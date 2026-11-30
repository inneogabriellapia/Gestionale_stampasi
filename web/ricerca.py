"""Ricerca per nome che non si ferma a spazi, punti, maiuscole e accenti: "falk ross" trova "FALK&ROSS",
"midocean" trova "MID OCEAN", "srl" o "s.r.l." indifferente."""
import re
import unicodedata

from django.db.models import Q


def normalizza(testo):
    t = unicodedata.normalize("NFKD", str(testo or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def filtra(qs, q, campi):
    """qs filtrato dai campi che contengono q (anche senza spazi/punteggiatura). Mantiene l'ordine di qs."""
    q = (q or "").strip()
    if not q:
        return qs
    filtro = Q()
    for campo in campi:
        filtro |= Q(**{f"{campo}__icontains": q})
    ids = set(qs.filter(filtro).values_list("pk", flat=True))
    chiave = normalizza(q)
    parole = [normalizza(p) for p in q.split() if normalizza(p)]
    if chiave:
        for riga in qs.values_list("pk", *campi):
            testo = normalizza(" ".join(str(v) for v in riga[1:] if v))
            if chiave in testo or (parole and all(p in testo for p in parole)):
                ids.add(riga[0])
    return qs.filter(pk__in=ids)
