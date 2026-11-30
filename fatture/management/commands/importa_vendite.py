"""Importa le vendite del negozio online dai file XML esportati dal sito.

Uso:  python manage.py importa_vendite C:\\percorso\\FATTURE --anni 2025
      (la cartella può contenere fatture_AAAA.xml, note_credito_AAAA.xml o uno zip con questi file)
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Importa fatture e note di credito del negozio online (XML)"

    def add_arguments(self, parser):
        parser.add_argument("percorso", help="Cartella o file .xml/.zip")
        parser.add_argument("--anni", default="", help="Anni da importare, es. 2025 oppure 2024,2025 (vuoto = tutti)")

    def handle(self, percorso, anni, **opzioni):
        from web.importa_vendite import esegui
        from web.models import ImportazioneVendite

        p = Path(percorso)
        if not p.exists():
            raise CommandError(f"Non trovo {p}")
        elenco_anni = {int(a) for a in anni.replace(" ", "").split(",") if a.isdigit()}
        cartella = p if p.is_dir() else p.parent
        imp = ImportazioneVendite.objects.create(nome_file=p.name[:255], anni=anni, utente="comando")
        if p.is_file():
            import shutil, tempfile
            tmp = Path(tempfile.mkdtemp(prefix="vendite_"))
            shutil.copy(p, tmp / p.name)
            cartella = tmp
        self.stdout.write("Importazione in corso: può richiedere qualche minuto...")
        esegui(cartella, elenco_anni, imp, cancella_cartella=p.is_file())
        imp.refresh_from_db()
        self.stdout.write(imp.messaggi)
        self.stdout.write(self.style.SUCCESS(
            f"{imp.get_stato_display()}: {imp.fatture} fatture, {imp.note_credito} note di credito, "
            f"{imp.gia_presenti} già presenti, {imp.clienti_nuovi} clienti nuovi, {imp.prodotti_nuovi} prodotti nuovi, "
            f"imponibile netto € {imp.imponibile}"))
