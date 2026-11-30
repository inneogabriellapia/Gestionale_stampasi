"""Controllo degli indirizzi IP dei computer che si collegano al gestionale."""
import ipaddress

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponseForbidden
from django.template.loader import render_to_string
from django.utils import timezone

CHIAVE_CACHE = "reti_consentite"


def ip_client(request):
    if settings.DIETRO_PROXY:
        inoltrato = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if inoltrato:
            return inoltrato.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def reti_consentite():
    """Lista di (rete, id_computer) da .env e dal database; vuota = nessuna restrizione."""
    reti = cache.get(CHIAVE_CACHE)
    if reti is None:
        from .models import ComputerAutorizzato

        reti = []
        for voce in settings.IP_CONSENTITI:
            try:
                reti.append((ipaddress.ip_network(voce, strict=False), None))
            except ValueError:
                pass
        for c in ComputerAutorizzato.objects.filter(attivo=True):
            try:
                reti.append((c.rete(), c.pk))
            except ValueError:
                pass
        cache.set(CHIAVE_CACHE, reti, 60)
    return reti


def svuota_cache():
    cache.delete(CHIAVE_CACHE)


def autorizzato(ip):
    """Restituisce (ammesso, id_computer)."""
    reti = reti_consentite()
    if not reti:
        return True, None
    try:
        indirizzo = ipaddress.ip_address(ip)
    except ValueError:
        return False, None
    if indirizzo.is_loopback:
        return True, None
    if isinstance(indirizzo, ipaddress.IPv6Address) and indirizzo.ipv4_mapped:
        indirizzo = indirizzo.ipv4_mapped
    for rete, pk in reti:
        if indirizzo.version == rete.version and indirizzo in rete:
            return True, pk
    return False, None


class ControlloIPMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ip = ip_client(request)
        request.ip_client = ip
        ammesso, pk = autorizzato(ip)
        self._registra(request, ip, ammesso, pk)
        if not ammesso:
            html = render_to_string("web/ip_non_autorizzato.html", {"ip": ip}, request=request)
            return HttpResponseForbidden(html)
        return self.get_response(request)

    @staticmethod
    def _registra(request, ip, ammesso, pk):
        # aggiorna al massimo una volta ogni 5 minuti per IP, per non appesantire il database
        if not ip or cache.get(f"accesso:{ip}:{ammesso}:{pk}"):
            return
        cache.set(f"accesso:{ip}:{ammesso}:{pk}", True, 300)
        from .models import AccessoRete, ComputerAutorizzato

        utente = request.user.get_username() if getattr(request, "user", None) and request.user.is_authenticated else ""
        voce, _ = AccessoRete.objects.get_or_create(ip=ip)
        voce.bloccato = not ammesso
        if utente:
            voce.utente = utente
        voce.save()
        if pk:
            ComputerAutorizzato.objects.filter(pk=pk).update(ultimo_accesso=timezone.now(), ultimo_ip=ip)


def contesto_rete(request):
    """Rende disponibili nelle pagine l'IP di chi è collegato e gli indirizzi del server."""
    from config.settings import indirizzi_locali

    return {"ip_client": getattr(request, "ip_client", ""), "indirizzi_server": indirizzi_locali(),
            "porta_server": request.get_port()}
