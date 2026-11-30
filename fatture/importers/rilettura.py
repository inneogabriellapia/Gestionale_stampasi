"""Rilettura dei documenti "da controllare": ogni documento viene riletto dal file originale con le regole di
lettura attuali (sostituisce quello di prima). Se adesso i dati si leggono tutti, esce da "Da controllare"."""
import logging
import threading

log = logging.getLogger(__name__)


def _stato(testo):
    from web.models import Impostazione
    Impostazione.scrivi("rilettura_da_controllare", testo[:200])


def stato():
    from web.models import Impostazione
    return Impostazione.leggi("rilettura_da_controllare")


def _rileggi_uno(nome_file, destinazione, fornitore=None, utente=""):
    from web.archivio_locale import PREFISSO_DOC, leggi_documento

    from .servizio import importa_file
    dati = leggi_documento(nome_file)
    rif = nome_file if nome_file.startswith(PREFISSO_DOC) else ""
    nome = nome_file[len(PREFISSO_DOC):] if rif else nome_file.rsplit("/", 1)[-1]
    return importa_file(nome, dati, destinazione=destinazione, utente=utente or "rilettura", fornitore=fornitore,
                        rif_onedrive=rif, sostituisci=True)


def elenco_lavori():
    """(file, destinazione, id fornitore) di tutti i documenti da controllare con un file originale."""
    from fatture.models import DocumentoDaConfermare, Fattura
    from ordini.models import OrdineFornitore

    lavori = []
    for f in Fattura.objects.filter(da_verificare=True).exclude(documento="").select_related("fornitore"):
        forn = f.fornitore_id if f.fornitore and not (f.fornitore.note or "").startswith("Creato automaticamente") else None
        lavori.append((f.documento.name, f.direzione, forn))
    for o in OrdineFornitore.objects.filter(da_verificare=True).exclude(documento=""):
        lavori.append((o.documento.name, "ordine_fornitore", o.fornitore_id))
    for d in DocumentoDaConfermare.objects.filter(stato="aperto").exclude(file=""):
        lavori.append((d.file.name, d.destinazione if d.destinazione in ("passiva", "attiva", "commessa") else "auto",
                       None))
    return lavori


def rileggi_lavoro(lavoro, utente=""):
    """Rilegge un documento. Restituisce risolti, ancora oppure errori."""
    from anagrafiche.models import Fornitore
    nome_file, dest, forn_id = lavoro
    forn = Fornitore.objects.filter(pk=forn_id).first() if forn_id else None
    try:
        e = _rileggi_uno(nome_file, dest, forn, utente)
    except Exception:
        log.exception("Rilettura non riuscita: %s", nome_file)
        return "errori"
    return {"creato": "risolti", "errore": "errori"}.get(e.stato, "ancora")


def rileggi_tutto(utente=""):
    """Rilegge (in questo thread) tutti i documenti da controllare."""
    lavori = elenco_lavori()
    c = {"risolti": 0, "ancora": 0, "errori": 0}
    for lavoro in lavori:
        c[rileggi_lavoro(lavoro, utente)] += 1
    testo = (f"finita: {len(lavori)} documenti riletti · {c['risolti']} ora a posto · {c['ancora']} ancora da controllare"
             + (f" · {c['errori']} non leggibili" if c["errori"] else ""))
    _stato(testo)
    return {"totale": len(lavori), **c}


def in_corso():
    from web.lavori import LAVORI
    return LAVORI["rilettura"].attivo


def avvia(utente=""):
    """Avvia la rilettura in sottofondo (con percentuale, Stoppa e Ferma). False se è già in corso."""
    from web.lavori import LAVORI
    return LAVORI["rilettura"].avvia()
