"""Le categorie di StampaSi e il riconoscimento automatico dalla descrizione (italiano e inglese)."""
import re

CATEGORIE = ["Abbigliamento", "Calendari", "Gadget", "Shopper"]

# parole che indicano la categoria (radici, minuscole). L'ordine conta: prima le più specifiche.
PAROLE = [
    ("Calendari", [
        "calendar", "calendari", "planner", "agenda", "almanac", "trittico", "olandese", "spirale mensile",
    ]),
    ("Shopper", [
        "shopper", "shopping", "borsa", "borse", "bag", "tote", "sacca", "sacchetto", "sacchett", "busta", "buste",
        "tnt", "non woven", "nonwoven", "juta", "jute", "drawstring", "coulisse", "cooler bag", "borsa frigo",
    ]),
    ("Abbigliamento", [
        "t-shirt", "tshirt", "t shirt", "maglia", "maglie", "maglietta", "polo", "felpa", "felpe", "hoodie",
        "sweatshirt", "giacca", "giubbotto", "jacket", "gilet", "vest", "pile", "fleece", "softshell", "k-way",
        "cappellino", "cappello", "cap", "hat", "beanie", "berretto", "bandana", "sciarpa", "scarf", "grembiule",
        "apron", "camicia", "shirt", "pantalon", "trousers", "calze", "socks", "guanti", "gloves", "canotta",
        "tank top", "smanicat", "abbigliamento", "apparel", "uniform", "divisa", "tuta",
    ]),
]


def categoria_da_testo(testo):
    """Restituisce il nome della categoria riconosciuta nel testo, oppure None."""
    t = " " + re.sub(r"[^a-zà-ú0-9\- ]", " ", (testo or "").lower()) + " "
    for nome, parole in PAROLE:
        for p in parole:
            if re.search(r"(?<![a-zà-ú])" + re.escape(p), t):
                return nome
    return None


def categoria_oggetto(nome):
    from .models import Categoria
    if not nome:
        return None
    obj = Categoria.objects.filter(nome__iexact=nome).first()
    if obj is None:
        obj = Categoria.objects.create(nome=nome)
    return obj
