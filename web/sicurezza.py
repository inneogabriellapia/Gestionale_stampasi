"""
Misure di sicurezza:
- intestazioni HTTP restrittive (CSP: niente script esterni o in linea, niente incorporamento in altri siti)
- blocco temporaneo dopo troppi accessi sbagliati
- file caricati serviti solo agli utenti autenticati e senza possibilità di eseguire codice
- registro delle operazioni (chi ha fatto cosa, quando, da quale IP)
"""
import logging
import mimetypes
import re
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.utils.http import content_disposition_header
from django.views.decorators.clickjacking import xframe_options_sameorigin

log = logging.getLogger("stampasi")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; frame-src 'self'")


class IntestazioniSicurezzaMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        risposta = self.get_response(request)
        risposta.setdefault("Content-Security-Policy", CSP)
        risposta.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        if request.user.is_authenticated if hasattr(request, "user") else False:
            # le pagine con dati aziendali non vanno conservate nella cache del browser
            risposta.setdefault("Cache-Control", "no-store, private")
        return risposta


# ---------------------------------------------------------------- accesso con blocco

def _chiavi(request):
    from .middleware import ip_client

    ip = ip_client(request)
    utente = (request.POST.get("username") or "").strip().lower()[:150]
    return f"login-ip:{ip}", f"login-utente:{utente}"


class AccessoSicuro(auth_views.LoginView):
    template_name = "web/accedi.html"
    redirect_authenticated_user = True

    def _bloccato(self):
        massimo = settings.LOGIN_TENTATIVI_MAX
        return any((cache.get(k) or 0) >= massimo for k in _chiavi(self.request))

    def post(self, request, *args, **kwargs):
        if self._bloccato():
            messages.error(request, f"Troppi tentativi sbagliati: riprova tra {settings.LOGIN_BLOCCO_MINUTI} minuti.")
            return self.get(request, *args, **kwargs)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        durata = settings.LOGIN_BLOCCO_MINUTI * 60
        for k in _chiavi(self.request):
            cache.set(k, (cache.get(k) or 0) + 1, durata)
        log.warning("Accesso fallito per '%s' da %s", self.request.POST.get("username", "")[:50], _chiavi(self.request)[0][9:])
        return super().form_invalid(form)

    def form_valid(self, form):
        for k in _chiavi(self.request):
            cache.delete(k)
        risposta = super().form_valid(form)
        registra(self.request, "accesso", "")
        return risposta


# ---------------------------------------------------------------- documenti caricati

TIPI_IN_LINEA = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


@xframe_options_sameorigin
@login_required
def documento(request, path):
    """Mostra un documento archiviato (bucket S3 privato o cartella locale) solo agli utenti autenticati.
    PDF e immagini si aprono nel browser, tutto il resto viene scaricato (mai interpretato come pagina web)."""
    nome = path.replace("\\", "/")
    if ".." in nome.split("/") or nome.startswith("/"):
        raise Http404
    try:
        from .archivio_locale import leggi_documento
        dati = leggi_documento(nome)
    except (FileNotFoundError, OSError, ValueError) as exc:
        # spiegazione chiara invece della pagina 404 generica (es. file spostato o rinominato su OneDrive)
        from django.utils.html import escape
        from django.http import HttpResponseNotFound
        r = HttpResponseNotFound(
            "<!DOCTYPE html><html lang=it><meta charset=utf-8><body style='font-family:system-ui;padding:24px'>"
            "<h3>Documento non trovato</h3><p>" + escape(str(exc) or nome) + "</p><p>Se il file è su OneDrive: "
            "controlla che non sia stato spostato o rinominato e che OneDrive sia sincronizzato su questo computer. "
            "Poi rileggi la cartella da \"Leggi da OneDrive\".</p></body></html>")
        r["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"
        return r
    except Exception:
        log.exception("Documento non leggibile: %s", nome)
        raise Http404
    estensione = Path(nome).suffix.lower()
    tipo = TIPI_IN_LINEA.get(estensione)
    risposta = HttpResponse(dati, content_type=tipo or "application/octet-stream")
    risposta["Content-Disposition"] = content_disposition_header(as_attachment=tipo is None, filename=Path(nome).name)
    if tipo == "application/pdf":
        # il visualizzatore PDF del browser non funziona con regole più strette
        regole = "frame-ancestors 'self'"
    elif tipo:
        regole = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
    else:
        regole = "default-src 'none'; sandbox"
    risposta["Content-Security-Policy"] = regole
    risposta["Cache-Control"] = "no-store, private"
    return risposta


# ---------------------------------------------------------------- file caricati

FIRME = [
    (b"%PDF", "pdf"),
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"PK\x03\x04", "zip"),
]


def tipo_reale(dati: bytes, nome: str = ""):
    """Riconosce il tipo dal contenuto, non dall'estensione."""
    testa = dati[:16]
    for firma, tipo in FIRME:
        if testa.startswith(firma):
            return tipo
    inizio = dati[:4096].lstrip(b"\xef\xbb\xbf \r\n\t")
    if inizio.startswith(b"<") and b"FatturaElettronica" in dati[:20000]:
        return "xml"
    if nome.lower().endswith(".p7m") and b"FatturaElettronica" in dati:
        return "p7m"
    return "sconosciuto"


def nome_sicuro(nome: str, tipo: str):
    """Nome file pulito con l'estensione corrispondente al contenuto reale."""
    base = Path(nome.replace("\\", "/")).name
    base = re.sub(r"\.(pdf|xml|p7m|jpe?g|png|zip)$", "", base, flags=re.I)
    base = re.sub(r"[^\w\-. ()]+", "_", base).strip(" ._")[:120] or "documento"
    estensione = {"pdf": ".pdf", "jpg": ".jpg", "png": ".png", "xml": ".xml", "p7m": ".xml.p7m", "zip": ".zip"}.get(tipo, ".bin")
    return base + estensione


def troppo_grande(dati: bytes):
    return len(dati) > settings.MAX_MB_PER_FILE * 1024 * 1024


# ---------------------------------------------------------------- registro operazioni

def registra(request, azione, oggetto, dettaglio=""):
    from .middleware import ip_client
    from .models import RegistroOperazioni

    try:
        RegistroOperazioni.objects.create(
            utente=request.user.get_username() if request.user.is_authenticated else "",
            azione=azione[:30], oggetto=str(oggetto)[:200], dettaglio=str(dettaglio)[:500], ip=ip_client(request) or None)
    except Exception:  # il registro non deve mai bloccare il lavoro
        log.exception("Registro operazioni non scritto")


def tipo_media(nome):
    return mimetypes.guess_type(nome)[0] or "application/octet-stream"
