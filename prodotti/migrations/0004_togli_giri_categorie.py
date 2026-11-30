from django.db import migrations


def togli_giri(apps, schema_editor):
    """Le categorie messe (per errore) sotto se stesse o sotto una loro sottocategoria tornano principali:
    quel giro faceva andare in errore le pagine che mostrano le categorie (es. Matching codici)."""
    Categoria = apps.get_model("prodotti", "Categoria")
    padre = dict(Categoria.objects.values_list("pk", "padre_id"))
    for pk in list(padre):
        visti, c = set(), pk
        while c is not None and c not in visti:
            visti.add(c)
            c = padre.get(c)
        if c is not None:            # c è dentro un giro: lo si spezza staccando c dal suo padre
            Categoria.objects.filter(pk=c).update(padre=None)
            padre[c] = None


class Migration(migrations.Migration):
    dependencies = [("prodotti", "0003_quattro_categorie")]
    operations = [migrations.RunPython(togli_giri, migrations.RunPython.noop)]
