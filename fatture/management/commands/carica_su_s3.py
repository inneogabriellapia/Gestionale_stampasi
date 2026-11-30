from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from web.archivio_s3 import ArchivioS3, s3_configurato


class Command(BaseCommand):
    help = ("Copia nel bucket S3 i documenti già archiviati in una cartella locale "
            "(vecchia cartella 'media', 'archivio/documenti' o la cartella 'Documenti' di OneDrive)")

    def add_arguments(self, parser):
        parser.add_argument("cartelle", nargs="*", help="Cartelle da cui copiare (predefinite: media e archivio/documenti)")

    def handle(self, *args, **opts):
        if not s3_configurato():
            raise CommandError("Prima configurare S3_ENDPOINT, S3_ACCESS_KEY_ID e S3_SECRET_ACCESS_KEY nel file .env")
        cartelle = [Path(c) for c in opts["cartelle"]] or [Path(settings.BASE_DIR) / "media", Path(settings.MEDIA_ROOT)]
        archivio = ArchivioS3()
        copiati = saltati = 0
        for origine in cartelle:
            if not origine.is_dir():
                continue
            self.stdout.write(f"Da {origine}")
            for f in sorted(origine.rglob("*")):
                if not f.is_file():
                    continue
                nome = f.relative_to(origine).as_posix()
                if archivio.exists(nome):
                    saltati += 1
                    continue
                with f.open("rb") as contenuto:
                    archivio._save(nome, contenuto)
                copiati += 1
                if copiati % 25 == 0:
                    self.stdout.write(f"  {copiati} file copiati…")
        self.stdout.write(self.style.SUCCESS(f"{copiati} file copiati su S3, {saltati} già presenti."))
