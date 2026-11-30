"""Scadenza e pagamento letti dal documento.

- scadenza: "Scadenza", "Data scadenza", "Due date", "Due in: 14 days = 25.09.2026", "Termin płatności"…
  (solo date plausibili: dal giorno della fattura a un anno dopo);
- già pagata: "pagato", "paid", "carta di credito", "PayPal", "pagamento anticipato", "prepayment", "contrassegno",
  "importo dovuto 0,00"… In quel caso la fattura risulta saldata alla data del documento.
"""
import re
from datetime import timedelta
from decimal import Decimal

from .generico import RE_DATA, data_it

ETICHETTE_SCADENZA = [r"data\s+scadenza", r"scadenza", r"due\s+date", r"due\s+in", r"payment\s+due", r"zahlbar\s+bis",
                      r"termin\s+p[lł]atno[sś]ci", r"fizet[eé]si\s+hat[aá]rid[oő]", r"pagamento\s+entro", r"vencimiento",
                      r"vencimento", r"f[aä]llig"]

PAGATA = re.compile(
    r"(?i)\b(gi[aà]\s+pagat[oa]|pagat[oa]\s+(con|tramite|il|in\s+data)|fattura\s+(gi[aà]\s+)?(pagata|quietanzata)|"
    r"quietanza|(already|fully)\s+paid|paid\s+(by|with|on|in\s+full)|payment\s+received|amount\s+paid|"
    r"zap[lł]acono|fizetve|bezahlt|pagado|"
    r"(saldo|importo\s+dovuto|da\s+pagare|amount\s+due|balance\s+due)\s*:?\s*(eur|€)?\s*0[,.]00\b)")
# modi di pagamento che significano "già pagata": contano solo sulla riga del pagamento (non "accettiamo PayPal")
MODO_PAGATO = re.compile(r"(?i)carta\s+di\s+credito|credit\s+card|paypal|stripe|anticipat\w*|prepa(id|yment)|"
                         r"pre-payment|vorauskasse|contrassegno|cash\s+on\s+delivery")
RIGA_PAGAMENTO = re.compile(r"(?i)pagament|payment|metodo|modalit|paid|zahlung|condizion")


TERMINI = re.compile(r"(?i)(\d{2,3})\s*(?:gg|giorni|days|dni|tage|nap)\.?\s*(?:d\.?\s*f\.?|data\s+fattura|from\s+invoice"
                     r"(?:\s+date)?|df)?\s*(f\.?\s*m\.?|fine\s+mese|end\s+of\s+(?:the\s+)?month|e\.?o\.?m\.?)?")


def _fine_mese(d):
    prossimo = (d.replace(day=28) + timedelta(days=4))
    return prossimo - timedelta(days=prossimo.day)


def scadenza_dal_testo(testo, data_doc):
    for et in ETICHETTE_SCADENZA:
        for m in re.finditer(et + r"[^\n]{0,40}?" + RE_DATA, testo or "", re.I):
            d = data_it(None, *m.groups()[-3:])
            if d and data_doc and data_doc <= d <= data_doc + timedelta(days=365):
                return d
    # condizioni di pagamento: "30 gg d.f.f.m.", "pagamento 60 gg fine mese", "Net 30 days"
    if data_doc:
        for riga in (testo or "").splitlines():
            if not re.search(r"(?i)pagament|payment|termin|condizion|zahlung|fizet", riga):
                continue
            m = TERMINI.search(riga)
            if m and 0 < int(m.group(1)) <= 180:
                d = data_doc + timedelta(days=int(m.group(1)))
                return _fine_mese(d) if m.group(2) else d
    return None


def gia_pagata(testo):
    if PAGATA.search(testo or ""):
        return True
    return any(RIGA_PAGAMENTO.search(r) and MODO_PAGATO.search(r) for r in (testo or "").splitlines())


def completa_pagamento(fattura, testo):
    """Dopo l'importazione: scadenza scritta sul documento e fatture già pagate. True se qualcosa è cambiato."""
    if fattura.direzione != "passiva":
        return False
    cambiato = False
    d = scadenza_dal_testo(testo, fattura.data)
    if d and d != fattura.data_scadenza:
        fattura.data_scadenza = d
        cambiato = True
    if fattura.stato_pagamento != "pagata" and fattura.totale > 0 and gia_pagata(testo):
        fattura.importo_pagato = fattura.totale
        fattura.data_pagamento = fattura.data
        cambiato = True
    if cambiato:
        fattura.save()
    return cambiato


VERSIONE = "1"


def controlla_esistenti():
    """Una volta sola: rilegge i PDF delle fatture ricevute non saldate per scadenza e pagamento."""
    import io
    import logging

    from fatture.models import Fattura
    from web.archivio_locale import leggi_documento
    from web.models import Impostazione

    from .base import leggi_testo_pdf

    n = provati = letti = 0
    for f in Fattura.objects.filter(direzione="passiva").exclude(stato_pagamento="pagata").exclude(
            documento="").iterator():
        if not f.documento.name.lower().endswith(".pdf"):
            continue
        provati += 1
        try:
            testo = leggi_testo_pdf(io.BytesIO(leggi_documento(f.documento.name)))
        except Exception:
            continue
        letti += 1
        if completa_pagamento(f, testo):
            n += 1
    if letti or not provati:      # se OneDrive non era raggiungibile si riprova al prossimo avvio
        Impostazione.scrivi("pagamenti_controllo", VERSIONE)
    if n:
        logging.getLogger(__name__).warning("Scadenze/pagamenti letti dai documenti: %s fatture aggiornate", n)
    return n
