from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from web.archivio_s3 import s3_configurato
from web.onedrive import analizza, avvia, cartella_onedrive


class Command(BaseCommand):
    help = "Copia (temporanea) di tutte le cartelle di OneDrive nel bucket Supabase, sotto 'onedrive/'"

    def add_arguments(self, parser):
        parser.add_argument("cartella", nargs="?", help="Cartella OneDrive (predefinita: ONEDRIVE_DIR o quella di Windows)")
        parser.add_argument("--solo-analisi", action="store_true", help="Conta file e dimensioni senza copiare")

    def handle(self, *args, **o):
        cartella = Path(o["cartella"]) if o["cartella"] else cartella_onedrive()
        if not cartella or not cartella.is_dir():
            raise CommandError("Cartella OneDrive non trovata: indicala, es. copia_onedrive \"C:\\Users\\...\\OneDrive - Vivasi SRL\"")
        a = analizza(cartella)
        self.stdout.write(f"{cartella}\n  {a['file']} file, {a['byte'] / 1024 / 1024:.1f} MB, "
                          f"{a['n_troppo_grandi']} troppo grandi da copiare")
        if o["solo_analisi"]:
            return
        if not s3_configurato():
            raise CommandError("Prima configura lo storage S3 di Supabase nel file .env")
        copia = avvia(cartella, "terminale", in_background=False)
        self.stdout.write(self.style.SUCCESS(
            f"Fine: {copia.get_stato_display()} · copiati {copia.file_copiati}, già presenti {copia.file_saltati}, "
            f"errori {copia.file_errori}"))
        if copia.errori:
            self.stdout.write(copia.errori[-3000:])
