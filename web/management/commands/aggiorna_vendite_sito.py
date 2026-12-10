"""Legge subito le vendite nuove dall'esportazione del sito (VENDITE_SITO_URL) e dice com'è andata.

    .venv/bin/python manage.py aggiorna_vendite_sito          (sulla VM)
    .venv/bin/python manage.py aggiorna_vendite_sito --prova  (scarica soltanto: dice cosa risponde il sito)
"""
from django.core.management.base import BaseCommand

from web import vendite_automatiche as va


class Command(BaseCommand):
    help = "Scarica e importa le fatture nuove dal sito (VENDITE_SITO_URL nel file .env)"

    def add_arguments(self, parser):
        parser.add_argument("--prova", action="store_true", help="scarica senza importare")

    def handle(self, *args, **o):
        if not va.configurato():
            self.stderr.write("Manca VENDITE_SITO_URL nel file .env")
            return
        url = va.indirizzo()
        self.stdout.write(f"Indirizzo usato (anno e numero aggiornati da soli): {url}")
        if o["prova"]:
            try:
                dati = va.scarica(url)
            except RuntimeError as exc:
                self.stdout.write(self.style.ERROR(f"Non riuscito: {exc}"))
                return
            n = dati.count(b"<invoice>")
            self.stdout.write(self.style.SUCCESS(f"Il sito risponde: {n} fatture nel file ({len(dati) // 1024} KB)."))
            return
        self.stdout.write("Lettura in corso…")
        self.stdout.write(self.style.SUCCESS(va.aggiorna("comando")))
