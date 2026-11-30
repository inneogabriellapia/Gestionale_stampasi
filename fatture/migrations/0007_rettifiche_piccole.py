import re
from decimal import Decimal

from django.db import migrations

RE = re.compile(r"righe lette € (-?[\d.]+), imponibile € (-?[\d.]+): aggiunta una riga di rettifica")


def togli(apps, schema_editor):
    """Le fatture "da controllare" solo per una piccola riga di rettifica (fino al 25% dell'imponibile) escono
    da "Da controllare": l'imponibile è quello scritto sul documento."""
    Fattura = apps.get_model("fatture", "Fattura")
    for f in Fattura.objects.filter(da_verificare=True, motivo_verifica__contains="riga di rettifica"):
        resto = []
        for m in [x.strip() for x in f.motivo_verifica.split(";") if x.strip()]:
            r = RE.search(m)
            if r and abs(Decimal(r.group(1)) - Decimal(r.group(2))) <= abs(Decimal(r.group(2))) * Decimal("0.25"):
                continue
            resto.append(m)
        f.motivo_verifica = "; ".join(resto)
        f.da_verificare = bool(resto)
        f.save(update_fields=["motivo_verifica", "da_verificare"])


class Migration(migrations.Migration):
    dependencies = [("fatture", "0006_togli_azienda_da_controllare")]
    operations = [migrations.RunPython(togli, migrations.RunPython.noop)]
