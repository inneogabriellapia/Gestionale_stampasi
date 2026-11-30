from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from fatture.importers.servizio import importa_file


class Command(BaseCommand):
    help = "Importa fatture, conferme d'ordine e visual da una cartella o da un file .zip"

    def add_arguments(self, parser):
        parser.add_argument("percorsi", nargs="+", help="Cartelle, file PDF/XML/immagini o archivi .zip")
        parser.add_argument("--senza-commesse", action="store_true",
                            help="Non creare automaticamente le commesse mancanti")
        parser.add_argument("--dettaglio", action="store_true", help="Mostra l'esito di ogni file")

    def handle(self, *args, **opts):
        file_da_importare = []
        for p in map(Path, opts["percorsi"]):
            if p.is_dir():
                file_da_importare += sorted(f for f in p.rglob("*") if f.is_file() and not f.name.startswith("."))
            elif p.is_file():
                file_da_importare.append(p)
            else:
                raise CommandError(f"Percorso inesistente: {p}")
        conteggio = Counter()
        for f in file_da_importare:
            esito = importa_file(f.name, f.read_bytes(), crea_commesse=not opts["senza_commesse"])
            conteggio[esito.stato] += 1
            if opts["dettaglio"] or esito.stato == "errore" or esito.avvisi:
                stile = self.style.ERROR if esito.stato == "errore" else self.style.WARNING if esito.avvisi else str
                self.stdout.write(stile(f"[{esito.stato}] {f.name}: {esito.descrizione}"))
                for a in esito.avvisi:
                    self.stdout.write(f"      ! {a}")
        self.stdout.write(self.style.SUCCESS(
            "Risultato: " + ", ".join(f"{k} {v}" for k, v in sorted(conteggio.items()))))
