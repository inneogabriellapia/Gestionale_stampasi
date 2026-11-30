from django.core.management.base import BaseCommand, CommandError

from fatture.backup import esegui_backup


class Command(BaseCommand):
    help = "Backup del database nel bucket S3 di Supabase (tiene le ultime BACKUP_DA_TENERE copie)"

    def handle(self, *args, **opts):
        try:
            posizione = esegui_backup()
        except Exception as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(f"Backup creato: {posizione}"))
