from django.db import migrations


def crea_avviso(apps, schema_editor):
    """I fornitori creati dal programma prima dell'avviso compaiono comunque nel messaggio in cima alle pagine."""
    Fornitore = apps.get_model("anagrafiche", "Fornitore")
    Avviso = apps.get_model("web", "Avviso")
    nomi = list(Fornitore.objects.filter(note__startswith="Creato automaticamente")
                .order_by("pk").values_list("denominazione", flat=True))
    if not nomi:
        return
    avviso = Avviso.objects.filter(tipo="fornitori_nuovi", chiuso=False).first()
    if avviso is None:
        try:
            from django.urls import reverse
            link = reverse("web:scheda_elenco", args=["fornitori"]) + "?nuovi=1"
        except Exception:
            link = "/anagrafiche/fornitori/?nuovi=1"
        avviso = Avviso(tipo="fornitori_nuovi", link=link)
    tutti = list(dict.fromkeys(list(avviso.elenco or []) + nomi))
    avviso.elenco = tutti[-200:]
    avviso.quanti = len(tutti)
    elenco = ", ".join(tutti[:8]) + (f" e altri {len(tutti) - 8}" if len(tutti) > 8 else "")
    avviso.testo = (f"Ho aggiunto {len(tutti)} fornitor{'e nuovo' if len(tutti) == 1 else 'i nuovi'}: {elenco}. "
                    "Controlla nome e partita IVA.")[:1000]
    avviso.save()


class Migration(migrations.Migration):
    dependencies = [
        ("web", "0007_avvisi"),
        ("anagrafiche", "0003_cliente_codice_sito"),
    ]
    operations = [migrations.RunPython(crea_avviso, migrations.RunPython.noop)]
