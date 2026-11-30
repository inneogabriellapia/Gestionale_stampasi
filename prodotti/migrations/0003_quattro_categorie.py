"""Porta tutte le categorie alle quattro di StampaSi: Abbigliamento, Calendari, Gadget, Shopper.

Le categorie vecchie vengono convertite (prodotti, codici fornitore, regole e righe dei documenti
passano alla nuova categoria) e poi eliminate. I prodotti di servizio (avviamento, stampa,
trasporto, arrotondamenti) restano senza categoria: nei margini vengono ripartiti sugli articoli.
"""
from django.db import migrations

NUOVE = ["Abbigliamento", "Calendari", "Gadget", "Shopper"]
CONVERSIONE = {
    "lanyard e braccialetti": "Gadget", "scrittura": "Gadget", "tecnologia": "Gadget", "borracce e tazze": "Gadget",
    "ufficio e quaderni": "Gadget", "abbigliamento": "Abbigliamento", "calendari": "Calendari", "gadget": "Gadget",
    "shopper": "Shopper",
}
SERVIZI = {"lavorazioni e avviamenti", "trasporti", "altro"}


def _da_nome(nome):
    from prodotti.categorie import categoria_da_testo
    n = (nome or "").strip().lower()
    if n in CONVERSIONE:
        return CONVERSIONE[n]
    if n in SERVIZI:
        return None
    return categoria_da_testo(n) or "Gadget"


def avanti(apps, schema_editor):
    Categoria = apps.get_model("prodotti", "Categoria")
    Prodotto = apps.get_model("prodotti", "Prodotto")
    CodiceFornitore = apps.get_model("prodotti", "CodiceFornitore")
    RegolaMatching = apps.get_model("prodotti", "RegolaMatching")
    RigaFattura = apps.get_model("fatture", "RigaFattura")
    RigaOrdineFornitore = apps.get_model("ordini", "RigaOrdineFornitore")

    nuove = {}
    for nome in NUOVE:
        obj = Categoria.objects.filter(nome__iexact=nome).first()
        if obj is None:
            obj = Categoria.objects.create(nome=nome)
        elif obj.nome != nome or obj.padre_id:
            obj.nome, obj.padre_id = nome, None
            obj.save()
        nuove[nome] = obj
    id_nuove = {o.pk for o in nuove.values()}

    for vecchia in Categoria.objects.exclude(pk__in=id_nuove):
        destinazione = _da_nome(vecchia.nome)
        nuova = nuove[destinazione] if destinazione else None
        for Modello in (Prodotto, CodiceFornitore, RigaFattura, RigaOrdineFornitore):
            Modello.objects.filter(categoria=vecchia).update(categoria=nuova)
        if nuova is None:
            RegolaMatching.objects.filter(categoria=vecchia, prodotto__isnull=True).delete()
        RegolaMatching.objects.filter(categoria=vecchia).update(categoria=nuova)
    Categoria.objects.exclude(pk__in=id_nuove).update(padre=None)
    Categoria.objects.exclude(pk__in=id_nuove).delete()
    # i servizi non hanno categoria
    Prodotto.objects.exclude(tipo="merce").update(categoria=None)


class Migration(migrations.Migration):
    dependencies = [
        ("prodotti", "0002_prodotto_parole_chiave_alter_prodotto_codice_and_more"),
        ("fatture", "0002_documentodaconfermare_alter_fattura_fonte"),
        ("ordini", "0002_alter_allegatocommessa_tipo"),
    ]
    operations = [migrations.RunPython(avanti, migrations.RunPython.noop)]
