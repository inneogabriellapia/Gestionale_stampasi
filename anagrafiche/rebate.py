"""
Rebate (premi dei fornitori) e condizioni generali di trasporto.

- importa_rebate(): legge il file Excel "Rebate" (FORNITORE | SOGLIA FATTURATO | PREMIO | APPLICAZIONE)
- importa_condizioni(): legge il file Excel dei trasporti (Fornitore | Costo trasporto 1 | 2 | Porto Franco | Note...)
- stato_accordo(): fatturato dell'anno, premio maturato, quanto manca al livello successivo e previsione al 31/12

Il fatturato per il rebate è l'imponibile delle fatture ricevute dell'anno (le note di credito in meno), SENZA
trasporto, spese di incasso/bancarie, contributo SIAE e i rebate/bonus degli anni prima: è la base usata nel file.
"""
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.db import transaction

from .models import AccordoRebate, Fornitore, ScaglioneRebate

SOGLIA_VICINO_PREDEFINITA = 80          # % della soglia successiva da cui il fornitore è "vicino"

# righe che NON contano nel fatturato del rebate
RE_ESCLUSE = re.compile(
    r"(?i)trasport|spedizion|freight|shipping|carriage|fuvar|\bportes?\b|corriere|"
    r"spese\s+(?:di\s+)?(?:incasso|bancari|riba)|commission\w*\s+bancari|insolut|"
    r"siae|copia\s+privata|copie\s+a\s+domicilio|"
    r"customer\s+bonus|\brebate\b|premio\s+(?:annuale|fatturato|di\s+fine\s+anno)|sample\s+budget")

RE_NUMERO = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:,\d+)?"


def numero(testo) -> Optional[Decimal]:
    """'775.168' → 775168 · '1,2' → 1.2 · 12.9 (numero vero di Excel) → 12.9"""
    if testo is None or testo == "":
        return None
    if isinstance(testo, (int, float, Decimal)):
        return Decimal(str(testo))
    m = re.search(RE_NUMERO, str(testo))
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def euro(valore) -> str:
    """12.9 → '12,90 €'; un testo resta com'è."""
    if valore is None or valore == "":
        return ""
    if isinstance(valore, (int, float, Decimal)):
        return f"{Decimal(str(valore)):,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(valore).strip()


FORME_SOCIETARIE = {"srl", "srls", "spa", "sas", "snc", "ltd", "limited", "kft", "bv", "gmbh", "sa", "sro", "spzoo",
                    "shpk", "inc", "llc", "ag", "nv", "sarl", "sl", "oy", "ab"}


def _norm(testo):
    """Nome per il confronto: minuscole, senza punteggiatura, lettere singole e forme societarie (srl, ltd, kft...)."""
    t = re.sub(r"(?i)\b(s\.?\s?r\.?\s?l|s\.?\s?p\.?\s?a|b\.?\s?v|sp\.?\s?z\s?o\.?\s?o|sh\.?\s?p\.?\s?k)\b\.?", " ", testo or "")
    parole = [p for p in re.split(r"[^a-z0-9]+", t.lower()) if len(p) > 1 and p not in FORME_SOCIETARIE]
    return "".join(parole)


def trova_fornitore(nome):
    """Il fornitore che corrisponde a un nome scritto a mano (es. 'Falk&Ross', 'Mid Ocean'), o None."""
    chiave = _norm(nome)
    if len(chiave) < 3:
        return None
    migliori = []
    for f in Fornitore.objects.all():
        nomi = [_norm(f.denominazione)] + [_norm(a) for a in f.alias_riconoscimento.split(",")]
        for n in nomi:
            if len(n) >= 3 and (n == chiave or (len(chiave) >= 4 and (chiave in n or (len(n) >= 4 and n in chiave)))):
                migliori.append((n != chiave, len(f.denominazione), f.pk, f))
                break
    return min(migliori)[3] if migliori else None


def _righe_excel(nome_file, dati):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(dati), data_only=True, read_only=True)
    return wb


# ---------------------------------------------------------------- importazione rebate

def _soglie(testo):
    """'650.000–775.168 €' → (650000, 775168) · 'Da 0 a 150.000 €' → (0, 150000) · 'Oltre 1.175.170 €' → (1175170, None)"""
    valori = [Decimal(n.replace(".", "").replace(",", ".")) for n in re.findall(RE_NUMERO, str(testo or ""))]
    if not valori:
        return None, None
    return valori[0], (valori[1] if len(valori) > 1 else None)


def _premio(testo):
    """'1,2% (9.302 €)' → (1.2, 9302) · '3,3%' → (3.3, None) · '4.500 €' → (None, 4500)"""
    t = str(testo or "")
    perc = re.search(rf"({RE_NUMERO})\s*%", t)
    fisso = re.search(rf"({RE_NUMERO})\s*€", t)
    p = Decimal(perc.group(1).replace(".", "").replace(",", ".")) if perc else None
    f = Decimal(fisso.group(1).replace(".", "").replace(",", ".")) if fisso else None
    if isinstance(testo, (int, float)) and p is None and f is None:
        p = Decimal(str(testo)) * (100 if testo < 1 else 1)
    return p, f


def _calcolo(applicazione):
    a = (applicazione or "").lower()
    if "fisso" in a:
        return "fisso"
    if "crescita" in a:
        return "crescita"
    if "scaglion" in a and "chiarire" not in a:
        return "scaglioni"
    return "totale"


def _nomi_fornitori(nome_accordo):
    """'Mid Ocean + Italian Distr. - Volume' → ['Mid Ocean', 'Italian Distr.']"""
    return [n.strip() for n in nome_accordo.split(" - ")[0].split("+") if n.strip()]


def importa_rebate(nome_file, dati, anno=None):
    """Crea o aggiorna gli accordi dal file Excel. Un accordo già presente (stesso nome e anno) ha i livelli
    sostituiti; restano i fornitori collegati a mano e il fatturato aggiunto a mano.
    -> {"creati", "aggiornati", "non_collegati": [nomi], "errori": [...]}"""
    wb = _righe_excel(nome_file, dati)
    ws = next((w for w in wb.worksheets if "rebate" in w.title.lower()), wb.worksheets[0])
    righe = list(ws.iter_rows(values_only=True))
    intest = next((i for i, r in enumerate(righe) if r and str(r[0] or "").strip().upper().startswith("FORNITORE")), None)
    if intest is None:
        raise ValueError("Nel file non c'è la riga di intestazione FORNITORE | SOGLIA FATTURATO | PREMIO | APPLICAZIONE")
    if anno is None:
        trovato = re.search(r"20\d\d", f"{ws.title} {nome_file}")
        anno = int(trovato.group(0)) if trovato else date.today().year
    gruppi = {}
    errori = []
    for n, r in enumerate(righe[intest + 1:], start=intest + 2):
        if not r or not str(r[0] or "").strip():
            continue
        nome = re.sub(r"\s+", " ", str(r[0]).strip())
        da, fino = _soglie(r[1] if len(r) > 1 else "")
        perc, fisso = _premio(r[2] if len(r) > 2 else "")
        if da is None or (perc is None and fisso is None):
            errori.append(f"riga {n} ({nome}): soglia o premio non leggibili")
            continue
        note = " ".join(re.findall(r"\(([^)]*chiarire[^)]*)\)", str(r[1] or "")))
        applicazione = str(r[3] or "").strip() if len(r) > 3 else ""
        if ("*" in applicazione or "chiarire" in applicazione.lower()) and "chiarire" not in note:
            note = (note + " · da chiarire").strip(" ·")
        gruppi.setdefault(nome, {"applicazione": applicazione, "livelli": []})["livelli"].append(
            {"soglia": da, "soglia_fino": fino, "percentuale": perc, "importo_fisso": fisso,
             "premio": str(r[2]).strip()[:100] if r[2] is not None else "", "note": note[:200]})
    creati = aggiornati = 0
    non_collegati = []
    with transaction.atomic():
        for nome, g in gruppi.items():
            calcolo = _calcolo(g["applicazione"])
            livelli = sorted(g["livelli"], key=lambda x: x["soglia"])
            acc, nuovo = AccordoRebate.objects.get_or_create(nome=nome[:150], anno=anno)
            acc.applicazione = g["applicazione"].rstrip("*").strip()[:200]
            acc.calcolo = calcolo
            acc.nomi_nel_file = ", ".join(_nomi_fornitori(nome))[:200]
            if calcolo == "crescita" and acc.fatturato_base is None:
                acc.fatturato_base = livelli[0]["soglia"]       # la prima soglia è il fatturato dell'anno base
            if "chiarire" in g["applicazione"].lower() and "da chiarire" not in acc.note:
                acc.note = f"{acc.note}\nDa chiarire: {g['applicazione']}".strip()
            acc.save()
            acc.scaglioni.all().delete()
            ScaglioneRebate.objects.bulk_create([ScaglioneRebate(accordo=acc, **lv) for lv in livelli])
            if not acc.fornitori.exists():
                for n in _nomi_fornitori(nome):
                    f = trova_fornitore(n)
                    if f:
                        acc.fornitori.add(f)
                    else:
                        non_collegati.append(n)
            creati += nuovo
            aggiornati += not nuovo
    return {"creati": creati, "aggiornati": aggiornati, "anno": anno,
            "non_collegati": sorted(set(non_collegati)), "errori": errori}


# ---------------------------------------------------------------- importazione condizioni di trasporto

def importa_condizioni(nome_file, dati, crea_mancanti=False):
    """Costi di trasporto, porto franco e note per ogni fornitore.
    -> {"aggiornati", "creati", "non_trovati": [nomi], "errori"}"""
    wb = _righe_excel(nome_file, dati)
    ws = wb.worksheets[0]
    righe = list(ws.iter_rows(values_only=True))
    intest = next((i for i, r in enumerate(righe) if r and str(r[0] or "").strip().lower().startswith("fornitore")), None)
    if intest is None:
        raise ValueError("Nel file non c'è la riga di intestazione che inizia con \"Fornitore\"")
    titoli = [str(t or "").strip().lower() for t in righe[intest]]

    def col(*parole):
        return next((i for i, t in enumerate(titoli) if all(p in t for p in parole)), None)

    c1, c2, pf = col("trasporto", "1"), col("trasporto", "2"), col("porto", "franco")
    note_cols = [i for i, t in enumerate(titoli) if t.startswith("note")]
    altre = [i for i, t in enumerate(titoli) if not t and i > 0]       # colonne senza titolo (es. "Nota Credito?")
    aggiornati = creati = 0
    non_trovati, errori = [], []
    with transaction.atomic():
        for r in righe[intest + 1:]:
            if not r or not str(r[0] or "").strip():
                continue
            nome = str(r[0]).strip()
            f = trova_fornitore(nome)
            if f is None:
                if not crea_mancanti:
                    non_trovati.append(nome)
                    continue
                f = Fornitore.objects.create(denominazione=nome[:200],
                                             note="Creato automaticamente dall'importazione delle condizioni")
                creati += 1

            def val(i):
                return r[i] if i is not None and i < len(r) and r[i] not in (None, "") else None

            f.trasporto_costo = euro(val(c1))[:100]
            f.trasporto_costo_2 = euro(val(c2))[:100]
            porto = val(pf)
            if porto is not None and str(porto).strip().lower() in ("no", "nessuno", "-"):
                f.porto_franco = None
                note_porto = "Nessun porto franco."
            else:
                f.porto_franco = numero(porto)
                note_porto = ""
            # la prima colonna "Note" sono le condizioni; le altre (es. "Note LEO") e quelle senza titolo in fondo
            # (es. "Nota Credito?") sono la trattativa
            prima = val(note_cols[0]) if note_cols else None
            f.condizioni_note = " ".join(x for x in [note_porto, str(prima).strip() if prima else ""] if x)
            extra = altre + list(range(len(titoli), len(r)))
            trattativa = [str(val(i)).strip() for i in note_cols[1:] + extra if val(i) is not None]
            f.condizioni_trattativa = "\n".join(trattativa)
            f.save()
            aggiornati += 1
    return {"aggiornati": aggiornati, "creati": creati, "non_trovati": non_trovati, "errori": errori}


# ---------------------------------------------------------------- calcolo

def fatturato_rebate(fornitori, anno):
    """Imponibile delle fatture ricevute dell'anno dai fornitori indicati, senza trasporto e spese."""
    from fatture.models import Fattura
    totale = Decimal("0")
    fatture = (Fattura.objects.filter(direzione="passiva", fornitore__in=fornitori, data__year=anno)
               .prefetch_related("righe"))
    for f in fatture:
        righe = list(f.righe.all())
        if not righe:
            totale += (f.imponibile or 0) * f.segno
            continue
        for r in righe:
            if not RE_ESCLUSE.search(f"{r.descrizione} {r.codice_articolo}"):
                totale += (r.imponibile or 0) * f.segno
    return totale.quantize(Decimal("0.01"))


def premio(accordo, scaglioni, fatturato):
    """Premio maturato con quel fatturato."""
    raggiunti = [s for s in scaglioni if fatturato >= s.soglia]
    if not raggiunti:
        return Decimal("0")
    s = raggiunti[-1]
    if accordo.calcolo == "scaglioni":
        tot = Decimal("0")
        for i, t in enumerate(scaglioni):
            if fatturato <= t.soglia:
                break
            fine = scaglioni[i + 1].soglia if i + 1 < len(scaglioni) else fatturato
            tot += (min(fatturato, fine) - t.soglia) * (t.percentuale or 0) / 100
        return tot.quantize(Decimal("0.01"))
    if s.importo_fisso is not None and accordo.calcolo in ("fisso", "totale"):
        return s.importo_fisso
    if accordo.calcolo == "crescita":
        base = accordo.fatturato_base if accordo.fatturato_base is not None else scaglioni[0].soglia
        return (max(fatturato - base, Decimal("0")) * (s.percentuale or 0) / 100).quantize(Decimal("0.01"))
    return (fatturato * (s.percentuale or 0) / 100).quantize(Decimal("0.01"))


@dataclass
class StatoRebate:
    accordo: AccordoRebate
    fatturato: Decimal
    previsione: Decimal
    raggiunto: Optional[ScaglioneRebate]
    premio_maturato: Decimal
    prossimo: Optional[ScaglioneRebate]
    mancante: Optional[Decimal]
    premio_prossimo: Optional[Decimal]
    avanzamento: int                 # % verso la soglia successiva (100 se raggiunto l'ultimo livello)
    vicino: bool
    raggiungibile: bool              # con la previsione al 31/12 si arriva alla soglia successiva
    fornitori: list

    @property
    def messaggio(self):
        if not self.prossimo:
            return f"Raggiunto l'ultimo livello con {self.accordo.nome}: premio {self.raggiunto.descrizione_premio}."
        importo = f"{self.mancante:,.0f}".replace(",", ".")
        return f"Mancano {importo} € per sbloccare il premio {self.prossimo.descrizione_premio} con {self.accordo.nome}"


def soglia_vicino():
    from web.models import Impostazione
    v = Impostazione.leggi("rebate_vicino", str(SOGLIA_VICINO_PREDEFINITA))
    return int(v) if v.isdigit() and 1 <= int(v) <= 99 else SOGLIA_VICINO_PREDEFINITA


def stato_accordo(accordo, oggi=None, vicino_da=None):
    oggi = oggi or date.today()
    vicino_da = vicino_da if vicino_da is not None else soglia_vicino()
    fornitori = list(accordo.fornitori.all())
    scaglioni = list(accordo.scaglioni.all())
    fatturato = (fatturato_rebate(fornitori, accordo.anno) if fornitori else Decimal("0")) + (accordo.rettifica or 0)
    if accordo.anno == oggi.year:
        giorni = (date(oggi.year, 12, 31) - date(oggi.year, 1, 1)).days + 1
        previsione = (fatturato * giorni / oggi.timetuple().tm_yday).quantize(Decimal("0.01"))
    else:
        previsione = fatturato
    raggiunti = [s for s in scaglioni if fatturato >= s.soglia]
    raggiunto = raggiunti[-1] if raggiunti else None
    prossimo = next((s for s in scaglioni if s.soglia > fatturato), None)
    mancante = (prossimo.soglia - fatturato) if prossimo else None
    if prossimo:
        avanzamento = int(max(fatturato, 0) * 100 / prossimo.soglia) if prossimo.soglia else 0
    else:
        avanzamento = 100
    return StatoRebate(
        accordo=accordo, fatturato=fatturato, previsione=previsione, raggiunto=raggiunto,
        premio_maturato=premio(accordo, scaglioni, fatturato), prossimo=prossimo, mancante=mancante,
        premio_prossimo=premio(accordo, scaglioni, prossimo.soglia) if prossimo else None,
        avanzamento=min(avanzamento, 100),
        vicino=bool(prossimo and fornitori and avanzamento >= vicino_da),
        raggiungibile=bool(prossimo and previsione >= prossimo.soglia), fornitori=fornitori)


def stati(anno=None, oggi=None):
    oggi = oggi or date.today()
    anno = anno or oggi.year
    vicino_da = soglia_vicino()
    qs = AccordoRebate.objects.filter(anno=anno, attivo=True).prefetch_related("fornitori", "scaglioni")
    return [stato_accordo(a, oggi, vicino_da) for a in qs]
