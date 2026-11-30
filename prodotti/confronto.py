"""
Confronto "intelligente" tra la descrizione del fornitore e il nome dei vostri prodotti.

Esempio:  fornitore  "Cotton shopping bag, natural, 130 gsm, 38x42cm"   (codice AP002182-00)
          prodotto   "Borsa shopping cotone naturale 130 g/m2 - 38X42 cm"  (COD. SHC099)
→ stessi materiali, colore, grammatura e misure: abbinamento sicuro anche se i codici sono diversi.

Cosa fa:
- traduce le parole inglesi più comuni dei cataloghi (cotton → cotone, bag → borsa, keyring → portachiavi…)
- riconosce misure (38x42), grammatura (130 g/m2 = 130 gsm = 130 g/mq), capacità (500 ml), formati (A5)
- se una misura o la grammatura è diversa l'abbinamento viene scartato (prodotto diverso)
- dà un punteggio da 0 a 1
"""
import re
from difflib import SequenceMatcher

SINONIMI = {
    # materiali
    "cotton": "cotone", "organic": "biologico", "bio": "biologico", "recycled": "riciclato", "rpet": "riciclato",
    "polyester": "poliestere", "nonwoven": "tnt", "jute": "juta", "paper": "carta", "kraft": "carta",
    "bamboo": "bambu", "wooden": "legno", "wood": "legno", "glass": "vetro", "metal": "metallo",
    "aluminium": "alluminio", "aluminum": "alluminio", "steel": "acciaio", "stainless": "inox", "plastic": "plastica",
    "silicone": "silicone", "leather": "pelle", "felt": "feltro", "canvas": "canvas", "cork": "sughero",
    "ceramic": "ceramica", "porcelain": "ceramica", "fleece": "pile", "copper": "rame", "insulated": "termica",
    "thermal": "termica", "thermo": "termica", "vacuum": "termica", "termico": "termica", "cover": "copertina",
    "hardcover": "copertina", "ruled": "righe", "lined": "righe", "dotted": "puntini", "squared": "quadretti",
    "sheets": "fogli", "pages": "pagine", "zipper": "zip", "pocket": "tasca", "gusset": "soffietto",
    # colori
    "natural": "naturale", "black": "nero", "white": "bianco", "blue": "blu", "navy": "blu", "red": "rosso",
    "green": "verde", "yellow": "giallo", "orange": "arancione", "grey": "grigio", "gray": "grigio",
    "pink": "rosa", "purple": "viola", "brown": "marrone", "beige": "beige", "silver": "argento", "gold": "oro",
    "nera": "nero", "bianca": "bianco", "rossa": "rosso", "gialla": "giallo",
    # oggetti
    "bag": "borsa", "bags": "borsa", "borse": "borsa", "shopper": "shopping", "tote": "shopping",
    "drawstring": "sacca", "backpack": "zaino", "keyring": "portachiavi", "keychain": "portachiavi",
    "pen": "penna", "ballpoint": "penna", "pencil": "matita", "notebook": "quaderno", "notepad": "blocco",
    "bottle": "borraccia", "mug": "tazza", "cup": "tazza", "umbrella": "ombrello", "cap": "cappellino",
    "hat": "cappello", "tshirt": "tshirt", "shirt": "maglia", "sweatshirt": "felpa", "hoodie": "felpa",
    "jacket": "giacca", "vest": "gilet", "apron": "grembiule", "scarf": "sciarpa", "calendar": "calendario",
    "charger": "caricatore", "cable": "cavo", "powerbank": "powerbank", "speaker": "altoparlante",
    "lanyard": "lanyard", "wristband": "braccialetto", "towel": "asciugamano", "blanket": "coperta",
    "lunchbox": "portapranzo", "cooler": "frigo", "handle": "manico", "handles": "manico", "manici": "manico",
    "long": "lungo", "lunghi": "lungo", "lunghe": "lungo", "short": "corto", "corti": "corto",
    "foldable": "pieghevole", "wall": "parete", "muro": "parete", "desk": "tavolo", "desktop": "tavolo",
    "table": "tavolo", "da": "", "spiral": "spirale", "monthly": "mensile", "weekly": "settimanale",
}
STOP = {
    "di", "da", "in", "con", "per", "e", "ed", "a", "al", "il", "la", "lo", "le", "gli", "i", "un", "una", "uno",
    "del", "della", "dei", "delle", "the", "and", "with", "of", "for", "in", "on", "cm", "mm", "pz", "pcs", "cod",
    "art", "codice", "x", "colore", "color", "colour", "col", "tipo", "type", "new", "nuovo", "model", "modello",
}


def _norm_numero(n):
    return n.replace(",", ".").rstrip("0").rstrip(".") if "." in n or "," in n else n


def attributi(testo):
    """Misure, grammatura, capacità, formato: devono coincidere se presenti in entrambi."""
    t = (testo or "").lower().replace("×", "x").replace("*", "x")
    out = {}
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:cm)?\s*x\s*(\d+(?:[.,]\d+)?)(?:\s*(?:cm)?\s*x\s*(\d+(?:[.,]\d+)?))?", t)
    if m:
        out["misure"] = "x".join(_norm_numero(g) for g in m.groups() if g)
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:g\s*/\s*m\s*[2²q]|gr?\s*/\s*mq|gsm|g/sqm|grammi(?:\s*al\s*mq)?|gr\b|g\b)", t)
    if m:
        out["grammatura"] = _norm_numero(m.group(1))
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(ml|l|cl)\b", t)
    if m:
        valore = float(m.group(1).replace(",", "."))
        ml = valore * {"ml": 1, "cl": 10, "l": 1000}[m.group(2)]
        out["capacita"] = str(int(ml))
    m = re.search(r"\b(a[3-6])\b", t)
    if m:
        out["formato"] = m.group(1)
    m = re.search(r"\b(\d{3,5})\s*mah\b", t)
    if m:
        out["mah"] = m.group(1)
    return out


def _radice(parola):
    if len(parola) > 5 and parola[-1] in "aeiou":
        return parola[:-1]
    return parola


def parole(testo):
    t = (testo or "").lower()
    t = re.sub(r"t[\s-]?shirt", "tshirt", t)
    t = re.sub(r"non[\s-]?woven", "nonwoven", t)
    t = re.sub(r"power[\s-]?bank", "powerbank", t)
    t = re.sub(r"\d+(?:[.,]\d+)?\s*(?:cm|mm|ml|cl|l|g|gr|gsm|mah)?\b", " ", t)
    out = set()
    for p in re.findall(r"[a-zà-ú]+", t):
        p = SINONIMI.get(p, p)
        if not p or p in STOP or len(p) < 3:
            continue
        out.add(_radice(p))
    return out


class Indice:
    """Pre-calcola parole e attributi dei prodotti, per confronti veloci su molti codici."""

    def __init__(self, prodotti, descrizioni_note=None):
        self.voci = []
        for p in prodotti:
            testi = [p.descrizione] + [x.strip() for x in (p.parole_chiave or "").split(",") if x.strip()]
            testi += (descrizioni_note or {}).get(p.pk, [])
            base = attributi(p.descrizione)          # misure e formato del nome valgono anche per gli altri nomi
            for testo in testi:
                self.voci.append((p, testo, parole(testo), {**base, **attributi(testo)}))

    def migliori(self, descrizione, quanti=2):
        """[(punteggio, prodotto)] ordinati, un prodotto compare una volta sola."""
        pf, af = parole(descrizione), attributi(descrizione)
        if not pf:
            return []
        risultati = {}
        for prodotto, testo, pp, ap in self.voci:
            s = punteggio(pf, af, pp, ap, descrizione, testo, veloce=True)
            if s > risultati.get(prodotto.pk, (0, None))[0]:
                risultati[prodotto.pk] = (s, prodotto, testo)
        candidati = sorted(risultati.values(), key=lambda x: -x[0])[:5]
        # rifinitura con il confronto dei caratteri solo sui migliori
        rifiniti = [(punteggio(pf, af, parole(t), {**attributi(p.descrizione), **attributi(t)}, descrizione, t), p)
                    for _, p, t in candidati]
        rifiniti.sort(key=lambda x: -x[0])
        return rifiniti[:quanti]


def punteggio(pf, af, pp, ap, testo_f="", testo_p="", veloce=False):
    if not pf or not pp:
        return 0.0
    comuni = pf & pp
    if not comuni:
        return 0.0
    copertura_prodotto = len(comuni) / len(pp)      # quante parole del vostro nome si ritrovano
    copertura_fornitore = len(comuni) / len(pf)
    s = 0.65 * copertura_prodotto + 0.25 * copertura_fornitore
    if not veloce:
        s += 0.10 * SequenceMatcher(None, " ".join(sorted(pf)), " ".join(sorted(pp))).ratio()
    else:
        s += 0.10 * copertura_prodotto
    for chiave in set(af) & set(ap):
        if af[chiave] == ap[chiave]:
            s += 0.12
        else:
            s *= 0.35          # misure o grammatura diverse: è un altro articolo
    for chiave in set(ap) - set(af):
        s *= 0.92              # il vostro nome specifica un dato che il fornitore non riporta
    return round(min(s, 1.0), 3)
