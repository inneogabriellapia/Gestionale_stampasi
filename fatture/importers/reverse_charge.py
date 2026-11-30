"""Riconoscimento delle fatture di fornitori UE (reverse charge / integrazione IVA) dal testo del documento.

Una fattura ricevuta è "UE" quando non ha IVA (0 €) e il documento lo dice (cessione intracomunitaria, reverse charge,
art. 138 direttiva, art. 7-bis…) oppure il fornitore ha una partita IVA di un altro paese UE. Le fatture italiane
con IVA non vengono mai toccate, anche se citano "art. 41" in un avviso legale.
"""
import logging
import re
from decimal import Decimal

log = logging.getLogger(__name__)

PAROLE_UE = re.compile(
    r"(?i)reverse[\s-]*charge|inversione\s+contabile|intra[\s-]*(comunitar\w*|community)|cessione\s+intracom|"
    r"articol[oe]\s*138|article\s*(138|19[46])|art\.?\s*7[\s-]*(bis|ter)\b|odwrotne\s+obci|fordított\s+adózás|"
    r"vat\s+(exempt|0\s*%\s*(eu|ue))|podatek\s+vat\s+ue|\bVAT\s+UE\s+0")
PIVA_UE = re.compile(r"\b(AT|BE|BG|CY|CZ|DE|DK|EE|EL|ES|FI|FR|HR|HU|IE|LT|LU|LV|MT|NL|PL|PT|RO|SE|SI|SK)"
                     r"\s?(U?\d[\dA-Z]{7,12})\b")


def paese_ue_nel_testo(testo):
    """Primo prefisso di partita IVA UE non italiana trovato nel testo (es. "PL"), oppure ""."""
    for m in PIVA_UE.finditer(testo or ""):
        return "GR" if m.group(1) == "EL" else m.group(1)
    return ""


def e_fattura_ue(testo, imposta, imponibile):
    if imponibile is None or imponibile <= 0 or abs(imposta or Decimal("0")) >= Decimal("0.01"):
        return False
    return bool(PAROLE_UE.search(testo or "")) or bool(paese_ue_nel_testo(testo))


def applica_al_fornitore(fornitore, paese=""):
    """Il fornitore diventa UE e tutte le sue fatture senza IVA passano all'integrazione (con protocollo)."""
    from anagrafiche.models import PAESI_UE
    from fatture.models import Fattura

    if fornitore is None:
        return 0
    if not fornitore.is_ue:
        nuovo = (paese or "").upper()
        if nuovo in PAESI_UE and nuovo != "IT":
            fornitore.nazione = nuovo
            fornitore.save(update_fields=["nazione"])
        elif not fornitore.is_estero:
            return 0      # paese non riconosciuto: si segnano solo le fatture che lo dicono esplicitamente
    n = 0
    for f in Fattura.objects.filter(direzione="passiva", fornitore=fornitore, reverse_charge=False, imposta=0,
                                    imponibile__gt=0):
        f.reverse_charge = True
        f.save()
        f.ricalcola_totali()
        n += 1
    return n


def controlla_fattura(fattura, testo):
    """Dopo l'importazione: se è una fattura UE la segna (e con lei il fornitore). Restituisce True se cambiata."""
    from fatture.models import Fattura

    if not isinstance(fattura, Fattura) or fattura.direzione != "passiva" or fattura.reverse_charge:
        return False
    if not e_fattura_ue(testo, fattura.imposta, fattura.imponibile):
        return False
    paese = paese_ue_nel_testo(testo)
    if applica_al_fornitore(fattura.fornitore, paese):
        return True
    fattura.reverse_charge = True          # il documento lo dice anche se il paese del fornitore non è noto
    fattura.save()
    fattura.ricalcola_totali()
    return True


VERSIONE = "1"


def controlla_esistenti():
    """Una volta sola (all'avvio del server): guarda i PDF delle fatture senza IVA già registrate, fornitore per
    fornitore (bastano pochi documenti per riconoscerlo), e segna quelle UE. Restituisce le fatture cambiate."""
    from django.db.models import Count

    from fatture.models import Fattura
    from web.archivio_locale import leggi_documento
    from web.models import Impostazione

    from .base import leggi_testo_pdf
    import io

    n = provati = letti = 0
    candidati = (Fattura.objects.filter(direzione="passiva", reverse_charge=False, imposta=0, imponibile__gt=0,
                                        fornitore__isnull=False).exclude(documento="")
                 .values("fornitore_id").annotate(q=Count("pk")))
    for c in candidati:
        for f in Fattura.objects.filter(direzione="passiva", reverse_charge=False, imposta=0, imponibile__gt=0,
                                        fornitore_id=c["fornitore_id"]).exclude(documento="")[:3]:
            if not f.documento.name.lower().endswith(".pdf"):
                continue
            provati += 1
            try:
                testo = leggi_testo_pdf(io.BytesIO(leggi_documento(f.documento.name)))
            except Exception:
                continue
            letti += 1
            if e_fattura_ue(testo, f.imposta, f.imponibile):
                cambiate = applica_al_fornitore(f.fornitore, paese_ue_nel_testo(testo))
                if not cambiate:
                    controlla_fattura(f, testo)
                    cambiate = 1
                n += cambiate
                break
    if letti or not provati:      # se OneDrive non era raggiungibile si riprova al prossimo avvio
        Impostazione.scrivi("reverse_charge_controllo", VERSIONE)
    if n:
        log.warning("Fatture di fornitori UE riconosciute: %s", n)
    return n
