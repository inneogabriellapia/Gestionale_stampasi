from django.contrib import admin

from .models import Fattura, Numeratore, RigaFattura


class RigaFatturaInline(admin.TabularInline):
    model = RigaFattura
    extra = 1
    autocomplete_fields = ["prodotto", "categoria", "commessa"]
    fields = ["numero_riga", "codice_articolo", "descrizione", "quantita", "unita_misura", "prezzo_unitario",
              "sconto_percentuale", "imponibile", "aliquota_iva", "natura", "prodotto", "categoria", "commessa", "accessoria"]


@admin.register(Fattura)
class FatturaAdmin(admin.ModelAdmin):
    list_display = ["numero", "data", "direzione", "tipo_documento", "controparte", "imponibile", "totale",
                    "data_scadenza", "stato_pagamento", "protocollo"]
    list_filter = ["direzione", "tipo_documento", "stato_pagamento", "reverse_charge", "fornitore", "fonte"]
    search_fields = ["numero", "cliente__denominazione", "fornitore__denominazione", "riferimento_esterno", "commessa__numero"]
    date_hierarchy = "data"
    autocomplete_fields = ["cliente", "fornitore", "commessa", "fattura_collegata"]
    readonly_fields = ["numero_progressivo", "imponibile", "imposta", "totale", "iva_integrazione", "creato_il", "hash_documento"]
    inlines = [RigaFatturaInline]
    fieldsets = [
        (None, {"fields": ["direzione", "tipo_documento", ("cliente", "fornitore"), ("sezionale", "numero_progressivo", "numero"),
                           ("data", "data_registrazione"), ("protocollo", "protocollo_integrazione"), "commessa",
                           "fattura_collegata", "riferimento_esterno"]}),
        ("Importi", {"fields": [("imponibile", "imposta", "totale"), ("reverse_charge", "aliquota_integrazione", "iva_integrazione")]}),
        ("Pagamento", {"fields": [("data_scadenza", "modalita_pagamento"), ("stato_pagamento", "importo_pagato", "data_pagamento")]}),
        ("Documento", {"fields": ["documento", "documento_timbrato", "fonte", "note", "creato_il", "hash_documento"]}),
    ]

    def has_add_permission(self, request):
        # le fatture entrano solo dai documenti (PDF/XML): non si creano a mano
        return False

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.ricalcola_totali()


@admin.register(Numeratore)
class NumeratoreAdmin(admin.ModelAdmin):
    list_display = ["registro", "sezionale", "anno", "ultimo"]
