import uuid

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from web.archivio_s3 import client, s3_configurato


class Command(BaseCommand):
    help = "Controlla il collegamento al database e allo storage S3 (Supabase)"

    def handle(self, *args, **opts):
        from config import settings as file_impostazioni
        doppie = sorted(set(getattr(file_impostazioni, "ENV_DOPPIE", [])))
        if doppie:
            self.stdout.write(self.style.ERROR(
                f"Nel file .env ci sono righe doppie per {', '.join(doppie)}: vale solo la PRIMA. Cancella le altre."))
        db = settings.DATABASES["default"]
        try:
            connection.ensure_connection()
            self.stdout.write(self.style.SUCCESS(f"Database OK: {connection.vendor} {db.get('NAME')}"))
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"Database NON raggiungibile: {exc}"))
            if "autenticazione" in str(exc) or "authentication" in str(exc):
                self.stdout.write(self.style.WARNING(
                    "La password del database nel file .env non è quella di PostgreSQL (o l'utente non esiste). "
                    "Per rifare utente e password:  .venv\\Scripts\\python manage.py passa_a_postgres --solo-accesso"))

        if not s3_configurato():
            self.stdout.write(self.style.WARNING(
                f"Storage S3 non configurato: i documenti vanno nella cartella locale {settings.MEDIA_ROOT}"))
        else:
            prova = f"{settings.S3_PREFISSO_DOCUMENTI}/.prova-{uuid.uuid4().hex}.txt"
            try:
                c = client()
                c.carica(prova, b"prova", "text/plain")
                letto = c.scarica(prova)
                c.elimina(prova)
                if letto != b"prova":
                    raise RuntimeError("il file letto non corrisponde")
                n = len(c.elenco(f"{settings.S3_PREFISSO_DOCUMENTI}/", massimo=1000))
                self.stdout.write(self.style.SUCCESS(
                    f"Storage S3 OK: bucket '{settings.S3_BUCKET}' (scrittura, lettura ed eliminazione riuscite; "
                    f"{n}{'+' if n >= 1000 else ''} documenti)"))
            except Exception as exc:
                self.stdout.write(self.style.ERROR(f"Storage S3 NON raggiungibile: {exc}"))
        self.stdout.write(f"DEBUG={'acceso (solo per prove!)' if settings.DEBUG else 'spento'}")
