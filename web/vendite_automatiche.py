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


def aggiorna(utente="automatico", lavoro=None):
    """Scarica e importa le vendite nuove (in questo thread). Restituisce un testo con il risultato.
    lavoro: il LavoroVendite che mostra la percentuale nella pagina (e può fermare la lettura)."""
    from .importa_vendite import Interrotta, esegui
    from .models import Impostazione, ImportazioneVendite

    if not configurato():
        return "indirizzo delle vendite non impostato (Fatture emesse → Vendite del sito)"
    if not _LOCK.acquire(blocking=False):
        return "aggiornamento già in corso"
    try:
        indirizzo_web = indirizzo()
        log.warning("Vendite del sito: lettura da %s", indirizzo_web.split("?")[0])
        if lavoro:
            lavoro.messaggio = "scaricamento delle fatture dal sito…"
        try:
            dati = scarica(indirizzo_web)
        except RuntimeError as exc:
            testo = f"non riuscito: {exc}"
            Impostazione.scrivi("vendite_sito_esito", f"{timezone.localtime():%d/%m %H:%M} {testo}"[:500])
            log.warning("Vendite del sito: %s", testo)
            return testo
        if lavoro:
            lavoro.controlla(0)
        if not dati:
            testo = "il sito ha risposto: nessuna fattura nuova"
        else:
            n_sito = dati.count(b"<invoice>") + dati.count(b"<invoice ")
            if lavoro:
                lavoro.totale = n_sito
                lavoro.messaggio = f"0 di {n_sito} fatture lette dal sito"
            cartella = Path(tempfile.mkdtemp(prefix="vendite_auto_"))
            (cartella / f"fatture_{date.today().year}.xml").write_bytes(dati)
            imp = ImportazioneVendite.objects.create(nome_file=f"automatica dal sito ({len(dati) // 1024} KB)",
                                                     utente=utente[:150])
            esegui(cartella, set(), imp, cancella_cartella=True, matching_in_sottofondo=True, avviso_se_niente=False,
                   controllo=lavoro.controlla if lavoro else None)
            imp.refresh_from_db()
            if imp.stato == "completata":
                testo = (f"{imp.fatture} fatture nuove, {imp.gia_presenti} già presenti "
                         f"(il sito ne ha mandate {n_sito})")
            elif lavoro and lavoro.interrotto:
                testo = f"fermato a mano: {imp.fatture} fatture nuove registrate prima dello stop"
            else:
                testo = f"importazione non riuscita: {imp.messaggi[:200]}"
        Impostazione.scrivi("vendite_sito_esito", f"{timezone.localtime():%d/%m %H:%M} {testo}"[:500])
        Impostazione.scrivi("vendite_sito_ultima", str(time.time()))
        log.warning("Vendite del sito aggiornate: %s", testo)
        return testo
    except Interrotta:
        return "fermato a mano"
    finally:
        _LOCK.release()


def in_corso():
    return _LOCK.locked()


class LavoroVendite:
    """Aggiornamento dal sito con percentuale, "Stoppa" (pausa, poi "Riprendi") e "Ferma", come gli altri lavori
    (stessa interfaccia di web.lavori.Lavoro: si mostra con _lavoro.html). Riprendere = scaricare di nuovo dal sito:
    le fatture già registrate vengono saltate."""
    chiave, titolo = "vendite_sito", "Aggiornamento dal sito"

    def __init__(self):
        self.stato = "fermo"           # fermo | in_corso | in_pausa | fermato | finito | errore
        self.totale = self.fatti = 0
        self.messaggio = ""
        self.interrotto = False
        self._pausa = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.pausa_dal = 0.0           # time.time() di quando è stato premuto "Stoppa"

    @property
    def percentuale(self):
        return min(100, int(self.fatti * 100 / self.totale)) if self.totale else (100 if self.stato == "finito" else 0)

    @property
    def attivo(self):
        return self.stato == "in_corso"

    @property
    def in_pausa(self):
        return self.stato == "in_pausa"

    def controlla(self, letti):
        """Chiamato a ogni fattura letta: aggiorna la percentuale e si ferma se è stato premuto Stoppa o Ferma."""
        from .importa_vendite import Interrotta
        self.fatti = letti
        if self.totale:
            self.messaggio = f"{letti} di {self.totale} fatture lette dal sito"
        if self._stop.is_set() or self._pausa.is_set():
            self.interrotto = True
            raise Interrotta()

    def avvia(self, utente="manuale"):
        with self._lock:
            if self.stato in ("in_corso", "in_pausa") or _LOCK.locked():
                return False
            self._parti(utente)
        return True

    def riprendi(self):
        with self._lock:
            if self.stato != "in_pausa" or _LOCK.locked():
                return False
            self._parti("ripresa")
        return True

    def stoppa(self):
        if self.stato == "in_corso":
            self._pausa.set()
            self._aspetta()
            self.stato, self.messaggio = "in_pausa", f"in pausa a {self.fatti} di {self.totale}"
            self.pausa_dal = time.time()
            return True
        return False

    def ferma(self):
        if self.stato in ("in_corso", "in_pausa"):
            if self.stato == "in_corso":
                self._stop.set()
                self._aspetta()
            self.stato, self.messaggio = "fermato", f"fermato dopo {self.fatti} di {self.totale} fatture"
            from .models import Impostazione       # l'automatico riparte all'ora successiva, non subito
            Impostazione.scrivi("vendite_sito_ultima", str(time.time()))
            return True
        return False

    def _aspetta(self, secondi=10):
        fine = time.monotonic() + secondi
        while self._thread is not None and self._thread.is_alive() and time.monotonic() < fine:
            time.sleep(0.05)

    def _parti(self, utente):
        self.stato, self.totale, self.fatti, self.interrotto = "in_corso", 0, 0, False
        self.messaggio = "collegamento al sito…"
        self._pausa.clear()
        self._stop.clear()
        self._thread = threading.Thread(target=self._esegui, args=(utente,), name="vendite-sito", daemon=True)
        self._thread.start()

    def _esegui(self, utente):
        close_old_connections()
        try:
            testo = aggiorna(utente, self)
            if self._pausa.is_set():
                self.stato, self.messaggio = "in_pausa", f"in pausa a {self.fatti} di {self.totale}"
            elif self._stop.is_set():
                self.stato = "fermato"
            else:
                self.stato = "errore" if testo.startswith(("non riuscito", "importazione non riuscita")) else "finito"
                if self.stato == "finito" and not self.totale:
                    self.fatti = self.totale = 1           # nessuna fattura nuova: 100%
                self.messaggio = testo
        except Exception as exc:
            log.exception("Aggiornamento vendite del sito non riuscito")
            self.stato, self.messaggio = "errore", f"interrotto da un errore ({type(exc).__name__})"
        finally:
            close_old_connections()


LAVORO = LavoroVendite()


def aggiorna_in_background(utente=""):
    return LAVORO.avvia(utente or "manuale")


# un aggiornamento lasciato in pausa ferma quello automatico al massimo per queste ore
PAUSA_MASSIMA_ORE = 12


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
                    if LAVORO.stato != "in_pausa":
                        LAVORO.avvia("automatico")
                    elif time.time() - (LAVORO.pausa_dal or 0) >= PAUSA_MASSIMA_ORE * 3600:
                        LAVORO.riprendi()       # lasciato in pausa: dopo qualche ora riparte da solo
            except Exception:
                log.exception("Aggiornamento automatico vendite del sito non riuscito")
            finally:
                close_old_connections()
            time.sleep(300)

    threading.Thread(target=ciclo, name="vendite-sito-automatico", daemon=True).start()
    return configurato()
