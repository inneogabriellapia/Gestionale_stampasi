from django.core.management.base import BaseCommand

from anagrafiche.predefiniti import carica_dati_iniziali


class Command(BaseCommand):
    help = "Crea i dati iniziali: azienda StampaSi, fornitori ANDA/AMGS, categorie, prodotti di servizio e regole di matching"

    def handle(self, *args, **opts):
        n = carica_dati_iniziali()
        self.stdout.write(self.style.SUCCESS(f"Dati iniziali pronti ({n} nuove regole di matching)."))
