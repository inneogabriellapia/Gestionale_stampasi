from django.contrib import admin

from .models import AllegatoCommessa, OrdineCliente, OrdineFornitore, RigaOrdineCliente, RigaOrdineFornitore


class RigaOrdineClienteInline(admin.TabularInline):
    model = RigaOrdineCliente
    extra = 1
    autocomplete_fields = ["prodotto"]
    fields = ["prodotto", "descrizione", "quantita", "prezzo_unitario", "sconto_percentuale", "aliquota_iva", "importo"]
    readonly_fields = ["importo"]


class AllegatoInline(admin.TabularInline):
    model = AllegatoCommessa
    extra = 0
    fields = ["tipo", "file", "fornitore", "data", "approvato"]


@admin.register(OrdineCliente)
class OrdineClienteAdmin(admin.ModelAdmin):
    list_display = ["numero", "data", "cliente", "descrizione", "stato", "totale"]
    list_filter = ["stato", "data"]
    search_fields = ["numero", "cliente__denominazione", "descrizione", "riferimento_cliente"]
    autocomplete_fields = ["cliente", "ordine_origine"]
    date_hierarchy = "data"
    inlines = [RigaOrdineClienteInline, AllegatoInline]


class RigaOrdineFornitoreInline(admin.TabularInline):
    model = RigaOrdineFornitore
    extra = 1
    autocomplete_fields = ["prodotto", "categoria"]
    fields = ["codice_articolo", "descrizione", "quantita", "prezzo_unitario", "importo", "prodotto", "categoria", "accessoria", "stato_match"]


@admin.register(OrdineFornitore)
class OrdineFornitoreAdmin(admin.ModelAdmin):
    list_display = ["numero_fornitore", "data", "fornitore", "commessa", "stato", "totale"]
    list_filter = ["stato", "fornitore", "data"]
    search_fields = ["numero_fornitore", "commessa__numero"]
    autocomplete_fields = ["commessa"]
    date_hierarchy = "data"
    inlines = [RigaOrdineFornitoreInline]


@admin.register(AllegatoCommessa)
class AllegatoCommessaAdmin(admin.ModelAdmin):
    list_display = ["nome_originale", "commessa", "tipo", "fornitore", "data", "approvato"]
    list_filter = ["tipo", "approvato", "fornitore"]
    search_fields = ["nome_originale", "commessa__numero"]
    autocomplete_fields = ["commessa"]
