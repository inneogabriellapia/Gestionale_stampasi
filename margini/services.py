"""
Calcolo dei margini (redditività).

Ricavi = righe delle fatture emesse; costi = righe delle fatture ricevute. Le note di credito (TD04)
entrano con segno negativo.

Raggruppamento: prodotto, categoria, commessa, cliente, fornitore.
Periodo: giorno, settimana, mese, anno (oppure nessuno = totale del periodo).

Costi accessori (avviamenti, stampa, trasporto): nel margine per prodotto/categoria vengono ripartiti
sugli articoli della stessa commessa nello stesso documento, in proporzione all'importo. Così il
margine di un articolo comprende anche la sua personalizzazione e la spedizione.

Criterio di data:
- "commessa" (consigliato): i costi di una commessa già fatturata al cliente vengono collocati alla
  data della (prima) fattura di vendita della commessa, così ricavi e costi cadono nello stesso periodo;
- "documento": ogni riga usa la data del proprio documento;
- "vendite" (cruscotto): come "commessa", ma conta SOLO i costi delle commesse già vendute (fatturate al
  cliente). È il margine sulle vendite: gli acquisti non ancora collegati a una vendita restano fuori e si
  vedono a parte (costi_non_collegati).
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Min, Q

from fatture.models import Fattura, RigaFattura
from prodotti.models import Categoria

ZERO = Decimal("0")
RAGGRUPPAMENTI = [
    ("prodotto", "Prodotto"),
    ("categoria", "Categoria"),
    ("commessa", "Commessa"),
    ("cliente", "Cliente"),
    ("fornitore", "Fornitore (solo costi)"),
]
GRANULARITA = [("", "Nessuna (totale periodo)"), ("giorno", "Giornaliera"), ("settimana", "Settimanale"),
               ("mese", "Mensile"), ("anno", "Annuale")]


@dataclass
class VoceMargine:
    periodo: str
    chiave: object
    etichetta: str
    ricavi: Decimal = ZERO
    costi: Decimal = ZERO
    quantita_venduta: Decimal = ZERO
    commesse: set = field(default_factory=set)

    @property
    def margine(self):
        return self.ricavi - self.costi

    @property
    def margine_percentuale(self):
        return (self.margine / self.ricavi * 100).quantize(Decimal("0.1")) if self.ricavi else None

    @property
    def ricarico_percentuale(self):
        return (self.margine / self.costi * 100).quantize(Decimal("0.1")) if self.costi else None

    @property
    def margine_unitario(self):
        return (self.margine / self.quantita_venduta).quantize(Decimal("0.0001")) if self.quantita_venduta else None


def chiave_periodo(d, granularita):
    if not granularita:
        return ""
    if granularita == "giorno":
        return d.isoformat()
    if granularita == "settimana":
        anno, sett, _ = d.isocalendar()
        return f"{anno}-S{sett:02d}"
    if granularita == "mese":
        return f"{d.year}-{d.month:02d}"
    return str(d.year)


def etichetta_periodo(chiave, granularita):
    if granularita == "giorno" and chiave:
        return date.fromisoformat(chiave).strftime("%d/%m/%Y")
    if granularita == "settimana" and chiave:
        anno, sett = chiave.split("-S")
        lun = date.fromisocalendar(int(anno), int(sett), 1)
        return f"Sett. {int(sett)} ({lun:%d/%m} – {lun + timedelta(days=6):%d/%m/%Y})"
    if granularita == "mese" and chiave:
        mesi = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
        a, m = chiave.split("-")
        return f"{mesi[int(m) - 1]} {a}"
    return chiave or "Totale"


class _Fattura:
    __slots__ = ("direzione", "segno", "data", "commessa_id", "cliente_id", "fornitore_id")


class _Riga:
    """Riga di fattura "leggera" (solo i campi che servono al calcolo): con decine di migliaia di righe
    creare gli oggetti completi del database renderebbe il calcolo molto lento."""
    __slots__ = ("fattura_id", "commessa_id", "imponibile", "quantita", "accessoria", "prodotto_id", "prodotto_tipo",
                 "prodotto_categoria_id", "categoria_id", "fattura", "fattore_iva")


CAMPI = ["fattura_id", "commessa_id", "imponibile", "quantita", "accessoria", "prodotto_id", "prodotto__tipo",
         "prodotto__categoria_id", "categoria_id", "aliquota_iva", "descrizione", "codice_articolo",
         "fattura__direzione", "fattura__tipo_documento", "fattura__data",
         "fattura__commessa_id", "fattura__cliente_id", "fattura__fornitore_id"]

# Cosa entra nel calcolo ("Quali costi contare" nella pagina Margini). Vale per ricavi e costi allo stesso modo.
MODI_CALCOLO = [
    ("senza_iva", "Senza IVA"),
    ("totale", "Calcolo totale (IVA e trasporti compresi)"),
    ("senza_trasporti", "Senza trasporti (IVA compresa)"),
    ("senza_trasporti_iva", "Senza trasporti e senza IVA"),
]
RE_TRASPORTO = re.compile(Fattura.RE_TRASPORTO)
UNO = Decimal("1")
CENTO = Decimal("100")


def opzioni_modo(modo):
    """(con_iva, con_trasporti) per un modo di calcolo."""
    modo = modo or "senza_iva"
    return modo in ("totale", "senza_trasporti"), modo in ("totale", "senza_iva")


def e_trasporto(descrizione, codice, prodotto_tipo=None):
    return prodotto_tipo == "trasporto" or bool(RE_TRASPORTO.search(f"{descrizione or ''} {codice or ''}"))


def _fatture_a_gruppi(filtro, iva=False, trasporti=True):
    """Le righe del filtro, una fattura alla volta (lista di _Riga): in memoria c'è solo la fattura che si sta
    calcolando, non tutte le righe del periodo (con anni di dati sarebbero centinaia di migliaia)."""
    corrente, righe, f = None, [], None
    qs = RigaFattura.objects.filter(filtro).order_by("fattura_id", "pk").values_list(*CAMPI)
    for (fid, cid, imp, qta, acc, pid, ptipo, pcat, cat, aliquota, descr, codice, direzione, tipo_doc, data_f,
         fcomm, fcli, fforn) in qs.iterator(chunk_size=5000):
        if fid != corrente:
            if righe:
                yield righe
            corrente, righe = fid, []
            f = _Fattura()
            f.direzione, f.segno, f.data = direzione, (Decimal("-1") if tipo_doc == "TD04" else UNO), data_f
            f.commessa_id, f.cliente_id, f.fornitore_id = fcomm, fcli, fforn
        if not trasporti and e_trasporto(descr, codice, ptipo):
            continue
        r = _Riga()
        r.fattura_id, r.commessa_id, r.imponibile, r.quantita, r.accessoria = fid, cid, imp, qta, acc
        r.prodotto_id, r.prodotto_tipo, r.prodotto_categoria_id, r.categoria_id, r.fattura = pid, ptipo, pcat, cat, f
        r.fattore_iva = (UNO + (aliquota or 0) / CENTO) if iva else UNO
        righe.append(r)
    if righe:
        yield righe


def _is_accessoria(riga):
    return riga.accessoria or (riga.prodotto_id is not None and riga.prodotto_tipo != "merce")


def _quote(righe):
    """Ripartisce le righe accessorie sulle righe articolo della stessa (fattura, commessa).
    Restituisce lista di (riga_origine, riga_destinazione, importo_con_segno)."""
    gruppi = defaultdict(list)
    for r in righe:
        gruppi[(r.fattura_id, r.commessa_id)].append(r)
    out = []
    for gruppo in gruppi.values():
        articoli = [r for r in gruppo if not _is_accessoria(r)]
        base = sum((abs(r.imponibile) for r in articoli), ZERO)
        for r in gruppo:
            valore = r.imponibile * r.fattura.segno * r.fattore_iva
            if _is_accessoria(r) and articoli and base:
                for a in articoli:
                    out.append((r, a, valore * abs(a.imponibile) / base))
            else:
                out.append((r, r, valore))
    return out


class _Nomi:
    """Etichette dei gruppi, lette dal database solo per gli id che servono."""

    def __init__(self):
        self.cache = {}

    def _carica(self, chiave, Modello, ids, campo):
        dati = self.cache.setdefault(chiave, {})
        mancanti = [i for i in ids if i not in dati]
        for k in range(0, len(mancanti), 500):
            dati.update(Modello.objects.filter(pk__in=mancanti[k:k + 500]).values_list("pk", campo))
        return dati

    def prepara(self, voci, gruppo):
        from anagrafiche.models import Cliente, Fornitore
        from ordini.models import OrdineCliente
        from prodotti.models import Prodotto
        ids = [k for k in voci if isinstance(k, int)]
        if gruppo == "prodotto":
            self.prodotti = {p: f"{c} – {d}" for p, c, d in
                             Prodotto.objects.filter(pk__in=ids).values_list("pk", "codice", "descrizione")}
            cat_ids = [int(k[4:]) for k in voci if isinstance(k, str) and k.startswith("cat-")]
            self.categorie = dict(Categoria.objects.filter(pk__in=cat_ids).values_list("pk", "nome"))
        elif gruppo == "categoria":
            self.categorie = dict(Categoria.objects.filter(pk__in=ids).values_list("pk", "nome"))
        elif gruppo == "commessa":
            self.commesse = {}
            for k in range(0, len(ids), 500):
                self.commesse.update({pk: f"{n} – {cli or 'cliente n.d.'}" for pk, n, cli in OrdineCliente.objects.filter(
                    pk__in=ids[k:k + 500]).values_list("pk", "numero", "cliente__denominazione")})
        elif gruppo == "cliente":
            self.clienti = self._carica("clienti", Cliente, ids, "denominazione")
        elif gruppo == "fornitore":
            self.fornitori = self._carica("fornitori", Fornitore, ids, "denominazione")

    def etichetta(self, chiave, gruppo):
        if chiave is None:
            return {"prodotto": "Non abbinato", "categoria": "Senza categoria", "commessa": "Senza commessa",
                    "cliente": "Cliente n.d.", "fornitore": "— Ricavi —"}[gruppo]
        if gruppo == "prodotto":
            if isinstance(chiave, str):
                return f"(solo categoria) {self.categorie.get(int(chiave[4:]), '')}"
            return self.prodotti.get(chiave, str(chiave))
        return {"categoria": getattr(self, "categorie", {}), "commessa": getattr(self, "commesse", {}),
                "cliente": getattr(self, "clienti", {}), "fornitore": getattr(self, "fornitori", {})}[gruppo].get(chiave, str(chiave))


def _chiave(dest, gruppo, f, cliente_commessa):
    if gruppo == "prodotto":
        if dest.prodotto_id:
            return dest.prodotto_id
        return f"cat-{dest.categoria_id}" if dest.categoria_id else None
    if gruppo == "categoria":
        return dest.categoria_id or dest.prodotto_categoria_id
    if gruppo == "commessa":
        return dest.commessa_id or f.commessa_id
    if gruppo == "cliente":
        if f.direzione == "attiva" and f.cliente_id:
            return f.cliente_id
        return cliente_commessa.get(dest.commessa_id or f.commessa_id)
    if gruppo == "fornitore":
        return f.fornitore_id
    raise ValueError(gruppo)


def _date_commesse():
    """Data di competenza di ogni commessa venduta = data della sua prima fattura di vendita."""
    data_commessa = dict(
        RigaFattura.objects.filter(fattura__direzione="attiva", commessa__isnull=False)
        .values_list("commessa_id").annotate(d=Min("fattura__data"))
    )
    for cid, d in Fattura.objects.filter(direzione="attiva", commessa__isnull=False).values_list(
            "commessa_id").annotate(d=Min("data")):
        if cid not in data_commessa or d < data_commessa[cid]:
            data_commessa[cid] = d
    return data_commessa


def _movimenti(data_da, data_a, criterio="commessa", modo="senza_iva"):
    """Ogni importo che entra nel margine del periodo: (data di competenza, fattura, riga origine, riga destinazione,
    importo con segno, commessa). È la base comune della pagina Margini e del Cruscotto."""
    solo_venduto = criterio == "vendite"
    if solo_venduto:
        criterio = "commessa"
    data_commessa = {}
    if criterio == "commessa":
        data_commessa = _date_commesse()
        # commesse vendute nel periodo (sottoquery: con decine di migliaia di commesse una lista sarebbe troppo lunga)
        per_riga = RigaFattura.objects.filter(fattura__direzione="attiva", commessa__isnull=False).values(
            "commessa_id").annotate(d=Min("fattura__data")).filter(d__range=(data_da, data_a)).values("commessa_id")
        per_fattura = Fattura.objects.filter(direzione="attiva", commessa__isnull=False).values(
            "commessa_id").annotate(d=Min("data")).filter(d__range=(data_da, data_a)).values("commessa_id")
        filtro = Q(fattura__data__range=(data_da, data_a))
        for sotto in (per_riga, per_fattura):
            filtro |= Q(commessa_id__in=sotto) | Q(fattura__commessa_id__in=sotto)
    else:
        filtro = Q(fattura__data__range=(data_da, data_a))
    iva, trasporti = opzioni_modo(modo)
    for righe in _fatture_a_gruppi(filtro, iva=iva, trasporti=trasporti):
        for origine, dest, valore in _quote(righe):
            f = origine.fattura
            cid = origine.commessa_id or f.commessa_id
            if solo_venduto and f.direzione == "passiva" and cid not in data_commessa:
                continue
            d = data_commessa[cid] if (criterio == "commessa" and cid in data_commessa) else f.data
            if data_da <= d <= data_a:
                yield d, f, origine, dest, valore, cid


def calcola_margini(data_da, data_a, gruppo="prodotto", granularita="", prodotto=None, categoria=None,
                    commessa=None, cliente=None, criterio="commessa", modo="senza_iva"):
    """Restituisce (voci ordinate, totale VoceMargine).
    modo: senza_iva (imponibile, come sempre) · totale (IVA e trasporti compresi) · senza_trasporti · senza_trasporti_iva"""
    cliente_commessa = {}
    if gruppo == "cliente" or cliente is not None:
        from ordini.models import OrdineCliente
        cliente_commessa = dict(OrdineCliente.objects.values_list("pk", "cliente_id").iterator(chunk_size=5000))

    cat_ids = set(categoria.discendenti_ids()) if categoria is not None else None
    voci = {}
    totale = VoceMargine("", None, "Totale")

    for d, f, origine, dest, valore, cid in _movimenti(data_da, data_a, criterio, modo):
        if prodotto is not None and dest.prodotto_id != prodotto.pk:
            continue
        if cat_ids is not None:
            cat_id = dest.categoria_id or dest.prodotto_categoria_id
            if cat_id not in cat_ids:
                continue
        if commessa is not None and (dest.commessa_id or f.commessa_id) != commessa.pk:
            continue
        if cliente is not None:
            cli_id = f.cliente_id if f.direzione == "attiva" else cliente_commessa.get(dest.commessa_id or f.commessa_id)
            if cli_id != cliente.pk:
                continue
        per = chiave_periodo(d, granularita)
        chiave = _chiave(dest, gruppo, f, cliente_commessa)
        voce = voci.get((per, chiave))
        if voce is None:
            voce = voci[(per, chiave)] = VoceMargine(per, chiave, "")
        for v in (voce, totale):
            if f.direzione == "attiva":
                v.ricavi += valore
                if origine is dest and not _is_accessoria(origine):
                    v.quantita_venduta += origine.quantita * f.segno
            else:
                v.costi += valore
            if cid:
                v.commesse.add(cid)

    nomi = _Nomi()
    nomi.prepara({k for _, k in voci}, gruppo)
    for v in voci.values():
        v.etichetta = nomi.etichetta(v.chiave, gruppo)
    for v in list(voci.values()) + [totale]:
        v.ricavi = v.ricavi.quantize(Decimal("0.01"))
        v.costi = v.costi.quantize(Decimal("0.01"))
    ordinate = sorted(voci.values(), key=lambda v: (v.periodo, -v.margine))
    return ordinate, totale


def _acquisti_non_venduti_per_giorno(data_da, data_a):
    """{data documento: importo} degli acquisti non collegati a una commessa già venduta."""
    vendute = set(Fattura.objects.filter(direzione="attiva", commessa__isnull=False).values_list("commessa_id", flat=True))
    vendute |= set(RigaFattura.objects.filter(fattura__direzione="attiva", commessa__isnull=False)
                   .values_list("commessa_id", flat=True))
    per_giorno = defaultdict(lambda: ZERO)
    for imp, cid, fcid, tipo, d in RigaFattura.objects.filter(
            fattura__direzione="passiva", fattura__data__range=(data_da, data_a)).values_list(
            "imponibile", "commessa_id", "fattura__commessa_id", "fattura__tipo_documento",
            "fattura__data").iterator(chunk_size=5000):
        if (cid or fcid) not in vendute:
            per_giorno[d] += imp * (-1 if tipo == "TD04" else 1)
    return per_giorno


def costi_non_collegati(data_da, data_a):
    """Acquisti del periodo (data del documento) non collegati a una commessa già venduta."""
    return sum(_acquisti_non_venduti_per_giorno(data_da, data_a).values(), ZERO).quantize(Decimal("0.01"))


def commesse_da_fatturare():
    """Commesse con costi registrati ma nessuna fattura di vendita: margine ancora 'aperto'."""
    from ordini.models import OrdineCliente

    con_ricavi = set(Fattura.objects.filter(direzione="attiva", commessa__isnull=False).values_list("commessa_id", flat=True))
    con_ricavi |= set(RigaFattura.objects.filter(fattura__direzione="attiva", commessa__isnull=False)
                      .values_list("commessa_id", flat=True))
    con_costi = set(RigaFattura.objects.filter(fattura__direzione="passiva", commessa__isnull=False)
                    .values_list("commessa_id", flat=True))
    ids = con_costi - con_ricavi
    return OrdineCliente.objects.filter(pk__in=ids).exclude(stato__in=["annullato", "chiuso"])


def margine_commessa(commessa):
    ricavi = costi = ZERO
    righe = RigaFattura.objects.filter(Q(commessa=commessa) | Q(fattura__commessa=commessa, commessa__isnull=True)) \
        .select_related("fattura")
    for r in righe:
        if r.fattura.direzione == "attiva":
            ricavi += r.imponibile * r.fattura.segno
        else:
            costi += r.imponibile * r.fattura.segno
    v = VoceMargine("", commessa.pk, str(commessa), ricavi, costi)
    return v


# ---------------------------------------------------------------- cruscotto: un solo calcolo per tutta la pagina

class MarginiGiornalieri:
    """Margine sulle vendite (criterio "vendite", per categoria) giorno per giorno, calcolato con UN solo passaggio
    sulle fatture. Da qui si ricavano tutti i numeri del Cruscotto (oggi, settimana, mese, anno, 12 settimane,
    mese per mese dalla prima fattura): prima ogni riquadro rifaceva il calcolo da capo, una ventina di volte."""

    def __init__(self, data_da, data_a):
        self.data_da, self.data_a = data_da, data_a
        self.giorni = defaultdict(lambda: [ZERO, ZERO])            # (giorno, categoria) -> [ricavi, costi]
        if data_da and data_a and data_da <= data_a:
            for d, f, origine, dest, valore, cid in _movimenti(data_da, data_a, criterio="vendite"):
                cella = self.giorni[(d, dest.categoria_id or dest.prodotto_categoria_id)]
                cella[0 if f.direzione == "attiva" else 1] += valore
        self._nomi = dict(Categoria.objects.values_list("pk", "nome"))
        self.acquisti = _acquisti_non_venduti_per_giorno(data_da, data_a) if data_da and data_a else {}

    def nome_categoria(self, pk):
        return self._nomi.get(pk, str(pk)) if pk is not None else "Senza categoria"

    def periodo(self, da, a):
        """(voci per categoria ordinate per margine, totale) come calcola_margini(da, a, "categoria", criterio="vendite")."""
        per_cat = {}
        totale = VoceMargine("", None, "Totale")
        for (d, cat), (ricavi, costi) in self.giorni.items():
            if da <= d <= a:
                v = per_cat.get(cat)
                if v is None:
                    v = per_cat[cat] = VoceMargine("", cat, self.nome_categoria(cat))
                v.ricavi += ricavi
                v.costi += costi
                totale.ricavi += ricavi
                totale.costi += costi
        for v in list(per_cat.values()) + [totale]:
            v.ricavi = v.ricavi.quantize(Decimal("0.01"))
            v.costi = v.costi.quantize(Decimal("0.01"))
        return sorted(per_cat.values(), key=lambda v: -v.margine), totale

    def acquisti_periodo(self, da, a):
        return sum((v for d, v in self.acquisti.items() if da <= d <= a), ZERO).quantize(Decimal("0.01"))


def riepilogo_storico(oggi=None, base=None):
    """Margine dalla prima fattura a oggi, andamento mese per mese e categoria su cui conviene investire.
    base: i MarginiGiornalieri già calcolati per il Cruscotto (se mancano si calcolano qui)."""
    oggi = oggi or date.today()
    inizio = Fattura.objects.aggregate(d=Min("data"))["d"]
    if inizio is None or inizio > oggi:
        _salva_consigliata(None)
        return {"inizio": None, "totale": None, "mesi": [], "categorie": [], "consiglio": None, "acquisti": ZERO}
    if base is None or base.data_da > inizio or base.data_a < oggi:
        base = MarginiGiornalieri(inizio, oggi)
    # prima mese per categoria (arrotondato al centesimo, come la pagina Margini mese per mese), poi le somme
    mese_cat = defaultdict(lambda: [ZERO, ZERO])
    totale = VoceMargine("", None, "Totale")
    for (d, cat), (ricavi, costi) in base.giorni.items():
        if inizio <= d <= oggi:
            cella = mese_cat[(f"{d.year}-{d.month:02d}", cat)]
            cella[0] += ricavi
            cella[1] += costi
            totale.ricavi += ricavi
            totale.costi += costi
    totale.ricavi = totale.ricavi.quantize(Decimal("0.01"))
    totale.costi = totale.costi.quantize(Decimal("0.01"))
    mesi, per_cat = {}, {}
    tre_mesi_fa = _meno_mesi(oggi.replace(day=1), 2)
    sei_mesi_fa = _meno_mesi(oggi.replace(day=1), 5)
    for (k, cat) in sorted(mese_cat, key=lambda x: (x[0], str(x[1]))):
        ricavi, costi = (x.quantize(Decimal("0.01")) for x in mese_cat[(k, cat)])
        m = mesi.setdefault(k, VoceMargine(k, None, ""))
        m.ricavi += ricavi
        m.costi += costi
        c = per_cat.get(cat)
        if c is None:
            c = per_cat[cat] = {"voce": VoceMargine("", cat, base.nome_categoria(cat)), "recenti": ZERO, "prima": ZERO}
        c["voce"].ricavi += ricavi
        c["voce"].costi += costi
        inizio_mese = date.fromisoformat(k + "-01")
        if inizio_mese >= tre_mesi_fa:
            c["recenti"] += ricavi
        elif inizio_mese >= sei_mesi_fa:
            c["prima"] += ricavi
    # tutti i mesi dalla prima fattura a oggi, anche quelli vuoti
    serie, m = [], inizio.replace(day=1)
    while m <= oggi:
        k = f"{m:%Y-%m}"
        serie.append(mesi.get(k) or VoceMargine(k, None, ""))
        m = _meno_mesi(m, -1)
    categorie = sorted(per_cat.values(), key=lambda c: -c["voce"].margine)
    consiglio = _consiglio(categorie, totale)
    _salva_consigliata(consiglio["chiave"] if consiglio else None)
    return {"inizio": inizio, "totale": totale, "mesi": serie, "categorie": [c["voce"] for c in categorie],
            "consiglio": consiglio, "acquisti": base.acquisti_periodo(inizio, oggi)}


def _meno_mesi(d, n):
    m = d.year * 12 + (d.month - 1) - n
    return date(m // 12, m % 12 + 1, 1)


def _consiglio(categorie, totale):
    """La categoria con il margine percentuale più alto, tra quelle con un peso vero sulle vendite e con costi
    collegati (senza costi il margine sarebbe 100% e non direbbe nulla). None se i dati non bastano."""
    if not totale or totale.ricavi <= 0:
        return None
    candidate = []
    for c in categorie:
        v = c["voce"]
        if v.chiave is None or v.ricavi <= 0 or v.costi <= 0 or v.margine <= 0:
            continue
        if v.ricavi < totale.ricavi * Decimal("0.03"):
            continue
        crescita = ((c["recenti"] - c["prima"]) / c["prima"] * 100).quantize(Decimal("1")) if c["prima"] > 0 else None
        candidate.append((v.margine_percentuale, v.margine, crescita, v))
    if not candidate:
        return None
    perc, margine, crescita, v = max(candidate, key=lambda x: (x[0], x[1]))
    media = totale.margine_percentuale
    return {"chiave": v.chiave, "nome": v.etichetta, "margine_percentuale": perc, "margine": margine, "ricavi": v.ricavi,
            "media": media, "crescita": crescita}


def _salva_consigliata(pk):
    try:
        from web.models import Impostazione
        if Impostazione.leggi("categoria_consigliata") != str(pk or ""):
            Impostazione.scrivi("categoria_consigliata", str(pk or ""))
    except Exception:
        pass
