"""
Collegamento TEMPORANEO a OneDrive: copia una volta tutte le cartelle e i file del Drive nel bucket
di Supabase (sotto "onedrive/"), mantenendo la stessa struttura di cartelle.

- La copia si può fermare e riprendere: i file già copiati (stessa dimensione) vengono saltati.
- I file "solo online" di OneDrive vengono scaricati da Windows al momento della lettura; se non è
  possibile vengono segnalati e si possono ricopiare dopo.
- I file più grandi del limite del piano Supabase (ONEDRIVE_MAX_MB) vengono elencati e non copiati.
"""
import logging
import mimetypes
import os
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from .archivio_s3 import client
from .models import CopiaOneDrive

log = logging.getLogger("stampasi")
IGNORA_NOMI = {"desktop.ini", "thumbs.db", ".ds_store"}
IGNORA_ESTENSIONI = (".tmp", ".partial", ".crdownload", ".lnk", ".url")
_lock = threading.Lock()
CONTATORI = ["file_copiati", "file_saltati", "file_errori", "byte_copiati", "ultimo_file", "errori", "aggiornata_il"]


def cartella_onedrive():
    for valore in (settings.ONEDRIVE_DIR, os.environ.get("OneDriveCommercial"), os.environ.get("OneDrive")):
        if valore and Path(valore).is_dir():
            return Path(valore)
    # sul server (VM): la copia mandata dai PC dell'ufficio (Leggi da OneDrive → Copia dai PC)
    from .copia_pc import cartella_copia
    copia = cartella_copia()
    try:
        if copia.is_dir() and any(c.is_dir() for c in copia.iterdir()):
            return copia
    except OSError:
        pass
    return None


def _da_ignorare(nome):
    n = nome.lower()
    return n in IGNORA_NOMI or n.startswith("~$") or n.endswith(IGNORA_ESTENSIONI)


def _file(cartella: Path):
    """(percorso, relativo, dimensione) di tutti i file, e cartelle vuote."""
    vuote = []
    for radice, cartelle, nomi in os.walk(cartella):
        cartelle[:] = [c for c in cartelle if not c.startswith(".")]
        validi = [n for n in nomi if not _da_ignorare(n)]
        if not validi and not cartelle and Path(radice) != cartella:
            vuote.append(Path(radice).relative_to(cartella).as_posix())
        for n in validi:
            p = Path(radice) / n
            try:
                dim = p.stat().st_size
            except OSError:
                dim = -1
            yield p, p.relative_to(cartella).as_posix(), dim
    for v in vuote:
        yield None, v, 0


def analizza(cartella: Path):
    limite = settings.ONEDRIVE_MAX_MB * 1024 * 1024
    n = byte = cartelle_vuote = 0
    grandi, maggiori = [], []
    for p, rel, dim in _file(cartella):
        if p is None:
            cartelle_vuote += 1
            continue
        n += 1
        byte += max(dim, 0)
        if dim > limite:
            grandi.append((rel, dim))
        maggiori.append((dim, rel))
        if len(maggiori) > 50:
            maggiori = sorted(maggiori, reverse=True)[:10]
    return {"file": n, "byte": byte, "cartelle_vuote": cartelle_vuote, "troppo_grandi": grandi[:50],
            "n_troppo_grandi": len(grandi), "maggiori": [(r, d) for d, r in sorted(maggiori, reverse=True)[:10]]}


def copia_in_corso():
    c = CopiaOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop"]).first()
    if c and c.bloccata:
        c.stato, c.finita_il = "fermata", timezone.now()
        c.errori += "\nInterrotta (il programma è stato chiuso o riavviato): premi 'Avvia copia' per riprendere.\n"
        c.save()
        return None
    return c


def avvia(cartella: Path, utente="", in_background=True):
    with _lock:
        if copia_in_corso():
            raise RuntimeError("C'è già una copia in corso")
        copia = CopiaOneDrive.objects.create(cartella=str(cartella), utente=utente)
    if not in_background:
        _esegui(copia.pk, thread=False)
        copia.refresh_from_db()
        return copia
    t = threading.Thread(target=_esegui, args=(copia.pk,), name="copia-onedrive", daemon=True)
    t.start()
    return copia


def _esegui(pk, thread=True):
    if thread:
        close_old_connections()
    copia = CopiaOneDrive.objects.get(pk=pk)
    cartella = Path(copia.cartella)
    prefisso = settings.S3_PREFISSO_ONEDRIVE.strip("/")
    limite = settings.ONEDRIVE_MAX_MB * 1024 * 1024
    errori = []
    try:
        c = client()
        esistenti = {k: dim for k, dim, _ in c.elenco(prefisso + "/")}
        tutti = list(_file(cartella))
        copia.file_totali = sum(1 for p, _, _ in tutti if p is not None)
        copia.byte_totali = sum(max(d, 0) for p, _, d in tutti if p is not None)
        copia.save(update_fields=["file_totali", "byte_totali", "aggiornata_il"])
        ultimo_salvataggio = time.monotonic()
        for p, rel, dim in tutti:
            chiave = f"{prefisso}/{rel}" if p is not None else f"{prefisso}/{rel}/.cartella"
            if p is None:
                if chiave not in esistenti:
                    c.carica(chiave, b"", "application/octet-stream")
                continue
            copia.ultimo_file = rel[:500]
            try:
                if dim > limite:
                    raise ValueError(f"più grande di {settings.ONEDRIVE_MAX_MB} MB (limite del piano Supabase)")
                if esistenti.get(chiave) == dim and dim >= 0:
                    copia.file_saltati += 1
                else:
                    dati = p.read_bytes()
                    c.carica(chiave, dati, mimetypes.guess_type(p.name)[0] or "application/octet-stream")
                    copia.file_copiati += 1
                    copia.byte_copiati += len(dati)
            except Exception as exc:
                copia.file_errori += 1
                errori.append(f"{rel}: {exc}"[:400])
            if time.monotonic() - ultimo_salvataggio > 3:
                copia.errori = "\n".join(errori[-300:])
                copia.save(update_fields=CONTATORI)
                ultimo_salvataggio = time.monotonic()
                copia.refresh_from_db(fields=["stato"])
                if copia.stato == "richiesta_stop":
                    copia.stato = "fermata"
                    break
        else:
            copia.stato = "completata"
    except Exception as exc:
        log.exception("Copia da OneDrive non riuscita")
        copia.stato = "errore"
        errori.append(f"Copia interrotta: {exc}")
    copia.errori = "\n".join(errori[-300:])
    copia.finita_il = timezone.now()
    copia.save()
    if thread:
        close_old_connections()


def ferma():
    CopiaOneDrive.objects.filter(stato="in_corso").update(stato="richiesta_stop")
