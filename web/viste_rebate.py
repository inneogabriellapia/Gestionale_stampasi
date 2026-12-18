"""Pagine Rebate (premi dei fornitori) e importazione delle condizioni dei fornitori da Excel."""
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from anagrafiche import rebate as servizio
from anagrafiche.models import AccordoRebate

from .sicurezza import registra


def _solo_responsabili(request):
    if not request.user.is_staff:
        raise PermissionDenied


@login_required
def rebate(request):
    """Per ogni accordo: fatturato dell'anno, livello raggiunto, premio, quanto manca al livello successivo."""
    _solo_responsabili(request)
    from .models import Impostazione
    if request.method == "POST" and request.POST.get("azione") == "vicino":
        v = request.POST.get("vicino", "").strip()
        if v.isdigit() and 1 <= int(v) <= 99:
            Impostazione.scrivi("rebate_vicino", v)
            messages.success(request, f"Avviso nel Cruscotto da quando si arriva al {v}% della soglia successiva.")
        else:
            messages.error(request, "Scrivi una percentuale tra 1 e 99.")
        return redirect("web:rebate")
    oggi = date.today()
    anni = sorted(set(AccordoRebate.objects.values_list("anno", flat=True)) | {oggi.year}, reverse=True)
    anno = int(request.GET["anno"]) if request.GET.get("anno", "").isdigit() else oggi.year
    elenco = sorted(servizio.stati(anno, oggi), key=lambda s: (not s.vicino, s.prossimo is None, -s.avanzamento))
    return render(request, "web/rebate.html", {
        "stati": elenco, "anno": anno, "anni": anni, "vicino_da": servizio.soglia_vicino(),
        "tot_maturato": sum((s.premio_maturato for s in elenco), 0),
        "tot_fatturato": sum((s.fatturato for s in elenco), 0),
        "n_vicini": sum(1 for s in elenco if s.vicino),
        "senza_fornitore": [s for s in elenco if not s.fornitori],
    })


@login_required
def importa_condizioni(request):
    """Carica i file Excel dei rebate e delle condizioni di trasporto."""
    _solo_responsabili(request)
    esito, tipo = None, request.POST.get("tipo", "")
    if request.method == "POST" and request.FILES.get("file"):
        f = request.FILES["file"]
        if f.size > 10 * 1024 * 1024 or not f.name.lower().endswith((".xlsx", ".xlsm")):
            messages.error(request, "Carica un file Excel (.xlsx) fino a 10 MB.")
        else:
            try:
                if tipo == "rebate":
                    anno = request.POST.get("anno", "")
                    esito = servizio.importa_rebate(f.name, f.read(), int(anno) if anno.isdigit() else None)
                    registra(request, "rebate importati", f.name,
                             f"{esito['creati']} nuovi, {esito['aggiornati']} aggiornati, anno {esito['anno']}")
                else:
                    tipo = "condizioni"
                    esito = servizio.importa_condizioni(f.name, f.read(), bool(request.POST.get("crea_mancanti")))
                    registra(request, "condizioni fornitori", f.name,
                             f"{esito['aggiornati']} fornitori aggiornati, {esito['creati']} creati")
            except Exception as exc:
                messages.error(request, f"File non leggibile: {exc if isinstance(exc, ValueError) else type(exc).__name__}")
    return render(request, "web/importa_condizioni.html", {"esito": esito, "tipo": tipo, "anno": date.today().year})


def avvisi_rebate(utente):
    """Accordi vicini alla soglia successiva, per il Cruscotto (solo responsabili e amministratori)."""
    if not utente.is_staff:
        return []
    try:
        return [s for s in servizio.stati() if s.vicino]
    except Exception:                       # il Cruscotto non deve mai fermarsi per i rebate
        import logging
        logging.getLogger(__name__).exception("Calcolo rebate per il Cruscotto non riuscito")
        return []
