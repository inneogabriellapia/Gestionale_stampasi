"""
Matching automatico tra codici dei fornitori e vostri prodotti (anche quando i codici sono diversi).

Ordine di ricerca (si ferma al primo risultato):
  1. abbinamento già confermato a mano                      → resta com'è
  2. regole a espressione regolare (RegolaMatching)        → confermato
  3. il vostro codice (es. SHC099) compare nel documento    → confermato
  4. variante di un codice già abbinato (es. -01 / -05)     → confermato
  0. spese accessorie (trasporto, impianto, avviamento…)  → confermato: ripartite sugli articoli
  5. descrizione: nome, materiali, colore, misure, grammatura (prodotti/confronto.py)
       punteggio alto e senza rivali                         → confermato in automatico
       punteggio medio                                       → proposto (da verificare)
  6. categoria riconosciuta dalle parole (borsa → Shopper, t-shirt → Abbigliamento…) → confermato
  7. altrimenti la categoria più usata per quel fornitore (o Gadget)                   → confermato
Ogni codice ha quindi sempre una categoria; restano "da verificare" solo le descrizioni simili ma incerte.

Gli abbinamenti automatici vengono ricalcolati quando aggiungete o modificate prodotti;
quelli confermati a mano non vengono mai toccati.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional

from .models import Categoria, CodiceFornitore, Prodotto, RegolaMatching

SOGLIA_DESCRIZIONE = 0.72


@dataclass
class EsitoMatch:
    prodotto: Optional[Prodotto] = None
    categoria: Optional[Categoria] = None
    stato: str = "da_abbinare"
    punteggio: int = 0
    metodo: str = ""

    @property
    def trovato(self):
        # una spesa accessoria confermata non ha prodotto né categoria: viene ripartita sugli articoli
        return self.prodotto is not None or self.categoria is not None or self.stato == "confermato"


# spese che non sono articoli: nei margini si ripartiscono sugli articoli della stessa fattura
RE_ACCESSORIA = re.compile(
    r"(?i)^\W*(spese?\b|trasport|spedizion|shipping|delivery|transport|freight|corriere|porto\b|imballo|"
    r"packing|setup|set-up|set up|impiant|avviament|cliché|cliche|contributo|arrotondament|sconto|discount|"
    r"handling|costi? fissi|matryc|dostawa)")


def e_accessoria(codice, descrizione):
    return bool(RE_ACCESSORIA.search(descrizione or "") or RE_ACCESSORIA.search(codice or ""))


def normalizza(testo):
    return re.sub(r"[^A-Z0-9]", "", (testo or "").upper())


def radice_codice(codice):
    """AP722043-01 → AP722043 ; S20.2.KR_A → S20.2.KR ; 1234/RED → 1234"""
    c = (codice or "").strip().upper()
    c = re.sub(r"[-_/][A-Z0-9]{1,3}$", "", c)
    return normalizza(c)


def normalizza_descrizione(testo):
    t = (testo or "").lower()
    t = re.sub(r"\b\d{5,}\b", " ", t)  # toglie numeri commessa/ordine che falsano il confronto
    t = re.sub(r"[^a-zà-ú0-9 ]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def similarita(a, b):
    a, b = normalizza_descrizione(a), normalizza_descrizione(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _categoria_di(prodotto, categoria):
    if prodotto is not None and prodotto.categoria_id:
        return prodotto.categoria
    if categoria is None and prodotto is not None:
        # prodotto senza categoria: la si ricava dal suo nome (non resta mai vuota)
        from .categorie import categoria_da_testo, categoria_oggetto
        categoria = categoria_oggetto(categoria_da_testo(prodotto.descrizione) or "Gadget")
    return categoria


_CATEGORIA_FORNITORE = {}


def categoria_del_fornitore(fornitore):
    """La categoria più usata nei codici confermati di quel fornitore (None se non ce ne sono)."""
    if fornitore is None:
        return None
    if fornitore.pk not in _CATEGORIA_FORNITORE:
        from collections import Counter
        conta = Counter()
        for cat_prod, cat in CodiceFornitore.objects.filter(fornitore=fornitore, stato="confermato").exclude(
                metodo__startswith="automatico (categoria").values_list("prodotto__categoria_id", "categoria_id"):
            if cat_prod or cat:
                conta[cat_prod or cat] += 1
        pk = conta.most_common(1)[0][0] if conta else None
        _CATEGORIA_FORNITORE[fornitore.pk] = Categoria.objects.filter(pk=pk).first() if pk else None
    return _CATEGORIA_FORNITORE[fornitore.pk]


def abbina(fornitore, codice, descrizione="", salva=True, prezzo=None, accessoria=False):
    """Restituisce un EsitoMatch e (se salva=True) aggiorna la tabella CodiceFornitore."""
    codice = (codice or "").strip()
    descrizione = (descrizione or "").strip()

    esistente = None
    if codice and fornitore is not None:
        esistente = CodiceFornitore.objects.select_related("prodotto__categoria", "categoria").filter(
            fornitore=fornitore, codice_fornitore=codice).first()
        if esistente and not _modificabile(esistente) and (esistente.prodotto_id or esistente.categoria_id):
            if salva and prezzo is not None:
                esistente.ultimo_prezzo = prezzo
                esistente.save(update_fields=["ultimo_prezzo", "aggiornato_il"])
            return EsitoMatch(esistente.prodotto, _categoria_di(esistente.prodotto, esistente.categoria),
                              "confermato", 100, "tabella codici")

    esito = _cerca(fornitore, codice, descrizione, accessoria=accessoria)

    if salva and codice and fornitore is not None:
        if esistente is None:
            esistente = CodiceFornitore(fornitore=fornitore, codice_fornitore=codice)
        if not esistente.descrizione_fornitore:
            esistente.descrizione_fornitore = descrizione[:300]
        if _modificabile(esistente):
            esistente.prodotto = esito.prodotto
            esistente.categoria = _categoria_propria(esito)
            esistente.stato = esito.stato if esito.trovato else "da_abbinare"
            esistente.punteggio = esito.punteggio
            esistente.metodo = esito.metodo[:200]
        if prezzo is not None:
            esistente.ultimo_prezzo = prezzo
        esistente.save()
    return esito


SOGLIA_AUTOMATICA = 0.80     # da qui in su è "molto simile" (ma resta comunque da confermare)
SOGLIA_PROPOSTA = 0.55
DISTACCO_MINIMO = 0.08       # il migliore deve staccare il secondo, altrimenti resta da verificare


_CACHE = {"chiave": None}


def _cache():
    """Catalogo prodotti pronto per il confronto, rifatto solo se i prodotti cambiano: con migliaia di prodotti e
    migliaia di righe da abbinare ricostruirlo a ogni riga renderebbe l'importazione lentissima."""
    from django.db.models import Count, Max
    stato = Prodotto.objects.aggregate(n=Count("id"), m=Max("id"))
    chiave = (stato["n"], stato["m"], CodiceFornitore.objects.filter(stato="confermato").exclude(
        metodo__startswith="automatico").count())
    if _CACHE["chiave"] != chiave:
        per_codice, per_radice = {}, {}
        for p in Prodotto.objects.filter(attivo=True).select_related("categoria"):
            norm = normalizza(p.codice)
            if not norm:
                continue
            per_codice[norm] = p
            # il codice intero e, per i codici composti (es. CAL003-PA670, AGE278S-2751), anche le sue parti:
            # PA670 è il codice del fornitore dentro il vostro
            varianti = {norm} | {normalizza(x) for x in re.split(r"[\s\-/_.]+", p.codice) if x}
            for v in varianti:
                if len(v) >= 5 and any(ch.isdigit() for ch in v):
                    per_radice.setdefault(v[:5], []).append((v, p))
        _CACHE.update(chiave=chiave, per_codice=per_codice, per_radice=per_radice, indice=indice_prodotti())
    return _CACHE


def invalida_cache():
    _CACHE["chiave"] = None
    _CATEGORIA_FORNITORE.clear()


def indice_prodotti():
    from .confronto import Indice

    note = {}
    # impara solo dai collegamenti fatti a mano (non da quelli automatici, per non rinforzare un errore)
    for pid, descr in CodiceFornitore.objects.filter(stato="confermato", prodotto__isnull=False).exclude(
            descrizione_fornitore="").exclude(metodo__startswith="automatico").values_list("prodotto_id", "descrizione_fornitore"):
        note.setdefault(pid, []).append(descr)
    return Indice(Prodotto.objects.filter(attivo=True, tipo="merce").select_related("categoria"), note)


def _categoria_propria(esito):
    """Categoria da salvare sul codice: serve se non c'è un prodotto o se il prodotto non ha categoria."""
    if esito.prodotto is not None and esito.prodotto.categoria_id:
        return None
    return esito.categoria


def _cerca(fornitore, codice, descrizione, indice=None, accessoria=False):
    # 2. regole
    regole = RegolaMatching.objects.filter(attiva=True).select_related("prodotto__categoria", "categoria")
    for regola in regole:
        if regola.fornitore_id and (fornitore is None or regola.fornitore_id != fornitore.pk):
            continue
        if regola.corrisponde(codice, descrizione):
            return EsitoMatch(regola.prodotto, _categoria_di(regola.prodotto, regola.categoria),
                              "confermato", 95, f"regola #{regola.pk}")

    # 0. spese accessorie (dopo le regole, che possono collegarle a un prodotto di servizio): non sono articoli
    if accessoria or e_accessoria(codice, descrizione):
        return EsitoMatch(None, None, "confermato", 100, "automatico (spesa accessoria: ripartita sugli articoli)")

    # 3. il vostro codice compare nel codice o nella descrizione del fornitore
    #    (es. Mid Ocean "WS11380-EA-L" contiene il vostro 11380; non vale dentro un numero più lungo)
    cache = _cache()
    if codice or descrizione:
        esatto = cache["per_codice"].get(normalizza(codice))
        if esatto is not None:
            return EsitoMatch(esatto, esatto.categoria, "confermato", 97, "automatico (vostro codice nel documento)")
        trovati = []
        testo_up = f"{codice} {descrizione}".upper()
        token_tutti = set(re.findall(r"[A-Z0-9]+", testo_up)) | {normalizza(codice)} | \
            {normalizza(w) for w in testo_up.split()}
        for token in token_tutti:
            for i in range(len(token) - 4):
                for norm, p in cache["per_radice"].get(token[i:i + 5], ()):
                    if not token.startswith(norm, i):
                        continue
                    prima = token[i - 1] if i > 0 else ""
                    dopo = token[i + len(norm)] if i + len(norm) < len(token) else ""
                    # 11380 non vale dentro 113805 (ma vale in WS11380-EA); per i codici con lettere e almeno
                    # 6 caratteri le cifre dopo sono colore/taglia: CA6554 vale in CA65544055, P76255 in P762.551
                    numerico = norm.isdigit() or len(norm) < 6
                    if (prima.isdigit() and norm[0].isdigit()) or (dopo.isdigit() and norm[-1].isdigit() and numerico):
                        continue
                    trovati.append((len(norm), p))
        if trovati:
            p = max(trovati, key=lambda x: x[0])[1]
            return EsitoMatch(p, p.categoria, "confermato", 97, "automatico (vostro codice nel documento)")

    # 4. variante di un codice già abbinato dello stesso fornitore
    rad = radice_codice(codice)
    if codice and fornitore is not None and len(rad) >= 4:
        for cf in CodiceFornitore.objects.filter(fornitore=fornitore, stato="confermato").exclude(
                codice_fornitore=codice).select_related("prodotto__categoria", "categoria"):
            if radice_codice(cf.codice_fornitore) == rad and (cf.prodotto_id or cf.categoria_id):
                return EsitoMatch(cf.prodotto, _categoria_di(cf.prodotto, cf.categoria),
                                  "confermato", 90, f"automatico (variante di {cf.codice_fornitore})")

    # 5. descrizione
    if descrizione:
        indice = indice or cache["indice"]
        migliori = indice.migliori(descrizione, quanti=2)
        if migliori:
            primo, prodotto = migliori[0]
            secondo = migliori[1][0] if len(migliori) > 1 else 0
            percento = f"{primo:.0%}"
            # PRUDENZA: un nome simile non basta per essere sicuri (stesso articolo in un altro colore, misura o
            # grammatura): l'abbinamento dalla sola descrizione resta SEMPRE da confermare in "Matching codici".
            # Si conferma da solo solo quando c'è il codice (vostro o del fornitore) o una conferma fatta a mano.
            if primo >= SOGLIA_AUTOMATICA and primo - secondo >= DISTACCO_MINIMO:
                return EsitoMatch(prodotto, _categoria_di(prodotto, None), "confermato", int(primo * 100),
                                  f"automatico (descrizione molto simile {percento})")
            if primo >= SOGLIA_PROPOSTA:
                # somiglianza media: il prodotto non è sicuro, la sua categoria sì → collegato alla categoria
                # (nessun prodotto sbagliato nei margini, e niente resta in sospeso)
                return EsitoMatch(None, _categoria_di(prodotto, None), "confermato", int(primo * 100),
                                  f"automatico (categoria di {prodotto.codice}, descrizione simile {percento})")

    # 6. almeno la categoria, dalle parole della descrizione
    from .categorie import categoria_da_testo, categoria_oggetto
    nome_cat = categoria_da_testo(f"{descrizione} {codice}")
    if nome_cat:
        return EsitoMatch(None, categoria_oggetto(nome_cat), "confermato", 60, "automatico (categoria dalle parole)")

    # 7. la categoria più usata per quel fornitore, altrimenti Gadget
    cat = categoria_del_fornitore(fornitore)
    if cat is not None:
        return EsitoMatch(None, cat, "confermato", 40, "automatico (categoria del fornitore)")
    return EsitoMatch(None, categoria_oggetto("Gadget"), "confermato", 30, "automatico (categoria predefinita)")


def _modificabile(cf):
    """Gli abbinamenti fatti a mano non si toccano; quelli automatici si possono migliorare."""
    return cf.stato != "confermato" or cf.metodo.startswith("automatico") or cf.metodo.startswith("regola")


def completa_categorie_prodotti():
    """I prodotti (articoli) senza categoria la ricevono dal nome; se il nome non dice nulla: Gadget."""
    from .categorie import categoria_da_testo, categoria_oggetto
    n = 0
    for p in Prodotto.objects.filter(tipo="merce", categoria__isnull=True).only("pk", "descrizione", "codice"):
        cat = categoria_oggetto(categoria_da_testo(f"{p.descrizione} {p.codice}") or "Gadget")
        Prodotto.objects.filter(pk=p.pk).update(categoria=cat)
        n += 1
    return n


def ricalcolo_prepara():
    """Prepara il ricalcolo: (contesto, id dei codici da rivedere, prima quelli con un prodotto)."""
    from django.db.models import F

    from fatture.models import RigaFattura

    completa_categorie_prodotti()
    invalida_cache()
    _CATEGORIA_FORNITORE.clear()
    contesto = {
        "indice": indice_prodotti(),
        "accessorie": set(RigaFattura.objects.filter(accessoria=True, fattura__fornitore__isnull=False).values_list(
            "fattura__fornitore_id", "codice_articolo").distinct()),
    }
    ids = list(CodiceFornitore.objects.order_by(F("prodotto_id").asc(nulls_last=True), "pk").values_list("pk", flat=True))
    return contesto, ids


def ricalcolo_uno(contesto, pk):
    """Rivede un codice. True se è cambiato."""
    cf = CodiceFornitore.objects.select_related("fornitore", "prodotto", "categoria").filter(pk=pk).first()
    if cf is None or not _modificabile(cf):
        return False
    esito = _cerca(cf.fornitore, cf.codice_fornitore, cf.descrizione_fornitore, contesto["indice"],
                   accessoria=(cf.fornitore_id, cf.codice_fornitore) in contesto["accessorie"])
    cat_propria = _categoria_propria(esito)
    nuovo = (esito.prodotto.pk if esito.prodotto else None,
             cat_propria.pk if cat_propria else None,
             esito.stato if esito.trovato else "da_abbinare")
    if nuovo == (cf.prodotto_id, cf.categoria_id, cf.stato):
        return False
    cf.prodotto = esito.prodotto
    cf.categoria = cat_propria
    cf.stato, cf.punteggio, cf.metodo = nuovo[2], esito.punteggio, esito.metodo[:200]
    cf.save()
    propaga_codice(cf)
    return True


def ricalcolo_concludi(contesto):
    return _completa_righe_senza_categoria()


def ricalcola_tutti():
    """Rifà il matching automatico di tutti i codici non confermati a mano. Restituisce quanti sono cambiati."""
    contesto, ids = ricalcolo_prepara()
    cambiati = sum(1 for pk in ids if ricalcolo_uno(contesto, pk))
    return cambiati + ricalcolo_concludi(contesto)


def _completa_righe_senza_categoria():
    """Righe d'acquisto rimaste senza prodotto né categoria (per esempio senza codice articolo)."""
    from anagrafiche.models import Fornitore
    from fatture.models import RigaFattura
    from .categorie import categoria_da_testo, categoria_oggetto

    n = 0
    fornitori = {}
    for r in RigaFattura.objects.filter(fattura__direzione="passiva", prodotto__isnull=True, categoria__isnull=True,
                                        accessoria=False).only("pk", "descrizione", "codice_articolo",
                                                               "fattura__fornitore_id").select_related("fattura"):
        if e_accessoria(r.codice_articolo, r.descrizione):
            RigaFattura.objects.filter(pk=r.pk).update(accessoria=True, stato_match="confermato")
        else:
            fid = r.fattura.fornitore_id
            if fid not in fornitori:
                fornitori[fid] = categoria_del_fornitore(Fornitore.objects.filter(pk=fid).first())
            cat = categoria_oggetto(categoria_da_testo(r.descrizione)) if categoria_da_testo(r.descrizione) else None
            RigaFattura.objects.filter(pk=r.pk).update(categoria=cat or fornitori[fid] or categoria_oggetto("Gadget"))
        n += 1
    return n


def conferma_codice(codice_fornitore, prodotto=None, categoria=None):
    """Conferma un abbinamento e lo propaga a tutte le righe documento con quel codice."""
    codice_fornitore.prodotto = prodotto
    if prodotto is not None and prodotto.categoria_id:
        categoria = None
    elif prodotto is not None and categoria is None:
        categoria = _categoria_di(prodotto, None)
    codice_fornitore.categoria = categoria
    codice_fornitore.stato = "confermato"
    codice_fornitore.punteggio = 100
    codice_fornitore.metodo = "confermato manualmente"
    codice_fornitore.save()
    return propaga_codice(codice_fornitore)


def propaga_codice(codice_fornitore):
    from fatture.models import RigaFattura
    from ordini.models import RigaOrdineFornitore

    cat = codice_fornitore.categoria_effettiva()
    valori = {"prodotto": codice_fornitore.prodotto, "categoria": cat, "stato_match": codice_fornitore.stato}
    if codice_fornitore.metodo.startswith("automatico (spesa accessoria"):
        valori["accessoria"] = True        # nei margini viene ripartita sugli articoli della fattura
    n = RigaFattura.objects.filter(
        fattura__fornitore=codice_fornitore.fornitore, codice_articolo=codice_fornitore.codice_fornitore,
    ).update(**valori)
    n += RigaOrdineFornitore.objects.filter(
        ordine__fornitore=codice_fornitore.fornitore, codice_articolo=codice_fornitore.codice_fornitore,
    ).update(**valori)
    return n


def applica_a_riga(riga, fornitore):
    """Imposta prodotto/categoria/stato su una riga (fattura o ordine fornitore). Non salva la riga."""
    if riga.prodotto_id and riga.stato_match == "manuale":
        return riga
    esito = abbina(fornitore, riga.codice_articolo, riga.descrizione, prezzo=getattr(riga, "prezzo_unitario", None),
                   accessoria=bool(getattr(riga, "accessoria", False)))
    riga.prodotto = esito.prodotto
    riga.categoria = esito.categoria
    riga.stato_match = esito.stato if esito.trovato else "da_abbinare"
    return riga


# ---------------------------------------------------------------- ricalcolo in sottofondo

VERSIONE_REGOLE = "36"      # cambia quando cambiano le regole: all'avvio del server si ricalcola tutto una volta


def ricalcolo_in_corso():
    from web.lavori import LAVORI
    return LAVORI["matching"].attivo


def ricalcola_in_background():
    """Avvia il ricalcolo in sottofondo (con percentuale, Stoppa e Ferma). False se è già in corso."""
    from web.lavori import LAVORI
    return LAVORI["matching"].avvia()


def ricalcola_se_regole_nuove():
    """All'avvio del server: se le regole sono cambiate con un aggiornamento, ricalcola tutto una volta."""
    from web.models import Impostazione
    if Impostazione.leggi("matching_regole") != VERSIONE_REGOLE:
        return ricalcola_in_background()
    return False
