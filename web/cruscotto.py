"""Numeri pesanti del Cruscotto (margini, andamento, storico, rebate vicini) tenuti pronti in memoria.

Prima ogni apertura del Cruscotto ricalcolava i margini di tutta la storia una ventina di volte (fino a un minuto) e
il risultato si buttava appena arrivava una fattura nuova: durante le letture da OneDrive e dal sito succede di
continuo, così il server restava occupato e le letture rallentavano o si fermavano.

Adesso:
- il calcolo è uno solo (margini.services.MarginiGiornalieri) e gira al massimo uno alla volta;
- la pagina mostra subito l'ultimo calcolo; se ha più di AGGIORNA_DOPO secondi parte un ricalcolo in sottofondo
  e la volta dopo si vedono i numeri nuovi;
- all'avvio del server il calcolo parte da solo, così la prima apertura è già veloce.
"""
import logging
import threading
import time
from datetime import date, timedelta

from django.db import close_old_connections
from django.urls import reverse

log = logging.getLogger(__name__)

AGGIORNA_DOPO = 120          # secondi: oltre, il Cruscotto si ricalcola in sottofondo
MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]

_pronto = {"giorno": None, "quando": 0.0, "dati": None}
_calcolo = threading.Lock()          # un solo calcolo alla volta
_sottofondo = threading.Lock()


def _stesso_giorno_anno_prima(d):
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29 febbraio
        return d.replace(year=d.year - 1, day=28)


def definizioni_periodi(oggi):
    """(nome, da, a, da precedente, a precedente, etichetta del confronto) dei quattro riquadri del margine."""
    lun = oggi - timedelta(days=oggi.weekday())
    inizio_mese = oggi.replace(day=1)
    mese_prec_fine = inizio_mese - timedelta(days=1)
    mese_prec_inizio = mese_prec_fine.replace(day=1)
    giorno_mese_prec = min(oggi.day, mese_prec_fine.day)
    return [
        ("Oggi", oggi, oggi, oggi - timedelta(days=1), oggi - timedelta(days=1), "ieri"),
        ("Questa settimana", lun, oggi, lun - timedelta(days=7), oggi - timedelta(days=7), "stessi giorni sett. scorsa"),
        ("Questo mese", inizio_mese, oggi, mese_prec_inizio, mese_prec_inizio.replace(day=giorno_mese_prec),
         "stesso periodo mese scorso"),
        ("Quest'anno", oggi.replace(month=1, day=1), oggi, oggi.replace(year=oggi.year - 1, month=1, day=1),
         _stesso_giorno_anno_prima(oggi), "stesso periodo anno scorso"),
    ]


def calcola(oggi):
    """Tutti i numeri pesanti del Cruscotto, con un solo passaggio sulle fatture."""
    from decimal import Decimal

    from django.db.models import Min

    from fatture.models import Fattura
    from margini.services import MarginiGiornalieri, commesse_da_fatturare, riepilogo_storico

    from .grafici import barre, serie_da_totali

    inizio = time.monotonic()
    definizioni = definizioni_periodi(oggi)
    lun = oggi - timedelta(days=oggi.weekday())
    prima_fattura = Fattura.objects.aggregate(d=Min("data"))["d"]
    da = min([d[3] for d in definizioni] + [lun - timedelta(days=77)] + ([prima_fattura] if prima_fattura else []))
    base = MarginiGiornalieri(da, max(oggi, lun + timedelta(days=6)))

    periodi = []
    for nome, pda, pa, prec_da, prec_a, etichetta_prec in definizioni:
        categorie, t = base.periodo(pda, pa)
        _, p = base.periodo(prec_da, prec_a)
        variazione = None
        if p.margine and (t.ricavi or t.costi):
            variazione = ((t.margine - p.margine) / abs(p.margine) * 100).quantize(Decimal("1"))
        somma = t.ricavi + t.costi
        periodi.append({
            "nome": nome, "da": pda, "a": pa, "t": t, "prec": p, "etichetta_prec": etichetta_prec,
            "categorie": categorie, "variazione": variazione,
            "quota_ricavi": int(t.ricavi / somma * 100) if somma > 0 else 0,
            "vuoto": not t.ricavi and not t.costi, "acquisti": base.acquisti_periodo(pda, pa),
            "url": f"{reverse('web:margini')}?vista=intervallo&data_da={pda:%Y-%m-%d}&data_a={pa:%Y-%m-%d}"})

    serie = []
    for i in range(11, -1, -1):
        l = lun - timedelta(days=7 * i)
        _, t = base.periodo(l, l + timedelta(days=6))
        serie.append(("oggi" if i == 0 else f"{l:%d/%m}", f"Settimana dal {l:%d/%m/%Y}", t))

    storico = riepilogo_storico(oggi, base=base)
    grafico_storico = barre(serie_da_totali([
        (f"{MESI[int(v.periodo[5:7]) - 1]} {v.periodo[2:4]}", f"{MESI[int(v.periodo[5:7]) - 1]} {v.periodo[:4]}", v)
        for v in storico["mesi"]]), gruppo=40) if storico["mesi"] else None

    try:
        from anagrafiche import rebate
        rebate_vicini = [s for s in rebate.stati(oggi=oggi) if s.vicino]
    except Exception:                       # il Cruscotto non deve mai fermarsi per i rebate
        log.exception("Calcolo rebate per il Cruscotto non riuscito")
        rebate_vicini = []

    dati = {"periodi": periodi, "grafico": barre(serie_da_totali(serie)), "storico": storico,
            "grafico_storico": grafico_storico, "commesse_aperte": commesse_da_fatturare().count(),
            "rebate_vicini": rebate_vicini}
    log.info("Cruscotto calcolato in %.1f s", time.monotonic() - inizio)
    return dati


def _ricalcola(oggi):
    with _calcolo:
        dati = calcola(oggi)
        _pronto.update(giorno=oggi, quando=time.time(), dati=dati)
    return dati


def _in_sottofondo(oggi):
    if not _sottofondo.acquire(blocking=False):
        return                               # c'è già un ricalcolo in corso

    def lavoro():
        try:
            close_old_connections()
            _ricalcola(oggi)
        except Exception:
            log.exception("Ricalcolo del Cruscotto non riuscito")
        finally:
            close_old_connections()
            _sottofondo.release()

    threading.Thread(target=lavoro, name="cruscotto", daemon=True).start()


def dati(oggi=None, forza=False):
    """(dati, quando) per il Cruscotto. Subito l'ultimo calcolo se è di oggi; se è vecchio parte un ricalcolo in
    sottofondo. forza=True ricalcola adesso ("Aggiorna i numeri")."""
    from django.conf import settings
    oggi = oggi or date.today()
    if not getattr(settings, "CRUSCOTTO_IN_MEMORIA", True):
        return calcola(oggi), time.time()
    if not forza and _pronto["dati"] is not None and _pronto["giorno"] == oggi:
        if time.time() - _pronto["quando"] > AGGIORNA_DOPO:
            _in_sottofondo(oggi)
        return _pronto["dati"], _pronto["quando"]
    quando_prima = _pronto["quando"]
    with _calcolo:                           # se un altro lo sta già calcolando si aspetta quello, senza rifarlo
        if not forza and _pronto["dati"] is not None and _pronto["giorno"] == oggi:
            return _pronto["dati"], _pronto["quando"]
        if forza and _pronto["quando"] > quando_prima and _pronto["giorno"] == oggi:
            return _pronto["dati"], _pronto["quando"]
    _ricalcola(oggi)
    return _pronto["dati"], _pronto["quando"]


def dimentica():
    """Per i test: il prossimo Cruscotto si ricalcola."""
    _pronto.update(giorno=None, quando=0.0, dati=None)


def prepara_all_avvio():
    """All'avvio del server: il primo Cruscotto è già pronto quando qualcuno lo apre."""
    _in_sottofondo(date.today())
