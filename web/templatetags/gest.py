from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def euro(valore, decimali=2):
    """1234.5 -> '1.234,50'"""
    if valore is None or valore == "":
        return "–"
    try:
        v = Decimal(valore)
    except (InvalidOperation, TypeError, ValueError):
        return valore
    s = f"{v:,.{int(decimali)}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


@register.filter
def perc(valore):
    if valore is None:
        return "–"
    return f"{euro(valore, 1)}%"


@register.filter
def classe_margine(valore):
    if valore is None:
        return ""
    return "neg" if valore < 0 else "pos"


@register.simple_tag(takes_context=True)
def qs(context, **kwargs):
    """Ricostruisce la query string corrente cambiando alcuni parametri (per paginazione/filtri)."""
    params = context["request"].GET.copy()
    for k, v in kwargs.items():
        params[k] = v
    return params.urlencode()


@register.simple_tag(takes_context=True)
def campi_qs(context, *togli):
    """I parametri della pagina corrente (tranne quelli indicati) come coppie, per i campi nascosti di un modulo."""
    return [(k, v) for k, valori in context["request"].GET.lists() if k not in togli for v in valori]


@register.filter
def url_sito(codice):
    """Indirizzo del prodotto sul sito StampaSi a partire dal solo codice (per gli elenchi raggruppati)."""
    from urllib.parse import quote
    from django.urls import reverse
    if not codice:
        return ""
    return reverse("web:apri_sito") + "?codice=" + quote(codice)
