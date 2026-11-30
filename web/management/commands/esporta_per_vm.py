"""Esporta TUTTI i dati del gestionale in un solo file compresso, da portare sulla macchina virtuale.

    .venv\\Scripts\\python manage.py esporta_per_vm

Crea archivio\\dati_per_vm.json.gz (fatture, righe, clienti, fornitori, prodotti, matching, commesse, utenti,
letture OneDrive...). Sulla VM lo script installa_vm_linux.sh lo carica nel database nuovo.
Il file contiene dati dei clienti e le password (cifrate) degli utenti: non mandarlo per email e non metterlo
in cartelle condivise; cancellalo dopo il passaggio.
"""
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

ESCLUSI = ["contenttypes", "auth.permission", "admin.logentry", "sessions"]


class Command(BaseCommand):
    help = "Esporta tutti i dati in archivio/dati_per_vm.json.gz per il passaggio alla macchina virtuale"

    def add_arguments(self, parser):
        parser.add_argument("--file", default="")

    def handle(self, *args, **o):
        destinazione = Path(o["file"]) if o["file"] else Path(settings.CARTELLA_LOCALE) / "dati_per_vm.json.gz"
        destinazione.parent.mkdir(parents=True, exist_ok=True)
        self.stdout.write("Esportazione in corso (con molte fatture ci vuole qualche minuto)…")
        import gzip
        # scritto in UTF-8 (su Windows il predefinito non sa scrivere lettere come ń, ł, ő dei fornitori esteri)
        with gzip.open(destinazione, "wt", encoding="utf-8") as uscita:
            call_command("dumpdata", "--natural-foreign", "--natural-primary",
                         *sum([["--exclude", e] for e in ESCLUSI], []), stdout=uscita)
        mb = destinazione.stat().st_size / 1024 / 1024
        self.stdout.write(self.style.SUCCESS(f"\nFatto: {destinazione}  ({mb:.1f} MB)"))
        self.stdout.write("Portalo sulla macchina virtuale insieme allo zip del gestionale. Contiene dati dei "
                          "clienti: non mandarlo per email e cancellalo dopo il passaggio.")
