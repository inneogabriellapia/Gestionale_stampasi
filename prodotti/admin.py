from django.contrib import admin, messages

from . import matching
from .models import Categoria, CodiceFornitore, Prodotto, RegolaMatching


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ["__str__", "padre"]
    search_fields = ["nome"]


class CodiceFornitoreInline(admin.TabularInline):
    model = CodiceFornitore
    fk_name = "prodotto"
    extra = 0
    fields = ["fornitore", "codice_fornitore", "descrizione_fornitore", "stato", "ultimo_prezzo"]
    readonly_fields = ["ultimo_prezzo"]


@admin.register(Prodotto)
class ProdottoAdmin(admin.ModelAdmin):
    list_display = ["codice", "descrizione", "categoria", "tipo", "prezzo_vendita", "costo_standard", "gestito_a_magazzino", "attivo"]
    list_filter = ["tipo", "categoria", "attivo", "gestito_a_magazzino"]
    search_fields = ["codice", "descrizione", "codici_fornitore__codice_fornitore"]
    list_editable = ["categoria", "prezzo_vendita"]
    inlines = [CodiceFornitoreInline]


@admin.register(CodiceFornitore)
class CodiceFornitoreAdmin(admin.ModelAdmin):
    list_display = ["fornitore", "codice_fornitore", "descrizione_fornitore", "prodotto", "categoria", "stato", "punteggio", "metodo", "ultimo_prezzo"]
    list_filter = ["stato", "fornitore"]
    search_fields = ["codice_fornitore", "descrizione_fornitore", "prodotto__codice"]
    autocomplete_fields = ["prodotto", "categoria"]
    actions = ["conferma", "ricalcola"]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.stato == "confermato":
            matching.propaga_codice(obj)

    @admin.action(description="Conferma l'abbinamento proposto")
    def conferma(self, request, queryset):
        n = 0
        for cf in queryset.exclude(prodotto__isnull=True, categoria__isnull=True):
            matching.conferma_codice(cf, cf.prodotto, cf.categoria)
            n += 1
        self.message_user(request, f"{n} codici confermati", messages.SUCCESS)

    @admin.action(description="Ricalcola il matching automatico")
    def ricalcola(self, request, queryset):
        for cf in queryset.exclude(stato="confermato"):
            matching.abbina(cf.fornitore, cf.codice_fornitore, cf.descrizione_fornitore)
            matching.propaga_codice(CodiceFornitore.objects.get(pk=cf.pk))
        self.message_user(request, "Matching ricalcolato", messages.SUCCESS)


@admin.register(RegolaMatching)
class RegolaMatchingAdmin(admin.ModelAdmin):
    list_display = ["priorita", "fornitore", "campo", "espressione", "prodotto", "categoria", "attiva"]
    list_editable = ["attiva"]
    list_filter = ["fornitore", "campo", "attiva"]
    autocomplete_fields = ["prodotto", "categoria"]
