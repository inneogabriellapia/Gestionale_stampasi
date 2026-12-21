"""Rebate: una scheda per fornitore (3/3: tolti anno e calcolo dell'accordo, ora ogni riga ha la sua applicazione)."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("anagrafiche", "0006_rebate_unisci_accordi")]

    operations = [
        migrations.RemoveConstraint("accordorebate", "rebate_nome_anno_unico"),
        migrations.RemoveField("accordorebate", "anno"),
        migrations.RemoveField("accordorebate", "calcolo"),
        migrations.RemoveField("accordorebate", "applicazione"),
        migrations.RemoveField("accordorebate", "fatturato_base"),
        migrations.RemoveField("accordorebate", "rettifica"),
        migrations.RemoveField("scaglionerebate", "premio"),
        migrations.RemoveField("scaglionerebate", "note"),
        migrations.AlterField("accordorebate", "nome", models.CharField(
            "fornitore", max_length=150, unique=True, help_text="Es. PF Concept")),
        migrations.AlterModelOptions("accordorebate", {"ordering": ["nome"], "verbose_name": "rebate",
                                                       "verbose_name_plural": "rebate"}),
        migrations.AlterModelOptions("scaglionerebate", {"ordering": ["accordo", "ordine", "soglia"],
                                                         "verbose_name": "soglia", "verbose_name_plural": "soglie"}),
        migrations.AlterField("scaglionerebate", "soglia", models.DecimalField(
            "da (€)", max_digits=14, decimal_places=2, default=0)),
        migrations.AlterField("scaglionerebate", "soglia_fino", models.DecimalField(
            "a (€)", max_digits=14, decimal_places=2, null=True, blank=True)),
    ]
