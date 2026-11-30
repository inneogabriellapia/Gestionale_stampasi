"""
Backup del database nel bucket S3 di Supabase (cartella "backup/"), con conservazione delle ultime N copie.
Se S3 non è configurato il backup resta nella cartella locale "archivio/backup".
"""
import logging
import os
import sqlite3
import subprocess
import tempfile
import threading
import time
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections, connection

from web.archivio_s3 import client, s3_configurato

log = logging.getLogger("stampasi")


def trova_pg_dump():
    """pg_dump dal file .env, dal PATH oppure dalla cartella standard di PostgreSQL su Windows."""
    import glob
    import shutil

    if settings.PG_DUMP != "pg_dump" or shutil.which("pg_dump"):
        return settings.PG_DUMP
    import re as _re
    candidati = sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin\pg_dump.exe"),
                       key=lambda p: int((_re.search(r"PostgreSQL\\(\d+)", p) or [0, 0])[1]), reverse=True)
    return candidati[0] if candidati else settings.PG_DUMP


def _crea_copia(cartella: Path):
    timbro = datetime.now().strftime("%Y-%m-%d_%H%M")
    db = settings.DATABASES["default"]
    if db["ENGINE"].endswith("postgresql"):
        file = cartella / f"stampasi_{timbro}.dump"
        ambiente = dict(os.environ, PGPASSWORD=db.get("PASSWORD", ""), PGSSLMODE=db.get("OPTIONS", {}).get("sslmode", "prefer"))
        comando = [trova_pg_dump(), "--format=custom", "--no-owner", "--file", str(file),
                   "--host", db.get("HOST") or "localhost", "--port", str(db.get("PORT") or 5432),
                   "--username", db.get("USER", ""), db.get("NAME", "")]
        try:
            risultato = subprocess.run(comando, env=ambiente, capture_output=True, text=True, timeout=1800)
        except FileNotFoundError:
            raise RuntimeError("pg_dump non trovato: indicare il percorso con PG_DUMP nel file .env")
        if risultato.returncode != 0:
            file.unlink(missing_ok=True)
            raise RuntimeError(f"pg_dump non riuscito: {risultato.stderr.strip()[:300]}")
    else:
        nome = str(db["NAME"])
        if nome == ":memory:" or "mode=memory" in nome:
            # database temporaneo (solo nei test): copia in formato SQL dalla connessione aperta
            file = cartella / f"stampasi_{timbro}.sql"
            connection.ensure_connection()
            file.write_text("\n".join(connection.connection.iterdump()), encoding="utf-8")
        else:
            file = cartella / f"stampasi_{timbro}.sqlite3"
            origine = sqlite3.connect(nome)
            try:
                with sqlite3.connect(str(file)) as copia:
                    origine.backup(copia)
            finally:
                origine.close()
    return file


def esegui_backup():
    """Crea il backup e lo carica su S3. Restituisce la posizione del backup."""
    if s3_configurato():
        with tempfile.TemporaryDirectory() as tmp:
            file = _crea_copia(Path(tmp))
            chiave = f"{settings.S3_PREFISSO_BACKUP}/{file.name}"
            client().carica(chiave, file.read_bytes(), "application/octet-stream")
        backup = sorted(k for k, _, _ in client().elenco(f"{settings.S3_PREFISSO_BACKUP}/stampasi_"))
        if settings.BACKUP_DA_TENERE > 0:
            for vecchio in backup[:-settings.BACKUP_DA_TENERE]:
                client().elimina(vecchio)
        posizione = f"s3://{settings.S3_BUCKET}/{chiave}"
    else:
        cartella = Path(settings.CARTELLA_LOCALE) / "backup"
        cartella.mkdir(parents=True, exist_ok=True)
        file = _crea_copia(cartella)
        vecchi = sorted(cartella.glob("stampasi_*"))
        for p in vecchi[:-settings.BACKUP_DA_TENERE] if settings.BACKUP_DA_TENERE > 0 else []:
            p.unlink(missing_ok=True)
        posizione = str(file)
    log.info("Backup creato: %s", posizione)
    return posizione


def backup_di_oggi_fatto():
    oggi = date.today().strftime("%Y-%m-%d")
    if s3_configurato():
        return bool(client().elenco(f"{settings.S3_PREFISSO_BACKUP}/stampasi_{oggi}", massimo=1))
    cartella = Path(settings.CARTELLA_LOCALE) / "backup"
    return cartella.is_dir() and any(cartella.glob(f"stampasi_{oggi}_*"))


def avvia_in_background():
    """Thread leggero: una volta all'ora controlla se il backup di oggi è stato fatto."""
    if not settings.BACKUP_AUTOMATICO:
        return None

    def ciclo():
        while True:
            close_old_connections()
            try:
                if not backup_di_oggi_fatto():
                    esegui_backup()
            except Exception as exc:
                log.error("Backup automatico non riuscito: %s", exc)
            close_old_connections()
            time.sleep(3600)

    t = threading.Thread(target=ciclo, name="backup", daemon=True)
    t.start()
    return t
