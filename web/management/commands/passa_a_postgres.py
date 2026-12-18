"""
Passaggio dal database di prova (SQLite) a PostgreSQL, in un solo comando.

    .venv\\Scripts\\python manage.py passa_a_postgres

Cosa fa:
  1. chiede la password dell'utente "postgres" (quella scelta installando PostgreSQL)
  2. crea l'utente "stampasi" con una password lunga e casuale e il database "stampasi"
  3. crea le tabelle e copia lì tutti i dati di adesso (fatture, commesse, prodotti, utenti…)
  4. controlla che il numero di dati copiati sia uguale
  5. aggiorna il file .env (DB_ENGINE=postgresql e i dati di accesso)
Il file db.sqlite3 non viene cancellato: resta come copia di sicurezza.

    .venv\\Scripts\\python manage.py passa_a_postgres --solo-accesso

Quando il .env punta già a PostgreSQL ma la password non va ("autenticazione con password fallita"):
rifà utente e password, crea le tabelle mancanti e aggiorna il .env, senza copiare dati e senza cancellarne.
"""
import getpass
import io
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

ESCLUSI = ["contenttypes", "auth.permission", "admin.logentry", "sessions"]


def aggiorna_env(percorso: Path, valori: dict):
    """Imposta le chiavi nel file .env (anche se erano commentate con #), senza toccare il resto."""
    righe = percorso.read_text(encoding="utf-8").splitlines() if percorso.exists() else []
    fatte = set()
    nuove = []
    for riga in righe:
        m = re.match(r"^\s*#?\s*([A-Z_]+)\s*=", riga)
        if m and m.group(1) in valori:
            chiave = m.group(1)
            if chiave in fatte:
                continue                    # toglie doppioni
            nuove.append(f"{chiave}={valori[chiave]}")
            fatte.add(chiave)
        else:
            nuove.append(riga)
    mancanti = [k for k in valori if k not in fatte]
    if mancanti:
        nuove += ["", "# ---- Database PostgreSQL (impostato da passa_a_postgres)"]
        nuove += [f"{k}={valori[k]}" for k in mancanti]
    percorso.write_text("\n".join(nuove) + "\n", encoding="utf-8")


class Command(BaseCommand):
    help = "Crea database e utente PostgreSQL, copia tutti i dati da SQLite e aggiorna il file .env"

    def add_arguments(self, parser):
        parser.add_argument("--host", default=os.environ.get("DB_HOST", "localhost") or "localhost")
        parser.add_argument("--porta", default=os.environ.get("DB_PORT", "5432") or "5432")
        parser.add_argument("--database", default="stampasi")
        parser.add_argument("--utente", default="stampasi")
        parser.add_argument("--admin", default="postgres", help="Utente amministratore di PostgreSQL")
        parser.add_argument("--sovrascrivi", action="store_true",
                            help="Se il database PostgreSQL contiene già dati, li cancella e ricopia")
        parser.add_argument("--solo-accesso", action="store_true",
                            help="Rifà solo utente, password e tabelle (nessuna copia di dati, niente viene cancellato)")

    def handle(self, *args, **o):
        if settings.DATABASES["default"]["ENGINE"].endswith("postgresql") and not o["solo_accesso"]:
            raise CommandError("Il gestionale usa già PostgreSQL (DB_ENGINE=postgresql nel file .env).")
        try:
            import psycopg
            from psycopg import sql
        except ImportError:
            raise CommandError("Manca la libreria psycopg: eseguire  .venv\\Scripts\\pip install -r requirements.txt")

        self.stdout.write(self.style.MIGRATE_HEADING("1/5 Collegamento a PostgreSQL"))
        admin_pw = os.environ.get("PG_ADMIN_PASSWORD") or getpass.getpass(
            f"Password dell'utente '{o['admin']}' di PostgreSQL (quella scelta durante l'installazione; "
            "mentre scrivi non compare nulla): ")
        try:
            admin = psycopg.connect(host=o["host"], port=o["porta"], user=o["admin"], password=admin_pw,
                                    dbname="postgres", autocommit=True, connect_timeout=10)
        except Exception as exc:
            raise CommandError(f"Collegamento non riuscito: {exc}\nControlla che PostgreSQL sia installato e acceso "
                               "e che la password sia giusta.")

        self.stdout.write(self.style.MIGRATE_HEADING("2/5 Creazione utente e database"))
        password = secrets.token_urlsafe(24)
        with admin.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [o["utente"]])
            if cur.fetchone():
                cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(o["utente"]), sql.Literal(password)))
                self.stdout.write(f"  utente '{o['utente']}' già presente: password rinnovata")
            else:
                cur.execute(sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(o["utente"]), sql.Literal(password)))
                self.stdout.write(f"  creato l'utente '{o['utente']}'")
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", [o["database"]])
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                    sql.Identifier(o["database"]), sql.Identifier(o["utente"])))
                self.stdout.write(f"  creato il database '{o['database']}'")
            else:
                cur.execute(sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
                    sql.Identifier(o["database"]), sql.Identifier(o["utente"])))
                self.stdout.write(f"  database '{o['database']}' già presente")
        admin.close()

        ambiente = dict(os.environ, DB_ENGINE="postgresql", DB_NAME=o["database"], DB_USER=o["utente"],
                        DB_PASSWORD=password, DB_HOST=o["host"], DB_PORT=str(o["porta"]), PYTHONUTF8="1")
        manage = str(Path(settings.BASE_DIR) / "manage.py")

        def esegui(*argomenti):
            r = subprocess.run([sys.executable, manage, *argomenti], env=ambiente, capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            if r.returncode != 0:
                raise CommandError(f"Errore in '{' '.join(argomenti)}':\n{r.stderr[-1500:]}")
            return r.stdout

        self.stdout.write(self.style.MIGRATE_HEADING("3/5 Creazione delle tabelle"))
        esegui("migrate", "--noinput")
        if o["solo_accesso"]:
            self._scrivi_env(o, password)
            self.stdout.write(self.style.SUCCESS(
                "\nFatto: utente e password del database rifatti, tabelle a posto, file .env aggiornato.\n"
                "  - Riavvia il gestionale. Se il database era nuovo: manage.py inizializza e manage.py createsuperuser."))
            return
        conteggio = esegui("shell", "-c",
                           "from fatture.models import Fattura; from prodotti.models import Prodotto; "
                           "print(Fattura.objects.count() + Prodotto.objects.count())")
        if int(conteggio.strip().splitlines()[-1] or 0) > 0 and not o["sovrascrivi"]:
            raise CommandError("Il database PostgreSQL contiene già dei dati. Per ricopiare tutto da capo "
                               "aggiungi --sovrascrivi al comando.")
        # svuota le tabelle (anche i dati di base creati dalle migrazioni), poi copia tutto da SQLite
        esegui("flush", "--noinput")

        self.stdout.write(self.style.MIGRATE_HEADING("4/5 Copia dei dati"))
        buffer = io.StringIO()
        call_command("dumpdata", "--natural-foreign", *sum([["--exclude", e] for e in ESCLUSI], []),
                     "--indent", "0", stdout=buffer)
        contenuto = buffer.getvalue()
        oggetti = contenuto.count('"model":')
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "dati.json"
            file.write_text(contenuto, encoding="utf-8")
            uscita = esegui("loaddata", str(file))
        m = re.search(r"Installed (\d+) object", uscita)
        copiati = int(m.group(1)) if m else -1
        if copiati != oggetti:
            raise CommandError(f"Copiati {copiati} elementi su {oggetti}: il file .env NON è stato cambiato.")
        self.stdout.write(f"  copiati {copiati} elementi")

        self._scrivi_env(o, password)
        self.stdout.write(self.style.SUCCESS(
            "\nFatto: il gestionale ora usa PostgreSQL.\n"
            "  - Chiudi il gestionale (Ctrl+C nel suo terminale) e riavvialo.\n"
            "  - db.sqlite3 resta come copia di sicurezza: tienilo qualche settimana, poi puoi cancellarlo.\n"
            "  - La password del database è stata creata a caso e salvata solo nel file .env."))

    def _scrivi_env(self, o, password):
        self.stdout.write(self.style.MIGRATE_HEADING("5/5 Aggiornamento del file .env"))
        aggiorna_env(Path(settings.BASE_DIR) / ".env", {
            "DB_ENGINE": "postgresql", "DB_NAME": o["database"], "DB_USER": o["utente"], "DB_PASSWORD": password,
            "DB_HOST": o["host"], "DB_PORT": str(o["porta"]),
        })
