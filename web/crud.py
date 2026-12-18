"""
Schede di archivio dentro l'interfaccia (stesso stile, menu laterale sempre visibile):
elenco con ricerca + scheda di modifica con eventuali righe.

Per aggiungere un archivio basta una voce in SCHEDE.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable, Optional

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import models, transaction
from django.db.models import ProtectedError, Q
from django.forms import inlineformset_factory, modelform_factory
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from anagrafiche.models import AccordoRebate, Azienda, Cliente, Fornitore, ScaglioneRebate
from fatture.models import Fattura, RigaFattura
from ordini.models import OrdineCliente, OrdineFornitore, RigaOrdineCliente, RigaOrdineFornitore
from prodotti.models import Categoria, CodiceFornitore, Prodotto, RegolaMatching

from .sicurezza import registra
from .models import ComputerAutorizzato, RegistroOperazioni


def _widget(f, **kw):
    """Widget leggeri e coerenti: date native del browser, testi brevi, decimali con la virgola."""
    if isinstance(f, models.DateField):
        return forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    if isinstance(f, models.TextField):
        return forms.Textarea(attrs={"rows": 3})
    return None


class CodiceField(forms.ModelChoiceField):
    """Campo di testo al posto della tendina per tabelle grandi (migliaia di clienti, prodotti, commesse):
    si scrive il codice (prodotto, commessa) o, per i clienti, la partita IVA, il nome esatto o il numero interno."""

    def __init__(self, *args, campo_codice="codice", **kw):
        self.campo_codice = campo_codice
        kw["widget"] = forms.TextInput(attrs={"autocomplete": "off", "placeholder": {
            "codice": "codice prodotto, es. SHC099", "numero": "numero commessa",
            "cliente": "P.IVA, nome esatto o n. cliente"}.get(campo_codice, "")})
        super().__init__(*args, **kw)

    def prepare_value(self, value):
        if hasattr(value, "pk"):
            obj = value
        elif value in (None, ""):
            return ""
        else:
            obj = self.queryset.filter(pk=value).first() if str(value).isdigit() else None
            if obj is None:
                return value
        if self.campo_codice == "cliente":
            return f"{obj.pk} · {obj.denominazione}"
        return getattr(obj, self.campo_codice)

    def to_python(self, value):
        value = (value or "").strip()
        if not value:
            return None
        qs = self.queryset
        if self.campo_codice == "cliente":
            numero = value.split("·")[0].strip()
            obj = (qs.filter(pk=numero).first() if numero.isdigit() and "·" in value else None) \
                or qs.filter(partita_iva=value).first() or qs.filter(codice_sito=value).first() \
                or qs.filter(denominazione__iexact=value).first()
        else:
            obj = qs.filter(**{f"{self.campo_codice}__iexact": value}).first()
        if obj is None:
            raise forms.ValidationError(f"\"{value}\" non trovato.")
        return obj


CAMPI_CODICE = {"prodotti.prodotto": "codice", "ordini.ordinecliente": "numero", "anagrafiche.cliente": "cliente"}


def _formfield(f, **kw):
    if isinstance(f, models.ForeignKey) and f.related_model._meta.label_lower in CAMPI_CODICE:
        return CodiceField(queryset=f.related_model.objects.all(), required=not f.blank, label=f.verbose_name.capitalize(),
                           campo_codice=CAMPI_CODICE[f.related_model._meta.label_lower], help_text=f.help_text)
    w = _widget(f)
    if w is not None:
        kw["widget"] = w
    if isinstance(f, models.DecimalField):
        # importi con la virgola (1.234,56): campo di testo con tastiera numerica sui telefoni
        kw["localize"] = True
    campo = f.formfield(**kw)
    if isinstance(f, models.DecimalField) and campo is not None:
        campo.widget.attrs.setdefault("inputmode", "decimal")
    return campo


@dataclass
class Riga:
    modello: type
    campi: list
    fk: Optional[str] = None
    extra: int = 1
    titolo: str = "Righe"


@dataclass
class Scheda:
    chiave: str
    modello: type
    titolo: str
    campi: list
    colonne: list
    ricerca: list
    righe: Optional[Riga] = None
    solo_staff: bool = False
    si_crea: bool = True
    si_elimina: bool = True
    filtri_get: dict = field(default_factory=dict)       # parametro GET -> campo (es. direzione)
    dopo_salvataggio: Optional[Callable] = None
    dettaglio: Optional[Callable] = None                  # url della pagina di dettaglio, se esiste
    iniziali: Optional[Callable] = None
    spiegazione: str = ""                                  # testo in cima all'elenco

    @property
    def plurale(self):
        return self.modello._meta.verbose_name_plural.capitalize()


# ---------------------------------------------------------------- funzioni dopo il salvataggio

def _dopo_fattura(request, obj, formset):
    obj.ricalcola_totali()


def _dopo_commessa(request, obj, formset):
    pass


def _dopo_computer(request, obj, formset):
    from .middleware import svuota_cache
    svuota_cache()


def _dopo_codice(request, obj, formset):
    """Dopo aver salvato un prodotto: propaga i codici collegati a mano e rifà il matching automatico."""
    from prodotti.matching import propaga_codice, ricalcola_tutti
    for cf in obj.codici_fornitore.filter(stato="confermato"):
        if not cf.metodo:
            cf.metodo = "collegato dalla scheda prodotto"
            cf.save(update_fields=["metodo"])
        propaga_codice(cf)
    n = ricalcola_tutti()
    if n:
        messages.info(request, f"Matching automatico: {n} codici dei fornitori collegati o aggiornati.")


def _iniziali_commessa(request):
    from fatture.importers.servizio import prossimo_numero_commessa
    from datetime import date
    return {"numero": prossimo_numero_commessa(), "data": date.today(), "stato": "confermato"}


def _iniziali_computer(request):
    return {"indirizzo": getattr(request, "ip_client", ""), "nome": f"PC {request.user.get_username()}"}


SCHEDE = {s.chiave: s for s in [
    Scheda("clienti", Cliente, "cliente",
           ["denominazione", "partita_iva", "codice_fiscale", "nazione", "indirizzo", "cap", "comune", "provincia",
            "email", "telefono", "pec", "codice_destinatario", "giorni_pagamento", "alias_riconoscimento", "note", "attivo"],
           ["denominazione", "partita_iva", "comune", "email", "attivo"], ["denominazione", "partita_iva", "email"]),
    Scheda("fornitori", Fornitore, "fornitore",
           ["denominazione", "partita_iva", "codice_fiscale", "nazione", "indirizzo", "cap", "comune", "provincia",
            "email", "telefono", "giorni_pagamento", "nostro_codice_cliente", "trasporto_costo", "trasporto_costo_2",
            "porto_franco", "sconti_concordati", "condizioni_note", "condizioni_trattativa", "alias_riconoscimento",
            "parser_pdf", "tipo_integrazione", "timbro_x_mm", "timbro_y_mm", "note", "attivo"],
           ["denominazione", "partita_iva", "nazione", "giorni_pagamento", "attivo"], ["denominazione", "partita_iva"]),
    Scheda("prodotti", Prodotto, "prodotto",
           ["descrizione", "codice", "categoria", "pagina_sito", "parole_chiave", "tipo", "unita_misura",
            "prezzo_vendita", "costo_standard", "aliquota_iva", "gestito_a_magazzino", "attivo"],
           ["descrizione", "codice", "categoria", "prezzo_vendita", "attivo"],
           ["codice", "descrizione", "parole_chiave", "codici_fornitore__codice_fornitore"],
           righe=Riga(CodiceFornitore, ["fornitore", "codice_fornitore", "descrizione_fornitore", "stato"], fk="prodotto",
                      extra=0, titolo="Codici dei fornitori collegati"),
           dopo_salvataggio=_dopo_codice),
    Scheda("rebate", AccordoRebate, "accordo rebate",
           ["nome", "anno", "fornitori", "calcolo", "applicazione", "fatturato_base", "rettifica", "note", "attivo"],
           ["nome", "anno", "calcolo", "attivo"], ["nome", "nomi_nel_file"], solo_staff=True,
           righe=Riga(ScaglioneRebate, ["soglia", "soglia_fino", "percentuale", "importo_fisso", "premio", "note"],
                      fk="accordo", titolo="Livelli del premio"),
           dettaglio=lambda o: reverse("web:rebate") + f"?anno={o.anno}"),
    Scheda("categorie", Categoria, "categoria", ["nome", "padre", "descrizione"], ["nome", "padre"], ["nome"]),
    Scheda("regole", RegolaMatching, "regola di matching",
           ["priorita", "fornitore", "campo", "espressione", "prodotto", "categoria", "attiva"],
           ["priorita", "fornitore", "campo", "espressione", "prodotto", "categoria", "attiva"], ["espressione"],
           solo_staff=True,
           spiegazione="Le regole servono per le righe che NON sono articoli e che ogni fornitore chiama a modo suo: "
                       "avviamenti, stampa, trasporti, arrotondamenti. Esempio: per ANDA ogni codice \"P-SETUP\" è un "
                       "avviamento, ogni \"P1\", \"P2\"... è una stampa tampografica. Il programma le applica prima di "
                       "tutto il resto. Per gli articoli non servono: lì il matching usa il codice (es. CA64240120 → "
                       "CA6424) e le conferme fatte a mano in Matching codici. Di solito non vanno toccate."),
    Scheda("commesse", OrdineCliente, "commessa",
           ["numero", "cliente", "data", "riferimento_cliente", "descrizione", "stato", "ordine_origine",
            "data_consegna_prevista", "indirizzo_consegna", "note"],
           ["numero", "data", "cliente", "descrizione", "stato"], ["numero", "cliente__denominazione", "descrizione"],
           righe=Riga(RigaOrdineCliente, ["prodotto", "descrizione", "quantita", "prezzo_unitario", "sconto_percentuale",
                                          "aliquota_iva"], titolo="Righe dell'ordine del cliente"),
           dopo_salvataggio=_dopo_commessa, dettaglio=lambda o: o.get_absolute_url(), iniziali=_iniziali_commessa),
    Scheda("ordini-fornitore", OrdineFornitore, "ordine a fornitore",
           ["fornitore", "commessa", "numero_fornitore", "data", "stato", "documento", "note"],
           ["data", "fornitore", "numero_fornitore", "commessa", "stato"], ["numero_fornitore", "commessa__numero",
                                                                             "fornitore__denominazione"],
           righe=Riga(RigaOrdineFornitore, ["codice_articolo", "descrizione", "quantita", "prezzo_unitario", "importo",
                                            "prodotto", "accessoria"])),
    # Le fatture non si creano qui: arrivano trascinando il PDF/XML. Qui si correggono i dati letti.
    Scheda("fatture", Fattura, "fattura",
           ["tipo_documento", "cliente", "fornitore", "numero", "data", "data_registrazione", "commessa",
            "riferimento_esterno", "reverse_charge", "data_scadenza", "modalita_pagamento", "importo_pagato",
            "data_pagamento", "note"],
           ["data", "numero", "cliente", "fornitore", "totale", "stato_pagamento"], ["numero"],
           righe=Riga(RigaFattura, ["codice_articolo", "descrizione", "quantita", "prezzo_unitario", "sconto_percentuale",
                                    "aliquota_iva", "natura", "prodotto", "commessa", "accessoria"]),
           si_crea=False, dopo_salvataggio=_dopo_fattura, dettaglio=lambda o: o.get_absolute_url()),
    Scheda("computer", ComputerAutorizzato, "computer autorizzato", ["nome", "indirizzo", "attivo", "note"],
           ["nome", "indirizzo", "attivo", "ultimo_accesso", "ultimo_ip"], ["nome", "indirizzo"], solo_staff=True,
           dopo_salvataggio=_dopo_computer, iniziali=_iniziali_computer),
    Scheda("azienda", Azienda, "dati azienda",
           ["ragione_sociale", "partita_iva", "codice_fiscale", "indirizzo", "cap", "comune", "provincia", "nazione",
            "regime_fiscale", "iban", "pec", "email", "telefono", "codice_destinatario", "rea_ufficio", "rea_numero"],
           ["ragione_sociale", "partita_iva", "comune"], [], solo_staff=True, si_crea=False, si_elimina=False),
    Scheda("registro", RegistroOperazioni, "operazione", [], ["quando", "utente", "azione", "oggetto", "dettaglio", "ip"],
           ["utente", "azione", "oggetto"], solo_staff=True, si_crea=False, si_elimina=False),
]}


def _scheda(request, chiave):
    s = SCHEDE.get(chiave)
    if s is None:
        raise Http404
    if s.solo_staff and not request.user.is_staff:
        raise PermissionDenied
    return s


def _valore_decimale(v):
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _valore(obj, campo):
    v = getattr(obj, campo)
    f = obj._meta.get_field(campo)
    if f.choices:
        return getattr(obj, f"get_{campo}_display")()
    if isinstance(v, bool):
        return "sì" if v else "no"
    if isinstance(v, Decimal):
        return _valore_decimale(v)
    return "" if v is None else v


def prezzi_acquisto(id_prodotti):
    """Ultimo prezzo di acquisto di ogni prodotto, dalle fatture ricevute (prezzo unitario al netto degli sconti).
    -> {id prodotto: {"prezzo", "fornitore", "data"}}"""
    from django.db.models import OuterRef, Subquery
    ultime = (RigaFattura.objects.filter(prodotto=OuterRef("pk"), fattura__direzione="passiva", quantita__gt=0,
                                         imponibile__gt=0)
              .order_by("-fattura__data", "-pk").values("pk")[:1])
    id_righe = (Prodotto.objects.filter(pk__in=id_prodotti).annotate(riga=Subquery(ultime))
                .exclude(riga=None).values_list("riga", flat=True))
    risultato = {}
    for r in RigaFattura.objects.filter(pk__in=list(id_righe)).select_related("fattura__fornitore"):
        fornitore = r.fattura.fornitore
        risultato[r.prodotto_id] = {"prezzo": (r.imponibile / r.quantita).quantize(Decimal("0.01")),
                                    "fornitore": fornitore.denominazione if fornitore else "",
                                    "data": r.fattura.data}
    return risultato


class RigheFormSet(forms.BaseInlineFormSet):
    """Se cambiano quantità, prezzo o sconto l'importo della riga viene ricalcolato."""

    def save_existing(self, form, obj, commit=True):
        if hasattr(obj, "imponibile") and {"quantita", "prezzo_unitario", "sconto_percentuale"} & set(form.changed_data):
            obj.imponibile = 0
        return super().save_existing(form, obj, commit)


@login_required
def elenco(request, chiave):
    s = _scheda(request, chiave)
    qs = s.modello.objects.all()
    if s.chiave == "prodotti":
        from django.db.models import Case, IntegerField, Value, When
        qs = qs.order_by(Case(When(tipo="merce", then=Value(0)), default=Value(1), output_field=IntegerField()),
                         "descrizione")      # prima i prodotti veri, in ordine di nome; poi i servizi
    q = request.GET.get("q", "").strip()
    if q and s.ricerca:
        if s.chiave in ("fornitori", "clienti"):
            from .ricerca import filtra
            campi = list(s.ricerca) + ["alias_riconoscimento", "comune"]
            qs = filtra(qs, q, campi)
        else:
            filtro = Q()
            for campo in s.ricerca:
                filtro |= Q(**{f"{campo}__icontains": q})
            qs = qs.filter(filtro).distinct()
    if request.GET.get("nuovi") and s.chiave in ("fornitori", "clienti"):
        qs = qs.filter(note__startswith="Creato automaticamente").order_by("-pk")    # creati dal programma
    if s.chiave == "azienda":
        return redirect("web:scheda_modifica", chiave="azienda", pk=Azienda.corrente().pk)
    if s.chiave == "rebate":
        return redirect("web:rebate")
    pagina = Paginator(qs, 50).get_page(request.GET.get("pagina"))
    righe = [(o, [_valore(o, c) for c in s.colonne]) for o in pagina]
    intestazioni = [s.modello._meta.get_field(c).verbose_name.capitalize() for c in s.colonne]
    if s.chiave == "prodotti":
        acquisto = prezzi_acquisto([o.pk for o in pagina])
        dopo = s.colonne.index("prezzo_vendita") + 1
        intestazioni.insert(dopo, "Prezzo di acquisto (ultima fattura)")
        for o, valori in righe:
            p = acquisto.get(o.pk)
            valori.insert(dopo, f"{_valore_decimale(p['prezzo'])} · {p['fornitore']}" if p else "—")
    consigliata = None
    if s.chiave == "categorie":
        from web.models import Impostazione
        valore = Impostazione.leggi("categoria_consigliata")
        consigliata = int(valore) if valore.isdigit() else None
    return render(request, "web/scheda_elenco.html", {"s": s, "pagina": pagina, "righe": righe,
                                                      "intestazioni": intestazioni, "q": q,
                                                      "categoria_consigliata": consigliata})


@login_required
def modifica(request, chiave, pk=None):
    s = _scheda(request, chiave)
    if not s.campi:
        raise Http404
    obj = get_object_or_404(s.modello, pk=pk) if pk else None
    if obj is None and not s.si_crea:
        raise Http404
    Form = modelform_factory(s.modello, fields=s.campi, formfield_callback=_formfield)
    FormRighe = None
    if s.righe:
        FormRighe = inlineformset_factory(s.modello, s.righe.modello, fields=s.righe.campi, fk_name=s.righe.fk,
                                          extra=s.righe.extra, can_delete=True, formset=RigheFormSet,
                                          formfield_callback=_formfield)
    iniziali = s.iniziali(request) if (obj is None and s.iniziali) else {}
    iniziali.update({k: v for k, v in request.GET.items() if k in s.campi})
    form = Form(request.POST or None, request.FILES or None, instance=obj, initial=iniziali)
    righe = FormRighe(request.POST or None, instance=obj or s.modello(), prefix="righe") if FormRighe else None

    if request.method == "POST" and form.is_valid() and (righe is None or righe.is_valid()):
        with transaction.atomic():
            nuovo = obj is None
            obj = form.save()
            if righe is not None:
                righe.instance = obj
                righe.save()
            if s.dopo_salvataggio:
                s.dopo_salvataggio(request, obj, righe)
        registra(request, "creazione" if nuovo else "modifica", f"{s.titolo}: {obj}")
        messages.success(request, f"{s.titolo.capitalize()} salvato/a.")
        if "salva_e_nuovo" in request.POST and s.si_crea:
            return redirect("web:scheda_nuova", chiave=chiave)
        if s.dettaglio:
            return redirect(s.dettaglio(obj))
        return redirect("web:scheda_modifica", chiave=chiave, pk=obj.pk)
    sezione = None
    if s.chiave == "fatture" and obj is not None:
        sezione = "emesse" if obj.direzione == "attiva" else "ricevute"
    extra = {}
    if s.chiave == "fornitori" and obj is not None:
        from anagrafiche.rebate import stato_accordo
        extra["rebate_fornitore"] = [stato_accordo(a) for a in obj.accordi_rebate.filter(attivo=True)
                                     .order_by("-anno", "nome").prefetch_related("fornitori", "scaglioni")[:6]]
    return render(request, "web/scheda_modifica.html", {"s": s, "obj": obj, "form": form, "righe": righe,
                                                        "sezione_forzata": sezione, **extra})


@login_required
@require_POST
def elimina(request, chiave, pk):
    s = _scheda(request, chiave)
    if not s.si_elimina or not request.user.is_staff:
        raise PermissionDenied
    obj = get_object_or_404(s.modello, pk=pk)
    descrizione = str(obj)
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, f"Impossibile eliminare '{descrizione}': è usato in altri documenti. Puoi disattivarlo.")
        return redirect("web:scheda_modifica", chiave=chiave, pk=pk)
    registra(request, "eliminazione", f"{s.titolo}: {descrizione}")
    messages.success(request, f"Eliminato: {descrizione}")
    return redirect("web:scheda_elenco", chiave=chiave)
