from django.core.management.base import BaseCommand

from config.settings import indirizzi_locali


class Command(BaseCommand):
    help = "Mostra gli indirizzi con cui gli altri computer dell'ufficio possono aprire il gestionale"

    def add_arguments(self, parser):
        parser.add_argument("--porta", default="8000")

    def handle(self, *args, **opts):
        ips = indirizzi_locali()
        self.stdout.write("")
        self.stdout.write("=" * 62)
        self.stdout.write(f"  Su questo computer:      http://127.0.0.1:{opts['porta']}/")
        if ips:
            for ip in ips:
                self.stdout.write(self.style.SUCCESS(f"  Dagli altri computer:    http://{ip}:{opts['porta']}/"))
        else:
            self.stdout.write(self.style.WARNING("  Nessuna rete trovata: gli altri PC non possono collegarsi."))
        self.stdout.write("=" * 62)
        self.stdout.write("")
