"""Apre una per una le pagine del gestionale (solo lettura) e scrive quali danno errore e perché.

Uso:  python manage.py controlla_pagine
Non modifica dati: fa solo richieste di visualizzazione, come farebbe una persona aprendo le pagine.
"""
import time
import traceback
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.test import Client
from django.urls import reverse


def _riga_progetto(tb):
    """L'ultimo punto del NOSTRO codice in cui è nato l'errore (non quello delle librerie)."""
    base = str(Path(settings.BASE_DIR).resolve())
    ultima = None
    for fr in traceback.extract_tb(tb):
        if fr.filename.startswith(base) and ".venv" not in fr.filename and "site-packages" not in fr.filename:
            ultima = fr
    if ultima is None:
        return ""
    return f"{Path(ultima.filename).relative_to(base)}:{ultima.lineno} ({ultima.name})"


class Command(BaseCommand):
    help = "Controlla che le pagine del gestionale si aprano senza errori"

    def handle(self, *args, **opts):
        from fatture.models import Fattura
        from ordini.models import OrdineCliente
        from web.crud import SCHEDE

        utente = get_user_model().objects.filter(is_superuser=True, is_active=True).first()
        if utente is None:
            self.stderr.write("Nessun amministratore attivo: impossibile controllare le pagine.")
            return
        client = Client(raise_request_exception=True, HTTP_HOST="127.0.0.1")
        client.force_login(utente)

        pagine = [reverse(f"web:{n}") for n in (
            "cruscotto", "importa", "aiuto", "da_confermare", "fatture", "commesse", "matching", "margini", "rete",
            "importa_catalogo", "onedrive", "archivio", "importa_onedrive", "utenti", "utente_nuovo")]
        pagine += [reverse("web:cerca") + "?q=a", reverse("web:fatture") + "?direzione=passiva",
                   reverse("web:fatture") + "?direzione=attiva", reverse("web:matching") + "?stato=venduti",
                   reverse("web:matching") + "?stato=confermato", reverse("web:matching") + "?stato=proposto"]
        for vista in ("giorno", "settimana", "mese", "anno"):
            pagine.append(reverse("web:margini") + f"?vista={vista}")
        for chiave, scheda in SCHEDE.items():
            pagine.append(reverse("web:scheda_elenco", args=[chiave]))
            pagine.append(reverse("web:scheda_nuova", args=[chiave]))
            primo = scheda.modello.objects.order_by("-pk").first()
            if primo is not None:
                pagine.append(reverse("web:scheda_modifica", args=[chiave, primo.pk]))
        for f in Fattura.objects.order_by("-pk")[:3]:
            pagine.append(reverse("web:fattura", args=[f.pk]))
        c = OrdineCliente.objects.order_by("-pk").first()
        if c is not None:
            pagine.append(reverse("web:commessa", args=[c.pk]))

        errori = 0
        for url in pagine:
            inizio = time.monotonic()
            try:
                r = client.get(url)
                durata = time.monotonic() - inizio
                if r.status_code >= 500:
                    errori += 1
                    self.stdout.write(self.style.ERROR(f"ERRORE  {url}  (codice {r.status_code})"))
                else:
                    lenta = f"  LENTA {durata:.1f}s" if durata > 5 else ""
                    self.stdout.write(f"ok      {url}{lenta}")
            except Exception as exc:
                errori += 1
                self.stdout.write(self.style.ERROR(
                    f"ERRORE  {url}\n        {type(exc).__name__}: {str(exc)[:300]}\n"
                    f"        punto: {_riga_progetto(exc.__traceback__)}"))
        self.stdout.write("")
        if errori:
            self.stdout.write(self.style.ERROR(f"{errori} pagine con errore su {len(pagine)}."))
        else:
            self.stdout.write(self.style.SUCCESS(f"Tutte le {len(pagine)} pagine si aprono senza errori."))
