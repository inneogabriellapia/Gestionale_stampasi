"""
Collegamento di una fattura ricevuta alla commessa tramite l'indirizzo di consegna.

Si usa solo quando nel documento non c'è il numero d'ordine (nessuna commessa collegata): si cercano nel testo
della fattura gli indirizzi di consegna delle commesse recenti. Se ce n'è uno, la fattura viene collegata alla
commessa più recente con quell'indirizzo e resta "da controllare" con una nota che spiega cosa è stato fatto.
"""
import re
import unicodedata
from datetime import timedelta
from functools import lru_cache

GIORNI_INDIETRO = 180          # commesse fino a 6 mesi prima della data della fattura
STATI_ESCLUSI = ("annullato", "chiuso")

ABBREVIAZIONI = [
    (r"\bv\.?\s*le\b", "viale"), (r"\bp\.?\s*za\b", "piazza"), (r"\bp\.?\s*zza\b", "piazza"),
    (r"\bc\.?\s*so\b", "corso"), (r"\bl\.?\s*go\b", "largo"), (r"\bv\.\s*", "via "),
]


def normalizza(testo):
    """Minuscole, senza accenti né punteggiatura, abbreviazioni sciolte, spazi singoli."""
    t = unicodedata.normalize("NFKD", testo or "").encode("ascii", "ignore").decode().lower()
    for regola, intero in ABBREVIAZIONI:
        t = re.sub(regola, intero + " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


@lru_cache(maxsize=20000)
def chiavi(indirizzo):
    """(via con civico, CAP) di un indirizzo di consegna; None se troppo vago per un confronto affidabile.
    Il risultato resta in memoria: durante la lettura OneDrive gli stessi indirizzi si confrontano molte volte."""
    righe = [r for r in (indirizzo or "").splitlines() if r.strip()]
    if not righe:
        return None
    cap = re.search(r"\b\d{5}\b", indirizzo)
    # la via è la prima riga con un numero civico che non sia solo il CAP
    via = next((normalizza(r) for r in righe
                if re.search(r"\d", re.sub(r"\b\d{5}\b", "", r)) and re.search(r"[A-Za-z]{3}", r)), "")
    via = re.sub(r"\b\d{5}\b.*$", "", via).strip()           # "via roma 3 20100 milano" -> "via roma 3"
    if len(via) < 8 or not re.search(r"\d", via):
        return None
    return via, cap.group(0) if cap else ""


def _compare(chiave, testo_norm):
    via, cap = chiave
    return f" {via} " in f" {testo_norm} " and (not cap or re.search(rf"\b{cap}\b", testo_norm))


def abbina_per_indirizzo(fattura, testo):
    """Collega la fattura alla commessa dall'indirizzo di consegna, se non ha già una commessa.
    -> la commessa collegata, o None."""
    from anagrafiche.models import Azienda
    from ordini.models import OrdineCliente

    if fattura.direzione != "passiva" or fattura.commessa_id or not testo:
        return None
    if fattura.righe.filter(commessa__isnull=False).exists():
        return None
    testo_norm = normalizza(testo)
    azienda = Azienda.corrente()
    nostra = chiavi(f"{azienda.indirizzo} {azienda.cap}")      # c'è su ogni fattura ricevuta
    # solo i campi che servono (con migliaia di ordini del sito caricare le commesse intere era lento)
    candidate = (OrdineCliente.objects.exclude(indirizzo_consegna="").exclude(stato__in=STATI_ESCLUSI)
                 .filter(data__lte=fattura.data, data__gte=fattura.data - timedelta(days=GIORNI_INDIETRO))
                 .order_by("-data", "-pk").values_list("pk", "indirizzo_consegna"))
    trovate = []
    for pk, indirizzo in candidate.iterator(chunk_size=2000):
        k = chiavi(indirizzo)
        if k and (not nostra or k[0] != nostra[0]) and _compare(k, testo_norm):
            trovate.append(pk)
    if not trovate:
        return None
    scelta = OrdineCliente.objects.get(pk=trovate[0])
    numeri = dict(OrdineCliente.objects.filter(pk__in=trovate[1:6]).values_list("pk", "numero"))
    altre = f" (altre {len(trovate) - 1} commesse con lo stesso indirizzo: " \
            f"{', '.join(numeri[pk] for pk in trovate[1:6] if pk in numeri)})" if len(trovate) > 1 else ""
    nota = (f"Nessun numero d'ordine nel documento: il programma ha trovato l'indirizzo di consegna della "
            f"commessa {scelta.numero} e ha collegato la fattura a quella{altre}. Controlla che sia giusta.")
    fattura.commessa = scelta
    fattura.da_verificare = True
    fattura.motivo_verifica = nota[:300]
    fattura.note = f"{fattura.note}\n{nota}".strip()
    fattura.save(update_fields=["commessa", "da_verificare", "motivo_verifica", "note"])
    fattura.righe.filter(commessa__isnull=True).update(commessa=scelta)
    return scelta
