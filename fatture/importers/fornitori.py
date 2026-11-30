"""
Lettori dedicati alle fatture PDF dei principali fornitori di StampaSi.

Per ogni fornitore si legge: numero, data, imponibile, IVA, totale, commesse (il numero d'ordine del sito
che StampaSi scrive come riferimento) e le righe con codice, descrizione, quantità, prezzo e importo.
La somma delle righe deve tornare con l'imponibile del documento; se non torna si aggiunge una riga di
rettifica, così il costo registrato è sempre l'imponibile esatto della fattura.

Un PDF può contenere più fatture (es. invio cumulativo): le pagine vengono raggruppate per numero di fattura.
"""
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from .base import DocumentoEstratto, RigaEstratta

N = r"(?:-?\d{1,3}(?:[.\u00a0 ]\d{3})+(?:,\d+)?|-?\d+(?:[.,]\d+)?)"     # importo in tutti i formati usati
RE_COMMESSA = re.compile(r"(?<![\d/.-])(2\d{5})(?![\d/])")
ACCESSORI = re.compile(
    r"(?i)stamp|print|personalizz|impiant|set\s?-?up|trasport|spedizion|freight|shipping|porte|consegna|corriere|"
    r"costo|transfer|serigraf|tampograf|ricam|incision|laser|doming|sublimaz|digitale|uv\b|imball|packing|"
    r"\bdpd\b|\bdhl\b|\bups\b|\btnt\b|\bbrt\b|campionatura|manipolazione|hk[a-z]?\b|setup|insert|confezion|"
    r"addebito|contributo|charge|fee")
MESI = {"gen": 1, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "may": 5, "giu": 6, "jun": 6, "lug": 7, "jul": 7,
        "ago": 8, "aug": 8, "set": 9, "sep": 9, "ott": 10, "oct": 10, "nov": 11, "dic": 12, "dec": 12}


def num(testo):
    """'1.234,56' · '1 130,96' · '138.60' · '1,740' (3 decimali) · '-0,50' → Decimal"""
    if testo is None:
        return None
    t = str(testo).strip().replace(" ", " ").replace("€", "").replace("EUR", "").strip()
    t = re.sub(r"(?<=\d)[ ](?=\d{3}\b)", "", t)
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".") if t.rfind(",") > t.rfind(".") else t.replace(",", "")
    elif "," in t:
        t = t.replace(",", ".")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def data(testo):
    if not testo:
        return None
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})", testo)
    try:
        if m:
            a = int(m.group(3))
            return date(a + 2000 if a < 100 else a, int(m.group(2)), int(m.group(1)))
        m = re.search(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?\s+(\d{4})", testo, re.I)
        if m and m.group(2).lower() in MESI:
            return date(int(m.group(3)), MESI[m.group(2).lower()], int(m.group(1)))
    except ValueError:
        return None
    return None


def cerca(testo, *schemi, gruppo=1, flags=re.I | re.M):
    for s in schemi:
        m = re.search(s, testo, flags)
        if m:
            return m.group(gruppo).strip()
    return ""


def riga(codice, descrizione, qta, prezzo, importo, commessa="", accessoria=None):
    descrizione = " ".join((descrizione or "").split())
    q, p, imp = num(qta) if qta is not None else Decimal("1"), num(prezzo), num(importo)
    if imp is None:
        return None
    if p is None:
        p = (imp / q) if q else imp
    acc = bool(ACCESSORI.search(f"{codice} {descrizione}")) if accessoria is None else accessoria
    return RigaEstratta(codice=(codice or "")[:80], descrizione=descrizione[:500] or (codice or "riga"),
                        quantita=q or Decimal("1"), prezzo_unitario=p, imponibile=imp, commessa=commessa, accessoria=acc)


@dataclass
class Fornitore:
    chiave: str
    denominazione: str
    partita_iva: str
    nazione: str
    alias: str
    riconosci: str                       # espressione cercata nel testo
    numero: re.Pattern                   # numero della fattura (per dividere i PDF con più fatture)
    estrai: object = None                # funzione(testo) -> dict
    iva_italiana: bool = True


# ---------------------------------------------------------------- lettori

def _mid_ocean(t):
    righe, prec = [], None
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.match(rf"^(.+?)\s+(?:\d{{4}} \d{{4}} \d{{2}}\s+)?({N})\s+PC\s+({N})\s+PC\s+EUR\s+({N})$", linea)
        if m:
            prec = riga("", m.group(1), m.group(2), m.group(3), m.group(4), accessoria=False)
            righe.append(prec)
            continue
        m = re.match(r"^([A-Z]{2,5}\d{3,6}(?:-[A-Z0-9]+)*)\s+[A-Z]{2}$", linea)
        if m and prec is not None and not prec.codice:
            prec.codice = m.group(1)
            continue
        m = re.match(rf"^(Costo [^\d]+?|Trasporto|Spese [^\d]+?|Contributo [^\d]+?|Supplemento [^\d]+?)\s+({N})$", linea)
        if m and "totale" not in m.group(1).lower():
            righe.append(riga(m.group(1).upper()[:20].replace(" ", "-"), m.group(1), "1", None, m.group(2), accessoria=True))
    nc = bool(re.search(r"^NOTA DI CREDITO", t, re.M))
    return {
        "numero": cerca(t, r"\bFattura (\d{6,})"), "data": data(cerca(t, r"\bData (\d{2}\.\d{2}\.\d{4})", r"Fecha (\d{2}\.\d{2}\.\d{4})")),
        "imponibile": num(cerca(t, rf"Costo totale IVA esclusa EUR ({N})")),
        "totale": num(cerca(t, rf"Totale fattura:\s*EUR ({N})", rf"Importe de abono:\s*EUR ({N})", rf"Totale.*?EUR ({N})")),
        "commesse": RE_COMMESSA.findall(cerca(t, r"^Riferimento (\S+)")), "righe": righe, "nota_credito": nc,
    }


def _promozionale(t):
    righe, blocchi = [], []
    vs_prima = None
    corrente = ""
    for linea in t.splitlines():
        linea = linea.strip()
        vs = re.match(r"^Vs\.Rifer\.Ordine\s+(\S+)", linea)
        if vs:
            if vs_prima is None:
                vs_prima = not righe
            if vs_prima:
                corrente = vs.group(1)
            else:   # il riferimento chiude il blocco di righe che lo precede
                for r in reversed(righe):
                    if r.commessa:
                        break
                    r.commessa = vs.group(1)
            continue
        if linea.startswith("Ns.Rifer.Ordine") and not vs_prima:
            corrente = ""
        m = re.match(rf"^([A-Z0-9][A-Z0-9.\-/]{{2,}})\s+(.+?)\s+(NR|PZ|N\.|CF|KG|MT)\s+({N})\s+({N})\s+(?:({N})\s+)?({N})\s+(\d{{1,2}})$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(4), m.group(5), m.group(7), commessa=corrente if vs_prima else ""))
            continue
        m = re.match(rf"^(TRN|SPE\w*|IMB\w*|CONTR\w*)\s+(.+?)\s+({N})\s+(\d{{1,2}})$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), "1", None, m.group(3), commessa=corrente if vs_prima else "",
                              accessoria=True))
    tot = re.search(rf"TotaleIva\s+TotaleFattura\s*\n\s*((?:{N}\s+)*{N})\s*$", t, re.M)
    imponibile = iva = totale = None
    if tot:
        valori = [num(x) for x in re.findall(N, tot.group(1))]
        if len(valori) >= 3:
            imponibile, iva, totale = valori[-3:]
    return {
        "numero": cerca(t, r"^Accompagnatoria\s+(\S+)", r"^(?:Fattura|NotaCredito|Nota di credito)\s+(\d+/\d+)"),
        "data": data(cerca(t, r"^Accompagnatoria\s+\S+\s+(\d{2}/\d{2}/\d{2,4})", r"^\S+\s+\d+/\d+\s+(\d{2}/\d{2}/\d{2,4})")),
        "imponibile": imponibile, "iva": iva, "totale": totale, "righe": righe,
        "commesse": list(dict.fromkeys(r.commessa for r in righe if r.commessa)),
        "nota_credito": bool(re.search(r"^Nota\s*(?:di)?\s*Credito", t[:300], re.I | re.M)),
    }


def _gorfactory(t):
    righe, corrente, sospesa = [], "", None
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.match(r"^Delivery:\s*\d+\s*/\s*(\S+)", linea)
        if m:
            corrente = (RE_COMMESSA.findall(m.group(1)) or [""])[0]
            continue
        m = re.match(rf"^({N})\s+({N})\s+({N})$", linea)
        if m:
            sospesa = m.groups()
            continue
        m = re.match(rf"^([A-Z]{{2}}\d{{3,}}[A-Z0-9]*)\s+(.+?)\s+({N})\s+({N})\s+({N})$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), commessa=corrente, accessoria=False))
            continue
        m = re.match(r"^([A-Z]{2}\d{3,}[A-Z0-9]*)\s+(.+)$", linea)
        if m and sospesa:
            righe.append(riga(m.group(1), m.group(2), sospesa[0], sospesa[1], sospesa[2], commessa=corrente, accessoria=False))
            sospesa = None
    for etichetta, nome in (("FREIGHT", "Trasporto"), ("M. CHARGE", "Supplemento"), ("ARR. FEES", "Spese")):
        valore = num(cerca(t, rf"^{re.escape(etichetta)}:\s*\n?\s*({N})"))
        if valore:
            righe.append(riga(etichetta.replace(". ", "-"), nome, "1", None, str(valore), accessoria=True))
    tot = re.search(rf"^({N}) EUR ({N}) EUR ({N}) EUR", t, re.M)
    return {
        "numero": cerca(t, r"^\d{2}/\d{2}/\d{2}\s+(\d{8,})"), "data": data(cerca(t, r"^(\d{2}/\d{2}/\d{2})\s+\d{8,}")),
        "imponibile": num(tot.group(2)) if tot else None, "totale": num(tot.group(3)) if tot else None,
        "commesse": RE_COMMESSA.findall(cerca(t, r"^Reference Number\s*\n\s*(.+)$")) or
        list(dict.fromkeys(r.commessa for r in righe if r.commessa)),
        "righe": righe, "nota_credito": bool(re.search(r"CREDIT NOTE|ABONO", t[:2500])),
    }


def _pf_concept(t):
    righe, dentro = [], False
    for linea in t.splitlines():
        linea = linea.strip()
        if linea.startswith("Nr. Ordine Descrizione"):
            dentro = True
            continue
        if linea.startswith(("Totale Parziale", "Pagamento", "Number of statistics", "Descrizione N°")) or "Pagina" in linea:
            dentro = False
            continue
        if not dentro:
            continue
        m = re.match(rf"^(?:\d{{6,8}}\s+)?(.+?)\s+([A-Z0-9]{{6,12}})(?:\s+\d{{3}})?\s+({N})\s+({N})(?:\s+({N}))?\s+({N})$", linea)
        if m and "%" not in linea:
            righe.append(riga(m.group(2), m.group(1), m.group(3), m.group(4), m.group(6)))
            continue
        m = re.match(rf"^((?:addebito|costi?|spese|contributo|supplemento)\b.*?)\s+({N})$", linea, re.I)
        if m:
            righe.append(riga("SPESE", m.group(1), "1", None, m.group(2), accessoria=True))
    iva = sum((num(x) for x in re.findall(rf"IVA \(\s*[\d,]+%\s+sopra\s+{N}\)\s+({N})", t)), Decimal("0"))
    nl = bool(re.search(r"ai fini IVA in Olanda|CESSIONE INTRACOMUNITARIA", t))
    return {
        "numero": cerca(t, r"Nr\. (?:Fattura|Nota di credito|Credit Note):\s*(\d+)"),
        "data": data(cerca(t, r"Data:\s*(\d{2}/\d{2}/\d{2,4})")),
        "imponibile": num(cerca(t, rf"Totale Parziale\s+({N})")),
        "iva": iva, "totale": num(cerca(t, rf"Totale EUR\s*:?\s*({N})")),
        "fornitore": ("pfconcept_nl", "PF Concept International Cooperatief U.A. (NL)", "856618019B01", "NL") if nl else None,
        "commesse": list(dict.fromkeys(RE_COMMESSA.findall(" ".join(re.findall(r"^\d{7} / \d+ (\S+)", t, re.M))))),
        "righe": righe, "nota_credito": bool(re.search(r"Nota di credito|Credit Note", t[:1500], re.I)),
    }


def _falk(t):
    righe = []
    for linea in t.splitlines():
        m = re.match(rf"^(\d{{4,6}})\s+(.+?)\s+({N})\s*pezzi\s+({N})\s+({N})$", linea.strip())
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), accessoria=False))
    for nome, valore in re.findall(rf"^(Trasporto|Spese [^\d]+|Contributo [^\d]+|Supplemento [^\d]+)\s+({N})$", t, re.M):
        righe.append(riga("SPESE", nome, "1", None, valore, accessoria=True))
    return {
        "numero": cerca(t, r"Nr\. Documento\s+(\d+)"), "data": data(cerca(t, r"^Data\s+(\d{2}\.\d{2}\.\d{4})")),
        "imponibile": num(cerca(t, rf"Importo IVA [\d,]+ %\s+({N})\s+{N}", rf"^Imponibile\s+({N})$", rf"Imponibile EUR\s+({N})")),
        "iva": num(cerca(t, rf"Importo IVA [\d,]+ %\s+{N}\s+({N})")),
        "totale": num(cerca(t, rf"^Totale EUR\s+({N})")),
        "commesse": RE_COMMESSA.findall(cerca(t, r"Il suo rif\s+(\S+)")), "righe": righe,
        "nota_credito": bool(re.search(r"^Nota di credito", t[:600], re.I | re.M)),
    }


def _stricker(t):
    righe, corrente = [], ""
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.search(r"Ordine n\.\s+(\S+)$", linea)
        if m and linea.startswith("Origine"):
            corrente = (RE_COMMESSA.findall(m.group(1)) or [""])[0]
            continue
        m = re.match(rf"^(\S+)\s+((?:PD|CS|SV)-\d+)\s+(.+?)\s+({N})UN\s+({N})\s+({N})\s+[\d,]+$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(3), m.group(4), m.group(5), m.group(6), commessa=corrente,
                              accessoria=not m.group(2).startswith("PD")))
    return {
        "numero": cerca(t, r"FATTURA SINV (SINV-\S+)", r"NOTA DI CREDITO \S+ (\S+)"),
        "data": data(cerca(t, r"^(\d{2}-\d{2}-\d{4}) \d{2}-\d{2}-\d{4}")),
        "imponibile": num(cerca(t, rf"Totale netto ({N}) EUR")), "iva": num(cerca(t, rf"Totale con IVA ({N}) EUR")),
        "totale": num(cerca(t, rf"TOTALE ({N}) EUR")),
        "commesse": RE_COMMESSA.findall(cerca(t, r"^Ordine n\.\s+(.+)$")), "righe": righe,
        "nota_credito": bool(re.search(r"NOTA DI CREDITO", t[:300])),
    }


def _xd(t):
    righe = []
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.match(rf"^(?:\d+\s+)?([A-Z0-9][A-Za-z0-9_\-.]{{2,}})\s+(.+?)\s+({N})\s+({N})\s+({N})$", linea)
        if m and not linea.startswith(("Imponibile", "Totale", "IVA", "Peso")):
            righe.append(riga(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)))
    return {
        "numero": cerca(t, r"Numero (?:fattura|nota di credito)\s+(\S+)"),
        "data": data(cerca(t, r"^Data\s+(\d{1,2} \w+ \d{4})", r"^Data\s+(\S+)")),
        "imponibile": num(cerca(t, rf"^Imponibile\s+({N})")), "iva": num(cerca(t, rf"^IVA\s+({N})")),
        "totale": num(cerca(t, rf"^Totale\s+({N})")), "commesse": RE_COMMESSA.findall(cerca(t, r"Rif\. cliente\s+(.+)$")),
        "righe": righe, "nota_credito": bool(re.search(r"Nota di credito", t[:1500], re.I)),
    }


def _giving(t):
    righe, corrente = [], ""
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.search(r"Riferimenti:\s*(\S+)", linea)
        if m:
            corrente = (RE_COMMESSA.findall(m.group(1)) or [""])[0]
            continue
        m = re.match(rf"^(\d+ \d{{2,3}})\s+(.+?)\s+(?:[A-Z]{{2}}\s+)?({N})\s+({N})\s+({N})$", linea)
        if m:
            righe.append(riga(m.group(1).replace(" ", "-"), m.group(2), m.group(3), m.group(4), m.group(5), commessa=corrente))
    tot = re.search(rf"^Merci\s*\n\s*({N})\s+({N})\s+[\d,]+\s+EUR\s+({N})", t, re.M)
    return {
        "numero": cerca(t, r"^\d{6} (\d{8}) \d{2}-\d{2}-\d{4}"), "data": data(cerca(t, r"^\d{6} \d{8} (\d{2}-\d{2}-\d{4})")),
        "imponibile": num(tot.group(1)) if tot else None, "iva": num(tot.group(2)) if tot else None,
        "totale": num(tot.group(3)) if tot else None, "righe": righe,
        "commesse": list(dict.fromkeys(r.commessa for r in righe if r.commessa)),
        "nota_credito": bool(re.search(r"Nota di credito|Credit note", t[:800], re.I)),
    }


def _solo(t):
    righe, corrente = [], ""
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.match(r"^Vs\. riferimento\s+(.+)$", linea)
        if m:
            corrente = (RE_COMMESSA.findall(m.group(1)) or [""])[0]
            continue
        m = re.match(rf"^(\d\S+)\s+(.+?)\s+(?:(PCS|PZ|NR)\s+)?({N})\s+({N})\s+(?:({N})\s+)?({N})\s+\d{{1,2}}$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(4), m.group(5), m.group(7), commessa=corrente))
    tot = re.search(rf"TOTALE IMPONIBILE TOTALE IVA IMPORTO\s*\n\s*({N})\s+({N})\s+EUR\s+({N})", t)
    return {
        "numero": cerca(t, r"^(\d{2}F\w*-\d+)\s+\d{2}/\d{2}/\d{4}"), "data": data(cerca(t, r"^\d{2}F\w*-\d+\s+(\d{2}/\d{2}/\d{4})")),
        "imponibile": num(tot.group(1)) if tot else None, "iva": num(tot.group(2)) if tot else None,
        "totale": num(tot.group(3)) if tot else None, "righe": righe,
        "commesse": list(dict.fromkeys(r.commessa for r in righe if r.commessa)),
        "nota_credito": bool(re.search(r"NOTA (?:DI )?CREDITO", t[:800])),
    }


def _deonet(t):
    return {
        "numero": cerca(t, r"(?:Fattura|Nota di credito)\s+(INV/\d{4}/\d+|RINV/\d{4}/\d+)"),
        "data": data(cerca(t, r"^(\d{2}/\d{2}/\d{4}) \d{2}/\d{2}/\d{4}")),
        "imponibile": num(cerca(t, rf"Importo imponibile\s+({N})")), "iva": num(cerca(t, rf"^VAT \d+%\s+({N})")),
        "commesse": RE_COMMESSA.findall(cerca(t, r"^\d{2}/\d{2}/\d{4} \d{2}/\d{2}/\d{4} .*$", gruppo=0)), "righe": [],
        "nota_credito": bool(re.search(r"Nota di credito|Credit note", t[:1500], re.I)),
    }


def _stanley(t):
    righe = []
    for linea in t.splitlines():
        linea = linea.strip()
        m = re.match(rf"^(ST[A-Z0-9]{{8,}})\s+(.+?)\s+({N})\s+({N})\s+({N})\s+({N})$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(3), m.group(4), m.group(6), accessoria=False))
            continue
        m = re.match(rf"^(TRANS\w*)\s+(.+?)\s+({N})$", linea)
        if m:
            righe.append(riga(m.group(1), m.group(2), "1", None, m.group(3), accessoria=True))
    return {
        "numero": cerca(t, r"^(STEU\d+|SCEU\d+)\s+\d{2}/\d{2}/\d{4}"), "data": data(cerca(t, r"^ST\w+\s+(\d{2}/\d{2}/\d{4})")),
        "imponibile": num(cerca(t, rf"Totale ordine EUR ({N})")), "iva": num(cerca(t, rf"^IVA EUR ({N})")),
        "totale": num(cerca(t, rf"Totale del\s*\nEUR ({N})", rf"inclusa\)\s*\n?EUR ({N})", rf"EUR ({N})\s*\ninclusa")),
        "commesse": RE_COMMESSA.findall(cerca(t, r"^(\d{6}) NA$", r"Riferimento del tuo ordine.*\n(?:.*\n){0,3}?(\d{6})\b")),
        "righe": righe, "nota_credito": bool(re.search(r"NOTA DI CREDITO|CREDIT NOTE", t[:400])),
    }


def _camac(t):
    righe = []
    for linea in t.splitlines():
        m = re.match(rf"^(\S+)\s+(.+?)\s+N\.\s+({N})\s+({N})\s+({N})\s+\d+%\s+\d+$", linea.strip())
        if m:
            righe.append(riga(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5),
                              accessoria=bool(re.match(r"ADD\.|SPESE|TRASP", m.group(1)))))
    tot = re.search(rf"^\d{{2}}-\d{{2}}-\d{{4}}\s+({N})\s+({N})\s+({N})\s+({N})\s+({N})\s*$", t, re.M)
    return {
        "numero": cerca(t, r"^(\d+/\d+) \d{2}-\d{2}-\d{4} \d+ IT"), "data": data(cerca(t, r"^\d+/\d+ (\d{2}-\d{2}-\d{4}) \d+ IT")),
        "imponibile": num(tot.group(3)) if tot else None, "iva": num(tot.group(4)) if tot else None,
        "totale": num(tot.group(5)) if tot else None, "righe": righe, "commesse": [],
        "nota_credito": bool(re.search(r"NOTA DI CREDITO|CREDIT NOTE", t[:600])),
    }


def _sipec(t):
    m = re.search(rf"IMPONIBILE ALIQ\. IMPORTO IVA TOTALE FATTURA\s*\n\s*({N})\s+\d+.*?({N})\s*\nEUR ({N})", t)
    return {
        "numero": cerca(t, r"\b((?:NC|FAT|FT)[-/A-Z]*[-/]\d+)\s+\d{2}/\d{2}/\d{4}"),
        "data": data(cerca(t, r"\b(?:NC|FAT|FT)[-/A-Z]*[-/]\d+\s+(\d{2}/\d{2}/\d{4})")),
        "imponibile": num(m.group(1)) if m else None, "iva": num(m.group(2)) if m else None,
        "totale": num(m.group(3)) if m else None, "righe": [], "commesse": RE_COMMESSA.findall(" ".join(
            re.findall(r"(?:Vs\.?\s*(?:ordine|rif)\S*|Rif\.? ordine)\s*(\S+)", t, re.I))),
        "nota_credito": bool(re.search(r"^Nota di credito", t, re.M)) or cerca(t, r"\b(NC)-VAL") == "NC",
    }


def _payper(t):
    m = re.search(rf"TOTALE IMPONIBILE TOTALE IVA.*\n\s*({N})\s+({N})\s+{N}\s+EUR\s+({N})", t)
    return {
        "numero": cerca(t, r"^\d{2} (\d{4,}) \d{2}/\d{2}/\d{4} \d+ \d+$"),
        "data": data(cerca(t, r"^\d{2} \d{4,} (\d{2}/\d{2}/\d{4}) \d+ \d+$")),
        "imponibile": num(m.group(1)) if m else None, "iva": num(m.group(2)) if m else None,
        "totale": num(m.group(3)) if m else None, "righe": [],
        "commesse": RE_COMMESSA.findall(" ".join(re.findall(r"Rif\. Ordine Cliente\s+(\S+)", t))),
        "nota_credito": bool(re.search(r"NOTA DI CREDITO|ACCREDITO", t[:1500])),
    }


def _rossini(t):
    m = re.search(rf"Total Taxable Total VAT\s*\nEURO ({N})\s*\n({N}) ({N})", t)
    return {
        "numero": cerca(t, r"^(FE\d{2}/\d+) \d{2}\.\d{2}\.\d{2}"), "data": data(cerca(t, r"^FE\d{2}/\d+ (\d{2}\.\d{2}\.\d{2})")),
        "imponibile": num(m.group(2)) if m else None, "iva": num(m.group(3)) if m else None,
        "totale": num(m.group(1)) if m else None, "righe": [],
        "commesse": RE_COMMESSA.findall(" ".join(re.findall(r"Vs\.Ordine/Your Order\s+(\S+)", t))),
        "nota_credito": bool(re.search(r"NOTA DI CREDITO|CREDIT NOTE", t[:600])),
    }


FORNITORI = [
    Fornitore("midocean", "Mid Ocean Brands B.V.", "009883332B01", "NL", "MID OCEAN, midocean, Mid Ocean Brands",
              r"Mid Ocean Brands|midocean\.com", re.compile(r"\bFattura (\d{6,})"), _mid_ocean, iva_italiana=False),
    Fornitore("promozionale", "Promozionale Italiana S.p.A.", "", "IT", "PROMOZIONALE, PROMIT, Promozionale Italiana",
              r"promitspa\.com|PromozionaleItaliana|Promozionale Italiana", re.compile(r"^Accompagnatoria\s+(\S+)", re.M),
              _promozionale),
    Fornitore("gorfactory", "Gor Factory S.A.", "A73089286", "ES", "GORFACTORY, GOR FACTORY, Roly",
              r"GOR FACTORY|gorfactory", re.compile(r"^\d{2}/\d{2}/\d{2}\s+(\d{8,})", re.M), _gorfactory, iva_italiana=False),
    Fornitore("pfconcept", "PF Concept International Cooperatief U.A.", "12518190967", "IT", "PF CONCEPT, PF Concept",
              r"PF Concept International", re.compile(r"Nr\. (?:Fattura|Nota di credito|Credit Note):\s*(\d+)"), _pf_concept),
    Fornitore("falk", "Falk & Ross Group Italia S.r.l.", "05968050962", "IT", "FALK&ROSS, FALK, Falk & Ross",
              r"Falk & Ross Group|falk-ross\.com", re.compile(r"Nr\. Documento\s+(\d+)"), _falk),
    Fornitore("stricker", "Paul Stricker Italia S.r.l.", "09886090969", "IT", "STRICKER, Paul Stricker",
              r"Paul Stricker", re.compile(r"FATTURA SINV (SINV-\S+)"), _stricker),
    Fornitore("xd", "XD Connects B.V.", "", "NL", "XD, XINDAO, XD Connects",
              r"XD Connects B\.V\.", re.compile(r"Numero (?:fattura|nota di credito)\s+(\S+)"), _xd, iva_italiana=False),
    Fornitore("giving", "Giving Europe B.V.", "", "NL", "GIVING, Giving Europe",
              r"Giving Europe B\.V\.", re.compile(r"^\d{6} (\d{8}) \d{2}-\d{2}-\d{4}", re.M), _giving, iva_italiana=False),
    Fornitore("solo", "Solo Italia S.r.l.", "02304620350", "IT", "SOLO GROUP, SOLO, Sol's",
              r"SOLO INVEST|sols-italia", re.compile(r"^(\d{2}F\w*-\d+)\s+\d{2}/\d{2}/\d{4}", re.M), _solo),
    Fornitore("deonet", "Deonet Production B.V.", "822012522B01", "NL", "DEONET, Deonet",
              r"Deonet Production B\.V\.", re.compile(r"(?:Fattura|Nota di credito)\s+((?:R?INV)/\d{4}/\d+)"), _deonet,
              iva_italiana=False),
    Fornitore("camac", "Camac S.r.l.", "", "IT", "CAMAC, Camac",
              r"FATTURA/INVOICE", re.compile(r"^(\d+/\d+) \d{2}-\d{2}-\d{4} \d+ IT", re.M), _camac),
    Fornitore("sipec", "SIPEC S.p.a.", "04441130152", "IT", "SIPEC, Sipec",
              r"SIPEC S\.p\.a|sipec\.com", re.compile(r"\b((?:NC|FAT|FT)[-/A-Z]*[-/]\d+)\s+\d{2}/\d{2}/\d{4}"), _sipec),
    Fornitore("payper", "Industrial Wear S.r.l. (Payper)", "03353860400", "IT", "PAYPER, Payper, INDUSTRIAL WEAR",
              r"payperwear\.com|INDUSTRIAL WEAR", re.compile(r"^\d{2} (\d{4,}) \d{2}/\d{2}/\d{4} \d+ \d+$", re.M), _payper),
    Fornitore("rossini", "Rossini S.p.A.", "", "IT", "ROSSINI, Rossini",
              r"FORO COMPETENTE: BERGAMO|ROSSINI", re.compile(r"^(FE\d{2}/\d+) \d{2}\.\d{2}\.\d{2}", re.M), _rossini),
    Fornitore("stanley", "Stanley Stella SA", "0810580894", "BE", "STANLEYSTELLA, Stanley Stella, Stanley/Stella",
              r"Stanley Stella SA", re.compile(r"^(ST[A-Z]{2}\d{6,})\s+\d{2}/\d{2}/\d{4}", re.M), _stanley, iva_italiana=False),
]


def riconosci(testo):
    for f in FORNITORI:
        if (re.search(f.riconosci, testo[:6000]) or re.search(f.riconosci, testo[-6000:])) and f.numero.search(testo):
            return f
    return None


def _dividi(testo, fornitore):
    """Raggruppa le pagine per numero di fattura (un PDF può contenere più fatture)."""
    pagine = testo.split("\f")
    gruppi, attuale, numero = [], [], None
    for p in pagine:
        m = fornitore.numero.search(p)
        n = m.group(1) if m else numero
        if attuale and n != numero:
            gruppi.append("\n".join(attuale))
            attuale = []
        attuale.append(p)
        numero = n
    if attuale:
        gruppi.append("\n".join(attuale))
    return gruppi


def estrai(testo, fornitore):
    """Restituisce la lista dei documenti (DocumentoEstratto) trovati nel PDF."""
    out = []
    for parte in _dividi(testo, fornitore):
        d = fornitore.estrai(parte)
        if not d.get("numero"):
            continue
        righe = [r for r in d.get("righe", []) if r is not None]
        imponibile, iva, totale = d.get("imponibile"), d.get("iva"), d.get("totale")
        if imponibile is None and totale is not None and not fornitore.iva_italiana:
            imponibile = totale
        if imponibile is None and totale is not None and iva is not None:
            imponibile = totale - iva
        avvisi = []
        if imponibile is None:
            imponibile = sum((r.imponibile for r in righe), Decimal("0"))
            avvisi.append("imponibile non trovato nel documento: usata la somma delle righe")
        somma = sum((r.imponibile for r in righe), Decimal("0"))
        if not righe:
            righe = [RigaEstratta("", "Come da documento allegato", Decimal("1"), imponibile, imponibile)]
        elif abs(somma - imponibile) > Decimal("0.02"):
            righe.append(RigaEstratta("RETTIFICA", "Differenza con l'imponibile del documento (spese, sconti, arrotondamenti)",
                                      Decimal("1"), imponibile - somma, imponibile - somma, accessoria=True))
            if abs(somma - imponibile) > max(Decimal("1"), imponibile * Decimal("0.02")):
                avvisi.append(f"righe lette € {somma}, imponibile € {imponibile}: aggiunta una riga di rettifica")
        italiana = fornitore.iva_italiana and not (d.get("fornitore") and d["fornitore"][3] != "IT")
        aliquota = Decimal("22") if italiana else Decimal("0")
        if italiana and iva is not None and imponibile:
            aliquota = Decimal("22") if abs(iva - imponibile * Decimal("0.22")) <= abs(iva - imponibile * Decimal("0.10")) else \
                (Decimal("10") if abs(iva - imponibile * Decimal("0.10")) < abs(iva - imponibile * Decimal("0.04")) else Decimal("4"))
            if iva == 0:
                aliquota = Decimal("0")
        for r in righe:
            r.aliquota_iva = aliquota
        commesse = list(dict.fromkeys(d.get("commesse") or []))
        for r in righe:
            if not r.commessa and len(commesse) == 1:
                r.commessa = commesse[0]
        doc = DocumentoEstratto(tipo="fattura", parser=fornitore.chiave, numero=d["numero"][:60],
                                data=d.get("data"), tipo_documento="TD04" if d.get("nota_credito") else "TD01",
                                totale=imponibile, righe=righe, commesse=commesse,
                                extra={"imponibile": str(imponibile), "iva": str(iva) if iva is not None else "",
                                       "totale_documento": str(totale) if totale is not None else "",
                                       "fornitore": d.get("fornitore")},
                                avvisi=avvisi)
        out.append(doc)
    return out
