from django.contrib import admin

from .models import Azienda, Cliente, Fornitore

admin.site.site_header = "StampaSi – Gestionale"
admin.site.site_title = "Gestionale StampaSi"
admin.site.index_title = "Archivi"


@admin.register(Azienda)
class AziendaAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not Azienda.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display = ["denominazione", "partita_iva", "comune", "nazione", "codice_destinatario", "email", "attivo"]
    list_filter = ["nazione", "attivo"]
    search_fields = ["denominazione", "partita_iva", "codice_fiscale", "email"]


@admin.register(Fornitore)
class FornitoreAdmin(admin.ModelAdmin):
    list_display = ["denominazione", "partita_iva", "nazione", "parser_pdf", "tipo_integrazione", "giorni_pagamento", "attivo"]
    list_filter = ["nazione", "parser_pdf", "attivo"]
    search_fields = ["denominazione", "partita_iva", "alias_riconoscimento"]
    fieldsets = [
        (None, {"fields": ["denominazione", "partita_iva", "codice_fiscale", "nazione", "attivo"]}),
        ("Indirizzo e contatti", {"fields": ["indirizzo", "cap", "comune", "provincia", "email", "telefono"]}),
        ("Condizioni", {"fields": ["giorni_pagamento", "nostro_codice_cliente", "note"]}),
        ("Importazione documenti e IVA estera", {"fields": [
            "parser_pdf", "alias_riconoscimento", "tipo_integrazione", "timbro_x_mm", "timbro_y_mm"]}),
    ]
