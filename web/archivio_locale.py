"""
Archivio OneDrive in LETTURA DIRETTA: il gestionale mostra le cartelle della OneDrive sincronizzata
sul PC dove gira il server, senza copiarle da nessuna parte (niente spazio Supabase consumato).

Sicurezza:
- sola lettura: nessuna funzione scrive, sposta o cancella file;
- ogni percorso richiesto viene risolto e deve restare DENTRO la cartella OneDrive (niente "..",
  percorsi assoluti, collegamenti simbolici che portano fuori);
- file di sistema e temporanei (desktop.ini, ~$..., .tmp, ...) non vengono mostrati.
"""
import os
import time
from datetime import datetime
from pathlib import Path

from .onedrive import _da_ignorare, cartella_onedrive

MAX_RISULTATI = 200
TEMPO_MAX_RICERCA = 8  # secondi


def radice():
    c = cartella_onedrive()
    return c.resolve() if c else None


def percorso_sicuro(rel: str):
    """Percorso assoluto di `rel` dentro OneDrive, oppure None se non valido o fuori cartella."""
    base = radice()
    if base is None:
        return None
    rel = (rel or "").replace("\\", "/").strip("/")
    parti = [p for p in rel.split("/") if p]
    if any(p in (".", "..") or ":" in p for p in parti):
        return None
    try:
        p = base.joinpath(*parti).resolve()
    except (OSError, ValueError):
        return None
    if p != base and not p.is_relative_to(base):
        return None
    return p


def _visibile(voce: os.DirEntry) -> bool:
    if voce.name.startswith(".") or _da_ignorare(voce.name):
        return False
    try:
        return not voce.is_symlink() and not getattr(voce, "is_junction", lambda: False)()
    except OSError:
        return False


def _data(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def elenco(rel: str):
    """(cartelle, file) di una cartella: cartelle = [(nome, rel)], file = [(nome, rel, byte, data)]."""
    p = percorso_sicuro(rel)
    if p is None or not p.is_dir():
        return None
    base = radice()
    cartelle, file = [], []
    try:
        voci = list(os.scandir(p))
    except OSError:
        return [], []
    for v in voci:
        if not _visibile(v):
            continue
        r = Path(v.path).relative_to(base).as_posix()
        try:
            if v.is_dir():
                cartelle.append((v.name, r))
            elif v.is_file():
                st = v.stat()
                file.append((v.name, r, st.st_size, _data(st.st_mtime)))
        except OSError:
            continue
    cartelle.sort(key=lambda x: x[0].lower())
    file.sort(key=lambda x: x[0].lower())
    return cartelle, file


def cerca(testo: str, rel: str = ""):
    """File il cui nome contiene tutte le parole cercate. Restituisce (risultati, troncato)."""
    parole = [w for w in testo.lower().split() if w]
    p = percorso_sicuro(rel)
    if not parole or p is None or not p.is_dir():
        return [], False
    base = radice()
    trovati, inizio = [], time.monotonic()
    for cartella, sotto, nomi in os.walk(p):
        sotto[:] = [s for s in sotto if not s.startswith(".") and not os.path.islink(os.path.join(cartella, s))]
        for n in nomi:
            if _da_ignorare(n) or n.startswith("."):
                continue
            if all(w in n.lower() for w in parole):
                full = Path(cartella, n)
                try:
                    st = full.stat()
                except OSError:
                    continue
                trovati.append((n, full.relative_to(base).as_posix(), st.st_size, _data(st.st_mtime)))
                if len(trovati) >= MAX_RISULTATI:
                    return trovati, True
        if time.monotonic() - inizio > TEMPO_MAX_RICERCA:
            return trovati, True
    return trovati, False


# ---------------------------------------------------------------- documenti collegati a OneDrive

PREFISSO_DOC = "od/"


def leggi_documento(nome: str) -> bytes:
    """Byte di un documento archiviato: "od/<percorso>" = file su OneDrive (non copiato), altrimenti lo storage."""
    nome = (nome or "").replace("\\", "/")
    if nome.startswith(PREFISSO_DOC):
        p = percorso_sicuro(nome[len(PREFISSO_DOC):])
        if p is None or not p.is_file():
            raise FileNotFoundError(f"File non più presente su OneDrive: {nome[len(PREFISSO_DOC):]}")
        return p.read_bytes()
    from django.core.files.storage import default_storage
    with default_storage.open(nome, "rb") as f:
        return f.read()
