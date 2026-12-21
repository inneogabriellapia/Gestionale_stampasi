"""I valori del rebate già scritti a mano diventano la base da adesso: le fatture registrate da qui in poi si sommano."""
from django.db import migrations
from django.utils import timezone


def da_adesso(apps, schema_editor):
    AccordoRebate = apps.get_model("anagrafiche", "AccordoRebate")
    adesso = timezone.now()
    AccordoRebate.objects.filter(fatturato_manuale__isnull=False, fatturato_manuale_il__isnull=True).update(
        fatturato_manuale_il=adesso)
    AccordoRebate.objects.filter(previsione_manuale__isnull=False, previsione_manuale_il__isnull=True).update(
        previsione_manuale_il=adesso)


class Migration(migrations.Migration):
    dependencies = [("anagrafiche", "0009_manuale_poi_fatture")]
    operations = [migrations.RunPython(da_adesso, migrations.RunPython.noop)]
