"""
Lettore "universale" per PDF di qualsiasi fornitore o cliente (fatture italiane, ordini, conferme).

Non conosce il formato in anticipo: cerca nel testo le informazioni tipiche (partite IVA, numero,
data, scadenza, imponibile, IVA, totale, numero d'ordine). Ogni dato trovato ha un'etichetta di
affidabilità; se manca qualcosa di essenziale il documento va "da confermare".
"""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .base import commesse_in

RE_DATA = r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})"
# importo con i decimali (1.220,00 · 34.67 · 1 234,50): numeri senza decimali (IBAN, codici, telefoni) non sono importi
RE_IMPORTO = r"(?<![\w.,])(-?(?:\d{1,3}(?:[.'\u00a0 ]\d{3})+|\d{1,7})[.,]\d{2})(?![\d])"
RIGHE_NON_IMPORTI = re.compile(r"iban|\bbic\b|swift|\babi\b|\bcab\b|c/c|conto\s+corrente|bank\s+account|"
                               r"\btel\b|telefono|phone|\bfax\b|cellulare|\brea\b|capitale\s+sociale|share\s+capital", re.I)
RE_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b")


def importo(testo):
    """Converte importi scritti in tutti i formati comuni: 1.234,56 · 1,234.56 · 1234,56 · 1 234,56 · 1'234.56"""
    if not testo:
        return None
    t = testo.strip().replace(" ", "").replace(" ", "").replace("'", "").replace("€", "")
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        intera, _, dec = t.rpartition(",")
        t = f"{intera.replace(',', '')}.{dec}" if len(dec) <= 2 else t.replace(",", "")
    elif t.count(".") > 1 or (t.count(".") == 1 and len(t.rpartition(".")[2]) == 3):
        t = t.replace(".", "")
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def data_it(g, d, m, y):
    try:
        anno = int(y)
        if anno < 100:
            anno += 2000
        valore = date(anno, int(m), int(d))
        # date impossibili (es. 2096 letto da "96") non sono la data del documento
        return valore if 2000 <= valore.year <= date.today().year + 1 else None
    except ValueError:
        return None


MESI = {"gen": 1, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "may": 5, "giu": 6, "jun": 6, "lug": 7, "jul": 7,
        "ago": 8, "aug": 8, "set": 9, "sep": 9, "sept": 9, "ott": 10, "oct": 10, "nov": 11, "dic": 12, "dec": 12}
RE_MESE = r"(gen|jan|feb|mar|apr|mag|may|giu|jun|lug|jul|ago|aug|sept?|ott|oct|nov|dic|dec)[a-z]*\.?"


def normalizza_date(testo):
    """Porta le date in forma gg/mm/aaaa: "Jan 18, 2026", "18 gennaio 2026", "18-Jan-2026" e le date americane
    (mm/gg/aaaa, riconosciute quando nel documento compare un giorno > 12 al secondo posto, es. 01/18/2026)."""
    numeriche = [m.groups() for m in re.finditer(RE_DATA, testo)]
    americano = any(int(m) > 12 and int(g) <= 12 for g, m, _ in numeriche) and \
        not any(int(g) > 12 for g, _, _ in numeriche)
    if americano:
        testo = re.sub(RE_DATA, lambda m: f"{m.group(2)}/{m.group(1)}/{m.group(3)}", testo)

    def da_mese(mese, giorno, anno):
        return f"{int(giorno):02d}/{MESI[mese.lower()[:4] if mese.lower().startswith('sept') else mese.lower()[:3]]:02d}/{anno}"

    testo = re.sub(r"\b" + RE_MESE + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
                   lambda m: da_mese(m.group(1), m.group(2), m.group(3)), testo, flags=re.I)
    testo = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-]+" + RE_MESE + r"[\s\-,]+(\d{4})\b",
                   lambda m: da_mese(m.group(2), m.group(1), m.group(3)), testo, flags=re.I)
    return testo


def _date_tutte(testo):
    return [x for x in (data_it(None, *m.groups()) for m in re.finditer(RE_DATA, testo)) if x]


def _cerca_data(testo, etichette):
    for et in etichette:
        m = re.search(et + r"[^\d\n]{0,25}" + RE_DATA, testo, re.I)
        if m:
            d = data_it(None, *m.groups()[-3:])
            if d:
                return d
    return None


def _cerca_importo(testo, etichette, prendi="ultimo"):
    trovati = []
    for et in etichette:
        for m in re.finditer(et + r"[^\d\n\-]{0,30}" + RE_IMPORTO, testo, re.I):
            v = importo(m.group(m.lastindex))
            if v is not None:
                trovati.append(v)
        if trovati:
            break
    if not trovati:
        return None
    return trovati[-1] if prendi == "ultimo" else max(trovati)


def partite_iva(testo):
    """Restituisce [(paese, numero)] trovati nel testo, senza doppioni."""
    out = []
    schemi = [
        r"(?:P\.?\s?I(?:VA|\.V\.A\.)|Partita\s+I\.?V\.?A\.?|VAT(?:\s+(?:Reg\.?|registration))?(?:\s+(?:No|Number|n)\.?)?|"
        r"Tax\s+ID|TIN|NIP|USt-?IdNr\.?|N\.?\s?IVA|Cod(?:ice)?\.?\s*Fisc(?:ale)?\.?\s*(?:e|/)\s*P\.?\s?IVA)"
        r"[\s:.#n°/]*([A-Z]{2})?\s?([0-9][0-9 \-]{6,14}[0-9])",
        r"\b(IT)\s?(\d{11})\b",
        r"\b([A-Z]{2})(\d{8,12})\b",
    ]
    for schema in schemi:
        for m in re.finditer(schema, testo, re.I):
            paese = (m.group(1) or "").upper()
            numero = re.sub(r"\D", "", m.group(2))
            if len(numero) < 8:
                continue
            if paese and paese not in PAESI:
                paese = ""
            if not paese and len(numero) == 11:
                paese = "IT"
            voce = (paese or "IT", numero)
            if voce not in out and all(numero != n for _, n in out):
                out.append(voce)
    return out


PAESI = {"IT", "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "EL", "HR", "HU", "IE", "LT",
         "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK", "CH", "GB", "SM", "US", "CN"}

ET_NUMERO_FATTURA = [
    r"(?:fattura|invoice|nota\s+di\s+credito|credit\s+note|documento)\s*(?:elettronica\s*)?(?:number|numero|num\.?|nr\.?|no\.?|n\.?|#)\s*[:°]?\s*",
    r"(?:numero|nr\.?|no\.?|n\.?)\s*(?:documento|fattura|doc\.?)\s*[:°]?\s*",
    r"(?:fattura|invoice)\s+",
]
ET_NUMERO_ORDINE = [
    r"(?:conferma\s+d['’]?ordine|ordine\s+(?:di\s+acquisto|cliente)?|order(?:\s+confirmation)?|purchase\s+order|"
    r"vs\.?\s*ordine|rif\.?\s*ordine|P\.?O\.?)\s*(?:numero|nr\.?|no\.?|n\.?|#)?\s*[:°]?\s*",
]


def _cerca_numero(testo, etichette, escludi=()):
    """escludi: partite IVA (solo cifre) da non scambiare per il numero del documento."""
    for et in etichette:
        for m in re.finditer(et + r"([A-Z0-9][A-Z0-9\-/_.]{0,24})", testo, re.I):
            valore = m.group(1).strip("./-_")
            cifre = re.sub(r"\D", "", valore)
            if cifre in escludi or any(len(e) >= 8 and e in cifre for e in escludi):
                continue
            if any(c.isdigit() for c in valore) and not re.fullmatch(RE_DATA, valore) and len(valore) <= 25:
                return valore
    return ""


IMPORTO_MASSIMO = Decimal("500000")   # oltre questa cifra per un singolo documento, l'importo letto non è credibile


def estrai(testo, nome_file="", nostra_piva=""):
    t = normalizza_date(testo or "")
    piva = [p for p in partite_iva(t) if p[1] != nostra_piva]
    # nota di credito solo se lo dice l'intestazione (non una frase in fondo al documento)
    tipo_doc = "TD04" if re.search(r"nota\s+di\s+credito|credit\s+note|gutschrift", t[:800], re.I) else "TD01"
    sembra_ordine = bool(re.search(r"\bordine\b|\border\b|purchase\s+order|conferma\s+d['’]?ordine", t, re.I)) and \
        not re.search(r"\bfattura\b|\binvoice\b", t, re.I)

    data_doc = _cerca_data(t, [r"data\s+(?:documento|fattura|emissione|doc\.?|ordine)", r"invoice\s+date",
                               r"order\s+date", r"\bdel\b", r"\bdata\b", r"\bdate\b"])
    if data_doc is None:
        tutte = _date_tutte(t)
        data_doc = tutte[0] if tutte else None
    scadenza = _cerca_data(t, [r"scadenza", r"due\s+date", r"data\s+scad", r"pagamento\s+entro", r"due\s+in"])

    # per gli importi si ignorano le righe con IBAN, telefoni, capitale sociale...
    t_importi = "\n".join(r for r in RE_IBAN.sub(" ", t).splitlines() if not RIGHE_NON_IMPORTI.search(r))
    imponibile = _cerca_importo(t_importi, [r"totale\s+imponibile", r"imponibile", r"net\s+(?:amount|value|total)",
                                    r"subtotal(?:e)?", r"totale\s+merce"])
    iva = _cerca_importo(t_importi, [r"totale\s+i\.?v\.?a\.?", r"totale\s+imposta", r"\bimposta\b", r"vat\s+amount",
                             r"\bi\.?v\.?a\.?\s+\d{1,2}\s*%", r"\biva\b"])
    totale = _cerca_importo(t_importi, [r"totale\s+(?:documento|fattura|ordine|da\s+pagare|complessivo|generale)",
                                r"netto\s+a\s+pagare", r"importo\s+totale", r"total\s+(?:amount|due|eur|invoice)",
                                r"amount\s+due", r"\btotale\b", r"\btotal\b"], prendi="max")
    m_al = re.search(r"(?:iva|vat|aliquota)[^%\n]{0,20}?(\d{1,2})(?:[.,]0{1,2})?\s*%", t, re.I)
    aliquota = Decimal(m_al.group(1)) if m_al else None

    # coerenza degli importi
    if totale and imponibile and iva is None and totale >= imponibile:
        iva = totale - imponibile
    if totale and iva is not None and imponibile is None:
        imponibile = totale - iva
    if imponibile and iva is not None and not totale:
        totale = imponibile + iva
    if totale and imponibile is None and aliquota is not None:
        imponibile = (totale / (1 + aliquota / 100)).quantize(Decimal("0.01"))
        iva = totale - imponibile
    if imponibile and iva is not None and totale and abs(imponibile + iva - totale) > Decimal("0.05"):
        # numeri incoerenti: ci fidiamo del totale e lo segnaliamo
        coerente = False
    else:
        coerente = True
    if aliquota is None and imponibile and iva is not None and imponibile > 0:
        stima = (iva / imponibile * 100).quantize(Decimal("1"))
        aliquota = stima if stima in (Decimal(0), Decimal(4), Decimal(5), Decimal(10), Decimal(22)) else None

    escludi = {n for _, n in partite_iva(t)} | ({re.sub(r"\D", "", nostra_piva)} if nostra_piva else set())
    escludi.discard("")
    if any(x is not None and abs(x) > IMPORTO_MASSIMO for x in (imponibile, iva, totale)):
        imponibile = iva = totale = None
        coerente = False
    numero_fattura = _cerca_numero(t, ET_NUMERO_FATTURA, escludi)
    numero_ordine = _cerca_numero(t, ET_NUMERO_ORDINE, escludi)
    commesse = commesse_in(t)[:5] or commesse_in(nome_file)[:1]

    return {
        "tipo_documento": tipo_doc,
        "sembra_ordine": sembra_ordine,
        "partite_iva": [f"{p}{n}" for p, n in piva],
        "numero": numero_fattura or (numero_ordine if sembra_ordine else ""),
        "numero_ordine": numero_ordine,
        "data": data_doc.isoformat() if data_doc else "",
        "scadenza": scadenza.isoformat() if scadenza else "",
        "imponibile": str(imponibile) if imponibile is not None else "",
        "iva": str(iva) if iva is not None else "",
        "totale": str(totale) if totale is not None else "",
        "aliquota": str(aliquota) if aliquota is not None else "",
        "importi_coerenti": coerente,
        "commesse": commesse,
        "intestazione": " ".join(t.split()[:40])[:300],
    }


def trova_controparte(testo, piva_trovate, modello):
    """Cerca tra le aziende registrate quella citata nel documento: prima per partita IVA, poi per nome/alias."""
    numeri = {re.sub(r"\D", "", p) for p in piva_trovate}
    if numeri:
        for c in modello.objects.filter(attivo=True).exclude(partita_iva=""):
            if re.sub(r"\D", "", c.partita_iva) in numeri or re.sub(r"\D", "", c.codice_fiscale or "-") in numeri:
                return c, "partita IVA"
    basso = (testo or "").lower()
    migliore = None
    for c in modello.objects.filter(attivo=True):
        for alias in c.alias_list():
            if len(alias) >= 4 and re.search(r"(?<![\w])" + re.escape(alias) + r"(?![\w])", basso):
                if migliore is None or len(alias) > migliore[1]:
                    migliore = (c, len(alias))
    if migliore:
        return migliore[0], "nome"
    return None, ""
