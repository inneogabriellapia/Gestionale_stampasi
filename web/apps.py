from django.apps import AppConfig


class WebConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "web"

    def ready(self):
        from django.db.models.signals import post_save

        from anagrafiche.models import Fornitore

        def fornitore_creato(sender, instance, created, **kwargs):
            # i fornitori creati dal programma (non a mano) compaiono nell'avviso in cima alle pagine
            if kwargs.get("raw"):      # copia dei dati (loaddata, passaggio a PostgreSQL): niente avvisi nuovi
                return
            if created and (instance.note or "").startswith("Creato automaticamente"):
                from .models import segnala_fornitore_nuovo
                segnala_fornitore_nuovo(instance)

        post_save.connect(fornitore_creato, sender=Fornitore, dispatch_uid="avviso_fornitore_nuovo", weak=False)
