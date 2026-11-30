"""Cancella TUTTI gli acquisti per ripartire da zero con la lettura di OneDrive.

Uso:  python manage.py azzera_acquisti            (mostra solo cosa verrebbe cancellato)
      python manage.py azzera_acquisti --conferma  (fa prima un backup, poi cancella)

Cancella: fatture ricevute, ordini a fornitori, documenti da controllare, il ricordo dei file OneDrive già letti,
commesse create in automatico dagli acquisti (senza vendite), fornitori creati in automatico e rimasti senza
documenti, abbinamenti dei codici fatti in automatico. I protocolli del registro acquisti ripartono da 1.
NON tocca: fatture emesse e vendite del sito, clienti, prodotti, abbinamenti confermati a mano, i file su OneDrive.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Cancella tutte le fatture ricevute e gli ordini a fornitori per rileggerli da zero"

    def add_arguments(self, parser):
        parser.add_argument("--conferma", action="store_true", help="Esegue davvero la cancellazione")
        parser.add_argument("--senza-backup", action="store_true", help="Non fare il backup prima (sconsigliato)")

    def handle(self, conferma, senza_backup, **opzioni):
        from anagrafiche.models import Fornitore
        from fatture.models import DocumentoDaConfermare, Fattura, Numeratore
        from ordini.models import AllegatoCommessa, OrdineCliente, OrdineFornitore
        from prodotti.models import CodiceFornitore
        from web.models import FileOneDrive, ImportazioneOneDrive, RegistroOperazioni

        passive = Fattura.objects.filter(direzione="passiva")
        attive_onedrive = Fattura.objects.filter(direzione="attiva", documento__startswith="od/")
        con_vendite = Fattura.objects.filter(direzione="attiva").exclude(documento__startswith="od/")
        commesse_auto = OrdineCliente.objects.filter(descrizione="Creata automaticamente dall'importazione documenti") \
            .exclude(pk__in=con_vendite.exclude(commessa=None).values("commessa_id")) \
            .exclude(righe_fattura__fattura__direzione="attiva")
        codici_auto = CodiceFornitore.objects.exclude(stato="confermato", metodo="confermato manualmente")
        conteggi = {
            "fatture ricevute": passive.count(),
            "fatture emesse lette per errore da OneDrive": attive_onedrive.count(),
            "ordini a fornitori": OrdineFornitore.objects.count(),
            "documenti da controllare": DocumentoDaConfermare.objects.count(),
            "file OneDrive già letti (verranno riletti)": FileOneDrive.objects.count(),
            "commesse create in automatico senza vendite": commesse_auto.count(),
            "abbinamenti codici automatici": codici_auto.count(),
        }
        for k, v in conteggi.items():
            self.stdout.write(f"  {k}: {v}")
        if not conferma:
            self.stdout.write(self.style.WARNING(
                "\nNiente è stato cancellato. Per procedere: python manage.py azzera_acquisti --conferma"))
            return

        if not senza_backup:
            from fatture.backup import esegui_backup
            try:
                self.stdout.write(f"Backup: {esegui_backup()}")
            except Exception as exc:
                raise CommandError(f"Backup non riuscito ({exc}): niente è stato cancellato. "
                                   "Se vuoi procedere lo stesso aggiungi --senza-backup")

        with transaction.atomic():
            attive_onedrive.delete()
            passive.delete()
            OrdineFornitore.objects.all().delete()
            DocumentoDaConfermare.objects.all().delete()
            AllegatoCommessa.objects.filter(file__startswith="od/").delete()
            FileOneDrive.objects.all().delete()
            codici_auto.delete()
            commesse_auto.delete()
            # fornitori nati da cartelle o documenti e rimasti senza nulla collegato
            tolti = 0
            for f in Fornitore.objects.filter(note__startswith="Creato automaticamente"):
                if not any(getattr(f, r.get_accessor_name()).exists()
                           for r in Fornitore._meta.related_objects if not r.one_to_one):
                    if f.parser_pdf:      # ANDA e AMGS restano (hanno il lettore dedicato)
                        continue
                    f.delete()
                    tolti += 1
            Numeratore.objects.filter(registro__in=["ACQ", "INT"]).update(ultimo=0)
            ImportazioneOneDrive.objects.exclude(stato__in=["in_corso", "richiesta_stop"]).update(stato="fermata")
            RegistroOperazioni.objects.create(utente="comando", azione="azzera acquisti",
                                              dettaglio=", ".join(f"{k} {v}" for k, v in conteggi.items())[:500])
        self.stdout.write(self.style.SUCCESS(
            f"Fatto. Tolti anche {tolti} fornitori creati in automatico. Ora apri \"Leggi da OneDrive\", "
            "scegli le cartelle e premi \"Leggi le cartelle scelte\"."))
