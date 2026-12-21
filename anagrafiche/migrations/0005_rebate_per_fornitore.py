"""Rebate: una scheda per fornitore (1/3: campi nuovi)."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("anagrafiche", "0004_condizioni_e_rebate")]

    operations = [
        migrations.AddField("scaglionerebate", "applicazione", models.CharField(
            choices=[("totale", "Sul totale"), ("scaglioni", "Per scaglioni"), ("crescita", "Sulla crescita"),
                     ("fisso", "Premio fisso")], default="totale", max_length=10)),
        migrations.AddField("scaglionerebate", "ordine", models.PositiveIntegerField(default=0)),
        migrations.AddField("accordorebate", "fatturato_manuale", models.DecimalField(
            "fatturato YTD scritto a mano", max_digits=14, decimal_places=2, null=True, blank=True)),
        migrations.AddField("accordorebate", "previsione_manuale", models.DecimalField(
            "previsione al 31/12 scritta a mano", max_digits=14, decimal_places=2, null=True, blank=True)),
        migrations.AddField("accordorebate", "anno_manuale", models.PositiveIntegerField(null=True, blank=True)),
    ]
