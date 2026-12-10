"""Vendite del sito lette in automatico dall'esportazione dell'area admin (out.php?action=invoices…).

Ogni VENDITE_SITO_ORE ore (e con il pulsante "Aggiorna dal sito" in Fatture emesse) il gestionale scarica le
fatture dell'ANNO IN CORSO a partire dall'ultima già importata e le registra come quando si carica il file a mano
(quelle già presenti vengono saltate). Anno e numero nell'indirizzo si aggiornano da soli.
"""
import base64
import logging
import tempfile
import threading
import time
import urllib.request
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from django.conf import settings
from django.db import close_old_connections
from django.db.models import Max
from django.utils import timezone

log = logging.getLogger("stampasi")
_LOCK = threading.Lock()


def _imp(chiave, valore_predefinito):
    """Valore inserito nella pagina Fatture emesse, altrimenti quello del file .env / predefinito."""
    from .models import Impostazione
    return Impostazione.leggi(chiave, "") or valore_predefinito


def url():
    return _imp("vendite_url", settings.VENDITE_SITO_URL)


def ore():
    try:
        return float(_imp("vendite_ore", "") or settings.VENDITE_SITO_ORE)
    except ValueError:
        return settings.VENDITE_SITO_ORE


def utente():
    return _imp("vendite_utente", settings.VENDITE_SITO_UTENTE)


def password():
    return _imp("vendite_password", settings.VENDITE_SITO_PASSWORD)


def configurato():
    return bool(url())


def indirizzo(anno=None):
    """L'indirizzo dell'esportazione con l'anno in corso e il numero dell'ultima fattura già importata."""
    from fatture.importers.sito import SEZIONALE_FATTURE
    from fatture.models import Fattura

    anno = anno or date.today().year
    parti = urlsplit(url())
    query = dict(parse_qsl(parti.query, keep_blank_values=True))
    ultimo = Fattura.objects.filter(direzione="attiva", sezionale=SEZIONALE_FATTURE, anno=anno).aggregate(
        m=Max("numero_progressivo"))["m"]
    if "year" in query:
        query["year"] = str(anno)
    if ultimo and "number" in query:
        query["number"] = str(ultimo)          # "from": dall'ultima importata (lei viene saltata come già presente)
    return urlunsplit((parti.scheme, parti.netloc, parti.path, urlencode(query), parti.fragment))


def scarica(indirizzo_web, timeout=300):
    """Scarica l'esportazione. Restituisce i byte; RuntimeError con una spiegazione chiara se non sono fatture."""
    from .importa_vendite import _testa_sito
    intestazioni = {"User-Agent": "Gestionale StampaSi"}
    if utente():
        chiave = base64.b64encode(f"{utente()}:{password()}".encode()).decode()
        intestazioni["Authorization"] = f"Basic {chiave}"
    if settings.VENDITE_SITO_COOKIE:
        intestazioni["Cookie"] = settings.VENDITE_SITO_COOKIE
    req = urllib.request.Request(indirizzo_web, headers=intestazioni)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (indirizzo scelto nel .env)
            dati = r.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise RuntimeError(f"il sito chiede di entrare (errore {exc.code}): inserisci utente e password "
                               "dell'esportazione in Fatture emesse → Vendite del sito")
        raise RuntimeError(f"il sito ha risposto con l'errore {exc.code}")
    except Exception as exc:
        raise RuntimeError(f"sito non raggiungibile ({type(exc).__name__}: {exc})")
    testa = dati[:4000]
    if not _testa_sito(testa):
        if b"<invoices" in testa and b"<invoice>" not in testa:
            return b""                        # nessuna fattura nuova
        if b"<form" in testa.lower() or b"password" in testa.lower() or b"login" in testa.lower():
            raise RuntimeError("il sito ha risposto con la pagina di accesso invece delle fatture: inserisci utente e "
                               "password dell'esportazione in Fatture emesse → Vendite del sito")
        if not dati.strip():
            return b""
        raise RuntimeError("il sito non ha restituito il file delle fatture (formato non riconosciuto)")
    return dati


def aggiorna(utente="automatico"):
    """Scarica e importa le vendite nuove (in questo thread). Restituisce un testo con il risultato."""
    from .importa_vendite import esegui
    from .models import Impostazione, ImportazioneVendite

    if not configurato():
        return "indirizzo delle vendite non impostato (Fatture emesse → Vendite del sito)"
    if not _LOCK.acquire(blocking=False):
        return "aggiornamento già in corso"
    try:
        try:
            dati = scarica(indirizzo())
        except RuntimeError as exc:
            testo = f"non riuscito: {exc}"
            Impostazione.scrivi("vendite_sito_esito", f"{timezone.localtime():%d/%m %H:%M} {testo}"[:500])
            log.warning("Vendite del sito: %s", testo)
            return testo
        if not dati:
            testo = "nessuna fattura nuova sul sito"
        else:
            cartella = Path(tempfile.mkdtemp(prefix="vendite_auto_"))
            (cartella / f"fatture_{date.today().year}.xml").write_bytes(dati)
            imp = ImportazioneVendite.objects.create(nome_file=f"automatica dal sito ({len(dati) // 1024} KB)",
                                                     utente=utente[:150])
            esegui(cartella, set(), imp, cancella_cartella=True, matching_in_sottofondo=True, avviso_se_niente=False)
            imp.refresh_from_db()
            testo = (f"{imp.fatture} fatture nuove, {imp.gia_presenti} già presenti" if imp.stato == "completata"
                     else f"importazione non riuscita: {imp.messaggi[:200]}")
        Impostazione.scrivi("vendite_sito_esito", f"{timezone.localtime():%d/%m %H:%M} {testo}"[:500])
        Impostazione.scrivi("vendite_sito_ultima", str(time.time()))
        log.warning("Vendite del sito aggiornate: %s", testo)
        return testo
    finally:
        _LOCK.release()


def in_corso():
    return _LOCK.locked()


def aggiorna_in_background(utente=""):
    if _LOCK.locked():
        return False

    def lavora():
        close_old_connections()
        try:
            aggiorna(utente or "manuale")
        except Exception:
            log.exception("Aggiornamento vendite del sito non riuscito")
        finally:
            close_old_connections()

    threading.Thread(target=lavora, name="vendite-sito", daemon=True).start()
    return True


def avvia_automatico():
    """Ogni N ore scarica le vendite nuove. Il ciclo gira sempre: si attiva appena l'indirizzo viene inserito."""

    def ciclo():
        from .models import Impostazione
        time.sleep(90)
        while True:
            try:
                close_old_connections()
                ultima = float(Impostazione.leggi("vendite_sito_ultima") or 0)
                if configurato() and ore() > 0 and time.time() - ultima >= ore() * 3600:
                    aggiorna("automatico")
            except Exception:
                log.exception("Aggiornamento automatico vendite del sito non riuscito")
            finally:
                close_old_connections()
            time.sleep(300)

    threading.Thread(target=ciclo, name="vendite-sito-automatico", daemon=True).start()
    return configurato()
