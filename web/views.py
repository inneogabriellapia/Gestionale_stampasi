import csv
import logging
import re
from datetime import date, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm, UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from fatture import fatturapa_export, timbro
from anagrafiche.models import Cliente, Fornitore
from fatture.importers.servizio import EsitoImport, importa_file
from fatture.models import DocumentoDaConfermare, Fattura, RigaFattura
from margini.services import calcola_margini, commesse_da_fatturare, costi_non_collegati, etichetta_periodo, margine_commessa
from ordini.models import OrdineCliente, OrdineFornitore
from prodotti import matching
from prodotti.models import Categoria, CodiceFornitore, Prodotto

from .grafici import barre, serie_da_totali
from .forms import ConfermaDocumentoForm, FascicoloForm, ImportaForm, MarginiForm, PagamentoForm
from .sicurezza import registra

log = logging.getLogger("stampasi")


# ------------------------------------------------------------------ cruscotto

def _lavoro(chiave):
    from .lavori import LAVORI
    return LAVORI[chiave]


def _periodi_cruscotto(oggi):
    """Margine di oggi, settimana, mese e anno in corso, confrontati con il periodo precedente equivalente."""
    lun = oggi - timedelta(days=oggi.weekday())
    inizio_mese = oggi.replace(day=1)
    mese_prec_fine = inizio_mese - timedelta(days=1)
    mese_prec_inizio = mese_prec_fine.replace(day=1)
    giorno_mese_prec = min(oggi.day, mese_prec_fine.day)
    definizioni = [
        ("Oggi", oggi, oggi, oggi - timedelta(days=1), oggi - timedelta(days=1), "ieri"),
        ("Questa settimana", lun, oggi, lun - timedelta(days=7), oggi - timedelta(days=7), "stessi giorni sett. scorsa"),
        ("Questo mese", inizio_mese, oggi, mese_prec_inizio, mese_prec_inizio.replace(day=giorno_mese_prec),
         "stesso periodo mese scorso"),
        ("Quest'anno", oggi.replace(month=1, day=1), oggi, oggi.replace(year=oggi.year - 1, month=1, day=1),
         _stesso_giorno_anno_prima(oggi), "stesso periodo anno scorso"),
    ]
    out = []
    for nome, da, a, pda, pa, etichetta_prec in definizioni:
        voci_cat, t = calcola_margini(da, a, gruppo="categoria", criterio="vendite")
        _, p = calcola_margini(pda, pa, gruppo="categoria", criterio="vendite")
        variazione = None
        if p.margine and (t.ricavi or t.costi):
            variazione = ((t.margine - p.margine) / abs(p.margine) * 100).quantize(Decimal("1"))
        somma = t.ricavi + t.costi
        out.append({"nome": nome, "da": da, "a": a, "t": t, "prec": p, "etichetta_prec": etichetta_prec,
                    "categorie": sorted(voci_cat, key=lambda v: -v.margine),
                    "variazione": variazione, "quota_ricavi": int(t.ricavi / somma * 100) if somma > 0 else 0,
                    "vuoto": not t.ricavi and not t.costi, "acquisti": costi_non_collegati(da, a),
                    "url": f"{reverse('web:margini')}?vista=intervallo&data_da={da:%Y-%m-%d}&data_a={a:%Y-%m-%d}&gruppo=categoria"
                           f"&granularita={'mese' if da.month != a.month else 'giorno'}&criterio=vendite"})
    return out


def _stesso_giorno_anno_prima(d):
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29 febbraio
        return d.replace(year=d.year - 1, day=28)


@login_required
def cruscotto(request):
    oggi = date.today()
    periodi = _periodi_cruscotto(oggi)

    # andamento delle ultime 12 settimane (grafico SVG)
    serie = []
    for i in range(11, -1, -1):
        lun = oggi - timedelta(days=oggi.weekday() + 7 * i)
        _, t = calcola_margini(lun, lun + timedelta(days=6), gruppo="categoria", criterio="vendite")
        serie.append(("oggi" if i == 0 else f"{lun:%d/%m}", f"Settimana dal {lun:%d/%m/%Y}", t))

    voci_mese, _ = calcola_margini(oggi.replace(day=1), oggi, gruppo="categoria", criterio="vendite")
    from margini.services import riepilogo_storico
    storico = riepilogo_storico(oggi)
    MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
    grafico_storico = barre(serie_da_totali([
        (f"{MESI[int(v.periodo[5:7]) - 1]} {v.periodo[2:4]}", f"{MESI[int(v.periodo[5:7]) - 1]} {v.periodo[:4]}", v)
        for v in storico["mesi"]]), gruppo=40) if storico["mesi"] else None
    aperte_p = Fattura.objects.filter(direzione="passiva").exclude(stato_pagamento="pagata")
    aperte_a = Fattura.objects.filter(direzione="attiva").exclude(stato_pagamento="pagata")
    tra_due_settimane = oggi + timedelta(days=14)
    scadenze = list(Fattura.objects.exclude(stato_pagamento="pagata").filter(data_scadenza__lte=tra_due_settimane,
                                                                              data_scadenza__gte=oggi)
                    .select_related("cliente", "fornitore").order_by("data_scadenza")[:8])
    from django.utils import timezone as tz
    ora = tz.localtime().hour
    ctx = {
        "oggi": oggi,
        "saluto": "Buongiorno" if ora < 13 else ("Buon pomeriggio" if ora < 18 else "Buonasera"),
        "periodi": periodi,
        "grafico": barre(serie_da_totali(serie)),
        "storico": storico, "grafico_storico": grafico_storico,
        "categorie_mese": voci_mese[:6],
        "tot_da_pagare": aperte_p.aggregate(t=Sum("totale"))["t"] or 0,
        "tot_da_incassare": aperte_a.aggregate(t=Sum("totale"))["t"] or 0,
        "n_da_pagare": aperte_p.count(),
        "n_da_incassare": aperte_a.count(),
        "scadute_attive": aperte_a.filter(data_scadenza__lt=oggi).count(),
        "commesse_aperte": commesse_da_fatturare().count(),
        "scadenze": scadenze,
        "n_ue": Fattura.objects.filter(direzione="passiva", reverse_charge=True, data__gte=oggi.replace(day=1)).count(),
        "ultime": Fattura.objects.select_related("cliente", "fornitore").order_by("-creato_il")[:6],
    }
    from .viste_rebate import avvisi_rebate
    ctx["rebate_vicini"] = avvisi_rebate(request.user)
    return render(request, "web/cruscotto.html", ctx)


# ------------------------------------------------------------------ ricerca

@login_required
def cerca(request):
    from .ricerca import filtra as filtra_nomi
    q = request.GET.get("q", "").strip()[:100]
    risultati = {}
    if len(q) >= 2:
        risultati = {
            "Fatture": [(f.get_absolute_url(), f"{f.get_tipo_documento_display().split(' ', 1)[1]} {f.numero}",
                         f"{f.controparte} · {f.data:%d/%m/%Y} · € {f.totale}", "file-in" if f.direzione == "passiva" else "file-out")
                        for f in Fattura.objects.select_related("cliente", "fornitore").filter(
                            Q(numero__icontains=q) | Q(riferimento_esterno__icontains=q) | Q(cliente__denominazione__icontains=q)
                            | Q(fornitore__denominazione__icontains=q) | Q(commessa__numero__icontains=q))[:10]],
            "Commesse": [(c.get_absolute_url(), f"Commessa {c.numero}", f"{c.cliente or 'cliente da indicare'} · {c.descrizione}", "briefcase")
                         for c in OrdineCliente.objects.select_related("cliente").filter(
                             Q(numero__icontains=q) | Q(cliente__denominazione__icontains=q) | Q(descrizione__icontains=q)
                             | Q(riferimento_cliente__icontains=q))[:10]],
            "Clienti": [(reverse("web:scheda_modifica", args=["clienti", c.pk]), c.denominazione, c.partita_iva or c.comune, "users")
                        for c in Cliente.objects.filter(Q(denominazione__icontains=q) | Q(partita_iva__icontains=q))[:8]],
            "Fornitori": [(reverse("web:scheda_modifica", args=["fornitori", f.pk]), f.denominazione, f.partita_iva or f.nazione, "building")
                          for f in filtra_nomi(Fornitore.objects.all(), q, ["denominazione", "partita_iva", "alias_riconoscimento"])[:8]],
            "Prodotti": [(reverse("web:scheda_modifica", args=["prodotti", p.pk]), f"{p.codice} – {p.descrizione}",
                          str(p.categoria or ""), "box")
                         for p in Prodotto.objects.select_related("categoria").filter(
                             Q(codice__icontains=q) | Q(descrizione__icontains=q) | Q(codici_fornitore__codice_fornitore__icontains=q)).distinct()[:8]],
        }
        risultati = {k: v for k, v in risultati.items() if v}
    return render(request, "web/cerca.html", {"q": q, "risultati": risultati,
                                               "totale": sum(len(v) for v in risultati.values())})


# ------------------------------------------------------------------ importazione

DESTINAZIONI_VALIDE = {"auto", "passiva", "attiva", "commessa"}


@login_required
def importa(request):
    """Caricamento file: dalla pagina oppure trascinando i file su qualunque pagina (risposta JSON)."""
    esiti = []
    form = ImportaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        destinazione = request.POST.get("destinazione", "auto")
        if destinazione not in DESTINAZIONI_VALIDE:
            destinazione = "auto"
        utente = request.user.get_username()
        from .importa_vendite import avvia_da_caricamento, e_vendite_sito
        vendite, altri = [], []
        for f in request.FILES.getlist("file")[:settings.DATA_UPLOAD_MAX_NUMBER_FILES]:
            testa = f.read(4000) if not f.name.lower().endswith(".zip") else f.read()
            f.seek(0)
            (vendite if e_vendite_sito(f.name, testa) else altri).append(f)
        if vendite:
            # file delle vendite del sito: importazione in sottofondo (decine di migliaia di fatture)
            try:
                avvia_da_caricamento(vendite, set(), utente)
                for f in vendite:
                    esiti.append(EsitoImport(f.name[:200], "creato", "Vendite del sito: importazione avviata in "
                                             "sottofondo. Quando finisce compare un messaggio in alto e i margini "
                                             "si aggiornano."))
            except RuntimeError as exc:
                esiti += [EsitoImport(f.name[:200], "errore", str(exc)) for f in vendite]
        for f in altri:
            if f.size > max(settings.MAX_MB_PER_FILE, settings.ZIP_MAX_MB_TOTALI) * 1024 * 1024:
                esiti.append(EsitoImport(f.name[:200], "errore", "File troppo grande"))
                continue
            esiti.append(importa_file(f.name, f.read(), crea_commesse=form.cleaned_data["crea_commesse"],
                                      destinazione=destinazione, utente=utente,
                                      sostituisci=request.POST.get("sostituisci") == "1",
                                      aggiungi=request.POST.get("aggiungi") == "1"))
        for e in esiti:
            registra(request, "importazione", e.file, f"{e.stato}: {e.descrizione}")
        if request.headers.get("x-requested-with") == "fetch":
            return JsonResponse({"esiti": [e.come_dict() for e in esiti]})
        if not esiti:
            messages.warning(request, "Seleziona almeno un file.")
        else:
            creati = sum(e.stato in ("creato", "allegato") for e in esiti)
            messages.success(request, f"{len(esiti)} file elaborati, {creati} documenti registrati.")
    elif request.method == "POST" and request.headers.get("x-requested-with") == "fetch":
        return JsonResponse({"esiti": [], "errore": "Richiesta non valida"}, status=400)
    return render(request, "web/importa.html", {"form": form, "esiti": esiti})


# ------------------------------------------------------------------ documenti da confermare

@login_required
def da_confermare(request):
    from fatture.importers import rilettura
    if request.method == "POST" and request.POST.get("azione") == "rileggi_tutto":
        if rilettura.avvia(request.user.get_username()):
            registra(request, "rileggi da controllare", "")
            messages.success(request, "Rilettura avviata: tutti i documenti da controllare vengono riletti dal file "
                                      "originale. Puoi continuare a lavorare; ricarica la pagina per vedere il risultato.")
        else:
            messages.info(request, "La rilettura è già in corso.")
        return redirect("web:da_confermare")
    stato = request.GET.get("stato", "aperto")
    solo = request.GET.get("solo", "")          # "", "fatture", "ordini", "documenti"
    qs = DocumentoDaConfermare.objects.filter(stato=stato)
    if solo in ("fatture", "ordini"):
        qs = qs.none()
    registrati = []
    if stato == "aperto" and solo != "documenti":
        for f in Fattura.objects.filter(da_verificare=True).select_related("fornitore", "cliente").order_by("-data")[:300]:
            registrati.append({"tipo": "fattura", "etichetta": "Fattura " + ("ricevuta" if f.direzione == "passiva" else "emessa"),
                               "nome": f.numero, "obj": f, "azienda": f.controparte, "data": f.data, "importo": f.imponibile,
                               "url": f.get_absolute_url()})
        if solo == "ordini":
            registrati = []
        for c in ([] if solo == "fatture" else OrdineCliente.objects.filter(da_verificare=True).select_related("cliente")[:200]):
            registrati.append({"tipo": "commessa", "etichetta": "Commessa", "nome": c.numero, "obj": c, "azienda": c.cliente,
                               "data": c.data, "importo": None, "url": c.get_absolute_url()})
        for o in ([] if solo == "fatture" else
                  OrdineFornitore.objects.filter(da_verificare=True).select_related("fornitore", "commessa")[:200]):
            registrati.append({"tipo": "ordine", "etichetta": "Ordine a fornitore", "nome": o.numero_fornitore, "obj": o,
                               "azienda": o.fornitore, "data": o.data, "importo": o.totale,
                               "url": reverse("web:scheda_modifica", args=["ordini-fornitore", o.pk])})
    motivi = _motivi_da_controllare()
    conteggi = {"fatture": Fattura.objects.filter(da_verificare=True).count(),
                "ordini": OrdineCliente.objects.filter(da_verificare=True).count()
                + OrdineFornitore.objects.filter(da_verificare=True).count(),
                "documenti": DocumentoDaConfermare.objects.filter(stato="aperto").count()}
    request.session.pop("giro_saltati", None)
    return render(request, "web/da_confermare.html", {"documenti": qs[:200], "stato": stato, "registrati": registrati,
                                                      "solo": solo, "conteggi": conteggi,
                                                      "rilettura_in_corso": rilettura.in_corso(),
                                                      "rilettura_stato": rilettura.stato(),
                                                      "lavoro_rilettura": _lavoro("rilettura"), "motivi": motivi})


def _motivi_da_controllare():
    """Perché i documenti sono ancora da controllare, raggruppati (es. "importo non trovato: 12")."""
    from collections import Counter
    gruppi = [("importo", "importo o imponibile non trovato"), ("imponibile", "importo o imponibile non trovato"),
              ("totale", "importo o imponibile non trovato"), ("numero", "numero non trovato"),
              ("data", "data non trovata"), ("azienda", "azienda da identificare"), ("rettifica", "righe diverse dall'imponibile"),
              ("senza testo", "PDF scansionato (senza testo)"), ("scansion", "PDF scansionato (senza testo)")]
    conta = Counter()
    for testo in list(Fattura.objects.filter(da_verificare=True).values_list("motivo_verifica", flat=True)) + \
            list(DocumentoDaConfermare.objects.filter(stato="aperto").values_list("motivo", flat=True)):
        trovati = {g for chiave, g in gruppi if chiave in (testo or "").lower()} or {"altro"}
        conta.update(trovati)
    return conta.most_common(8)


@login_required
def apri_sito(request):
    """Apre la pagina del prodotto sul sito StampaSi partendo dal codice."""
    from . import sito
    codice = request.GET.get("codice", "").strip()[:80]
    prodotto = Prodotto.objects.filter(codice=codice).first()
    if prodotto and prodotto.pagina_sito:
        return redirect(prodotto.pagina_sito)
    nome = prodotto.descrizione if prodotto else ""
    url = sito.pagina_per_codice(codice, nome)
    if not url and sito.da_aggiornare():
        try:
            sito.aggiorna_indice()          # prima volta (o elenco vecchio): si scarica l'elenco dei prodotti del sito
            url = sito.pagina_per_codice(codice, nome)
        except Exception as exc:
            log.warning("Elenco prodotti del sito non scaricato: %s", exc)
    if not url and prodotto and sito.esiste(prodotto.url_sito_da_nome()):
        url = prodotto.url_sito_da_nome()
    if not url:
        # mai una pagina 404: ricerca del codice sulle pagine di stampasi.it
        from urllib.parse import quote_plus, urlparse
        dominio = urlparse(settings.SITO_URL).netloc.replace("www.", "")
        url = f"https://duckduckgo.com/?q=%21ducky+site%3A{dominio}+{quote_plus(codice)}+{quote_plus(nome[:60])}"
        log.info("Prodotto %s non trovato nell'elenco del sito: ricerca", codice)
    return redirect(url)


@login_required
@require_POST
def lavoro(request, chiave):
    """Comandi dei lavori in sottofondo: avvia, stoppa (pausa), riprendi, ferma."""
    from .lavori import LAVORI
    l = LAVORI.get(chiave)
    if l is None:
        raise Http404
    azione = request.POST.get("azione")
    fatto = {"avvia": l.avvia, "stoppa": l.stoppa, "riprendi": l.riprendi, "ferma": l.ferma}.get(azione, lambda: False)()
    if fatto:
        registra(request, f"{chiave} {azione}", "")
        testi = {"avvia": "avviato", "stoppa": "in pausa: premi Riprendi per continuare", "riprendi": "ripreso",
                 "ferma": "fermato"}
        messages.info(request, f"{l.titolo}: {testi[azione]}.")
    prossimo = request.POST.get("next", "")
    return redirect(prossimo if prossimo.startswith("/") and not prossimo.startswith("//") else "web:cruscotto")


@login_required
def controlla_prossimo(request):
    """Controllo una alla volta: apre il prossimo documento da controllare (fatture, poi commesse, ordini, bozze)."""
    saltati = request.session.get("giro_saltati", [])
    if request.GET.get("salta"):
        saltati = (saltati + [request.GET["salta"][:40]])[-500:]
        request.session["giro_saltati"] = saltati

    def esclusi(tipo):
        return [int(x.split("-", 1)[1]) for x in saltati if x.startswith(tipo + "-") and x.split("-", 1)[1].isdigit()]

    f = Fattura.objects.filter(da_verificare=True).exclude(pk__in=esclusi("fattura")).order_by("data", "pk").first()
    if f:
        return redirect(f.get_absolute_url() + "?giro=1")
    c = OrdineCliente.objects.filter(da_verificare=True).exclude(pk__in=esclusi("commessa")).order_by("pk").first()
    if c:
        return redirect(c.get_absolute_url() + "?giro=1")
    o = OrdineFornitore.objects.filter(da_verificare=True).exclude(pk__in=esclusi("ordine")).order_by("pk").first()
    if o:
        return redirect(reverse("web:scheda_modifica", args=["ordini-fornitore", o.pk]))
    d = DocumentoDaConfermare.objects.filter(stato="aperto").exclude(pk__in=esclusi("documento")).order_by("pk").first()
    if d:
        return redirect(d.get_absolute_url())
    request.session.pop("giro_saltati", None)
    messages.success(request, "Hai finito: non ci sono altri documenti da controllare" +
                     (" (tranne quelli saltati)." if saltati else "."))
    return redirect("web:da_confermare")


@login_required
def segna_controllato(request, tipo, pk):
    """Toglie il segno "da controllare" da un documento registrato in automatico."""
    modelli = {"fattura": Fattura, "commessa": OrdineCliente, "ordine": OrdineFornitore}
    if request.method != "POST" or tipo not in modelli:
        raise Http404
    obj = get_object_or_404(modelli[tipo], pk=pk)
    obj.da_verificare, obj.motivo_verifica = False, ""
    obj.save(update_fields=["da_verificare", "motivo_verifica"])
    registra(request, "controllato", f"{tipo} {pk}")
    messages.success(request, "Segnato come controllato.")
    prossimo = request.POST.get("next", "")
    if prossimo.startswith("/") and not prossimo.startswith("//"):
        return redirect(prossimo)
    return redirect("web:da_confermare")


@login_required
def conferma_documento(request, pk):
    from fatture.importers.servizio import registra_documento, valori_da_info

    bozza = get_object_or_404(DocumentoDaConfermare, pk=pk)
    if request.method == "POST" and request.POST.get("azione") == "scarta":
        bozza.stato = "scartato"
        bozza.save(update_fields=["stato"])
        registra(request, "scarto", bozza.nome_originale)
        messages.info(request, "Documento scartato.")
        return redirect("web:da_confermare")

    info = bozza.dati or {}
    v = valori_da_info(info) if info else {}
    iniziali = {
        "destinazione": bozza.destinazione, "tipo_documento": v.get("tipo_documento", "TD01"),
        "numero": v.get("numero", ""), "numero_ordine": v.get("numero_ordine", ""), "data": v.get("data"),
        "scadenza": v.get("scadenza"), "imponibile": v.get("imponibile"), "aliquota": v.get("aliquota", 22),
        "commessa": v.get("commessa", ""),
        "partita_iva": (info.get("partite_iva") or [""])[0][2:] if info.get("partite_iva") else "",
        "nazione": (info.get("partite_iva") or ["IT"])[0][:2] if info.get("partite_iva") else "IT",
    }
    if info.get("controparte_id"):
        prefisso = "f" if bozza.destinazione == "passiva" else "c"
        iniziali["azienda"] = f"{prefisso}{info['controparte_id']}"
    form = ConfermaDocumentoForm(request.POST or None, initial=iniziali)
    if request.method == "POST" and form.is_valid() and bozza.stato == "aperto":
        cd = form.cleaned_data
        destinazione = cd["destinazione"]
        Modello = Fornitore if destinazione == "passiva" else Cliente
        try:
            with transaction.atomic():
                controparte = form.azienda_scelta(Modello)
                if controparte is None:
                    controparte = Modello.objects.create(
                        denominazione=cd["nuova_denominazione"], partita_iva=cd["partita_iva"], nazione=cd["nazione"] or "IT",
                        indirizzo=cd["indirizzo"], comune=cd["comune"], email=cd["email"])
                    registra(request, "creazione", f"{Modello._meta.verbose_name}: {controparte}")
                elif cd["partita_iva"] and not controparte.partita_iva:
                    # l'azienda viene "imparata": dalla prossima volta il PDF sarà riconosciuto da solo
                    controparte.partita_iva = cd["partita_iva"]
                    controparte.save(update_fields=["partita_iva"])
                valori = {
                    "tipo_documento": cd["tipo_documento"], "numero": cd["numero"], "numero_ordine": cd["numero_ordine"],
                    "data": cd["data"], "scadenza": cd["scadenza"], "imponibile": cd["imponibile"] or Decimal("0"),
                    "aliquota": cd["aliquota"] if cd["aliquota"] is not None else Decimal("22"),
                    "commessa": cd["commessa"], "descrizione": cd["descrizione"],
                    "reverse_charge": cd["reverse_charge"],
                }
                from fatture.importers.servizio import da_onedrive

                from .archivio_locale import leggi_documento
                dati = leggi_documento(bozza.file.name)
                with da_onedrive(bozza.file.name):
                    oggetto = registra_documento(destinazione, controparte, valori, bozza.nome_originale, dati,
                                                 bozza.hash_file)
                bozza.stato = "confermato"
                bozza.risultato_url = oggetto.get_absolute_url()
                bozza.save(update_fields=["stato", "risultato_url"])
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            registra(request, "conferma documento", bozza.nome_originale, str(oggetto))
            messages.success(request, f"Registrato. {controparte} sarà riconosciuta automaticamente nei prossimi PDF.")
            prossimo = DocumentoDaConfermare.objects.filter(stato="aperto").exclude(pk=bozza.pk).first()
            return redirect(prossimo.get_absolute_url() if prossimo else oggetto.get_absolute_url())
    return render(request, "web/conferma_documento.html", {"bozza": bozza, "form": form, "info": info})


# ------------------------------------------------------------------ fatture

@login_required
def fatture(request):
    if request.method == "POST" and request.POST.get("azione") == "segna_saldate":
        return _segna_saldate(request)
    if request.method == "POST" and request.POST.get("azione") in ("vendite_salva", "vendite_prova", "vendite_auto"):
        return _vendite_impostazioni(request)
    if request.method == "POST" and request.POST.get("azione") == "vendite_sito":
        from . import vendite_automatiche
        if vendite_automatiche.aggiorna_in_background(request.user.get_username()):
            registra(request, "aggiorna vendite sito", "")
            messages.success(request, "Lettura delle vendite dal sito avviata: la percentuale si aggiorna qui sotto.")
        else:
            messages.info(request, "La lettura delle vendite dal sito è già in corso.")
        return redirect(f"{reverse('web:fatture')}?direzione=attiva")
    qs = Fattura.objects.select_related("cliente", "fornitore", "commessa")
    direzione = request.GET.get("direzione", "")
    if direzione:
        qs = qs.filter(direzione=direzione)
    stato = request.GET.get("stato", "")
    if stato == "aperte":
        qs = qs.exclude(stato_pagamento="pagata")
    elif stato == "scadute":
        qs = qs.exclude(stato_pagamento="pagata").filter(data_scadenza__lt=date.today())
    elif stato == "pagate":
        qs = qs.filter(stato_pagamento="pagata")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(numero__icontains=q) | Q(cliente__denominazione__icontains=q) |
                       Q(fornitore__denominazione__icontains=q) | Q(riferimento_esterno__icontains=q) |
                       Q(commessa__numero__icontains=q))
    if request.GET.get("da"):
        qs = qs.filter(data__gte=request.GET["da"])
    if request.GET.get("a"):
        qs = qs.filter(data__lte=request.GET["a"])
    totali = qs.aggregate(imponibile=Sum("imponibile"), totale=Sum("totale"), integrazione=Sum("iva_integrazione"))
    pagina = Paginator(qs, 50).get_page(request.GET.get("pagina"))
    from . import vendite_automatiche
    from .models import Impostazione
    onedrive = _contesto_onedrive(request) if direzione == "passiva" and request.user.is_staff else {}
    return render(request, "web/fatture.html", {**onedrive, "pagina": pagina, "totali": totali, "filtri": request.GET,
                                                "oggi_data": date.today(),
                                                "vendite_sito": vendite_automatiche.configurato(),
                                                "vendite_sito_esito": Impostazione.leggi("vendite_sito_esito"),
                                                "vendite_sito_in_corso": vendite_automatiche.in_corso(),
                                                "lavoro_vendite": vendite_automatiche.LAVORO,
                                                "vendite_sito_ore": vendite_automatiche.ore(),
                                                "vendite_url": vendite_automatiche.url(),
                                                "vendite_utente": vendite_automatiche.utente(),
                                                "vendite_ha_password": bool(vendite_automatiche.password())})


def _vendite_impostazioni(request):
    """Indirizzo dell'esportazione del sito, ogni quante ore e (se serve) utente e password: dalla pagina."""
    from . import vendite_automatiche as va
    from .models import Impostazione
    _solo_responsabili(request)
    torna = redirect(f"{reverse('web:fatture')}?direzione=attiva")
    if request.POST.get("azione") == "vendite_auto":
        # casella "Aggiorna da solo ogni ora": accesa = ogni ora (o il numero di ore già scelto), spenta = solo a mano
        acceso = bool(request.POST.get("acceso"))
        ore = (va.ore() or 1) if acceso else 0
        Impostazione.scrivi("vendite_ore", f"{ore:g}")
        registra(request, "impostazioni vendite sito", f"automatico {'ogni %g ore' % ore if acceso else 'spento'}")
        messages.success(request, "Aggiornamento automatico dal sito acceso." if acceso else
                         "Aggiornamento automatico dal sito spento: usa \"Aggiorna dal sito\".")
        return torna
    if request.POST.get("azione") == "vendite_salva":
        indirizzo_web = request.POST.get("url", "").strip()
        if indirizzo_web and not indirizzo_web.lower().startswith(("https://", "http://")):
            messages.error(request, "L'indirizzo deve iniziare con https://")
            return torna
        Impostazione.scrivi("vendite_url", indirizzo_web)
        ore = request.POST.get("ore", "").strip().replace(",", ".")
        if re.fullmatch(r"\d+(\.\d+)?", ore):            # vuoto o sbagliato = resta quello di adesso
            Impostazione.scrivi("vendite_ore", ore)
        Impostazione.scrivi("vendite_utente", request.POST.get("utente", "").strip())
        if request.POST.get("password"):                 # vuoto = lascia quella salvata
            Impostazione.scrivi("vendite_password", request.POST["password"])
        if request.POST.get("togli_password"):
            Impostazione.scrivi("vendite_password", "")
        registra(request, "impostazioni vendite sito", indirizzo_web[:200])
        messages.success(request, "Impostazioni delle vendite del sito salvate." if indirizzo_web else
                         "Lettura automatica delle vendite del sito spenta.")
        return torna
    if not va.configurato():
        messages.error(request, "Inserisci prima l'indirizzo dell'esportazione e salva.")
        return torna
    try:
        dati = va.scarica(va.indirizzo())
        n = dati.count(b"<invoice>")
        messages.success(request, f"Collegamento riuscito: il sito risponde con {n} fatture "
                                  f"({len(dati) // 1024} KB). Premi \"Aggiorna dal sito\" per importarle.")
    except RuntimeError as exc:
        messages.error(request, f"Collegamento non riuscito: {exc}")
    return torna


def _segna_saldate(request):
    """Per lo storico importato: segna saldate tutte le fatture (ricevute o emesse) con scadenza fino a una data."""
    _solo_responsabili(request)
    direzione = request.POST.get("direzione") if request.POST.get("direzione") in ("attiva", "passiva") else "passiva"
    try:
        fino_al = date.fromisoformat(request.POST.get("fino_al", ""))
    except ValueError:
        messages.error(request, "Indica la data fino a cui segnare le fatture come saldate.")
        return redirect(f"{reverse('web:fatture')}?direzione={direzione}")
    n = 0
    with transaction.atomic():
        for f in Fattura.objects.filter(direzione=direzione).exclude(stato_pagamento="pagata").filter(
                Q(data_scadenza__lte=fino_al) | Q(data_scadenza__isnull=True, data__lte=fino_al)):
            f.stato_pagamento, f.importo_pagato = "pagata", f.totale
            f.data_pagamento = f.data_scadenza or f.data
            f.save(update_fields=["stato_pagamento", "importo_pagato", "data_pagamento"])
            n += 1
    registra(request, "segna saldate", f"{direzione} fino al {fino_al}: {n}")
    messages.success(request, f"{n} fatture segnate come saldate.")
    return redirect(f"{reverse('web:fatture')}?direzione={direzione}")


@login_required
def fattura(request, pk):
    f = get_object_or_404(Fattura.objects.select_related("cliente", "fornitore", "commessa"), pk=pk)
    righe = f.righe.select_related("prodotto", "categoria", "commessa")
    sconti, totale_sconti = f.sconti()
    return render(request, "web/fattura.html", {
        "sconti": sconti, "totale_sconti": totale_sconti, "giro": request.GET.get("giro") == "1",
        "riepilogo": f.riepilogo(),
        "f": f, "righe": righe, "sezione_forzata": "emesse" if f.direzione == "attiva" else "ricevute", "pagamento_form": PagamentoForm(initial={"importo": f.residuo}),
        "modifica_url": reverse("web:scheda_modifica", args=["fatture", f.pk]),
    })


@login_required
def fattura_xml(request, pk):
    f = get_object_or_404(Fattura, pk=pk)
    try:
        if f.direzione == "attiva":
            nome, xml = fatturapa_export.xml_fattura_emessa(f)
        else:
            nome, xml = fatturapa_export.xml_integrazione(f)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(f.get_absolute_url())
    Fattura.objects.filter(pk=f.pk).update(xml_esportato=True)
    resp = HttpResponse(xml, content_type="application/xml")
    resp["Content-Disposition"] = f'attachment; filename="{nome}"'
    return resp


@login_required
def fattura_timbrata(request, pk):
    f = get_object_or_404(Fattura, pk=pk, direzione="passiva")
    try:
        dati = timbro.pdf_timbrato(f)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(f.get_absolute_url())
    except (FileNotFoundError, OSError) as exc:
        messages.error(request, f"PDF originale non trovato ({exc}). Se il file è su OneDrive, controlla che sia "
                                "sincronizzato su questo computer.")
        return redirect(f.get_absolute_url())
    resp = HttpResponse(dati, content_type="application/pdf")
    resp["Content-Disposition"] = f'inline; filename="{f.numero.replace("/", "_")}_timbrata.pdf"'
    return resp


@login_required
@require_POST
def fattura_pagamento(request, pk):
    f = get_object_or_404(Fattura, pk=pk)
    form = PagamentoForm(request.POST)
    if form.is_valid():
        f.importo_pagato += form.cleaned_data["importo"]
        f.data_pagamento = form.cleaned_data["data"]
        f.save()
        registra(request, "pagamento", f, str(form.cleaned_data["importo"]))
        messages.success(request, f"Registrato {'incasso' if f.direzione == 'attiva' else 'pagamento'} di € {form.cleaned_data['importo']}")
    return redirect(f.get_absolute_url())


@login_required
def fascicolo(request):
    if not request.GET:
        # appena aperta: mostra subito le fatture UE degli ultimi tre mesi
        oggi = date.today()
        m = oggi.year * 12 + oggi.month - 1 - 2
        form = FascicoloForm({"data_da": date(m // 12, m % 12 + 1, 1).isoformat(), "data_a": oggi.isoformat(),
                              "criterio_data": "data"})
    else:
        form = FascicoloForm(request.GET)
    fatture_sel = None
    if form.is_valid():
        cd = form.cleaned_data
        campo = cd["criterio_data"]
        fatture_sel = Fattura.objects.filter(direzione="passiva", reverse_charge=True,
                                             **{f"{campo}__range": (cd["data_da"], cd["data_a"])}).exclude(documento="")
        if cd["fornitore"]:
            fatture_sel = fatture_sel.filter(fornitore=cd["fornitore"])
        fatture_sel = fatture_sel.select_related("fornitore").order_by("protocollo")
        if request.GET.get("scarica") and fatture_sel.exists():
            try:
                dati = timbro.fascicolo_fronte_retro(list(fatture_sel))
            except (FileNotFoundError, OSError) as exc:
                messages.error(request, f"PDF non creato: {exc}. Controlla che OneDrive sia sincronizzato.")
                return redirect(f"{reverse('web:fascicolo')}?{request.GET.urlencode().replace('scarica=1', '')}")
            resp = HttpResponse(dati, content_type="application/pdf")
            resp["Content-Disposition"] = f'attachment; filename="fatture_timbrate_{cd["data_da"]:%d-%m-%Y}_{cd["data_a"]:%d-%m-%Y}_fronte_retro.pdf"'
            return resp
    totale_ue = Fattura.objects.filter(direzione="passiva", reverse_charge=True).count()
    return render(request, "web/fascicolo.html", {"form": form, "fatture": fatture_sel, "totale_ue": totale_ue})


# ------------------------------------------------------------------ commesse

@login_required
def commesse(request):
    qs = OrdineCliente.objects.select_related("cliente").order_by("-data", "-numero").annotate(
        n_fatture_forn=Count("righe_fattura__fattura", filter=Q(righe_fattura__fattura__direzione="passiva"), distinct=True),
        n_allegati=Count("allegati", distinct=True),
    )
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(numero__icontains=q) | Q(cliente__denominazione__icontains=q) | Q(descrizione__icontains=q))
    if request.GET.get("stato"):
        qs = qs.filter(stato=request.GET["stato"])
    if request.GET.get("da_fatturare"):
        qs = qs.filter(pk__in=commesse_da_fatturare().values("pk"))
    pagina = Paginator(qs, 50).get_page(request.GET.get("pagina"))
    return render(request, "web/commesse.html", {"pagina": pagina, "filtri": request.GET,
                                                 "stati": OrdineCliente.STATO_CHOICES})


@login_required
def commessa(request, pk):
    c = get_object_or_404(OrdineCliente.objects.select_related("cliente"), pk=pk)
    righe_costo = RigaFattura.objects.filter(Q(commessa=c) | Q(fattura__commessa=c, commessa__isnull=True)) \
        .select_related("fattura__fornitore", "fattura__cliente", "prodotto").order_by("fattura__data")
    return render(request, "web/commessa.html", {
        "c": c, "righe_fattura": righe_costo, "margine": margine_commessa(c),
        "ordini_fornitore": c.ordini_fornitore.select_related("fornitore").prefetch_related("righe"),
        "allegati": c.allegati.all(), "righe_ordine": c.righe.select_related("prodotto"),
        "modifica_url": reverse("web:scheda_modifica", args=["commesse", c.pk]),
    })


# ------------------------------------------------------------------ matching

@login_required
def matching_view(request):
    if request.method == "POST":
        return _matching_post(request)
    stato = request.GET.get("stato", "da_verificare")
    if stato == "venduti":
        return _prodotti_venduti(request)
    qs = CodiceFornitore.objects.select_related("fornitore", "prodotto__categoria", "categoria")
    if stato == "da_verificare":
        qs = qs.exclude(stato="confermato")
    elif stato:
        qs = qs.filter(stato=stato)
    if request.GET.get("fornitore"):
        qs = qs.filter(fornitore_id=request.GET["fornitore"])
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(codice_fornitore__icontains=q) | Q(descrizione_fornitore__icontains=q) | Q(prodotto__codice__icontains=q))
    pagina = Paginator(qs.order_by("fornitore__denominazione", "codice_fornitore"), 60).get_page(request.GET.get("pagina"))
    for cf in pagina:
        righe = RigaFattura.objects.filter(fattura__fornitore=cf.fornitore_id, codice_articolo=cf.codice_fornitore)
        cf.n_righe = righe.count()
        cf.importo = righe.aggregate(t=Sum("imponibile"))["t"] or 0
    from anagrafiche.models import Fornitore
    return render(request, "web/matching.html", {
        "pagina": pagina, "filtri": request.GET, "stato": stato, "ricalcolo_in_corso": matching.ricalcolo_in_corso(),
        "lavoro_matching": _lavoro("matching"),
        "prodotti": Prodotto.objects.filter(attivo=True).only("codice", "descrizione"),
        "categorie": Categoria.objects.all(), "fornitori": Fornitore.objects.all(),
    })


def _prodotti_venduti(request):
    """Prodotti venduti (fatture emesse) messi a confronto con gli acquisti degli stessi prodotti (fatture ricevute
    abbinate dal matching): prezzo medio di vendita, costo medio d'acquisto e margine unitario stimato."""
    anni = sorted({d.year for d in Fattura.objects.filter(direzione="attiva").dates("data", "year")}, reverse=True)
    try:
        anno = int(request.GET.get("anno") or (anni[0] if anni else date.today().year))
    except ValueError:
        anno = date.today().year
    q = request.GET.get("q", "").strip()
    vendite = RigaFattura.objects.filter(fattura__direzione="attiva", fattura__data__year=anno, prodotto__tipo="merce") \
        .exclude(fattura__tipo_documento="TD04")
    if q:
        vendite = vendite.filter(Q(prodotto__codice__icontains=q) | Q(prodotto__descrizione__icontains=q))
    if request.GET.get("categoria"):
        vendite = vendite.filter(prodotto__categoria_id=request.GET["categoria"])
    gruppi = vendite.values("prodotto_id", "prodotto__codice", "prodotto__descrizione", "prodotto__categoria__nome") \
        .annotate(qta=Sum("quantita"), ricavi=Sum("imponibile"), n=Count("fattura", distinct=True)).order_by("-ricavi")
    pagina = Paginator(gruppi, 50).get_page(request.GET.get("pagina"))
    ids = [g["prodotto_id"] for g in pagina]
    acquisti = {a["prodotto_id"]: a for a in RigaFattura.objects.filter(
        fattura__direzione="passiva", prodotto_id__in=ids).exclude(fattura__tipo_documento="TD04").values(
        "prodotto_id").annotate(qta=Sum("quantita"), costi=Sum("imponibile"))}
    codici = {}
    for cf in CodiceFornitore.objects.filter(prodotto_id__in=ids).select_related("fornitore"):
        codici.setdefault(cf.prodotto_id, []).append(cf)
    for g in pagina:
        g["prezzo_medio"] = (g["ricavi"] / g["qta"]) if g["qta"] else None
        a = acquisti.get(g["prodotto_id"])
        g["costo_medio"] = (a["costi"] / a["qta"]) if a and a["qta"] else None
        g["margine_unitario"] = (g["prezzo_medio"] - g["costo_medio"]) if g["prezzo_medio"] is not None and g["costo_medio"] is not None else None
        g["codici"] = codici.get(g["prodotto_id"], [])
    return render(request, "web/matching_venduti.html", {
        "pagina": pagina, "filtri": request.GET, "stato": "venduti", "anno": anno, "anni": anni,
        "categorie": Categoria.objects.all(), "totali": vendite.aggregate(ricavi=Sum("imponibile"), qta=Sum("quantita")),
    })


def _matching_post(request):
    azione = request.POST.get("azione")
    torna = request.POST.get("next") or reverse("web:matching")
    if azione == "conferma_proposti":
        n = 0
        for cf in CodiceFornitore.objects.filter(stato="proposto"):
            matching.conferma_codice(cf, cf.prodotto, cf.categoria)
            n += 1
        messages.success(request, f"{n} abbinamenti proposti confermati.")
        return redirect(torna)
    if azione == "ricalcola":
        if matching.ricalcola_in_background():
            messages.success(request, "Ricalcolo avviato: con molti codici ci vuole qualche minuto. "
                                      "Puoi continuare a lavorare; ricarica la pagina per vedere il risultato.")
        else:
            messages.info(request, "Il ricalcolo è già in corso: ricarica la pagina tra qualche minuto.")
        return redirect(torna)

    cf = get_object_or_404(CodiceFornitore, pk=request.POST.get("codice_id"))
    if azione == "conferma":
        prodotto = None
        codice_prod = request.POST.get("prodotto", "").split(" – ")[0].strip()
        if codice_prod:
            prodotto = Prodotto.objects.filter(codice=codice_prod).first()
            if prodotto is None:
                messages.error(request, f"Prodotto '{codice_prod}' inesistente: usa 'Crea prodotto'.")
                return redirect(torna)
        categoria = Categoria.objects.filter(pk=request.POST.get("categoria") or 0).first()
        if not prodotto and not categoria:
            messages.error(request, "Scegli un prodotto oppure una categoria.")
            return redirect(torna)
        n = matching.conferma_codice(cf, prodotto, categoria)
        messages.success(request, f"{cf.codice_fornitore} → {prodotto or categoria} ({n} righe aggiornate)")
    elif azione == "crea_prodotto":
        codice = request.POST.get("nuovo_codice", "").strip() or matching.radice_codice(cf.codice_fornitore)
        if Prodotto.objects.filter(codice=codice).exists():
            prodotto = Prodotto.objects.get(codice=codice)
        else:
            categoria = Categoria.objects.filter(pk=request.POST.get("categoria") or 0).first()
            prodotto = Prodotto.objects.create(
                codice=codice, descrizione=request.POST.get("nuova_descrizione", "").strip() or cf.descrizione_fornitore or codice,
                categoria=categoria, costo_standard=cf.ultimo_prezzo or 0)
        n = matching.conferma_codice(cf, prodotto, None)
        # le varianti dello stesso articolo (stessa radice) vengono proposte subito
        for altro in CodiceFornitore.objects.filter(fornitore=cf.fornitore).exclude(stato="confermato"):
            if matching.radice_codice(altro.codice_fornitore) == matching.radice_codice(cf.codice_fornitore):
                matching.abbina(altro.fornitore, altro.codice_fornitore, altro.descrizione_fornitore)
                matching.propaga_codice(CodiceFornitore.objects.get(pk=altro.pk))
        messages.success(request, f"Prodotto {prodotto.codice} abbinato a {cf.codice_fornitore} ({n} righe aggiornate)")
    return redirect(torna)


# ------------------------------------------------------------------ margini

MAX_VOCI_PERIODO = 200


@login_required
def margini(request):
    oggi = date.today()
    form = MarginiForm(request.GET or {"vista": "mese", "mese": oggi.month, "anno": oggi.year, "gruppo": "categoria",
                                       "criterio": "vendite", "granularita": "giorno"})
    voci = totale = None
    granularita = ""
    if form.is_valid():
        cd = form.cleaned_data
        granularita = cd["granularita"]
        voci, totale = calcola_margini(cd["data_da"], cd["data_a"], gruppo=cd["gruppo"], granularita=granularita,
                                       prodotto=cd["prodotto"], categoria=cd["categoria"], cliente=cd["cliente"],
                                       criterio=cd["criterio"])
        if request.GET.get("formato") == "csv":
            return _margini_csv(voci, totale, granularita)
    periodi = []
    if voci:
        correnti = {}
        for v in voci:
            correnti.setdefault(v.periodo, []).append(v)
        for per, lista in correnti.items():
            sub = {"ricavi": sum(x.ricavi for x in lista), "costi": sum(x.costi for x in lista)}
            sub["margine"] = sub["ricavi"] - sub["costi"]
            sub["margine_percentuale"] = ((sub["margine"] / sub["ricavi"] * 100).quantize(Decimal("0.1"))
                                          if sub["ricavi"] else None)
            # con migliaia di prodotti/clienti si mostrano le voci più importanti; tutte nel file per Excel
            lista = sorted(lista, key=lambda x: -(abs(x.ricavi) + abs(x.costi)))
            periodi.append({"etichetta": etichetta_periodo(per, granularita), "breve": _etichetta_breve(per, granularita),
                            "voci": lista[:MAX_VOCI_PERIODO], "altre": max(0, len(lista) - MAX_VOCI_PERIODO), **sub})
    grafico = None
    if periodi and granularita and len(periodi) > 1:
        grafico = barre([{"etichetta": p["breve"], "titolo": p["etichetta"], "ricavi": p["ricavi"],
                          "costi": p["costi"], "margine": p["margine"]} for p in periodi[-24:]],
                        gruppo=max(36, min(96, 1080 // len(periodi[-24:]))))
    elif voci and not granularita:
        prime = sorted(voci, key=lambda v: -max(v.ricavi, v.costi))[:12]
        grafico = barre([{"etichetta": (v.etichetta[:10] + "…") if len(v.etichetta) > 11 else v.etichetta,
                          "titolo": v.etichetta, "ricavi": v.ricavi, "costi": v.costi, "margine": v.margine} for v in prime],
                        gruppo=max(48, min(110, 1080 // max(len(prime), 1))))
    return render(request, "web/margini.html", {"form": form, "periodi": periodi, "totale": totale,
                                                "etichetta_periodo": form.cleaned_data.get("etichetta_periodo", "")
                                                if form.is_valid() else "",
                                                "granularita": granularita, "grafico": grafico})


def _etichetta_breve(per, granularita):
    if granularita == "giorno":
        return f"{per[8:10]}/{per[5:7]}"
    if granularita == "settimana":
        return "S" + per.split("-S")[1]
    if granularita == "mese":
        return etichetta_periodo(per, "mese").replace(" 20", " ")
    return per


def _margini_csv(voci, totale, granularita):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="margini.csv"'
    resp.write("﻿")
    w = csv.writer(resp, delimiter=";")
    w.writerow(["Periodo", "Voce", "Ricavi", "Costi", "Margine", "Margine %", "Ricarico %", "Q.tà venduta", "Margine unitario"])

    def n(x):
        return "" if x is None else str(x).replace(".", ",")
    for v in voci + [totale]:
        w.writerow([etichetta_periodo(v.periodo, granularita) if v is not totale else "TOTALE", v.etichetta,
                    n(v.ricavi), n(v.costi), n(v.margine), n(v.margine_percentuale), n(v.ricarico_percentuale),
                    n(v.quantita_venduta), n(v.margine_unitario)])
    return resp


# ------------------------------------------------------------------ rete

@login_required
def rete(request):
    from .middleware import reti_consentite
    from .models import AccessoRete, ComputerAutorizzato

    return render(request, "web/rete.html", {
        "computer": ComputerAutorizzato.objects.all(),
        "accessi": AccessoRete.objects.all()[:30],
        "limitato": bool(reti_consentite()),
    })


# ------------------------------------------------------------------ utenti (solo amministratori)

def _solo_amministratori(request):
    if not request.user.is_superuser:
        raise PermissionDenied


class NuovaPasswordForm(forms.Form):
    """Password per un utente nuovo (il nome utente è già nella parte "Dati e ruolo")."""
    password1 = forms.CharField(label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Ripeti la password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, *args, username="", **kwargs):
        super().__init__(*args, **kwargs)
        self.username = username

    def clean(self):
        from django.contrib.auth.password_validation import validate_password
        dati = super().clean()
        p1, p2 = dati.get("password1"), dati.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Le due password non coincidono.")
        elif p1:
            try:
                validate_password(p1, User(username=self.username))
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return dati


class UtenteForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "is_active", "is_staff", "is_superuser"]
        labels = {"is_staff": "Responsabile (può gestire archivi, computer e cancellare)",
                  "is_superuser": "Amministratore (vede e può fare tutto, anche gestire gli utenti)",
                  "is_active": "Attivo (può accedere)"}
        help_texts = {"is_staff": "", "is_superuser": "", "is_active": "", "username": ""}

    def clean(self):
        dati = super().clean()
        if dati.get("is_superuser"):
            dati["is_staff"] = True                 # l'amministratore è anche responsabile
        return dati


class CambiaPasswordForm(SetPasswordForm):
    """Modifica di un utente esistente: la password si cambia solo se scritta (vuota = resta quella di adesso)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.required = False

    def clean(self):
        if not (self.data.get(self.add_prefix("new_password1")) or self.data.get(self.add_prefix("new_password2"))):
            return {}                               # niente da cambiare
        for nome in ("new_password1", "new_password2"):
            if not self.cleaned_data.get(nome):
                self.add_error(nome, "Scrivi la nuova password in tutte e due le caselle.")
        return super().clean()


@login_required
def utenti(request):
    _solo_amministratori(request)
    return render(request, "web/utenti.html", {"utenti": User.objects.order_by("username")})


@login_required
def utente(request, pk=None):
    _solo_amministratori(request)
    obj = get_object_or_404(User, pk=pk) if pk else None
    form = UtenteForm(request.POST or None, instance=obj, prefix="u")
    pw = (CambiaPasswordForm(obj, request.POST or None, prefix="p") if obj
          else NuovaPasswordForm(request.POST or None, prefix="p", username=request.POST.get("u-username", "")))
    if request.method == "POST":
        creato = False
        cambia_pw = bool(request.POST.get("p-new_password1") or request.POST.get("p-new_password2")
                         or request.POST.get("p-password1"))
        if not (form.is_valid() and (not cambia_pw and obj or pw.is_valid())):
            messages.error(request, "Utente non salvato: controlla i campi segnati in rosso.")
        if form.is_valid() and (not cambia_pw and obj or pw.is_valid()):
            with transaction.atomic():
                if obj is None:
                    nuovo = form.save(commit=False)
                    nuovo.set_password(pw.cleaned_data["password1"])
                    nuovo.save()
                    obj = nuovo
                    creato = True
                else:
                    if obj == request.user and not form.cleaned_data["is_active"]:
                        messages.error(request, "Non puoi disattivare il tuo stesso utente.")
                        return redirect("web:utente", pk=obj.pk)
                    if obj == request.user and not form.cleaned_data["is_superuser"]:
                        messages.error(request, "Non puoi togliere a te stesso il ruolo di amministratore.")
                        return redirect("web:utente", pk=obj.pk)
                    form.save()
                    if cambia_pw:
                        pw.save()
            registra(request, "utente", obj.username, "password cambiata" if cambia_pw else "dati aggiornati")
            messages.success(request, f"Nuovo utente aggiunto: {obj.username}." if creato else f"Utente {obj.username} salvato.")
            return redirect("web:utenti")
    return render(request, "web/utente.html", {"obj": obj, "form": form, "pw": pw})


@login_required
@require_POST
def chiudi_avviso(request, pk):
    """Chiude l'avviso in cima alle pagine (resta chiuso per tutti)."""
    from .models import Avviso
    Avviso.objects.filter(pk=pk).update(chiuso=True, chiuso_da=request.user.get_username()[:150])
    prossimo = request.POST.get("next", "")
    return redirect(prossimo if prossimo.startswith("/") and not prossimo.startswith("//") else "web:cruscotto")


@login_required
@require_POST
def utente_elimina(request, pk):
    """Elimina un account che non serve più (solo amministratori; non il proprio, non l'ultimo amministratore)."""
    _solo_amministratori(request)
    obj = get_object_or_404(User, pk=pk)
    if obj == request.user:
        messages.error(request, "Non puoi eliminare il tuo stesso utente.")
    elif obj.is_superuser and User.objects.filter(is_superuser=True, is_active=True).exclude(pk=obj.pk).count() == 0:
        messages.error(request, "È l'unico amministratore: creane prima un altro.")
    else:
        nome = obj.username
        # chiude subito le sessioni aperte di quell'utente, poi lo elimina: non può più entrare
        from django.contrib.sessions.models import Session
        from django.utils import timezone as tz
        for sess in Session.objects.filter(expire_date__gt=tz.now()):
            try:
                if str(sess.get_decoded().get("_auth_user_id")) == str(obj.pk):
                    sess.delete()
            except Exception:
                continue
        obj.delete()
        registra(request, "utente eliminato", nome)
        messages.success(request, f"Utente {nome} eliminato.")
    return redirect("web:utenti")


# ------------------------------------------------------------------ catalogo prodotti

@login_required
def importa_catalogo(request):
    from prodotti.catalogo import MODELLO_CSV, importa_catalogo as importa

    if request.GET.get("modello"):
        r = HttpResponse("\ufeff" + MODELLO_CSV, content_type="text/csv; charset=utf-8")
        r["Content-Disposition"] = 'attachment; filename="modello_catalogo_prodotti.csv"'
        return r
    esito = None
    if request.method == "POST" and request.FILES.get("file"):
        f = request.FILES["file"]
        if f.size > 20 * 1024 * 1024 or not f.name.lower().endswith((".csv", ".xlsx", ".xlsm", ".txt")):
            messages.error(request, "Carica un file Excel (.xlsx) o CSV fino a 20 MB.")
        else:
            try:
                esito = importa(f.name, f.read())
            except Exception as exc:
                esito = {"creati": 0, "aggiornati": 0, "errori": [f"File non leggibile: {type(exc).__name__}"]}
            if esito["creati"] or esito["aggiornati"]:
                esito["abbinati"] = matching.ricalcola_tutti()
                registra(request, "catalogo", f.name, f"{esito['creati']} nuovi, {esito['aggiornati']} aggiornati")
    return render(request, "web/importa_catalogo.html", {"esito": esito, "sezione_forzata": "prodotti"})


# ------------------------------------------------------------------ OneDrive (temporaneo) e archivio

def _solo_responsabili(request):
    if not request.user.is_staff:
        raise PermissionDenied


@login_required
def onedrive(request):
    from .archivio_s3 import s3_configurato
    from .models import CopiaOneDrive
    from .onedrive import analizza, avvia, cartella_onedrive, copia_in_corso, ferma

    _solo_responsabili(request)
    cartella = cartella_onedrive()
    analisi = None
    if request.method == "POST":
        azione = request.POST.get("azione")
        if azione == "ferma":
            ferma()
            messages.info(request, "Arresto richiesto: la copia si ferma entro pochi secondi.")
        elif not s3_configurato():
            messages.error(request, "Prima configura lo storage S3 di Supabase nel file .env.")
        elif cartella is None:
            messages.error(request, "Cartella OneDrive non trovata: indica ONEDRIVE_DIR nel file .env.")
        elif azione == "analizza":
            analisi = analizza(cartella)
        elif azione == "avvia":
            try:
                avvia(cartella, request.user.get_username())
                registra(request, "copia onedrive", str(cartella))
                messages.success(request, "Copia avviata: puoi continuare a lavorare, l'avanzamento si aggiorna da solo.")
            except RuntimeError as exc:
                messages.warning(request, str(exc))
            return redirect("web:onedrive")
        if azione == "ferma":
            return redirect("web:onedrive")
    corrente = copia_in_corso()
    return render(request, "web/onedrive.html", {
        "cartella": cartella, "analisi": analisi, "corrente": corrente, "s3": s3_configurato(),
        "storico": CopiaOneDrive.objects.all()[:10], "limite_mb": settings.ONEDRIVE_MAX_MB,
    })


@login_required
def importa_onedrive(request):
    """Lettura delle cartelle OneDrive: registra fatture, ordini e fornitori."""
    from .importa_onedrive import avvia, cartelle_principali, ferma
    from .models import ImportazioneOneDrive

    _solo_responsabili(request)
    if request.method == "POST" and request.POST.get("azione", "").startswith("pc_"):
        return _copia_pc_azioni(request)
    if request.method != "POST":
        return _torna_onedrive()           # "Leggi da OneDrive" adesso è dentro Fatture ricevute
    cartelle = cartelle_principali()
    if request.method == "POST":
        azione = request.POST.get("azione")
        if azione == "ferma":
            ferma()
            messages.info(request, "Lettura fermata.")
        elif azione == "stoppa":
            from .importa_onedrive import stoppa
            if not stoppa():
                ultima = ImportazioneOneDrive.objects.first()
                messages.info(request, "Non c'era nessuna lettura in corso da mettere in pausa" + (
                    f": l'ultima è già {ultima.get_stato_display().lower()} ({ultima.file_letti} file nuovi letti, "
                    f"{ultima.gia_letti} già letti su {ultima.file_totali}). Quando tutti i file sono già stati letti "
                    "la lettura dura pochi secondi." if ultima else "."))
                return _torna_onedrive()
            import threading as _th
            import time as _t
            fine = _t.monotonic() + 5          # si aspetta che la lettura si sia davvero messa in pausa
            while _t.monotonic() < fine and any(t.name in ("importa-onedrive", "onedrive-automatico") and t.is_alive()
                                                 and t.name == "importa-onedrive" for t in _th.enumerate()):
                _t.sleep(0.1)
            ultima = ImportazioneOneDrive.objects.first()
            messages.info(request, "Lettura in pausa: premi \"Riprendi\" per continuare da dove è arrivata."
                          + (f" (stato adesso: {ultima.get_stato_display()})" if ultima else ""))
        elif azione == "riprendi":
            from .importa_onedrive import riprendi
            try:
                riprendi(request.user.get_username())
                registra(request, "riprendi onedrive", "")
                messages.success(request, "Lettura ripresa: i file già letti vengono saltati, si riparte dall'ultimo.")
            except RuntimeError as exc:
                messages.warning(request, str(exc))
        elif azione == "aggiorna_ora":
            from .importa_onedrive import cartelle_salvate
            try:
                avvia(cartelle_salvate(), request.user.get_username())
                messages.success(request, "Aggiornamento avviato: si leggono solo i file nuovi o cambiati.")
            except RuntimeError as exc:
                messages.warning(request, str(exc))
        elif azione == "automatico":
            from .models import Impostazione
            Impostazione.scrivi("onedrive_auto", "1" if request.POST.get("acceso") else "0")
            minuti = request.POST.get("minuti", "60")
            Impostazione.scrivi("onedrive_minuti", minuti if minuti in ("30", "60", "120", "240", "480") else "60")
            registra(request, "onedrive automatico", f"{request.POST.get('acceso') and 'acceso' or 'spento'} {minuti} min")
            messages.success(request, "Impostazione salvata.")
        elif azione == "togli":
            from .importa_onedrive import cancella_registrati
            scelte = _cartelle_scelte(request, cartelle)
            if request.POST.get("conferma_da_zero") != "CANCELLA" or not scelte:
                messages.warning(request, "Scegli le cartelle e scrivi CANCELLA nella casella di conferma.")
            else:
                n = cancella_registrati(scelte)
                ultima = ImportazioneOneDrive.objects.filter(automatica=False, stato="completata").first()
                if ultima:   # l'aggiornamento automatico non le rilegge più
                    ultima.cartelle = [c for c in ultima.cartelle if c not in scelte]
                    ultima.save(update_fields=["cartelle"])
                registra(request, "togli onedrive", ", ".join(scelte)[:300])
                messages.success(request, f"Tolto dal gestionale quanto letto da {len(scelte)} cartelle ({n} fatture).")
        elif azione == "avvia":
            try:
                scelte = _cartelle_scelte(request, cartelle)
                da_zero = request.POST.get("da_zero") == "1" and request.POST.get("conferma_da_zero") == "CANCELLA"
                if request.POST.get("da_zero") == "1" and not da_zero:
                    raise RuntimeError("Per rileggere da zero scrivi CANCELLA nella casella di conferma.")
                avvia(scelte, request.user.get_username(), rileggi=bool(request.POST.get("rileggi")), da_zero=da_zero)
                if da_zero:
                    registra(request, "onedrive da zero", ", ".join(scelte)[:300])
                registra(request, "lettura onedrive", ", ".join(scelte)[:300])
                messages.success(request, "Lettura avviata: puoi continuare a lavorare, l'avanzamento si aggiorna da solo.")
            except RuntimeError as exc:
                messages.warning(request, str(exc))
        return _torna_onedrive()


TUTTE_LE_CARTELLE = "__tutte__"


def _torna_onedrive():
    return redirect(f"{reverse('web:fatture')}?direzione=passiva&onedrive=1#onedrive")


def _cartelle_scelte(request, cartelle):
    """Il menu a tendina: "Tutte le cartelle" (tutte quelle leggibili, mai le +TIMBRO) oppure una sola."""
    scelte = request.POST.getlist("cartella")
    if TUTTE_LE_CARTELLE in scelte:
        return [c["nome"] for c in cartelle if c["tipo"] != "timbrate"]
    return scelte


def _contesto_onedrive(request):
    """I dati del riquadro "Leggi da OneDrive" in Fatture ricevute."""
    from .archivio_locale import radice
    from .importa_onedrive import (cartelle_principali, cartelle_salvate, da_riprendere, impostazioni_automatico,
                                   in_corso, prossimo_aggiornamento)
    from .models import FileOneDrive, ImportazioneOneDrive

    return {
        "tutte_le_cartelle": TUTTE_LE_CARTELLE,
        "cartelle_aggiorna": cartelle_salvate(),
        "da_riprendere": da_riprendere(),
        "radice": radice(), "cartelle": cartelle_principali(), "corrente": in_corso(),
        "ultima": ImportazioneOneDrive.objects.exclude(stato__in=["in_corso", "richiesta_stop"]).first(),
        "storico": ImportazioneOneDrive.objects.all()[:8], "n_file": FileOneDrive.objects.count(),
        "auto_acceso": impostazioni_automatico()[0], "auto_minuti": impostazioni_automatico()[1],
        "prossimo": prossimo_aggiornamento(),
        "ultima_auto": ImportazioneOneDrive.objects.filter(automatica=True).first(),
        "scelte_minuti": [(30, "30 minuti"), (60, "ora"), (120, "2 ore"), (240, "4 ore"), (480, "8 ore")],
        "chiave_pc_nuova": request.session.pop("chiave_pc_nuova", None),
        **_contesto_copia_pc()}


@login_required
def programma_copia_pc(request):
    _solo_responsabili(request)
    from .copia_pc import programma
    return programma(request)


def _contesto_copia_pc():
    from datetime import timedelta as _td

    from django.utils import timezone as _tz

    from .models import PCCopia
    pcs = list(PCCopia.objects.all())
    attivi = [p for p in pcs if p.attivo]
    ultimo = max((p.ultimo_contatto for p in attivi if p.ultimo_contatto), default=None)
    return {"pc_copia": pcs, "pc_ultimo": ultimo,
            "pc_fermi": bool(attivi) and (ultimo is None or _tz.now() - ultimo > _td(hours=24))}


def _copia_pc_azioni(request):
    """Copia dai PC dell'ufficio: aggiungi un PC (genera la chiave), revoca, riattiva."""
    from . import copia_pc
    from .models import PCCopia
    _solo_amministratori(request)
    azione = request.POST["azione"]
    if azione == "pc_aggiungi":
        pc, chiave = copia_pc.nuova_chiave(request.POST.get("nome", ""))
        registra(request, "copia dai PC: nuova chiave", pc.nome)
        request.session["chiave_pc_nuova"] = [pc.nome, chiave]       # si mostra una volta sola
    elif azione in ("pc_revoca", "pc_riattiva"):
        pc = get_object_or_404(PCCopia, pk=request.POST.get("pc"))
        pc.attivo = azione == "pc_riattiva"
        pc.save(update_fields=["attivo"])
        registra(request, f"copia dai PC: {'riattivato' if pc.attivo else 'revocato'}", pc.nome)
        messages.info(request, f"{pc.nome}: {'chiave riattivata' if pc.attivo else 'chiave revocata, quel PC non può più mandare file'}.")
    elif azione == "pc_elimina":
        pc = get_object_or_404(PCCopia, pk=request.POST.get("pc"), attivo=False)
        registra(request, "copia dai PC: eliminato", pc.nome)
        pc.delete()
    return _torna_onedrive()


def _modo_archivio():
    """'locale' = lettura diretta della OneDrive sincronizzata; 's3' = copia salvata su Supabase."""
    from .archivio_locale import radice
    if settings.ARCHIVIO_ONEDRIVE != "s3" and radice() is not None:
        return "locale"
    return "s3"


def _briciole(rel):
    briciole, acc = [], ""
    for parte in [x for x in rel.split("/") if x]:
        acc = f"{acc}/{parte}" if acc else parte
        briciole.append((parte, acc))
    return briciole


@login_required
def archivio(request):
    """Consultazione delle cartelle OneDrive: in lettura diretta dal PC oppure dalla copia nel bucket."""
    rel = request.GET.get("p", "").replace("\\", "/").strip("/")
    if ".." in rel.split("/"):
        rel = ""
    q = request.GET.get("q", "").strip()[:100]
    modo = _modo_archivio()
    cartelle, file, errore, troncato = [], [], "", False
    if modo == "locale":
        _solo_responsabili(request)
        from .archivio_locale import cerca, elenco
        if q:
            file, troncato = cerca(q, rel)
            registra(request, "ricerca archivio", q)
        else:
            esito = elenco(rel)
            if esito is None:
                raise Http404
            cartelle, file = esito
    else:
        from .archivio_s3 import ErroreS3, client, elenco_livello, s3_configurato
        base = settings.S3_PREFISSO_ONEDRIVE.strip("/") + "/"
        if s3_configurato():
            try:
                c, f = elenco_livello(client(), base + (rel + "/" if rel else ""))
                cartelle = [(x[len(base):].rstrip("/").rsplit("/", 1)[-1], x[len(base):].rstrip("/")) for x in c]
                file = [(k[len(base):].rsplit("/", 1)[-1], k[len(base):], dim, data[:10])
                        for k, dim, data in f if not k.endswith("/.cartella")]
            except ErroreS3 as exc:
                errore = str(exc)
        q = ""
    return render(request, "web/archivio.html", {
        "rel": rel, "cartelle": cartelle, "file": file, "q": q, "troncato": troncato,
        "briciole": _briciole(rel), "errore": errore, "modo": modo})


@login_required
def archivio_file(request):
    from django.http import FileResponse
    from django.utils.http import content_disposition_header

    from .sicurezza import TIPI_IN_LINEA

    rel = request.GET.get("k", "").strip("/")
    if not rel or ".." in rel.replace("\\", "/").split("/"):
        raise Http404
    nome = rel.rsplit("/", 1)[-1]
    tipo = TIPI_IN_LINEA.get(("." + nome.rsplit(".", 1)[-1].lower()) if "." in nome else "")
    if _modo_archivio() == "locale":
        _solo_responsabili(request)
        from .archivio_locale import percorso_sicuro
        from .onedrive import _da_ignorare
        p = percorso_sicuro(rel)
        if p is None or not p.is_file() or _da_ignorare(p.name):
            raise Http404
        try:
            r = FileResponse(open(p, "rb"), content_type=tipo or "application/octet-stream")
        except OSError:
            raise Http404
    else:
        from .archivio_s3 import client, s3_configurato
        if not s3_configurato():
            raise Http404
        dati = client().scarica(settings.S3_PREFISSO_ONEDRIVE.strip("/") + "/" + rel)
        if dati is None:
            raise Http404
        r = HttpResponse(dati, content_type=tipo or "application/octet-stream")
    r["Content-Disposition"] = content_disposition_header(as_attachment=tipo is None, filename=nome)
    r["Content-Security-Policy"] = "frame-ancestors 'self'" if tipo == "application/pdf" else "default-src 'none'; img-src 'self'; sandbox"
    r["X-Content-Type-Options"] = "nosniff"
    r["Cache-Control"] = "no-store, private"
    registra(request, "download archivio", rel)
    return r


# ------------------------------------------------------------------ guida

@login_required
def aiuto(request):
    from .aiuto import GUIDA_VSCODE, ORDINE_GUIDA, PAGINE, PROBLEMI

    return render(request, "web/aiuto.html", {
        "pagine": [(k, PAGINE[k]) for k in ORDINE_GUIDA if k in PAGINE], "vscode": GUIDA_VSCODE, "problemi": PROBLEMI})
