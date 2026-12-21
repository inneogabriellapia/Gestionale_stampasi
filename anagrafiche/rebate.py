"""
Rebate (premi dei fornitori) e regole di trasporto.

- importa_rebate(): legge il file Excel "Rebate" (FORNITORE | SOGLIA FATTURATO | PREMIO | APPLICAZIONE): una scheda
  per fornitore, con le righe una sotto l'altra come nel file; i fornitori che non ci sono vengono registrati
- importa_condizioni(): legge il file Excel dei trasporti (Fornitore | Costo trasporto 1 | 2 | Porto Franco | Note...)
- stato_accordo(): la "Previsione" come nel foglio dell'ufficio: fatturato YTD, previsione al 31/12, rebate previsto,
  soglia successiva, rebate alla soglia successiva e fatturato che manca per raggiungerla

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


def leggi_numero(testo) -> Optional[Decimal]:
    """Un importo scritto a mano: '775.169' · '775169,50' · '775.169,50' · '775169.50' · '1,4%' · '€ 9.500'.
    Vuoto -> None. Non è un numero -> ValueError."""
    if testo is None:
        return None
    if isinstance(testo, (int, float, Decimal)):
        return Decimal(str(testo))
    t = re.sub(r"[\s€%]", "", str(testo)).replace("\u00a0", "")
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")                      # 775.169 = settecentosettantacinquemila
    try:
        return Decimal(t)
    except InvalidOperation:
        raise ValueError(f"\"{testo}\" non è un numero")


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


def _applicazione(testo):
    """Il testo della colonna APPLICAZIONE -> totale | scaglioni | crescita | fisso."""
    a = (testo or "").lower()
    if "fisso" in a:
        return "fisso"
    if "crescita" in a:
        return "crescita"
    if "scaglion" in a:              # anche "Da chiarire: totale/scaglioni" (Camac): a scaglioni come nel foglio
        return "scaglioni"           # Previsione; resta la nota "da chiarire"
    return "totale"


def nome_fornitore(nome_accordo):
    """'PF Concept - Loyalty' -> 'PF Concept' · 'Mid Ocean + Italian Distr. - Volume' -> 'Mid Ocean + Italian Distr.'"""
    return re.sub(r"\s+", " ", nome_accordo.split(" - ")[0]).strip()


def _nomi_fornitori(nome_accordo):
    """'Mid Ocean + Italian Distr. - Volume' -> ['Mid Ocean', 'Italian Distr.']"""
    return [n.strip() for n in nome_fornitore(nome_accordo).split("+") if n.strip()]


def registra_fornitore(nome, origine="rebate"):
    """Il fornitore con quel nome; se non c'è viene registrato (e compare nell'avviso dei fornitori nuovi).
    -> (fornitore, creato)"""
    f = trova_fornitore(nome)
    if f is not None:
        return f, False
    return Fornitore.objects.create(
        denominazione=nome.strip()[:200],
        note=f"Creato automaticamente dall'importazione {'dei rebate' if origine == 'rebate' else 'dei trasporti'}"), True


def importa_rebate(nome_file, dati):
    """Crea o aggiorna una scheda rebate per fornitore. Le righe di una scheda già presente vengono sostituite da
    quelle del file; restano i fornitori collegati a mano e i valori scritti a mano nella Previsione.
    -> {"creati", "aggiornati", "fornitori_nuovi": [nomi], "errori": [...]}"""
    wb = _righe_excel(nome_file, dati)
    ws = next((w for w in wb.worksheets if "rebate" in w.title.lower()), wb.worksheets[0])
    righe = list(ws.iter_rows(values_only=True))
    intest = next((i for i, r in enumerate(righe) if r and str(r[0] or "").strip().upper().startswith("FORNITORE")), None)
    if intest is None:
        raise ValueError("Nel file non c'è la riga di intestazione FORNITORE | SOGLIA FATTURATO | PREMIO | APPLICAZIONE")
    gruppi, errori = {}, []
    for n, r in enumerate(righe[intest + 1:], start=intest + 2):
        if not r or not str(r[0] or "").strip():
            continue
        nome_riga = re.sub(r"\s+", " ", str(r[0]).strip())
        da, fino = _soglie(r[1] if len(r) > 1 else "")
        perc, fisso = _premio(r[2] if len(r) > 2 else "")
        if da is None or (perc is None and fisso is None):
            errori.append(f"riga {n} ({nome_riga}): soglia o premio non leggibili")
            continue
        testo_app = str(r[3] or "").strip() if len(r) > 3 else ""
        applicazione = _applicazione(testo_app)
        if applicazione == "fisso" and perc is not None:
            # "1,4% (10.852 €)" = 1,4% del fatturato base (775.169): l'importo tra parentesi è arrotondato, come nel
            # foglio Previsione si usa quello esatto (10.852,37). Senza importo: la % della soglia.
            esatti = [(x * perc / 100).quantize(CENT) for x in (da, fino) if x]
            vicino = [e for e in esatti if fisso is not None and abs(e - fisso) < 1]
            fisso = vicino[0] if vicino else (fisso if fisso is not None else (esatti[0] if esatti else ZERO))
        g = gruppi.setdefault(nome_fornitore(nome_riga), {"righe": [], "nomi": [], "note": []})
        for x in _nomi_fornitori(nome_riga):
            if x not in g["nomi"]:
                g["nomi"].append(x)
        da_chiarire = "chiarire" in f"{r[1]} {testo_app}".lower() or "*" in testo_app
        if da_chiarire:
            nota = f"Da chiarire: {nome_riga}, {str(r[1]).strip()} → {str(r[2]).strip()} ({testo_app.rstrip('*')})"
            g["note"].append(nota)
        g["righe"].append({"soglia": da, "soglia_fino": fino, "percentuale": perc, "importo_fisso": fisso,
                           "applicazione": applicazione})
    creati = aggiornati = 0
    fornitori_nuovi = []
    with transaction.atomic():
        for nome, g in gruppi.items():
            acc, nuovo = AccordoRebate.objects.get_or_create(nome=nome[:150])
            acc.nomi_nel_file = ", ".join(g["nomi"])[:200]
            note = [x for x in acc.note.splitlines() if x.strip() and not x.startswith("Da chiarire:")] + g["note"]
            acc.note = "\n".join(note)
            acc.attivo = True
            acc.save()
            acc.scaglioni.all().delete()
            ScaglioneRebate.objects.bulk_create([ScaglioneRebate(accordo=acc, ordine=i, **riga)
                                                 for i, riga in enumerate(g["righe"])])
            if not acc.fornitori.exists():
                for x in g["nomi"]:
                    f, creato = registra_fornitore(x)
                    acc.fornitori.add(f)
                    if creato:
                        fornitori_nuovi.append(f.denominazione)
            creati += nuovo
            aggiornati += not nuovo
    return {"creati": creati, "aggiornati": aggiornati, "fornitori_nuovi": fornitori_nuovi, "errori": errori}


# ---------------------------------------------------------------- importazione condizioni di trasporto

def importa_condizioni(nome_file, dati, crea_mancanti=True):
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
                f, _ = registra_fornitore(nome, origine="trasporti")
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

ZERO = Decimal("0")
CENT = Decimal("0.01")


def fatturati_fornitori(anno, fornitori_ids=None, registrate_dopo=None):
    """{fornitore: fatturato per il rebate dell'anno} con una sola lettura delle righe (senza trasporto e spese).
    registrate_dopo: solo le fatture registrate nel gestionale dopo quel momento."""
    from fatture.models import Fattura, RigaFattura
    filtro = {"fattura__direzione": "passiva", "fattura__data__year": anno}
    if fornitori_ids is not None:
        filtro["fattura__fornitore_id__in"] = list(fornitori_ids)
    if registrate_dopo is not None:
        filtro["fattura__creato_il__gt"] = registrate_dopo
    out = {}
    for forn, tipo, imp, descr, cod in RigaFattura.objects.filter(**filtro).values_list(
            "fattura__fornitore_id", "fattura__tipo_documento", "imponibile", "descrizione",
            "codice_articolo").iterator(chunk_size=5000):
        if not RE_ESCLUSE.search(f"{descr} {cod}"):
            out[forn] = out.get(forn, ZERO) + (imp or 0) * (-1 if tipo == "TD04" else 1)
    # fatture senza righe: conta l'imponibile del documento
    senza = Fattura.objects.filter(direzione="passiva", data__year=anno, righe__isnull=True)
    if fornitori_ids is not None:
        senza = senza.filter(fornitore_id__in=list(fornitori_ids))
    if registrate_dopo is not None:
        senza = senza.filter(creato_il__gt=registrate_dopo)
    for forn, tipo, imp in senza.values_list("fornitore_id", "tipo_documento", "imponibile"):
        out[forn] = out.get(forn, ZERO) + (imp or 0) * (-1 if tipo == "TD04" else 1)
    return {k: v.quantize(CENT) for k, v in out.items()}


def fatturato_rebate(fornitori, anno):
    """Imponibile delle fatture ricevute dell'anno dai fornitori indicati, senza trasporto e spese."""
    ids = [f.pk for f in fornitori]
    return sum(fatturati_fornitori(anno, ids).values(), ZERO).quantize(CENT)


def _per_applicazione(righe):
    gruppi = {}
    for r in sorted(righe, key=lambda r: r.soglia):
        gruppi.setdefault(r.applicazione, []).append(r)
    return gruppi


def premio(righe, fatturato):
    """Rebate con quel fatturato. Le righe con la stessa applicazione si calcolano insieme, poi si sommano
    (es. PF Concept: premio fisso Loyalty + Growth sulla crescita):
    - sul totale: la percentuale dell'ultima soglia raggiunta su tutto il fatturato;
    - per scaglioni / sulla crescita: ogni fascia con la sua percentuale, dalla prima soglia (per la crescita la
      prima soglia è il fatturato dell'anno prima, quindi conta solo la crescita);
    - premio fisso: l'importo dell'ultima soglia raggiunta (non si sommano)."""
    fatturato = fatturato or ZERO
    tot = ZERO
    for applicazione, gruppo in _per_applicazione(righe).items():
        if applicazione in ("scaglioni", "crescita"):
            for i, t in enumerate(gruppo):
                if fatturato <= t.soglia:
                    break
                fine = gruppo[i + 1].soglia if i + 1 < len(gruppo) else None
                parte = (min(fatturato, fine) if fine is not None else fatturato) - t.soglia
                tot += parte * (t.percentuale or 0) / 100
            continue
        raggiunte = [r for r in gruppo if fatturato >= r.soglia]
        if not raggiunte:
            continue
        r = raggiunte[-1]
        if applicazione == "fisso":
            tot += r.importo_fisso if r.importo_fisso is not None else r.soglia * (r.percentuale or 0) / 100
        else:
            tot += fatturato * (r.percentuale or 0) / 100
    return tot.quantize(CENT)


def previsione_al_31_12(fatturato, oggi):
    """Come nel foglio Previsione: fatturato YTD × giorni dell'anno / giorno dell'anno di oggi."""
    giorni = (date(oggi.year + 1, 1, 1) - date(oggi.year, 1, 1)).days
    return (fatturato * giorni / oggi.timetuple().tm_yday).quantize(CENT)


@dataclass
class StatoRebate:
    accordo: AccordoRebate
    righe: list
    fornitori: list
    fatturato_calcolato: Decimal
    fatturato: Decimal                       # Fatturato YTD (scritto a mano o calcolato)
    previsione_calcolata: Decimal
    previsione: Decimal                      # Previsione fatturato al 31/12 (scritta a mano o calcolata)
    rebate_previsto: Decimal
    soglia_successiva: Optional[Decimal]
    rebate_soglia_successiva: Optional[Decimal]
    mancante: Optional[Decimal]              # Fatturato per raggiungere la soglia successiva (soglia - YTD)
    premio_soglia: str                       # il premio scritto nella riga della soglia successiva (es. "2%")
    avanzamento: int                         # % del fatturato YTD sulla soglia successiva
    vicino: bool
    fatturato_a_mano: bool = False
    previsione_a_mano: bool = False
    aggiunta_fatturato: Decimal = ZERO       # fatture registrate dopo aver scritto a mano il Fatturato YTD
    aggiunta_previsione: Decimal = ZERO      # fatture registrate dopo aver scritto a mano la Previsione

    @property
    def nome(self):
        return self.accordo.nome

    @property
    def messaggio(self):
        if self.soglia_successiva is None:
            return f"{self.nome}: raggiunta l'ultima soglia, rebate previsto {euro(self.rebate_previsto)}."
        importo = f"{max(self.mancante, ZERO):,.0f}".replace(",", ".")
        return f"Mancano {importo} € per sbloccare il premio {self.premio_soglia} con {self.nome}"


def soglia_vicino():
    from web.models import Impostazione
    v = Impostazione.leggi("rebate_vicino", str(SOGLIA_VICINO_PREDEFINITA))
    return int(v) if v.isdigit() and 1 <= int(v) <= 99 else SOGLIA_VICINO_PREDEFINITA


def calcola_stato(accordo, righe, fornitori, fatturato_calcolato, oggi, vicino_da,
                  fatturato_manuale=None, previsione_manuale=None, aggiunte=(ZERO, ZERO)):
    """La Previsione di una scheda (anche con dati non ancora salvati: la pagina la ricalcola mentre si scrive).
    Un valore scritto a mano è la base: le fatture registrate dopo (aggiunte) gli si sommano."""
    agg_f, agg_p = aggiunte
    if fatturato_manuale is None:
        agg_f = ZERO
    if previsione_manuale is None:
        agg_p = ZERO
    fatturato = fatturato_manuale + agg_f if fatturato_manuale is not None else fatturato_calcolato
    previsione_calcolata = previsione_al_31_12(fatturato, oggi)
    previsione = previsione_manuale + agg_p if previsione_manuale is not None else previsione_calcolata
    soglie = sorted({r.soglia for r in righe if r.soglia > previsione})
    soglia = soglie[0] if soglie else None
    mancante = (soglia - fatturato) if soglia is not None else None
    premio_soglia = " + ".join(r.descrizione_premio for r in righe if r.soglia == soglia) if soglia is not None else ""
    avanzamento = int(max(fatturato, ZERO) * 100 / soglia) if soglia else 100
    return StatoRebate(
        accordo=accordo, righe=righe, fornitori=fornitori, fatturato_calcolato=fatturato_calcolato,
        fatturato=fatturato, previsione_calcolata=previsione_calcolata, previsione=previsione,
        rebate_previsto=premio(righe, previsione), soglia_successiva=soglia,
        rebate_soglia_successiva=premio(righe, soglia) if soglia is not None else None,
        mancante=mancante, premio_soglia=premio_soglia, avanzamento=min(avanzamento, 100),
        vicino=bool(soglia is not None and fornitori and avanzamento >= vicino_da),
        fatturato_a_mano=fatturato_manuale is not None, previsione_a_mano=previsione_manuale is not None,
        aggiunta_fatturato=agg_f, aggiunta_previsione=agg_p)


def valori_manuali(accordo, anno):
    """I valori scritti a mano valgono solo per l'anno in cui sono stati scritti."""
    if accordo.anno_manuale != anno:
        return None, None
    return accordo.fatturato_manuale, accordo.previsione_manuale


def aggiunte(accordo, fornitori, anno, fatturato_manuale=None, previsione_manuale=None):
    """(al fatturato, alla previsione): le fatture registrate dopo che i valori sono stati scritti a mano.
    Un valore appena cambiato nella pagina (diverso da quello salvato) riparte da adesso: niente da aggiungere."""
    if accordo is None or accordo.pk is None or not fornitori or accordo.anno_manuale != anno:
        return ZERO, ZERO
    ids = [f.pk for f in fornitori]
    out = []
    for scritto, salvato, quando in ((fatturato_manuale, accordo.fatturato_manuale, accordo.fatturato_manuale_il),
                                     (previsione_manuale, accordo.previsione_manuale, accordo.previsione_manuale_il)):
        if scritto is None or quando is None or salvato is None or scritto != salvato:
            out.append(ZERO)
        else:
            out.append(sum(fatturati_fornitori(anno, ids, registrate_dopo=quando).values(), ZERO).quantize(CENT))
    return tuple(out)


def stato_accordo(accordo, oggi=None, vicino_da=None, fatturati=None):
    oggi = oggi or date.today()
    vicino_da = vicino_da if vicino_da is not None else soglia_vicino()
    fornitori = list(accordo.fornitori.all())
    if fatturati is None:
        fatturati = fatturati_fornitori(oggi.year, [f.pk for f in fornitori]) if fornitori else {}
    calcolato = sum((fatturati.get(f.pk, ZERO) for f in fornitori), ZERO)
    f_man, p_man = valori_manuali(accordo, oggi.year)
    return calcola_stato(accordo, list(accordo.scaglioni.all()), fornitori, calcolato, oggi, vicino_da, f_man, p_man,
                         aggiunte(accordo, fornitori, oggi.year, f_man, p_man))


def stati(oggi=None):
    """La Previsione di tutte le schede attive (una sola lettura delle fatture per tutti i fornitori)."""
    oggi = oggi or date.today()
    vicino_da = soglia_vicino()
    accordi = list(AccordoRebate.objects.filter(attivo=True).prefetch_related("fornitori", "scaglioni"))
    ids = {f.pk for a in accordi for f in a.fornitori.all()}
    fatturati = fatturati_fornitori(oggi.year, ids) if ids else {}
    return [stato_accordo(a, oggi, vicino_da, fatturati) for a in accordi]
