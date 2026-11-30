from django.contrib import admin, messages

from .middleware import svuota_cache
from .models import AccessoRete, ComputerAutorizzato


@admin.register(ComputerAutorizzato)
class ComputerAutorizzatoAdmin(admin.ModelAdmin):
    list_display = ["nome", "indirizzo", "attivo", "ultimo_accesso", "ultimo_ip", "note"]
    list_editable = ["attivo"]
    search_fields = ["nome", "indirizzo"]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        svuota_cache()
        if not ComputerAutorizzato.objects.exclude(pk=obj.pk).filter(attivo=True).exists() and obj.attivo:
            messages.warning(request, "Da ora il gestionale è accessibile solo dai computer in questo elenco "
                                      "(e dal computer server). Aggiungi anche il tuo se lavori da un altro PC.")

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        svuota_cache()

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        svuota_cache()

    def changelist_view(self, request, extra_context=None):
        svuota_cache()
        extra = {"title": f"Computer autorizzati – il tuo IP attuale è {getattr(request, 'ip_client', '?')}"}
        extra.update(extra_context or {})
        return super().changelist_view(request, extra)

    def get_changeform_initial_data(self, request):
        iniziali = super().get_changeform_initial_data(request)
        iniziali.setdefault("indirizzo", getattr(request, "ip_client", ""))
        return iniziali


@admin.register(AccessoRete)
class AccessoReteAdmin(admin.ModelAdmin):
    list_display = ["ip", "utente", "primo_accesso", "ultimo_accesso", "bloccato"]
    list_filter = ["bloccato"]
    readonly_fields = ["ip", "utente", "primo_accesso", "ultimo_accesso", "bloccato"]
    actions = ["autorizza"]

    def has_add_permission(self, request):
        return False

    @admin.action(description="Autorizza i computer selezionati")
    def autorizza(self, request, queryset):
        n = 0
        for a in queryset:
            _, nuovo = ComputerAutorizzato.objects.get_or_create(
                indirizzo=a.ip, defaults={"nome": f"PC {a.utente or a.ip}"})
            n += nuovo
        svuota_cache()
        self.message_user(request, f"{n} computer aggiunti agli autorizzati", messages.SUCCESS)


# L'amministrazione tecnica di Django è riservata agli amministratori: il lavoro quotidiano
# si fa tutto dalle pagine del gestionale.
admin.site.has_permission = lambda request: request.user.is_active and request.user.is_superuser
