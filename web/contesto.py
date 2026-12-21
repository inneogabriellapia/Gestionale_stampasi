"""Dati comuni a tutte le pagine: voce di menu attiva e contatori delle cose da fare."""
from datetime import date

SEZIONE_PER_VISTA = {
    "cruscotto": "cruscotto", "importa": "importa", "da_confermare": "controllo", "conferma_documento": "controllo",
    "fascicolo": "timbrate", "commesse": "commesse", "commessa": "commesse", "margini": "margini",
    "matching": "matching", "rete": "rete", "utenti": "utenti", "utente": "utenti", "utente_nuovo": "utenti",
    "cerca": "cerca", "fattura": "ricevute", "onedrive": "onedrive", "archivio": "archivio", "importa_onedrive": "importa_onedrive", "importa_vendite": "importa_vendite",
    "importa_catalogo": "prodotti", "aiuto": "aiuto", "rebate": "rebate", "rebate_nuovo": "rebate", "rebate_fornitore": "rebate", "importa_rebate": "rebate",
    "trasporti": "trasporti",
}
SEZIONE_PER_SCHEDA = {"computer": "rete"}


def globale(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}
    from fatture.models import DocumentoDaConfermare, Fattura
    from prodotti.models import CodiceFornitore

    rm = request.resolver_match
    nome = rm.url_name if rm else ""
    sezione = SEZIONE_PER_VISTA.get(nome, "")
    if nome == "fatture":
        sezione = "emesse" if request.GET.get("direzione") == "attiva" else "ricevute"
    elif nome and nome.startswith("scheda") and rm.kwargs.get("chiave"):
        chiave = rm.kwargs["chiave"]
        sezione = SEZIONE_PER_SCHEDA.get(chiave, chiave)
    from django.conf import settings


    from .aiuto import PAGINE

    return {
        "sezione": sezione,
        "aiuto": PAGINE.get(sezione),
        "ha_archivio": _ha_archivio(request),
        "modo_locale": _modo_locale(),
        # "Leggi da OneDrive" sempre nel menu (anche prima del collegamento, che si fa da quella pagina)
        "leggi_onedrive": request.user.is_authenticated and request.user.is_staff
        and settings.ARCHIVIO_ONEDRIVE != "s3",
        "avvisi": _avvisi(),
        "versione": settings.VERSIONE_GESTIONALE,
        "onedrive_attivo": settings.ONEDRIVE_COPIA_S3,
        "n_da_controllare": _n_da_controllare(DocumentoDaConfermare, Fattura),
        "n_codici": CodiceFornitore.objects.exclude(stato="confermato").count(),
        "n_scadute": Fattura.objects.filter(direzione="passiva", data_scadenza__lt=date.today())
        .exclude(stato_pagamento="pagata").count(),
    }


def _modo_locale():
    from django.conf import settings
    if settings.ARCHIVIO_ONEDRIVE == "s3":
        return False
    from .archivio_locale import radice
    return radice() is not None


def _ha_archivio(request):
    from django.conf import settings

    from .models import CopiaOneDrive
    if settings.ARCHIVIO_ONEDRIVE != "s3":
        from .archivio_locale import radice
        if radice() is not None:
            return request.user.is_staff
    return CopiaOneDrive.objects.exists()


def _n_da_controllare(DocumentoDaConfermare, Fattura):
    from ordini.models import OrdineCliente, OrdineFornitore
    return (DocumentoDaConfermare.objects.filter(stato="aperto").count()
            + Fattura.objects.filter(da_verificare=True).count()
            + OrdineCliente.objects.filter(da_verificare=True).count()
            + OrdineFornitore.objects.filter(da_verificare=True).count())


def _avvisi():
    from .models import Avviso
    return list(Avviso.objects.filter(chiuso=False)[:3])
