"""Collegamento ai prodotti del sito StampaSi tramite il CODICE.

Il sito pubblica l'elenco di tutte le pagine prodotto (sitemap_product_N.xml): molti indirizzi finiscono con il
codice, es. .../riviste-fto-chiuso-a5-16-facciate-carta-patinata-opaca-riv001. Il gestionale scarica l'elenco (una
volta al giorno, in sottofondo) e trova la pagina dal codice, anche se il nome nel gestionale è diverso.
"""
import json
import logging
import re
import threading
import time
import urllib.request
from pathlib import Path
from xml.etree import ElementTree as ET

from django.conf import settings
from django.utils.text import slugify

log = logging.getLogger("stampasi")
_CACHE = {"mtime": None, "mappa": {}, "tutti": []}
_LOCK = threading.Lock()
VALIDITA = 24 * 3600


def _file():
    cartella = Path(settings.CARTELLA_LOCALE)
    cartella.mkdir(parents=True, exist_ok=True)
    return cartella / "sito_prodotti.json"


def _loc_da_url(url, timeout=60):
    """Indirizzi <loc> di una sitemap, letti un pezzo alla volta (alcune sitemap del sito superano i 20 MB)."""
    import gzip
    req = urllib.request.Request(url, headers={"User-Agent": "Gestionale StampaSi"})
    out = []
    with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (solo l'indirizzo del sito)
        flusso = gzip.GzipFile(fileobj=r) if url.lower().endswith(".gz") else r
        for _, el in ET.iterparse(flusso, events=("end",)):
            if el.tag.endswith("loc") and el.text:
                out.append(el.text.strip())
            el.clear()
    return out


def aggiorna_indice():
    """Scarica le sitemap dei prodotti e salva l'elenco degli indirizzi. Restituisce quanti prodotti."""
    base = settings.SITO_URL.rstrip("/")
    indice = _loc_da_url(f"{base}/sitemap.xml")
    figli = [u for u in indice if "product" in u.lower() and u.lower().endswith(".xml")] or \
        [u for u in indice if u.lower().endswith(".xml")]
    pagine = []
    for u in figli:
        try:
            pagine += [p for p in _loc_da_url(u) if not p.lower().endswith(".xml")]
        except Exception:
            log.exception("Sitemap del sito non letta: %s", u)
    if not figli:      # sitemap semplice, non un indice
        pagine = [p for p in indice if not p.lower().endswith(".xml")]
    _file().write_text(json.dumps({"aggiornato": time.time(), "pagine": pagine}), encoding="utf-8")
    _CACHE["mtime"] = None
    log.info("Sito StampaSi: elenco di %s pagine prodotto aggiornato", len(pagine))
    return len(pagine)


PAROLE_VUOTE = {"con", "per", "in", "da", "di", "del", "della", "e", "il", "la", "le", "lo", "gli", "i", "a", "al",
                "personalizzato", "personalizzata", "personalizzati", "personalizzate", "stampa", "stampato",
                "stampata", "stampati", "stampate", "cm", "mm", "gr", "g"}


def _parole(testo):
    return {t for t in slugify(testo or "").split("-") if t and t not in PAROLE_VUOTE and len(t) > 1}


def _carica():
    f = _file()
    if not f.exists():
        return {}, [], {}
    mtime = f.stat().st_mtime
    if _CACHE["mtime"] != mtime:
        try:
            pagine = json.loads(f.read_text(encoding="utf-8")).get("pagine", [])
        except Exception:
            pagine = []
        mappa, inverso = {}, {}
        for n, p in enumerate(pagine):
            pezzi = p.rstrip("/").rsplit("/", 1)[-1].lower().split("-")
            # prima l'ultima parte (di solito è il codice), poi le altre che contengono cifre
            for t in [pezzi[-1]] + pezzi[:-1]:
                if re.search(r"\d", t) and re.search(r"[a-z]", t) or t.isdigit() and len(t) >= 4:
                    mappa.setdefault(t, p)
            for t in set(pezzi):
                if t and t not in PAROLE_VUOTE and len(t) > 1:
                    inverso.setdefault(t, []).append(n)
        _CACHE.update(mtime=mtime, mappa=mappa, tutti=pagine, inverso=inverso)
    return _CACHE["mappa"], _CACHE["tutti"], _CACHE["inverso"]


def da_aggiornare():
    f = _file()
    return not f.exists() or time.time() - f.stat().st_mtime > VALIDITA


def aggiorna_in_background():
    if not _LOCK.acquire(blocking=False):
        return False

    def lavora():
        try:
            aggiorna_indice()
        except Exception as exc:
            log.warning("Elenco prodotti del sito non scaricato (%s): i link useranno nome + codice", exc)
        finally:
            _LOCK.release()

    threading.Thread(target=lavora, name="sito-prodotti", daemon=True).start()
    return True


def pagina_per_codice(codice, nome=""):
    """Pagina del prodotto sul sito: prima dal CODICE (anche dentro l'indirizzo), poi dal nome più simile.
    Restituisce "" se non trovata."""
    if not codice and not nome:
        return ""
    mappa, tutti, inverso = _carica()
    if codice:
        parti = [x for x in re.split(r"[-_/\s.]+", codice.lower()) if x]
        candidati = [slugify(codice), re.sub(r"[^a-z0-9]", "", codice.lower())] + parti
        for c in candidati:
            if c and c in mappa:
                return mappa[c]
        s = slugify(codice)
        if s and "-" in s:      # codici con trattini (es. cal003-pa670) dentro l'indirizzo
            for p in tutti:
                q = p.lower().rstrip("/")
                if q.endswith("-" + s) or ("-" + s + "-") in q:
                    return p
    # nessun codice nell'indirizzo: la pagina con il nome più simile
    parole = _parole(nome)
    if len(parole) >= 2:
        conta = {}
        for t in parole:
            for n in inverso.get(t, [])[:5000]:
                conta[n] = conta.get(n, 0) + 1
        migliori = sorted(conta.items(), key=lambda x: -x[1])[:200]
        meglio, punteggio = "", 0.0
        for n, comuni in migliori:
            altre = _parole(tutti[n].rstrip("/").rsplit("/", 1)[-1])
            sim = comuni / len(parole | altre) if altre else 0
            if sim > punteggio:
                meglio, punteggio = tutti[n], sim
        if punteggio >= 0.5:
            return meglio
    return ""


def esiste(url, timeout=6):
    """True se la pagina risponde (per non aprire indirizzi che danno 404)."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Gestionale StampaSi"})
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310
            return r.status < 400
    except Exception:
        return False
