"""Rebate (2/3): una scheda per fornitore (senza anno nel nome) con le righe una sotto l'altra, come nel file Excel.

Gli accordi dello stesso fornitore ("PF Concept - Loyalty" e "PF Concept - Growth") diventano una sola scheda
"PF Concept": ogni riga tiene la sua applicazione (premio fisso, sulla crescita...) e i premi si sommano.
"""
from decimal import Decimal

from django.db import migrations


def _applicazione(calcolo, testo):
    if calcolo in ("fisso", "crescita", "scaglioni"):
        return calcolo
    if "scaglion" in (testo or "").lower():          # "Da chiarire: totale/scaglioni" (Camac): a scaglioni,
        return "scaglioni"                           # come nel foglio Previsione
    return "totale"


def unisci_accordi(apps, schema_editor):
    Accordo = apps.get_model("anagrafiche", "AccordoRebate")
    Fornitore = apps.get_model("anagrafiche", "Fornitore")
    gruppi = {}
    for acc in Accordo.objects.order_by("-anno", "pk"):
        gruppi.setdefault(acc.nome.split(" - ")[0].strip(), []).append(acc)
    for nome, accordi in gruppi.items():
        anno = accordi[0].anno                       # si tiene l'anno più recente
        tenuti = sorted((a for a in accordi if a.anno == anno), key=lambda a: a.pk)
        primo = tenuti[0]
        note, nomi, ordine = [], [], 0
        for acc in tenuti:
            applicazione = _applicazione(acc.calcolo, acc.applicazione)
            for s in acc.scaglioni.order_by("soglia", "pk"):
                s.accordo_id, s.applicazione, s.ordine = primo.pk, applicazione, ordine
                if applicazione == "fisso" and s.percentuale is not None:
                    # "1,4% (10.852 €)": l'importo del file è arrotondato; come nel foglio Previsione si usa
                    # quello esatto (1,4% di 775.169 = 10.852,37)
                    esatti = [(x * s.percentuale / 100).quantize(Decimal("0.01")) for x in (s.soglia, s.soglia_fino) if x]
                    vicini = [e for e in esatti if s.importo_fisso is not None and abs(e - s.importo_fisso) < 1]
                    if vicini:
                        s.importo_fisso = vicini[0]
                    elif s.importo_fisso is None and esatti:
                        s.importo_fisso = esatti[0]
                s.save()
                ordine += 1
            for f in acc.fornitori.all():
                primo.fornitori.add(f)
            if acc.note and acc.note not in note:
                note.append(acc.note)
            if acc.rettifica:
                note.append(f"{acc.nome}: prima c'erano {acc.rettifica} € di fatturato aggiunti a mano.")
            nomi += [n.strip() for n in acc.nomi_nel_file.split(",") if n.strip() and n.strip() not in nomi]
        for acc in accordi:
            if acc.pk != primo.pk:
                acc.delete()
        primo.nome = nome[:150]
        primo.note = "\n".join(note)
        primo.nomi_nel_file = ", ".join(nomi)[:200]
        primo.save()
        if not primo.fornitori.exists():
            # il fornitore non c'era nel gestionale: si registra (come fa adesso l'importazione dei rebate)
            for n in nomi or [nome]:
                f = Fornitore.objects.filter(denominazione__iexact=n).first() or Fornitore.objects.create(
                    denominazione=n[:200], note="Creato automaticamente dall'importazione dei rebate")
                primo.fornitori.add(f)


class Migration(migrations.Migration):
    dependencies = [("anagrafiche", "0005_rebate_per_fornitore")]

    operations = [migrations.RunPython(unisci_accordi, migrations.RunPython.noop)]
