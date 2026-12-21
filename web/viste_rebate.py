"""Pagine Rebate (premi dei fornitori) e Regole trasporti. Solo responsabili e amministratori."""
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from anagrafiche import rebate as servizio
from anagrafiche.models import AccordoRebate, Fornitore, ScaglioneRebate

from .sicurezza import registra

ZERO = Decimal("0")


def _solo_responsabili(request):
    if not request.user.is_staff:
        raise PermissionDenied


def _euro(v, decimali=2):
    if v is None:
        return "—"
    return f"{v:,.{decimali}f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _numero_campo(v):
    """Decimal -> testo per una casella (775169.50 -> '775.169,50', 775169 -> '775.169')."""
    if v is None:
        return ""
    v = Decimal(v)
    intero, _, decimali = f"{v:,.3f}".partition(".")
    decimali = decimali.rstrip("0")                  # 3,300 -> 3,3 · 9.302,020 -> 9.302,02 · 650.000,000 -> 650.000
    return intero.replace(",", ".") + ("," + decimali if decimali else "")


# ---------------------------------------------------------------- elenco

@login_required
def rebate(request):
    """Le icone dei fornitori, il totale del rebate previsto e chi è vicino alla soglia successiva."""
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
    elenco = sorted(servizio.stati(oggi), key=lambda s: s.nome.lower())
    vicini = sorted((s for s in elenco if s.vicino), key=lambda s: -s.avanzamento)
    return render(request, "web/rebate.html", {
        "stati": elenco, "vicini": vicini, "vicino_da": servizio.soglia_vicino(), "oggi": oggi,
        "tot_previsto": sum((s.rebate_previsto for s in elenco), ZERO),
        "tot_fatturato": sum((s.fatturato for s in elenco), ZERO),
        "senza_fornitore": [s for s in elenco if not s.fornitori],
    })


# ---------------------------------------------------------------- scheda di un fornitore

class _Errori(Exception):
    pass


def _leggi_scheda(request):
    """I dati scritti nella pagina (anche non salvati) -> dict; _Errori se qualcosa non si legge."""
    p = request.POST
    errori = []

    def num(testo, etichetta):
        try:
            return servizio.leggi_numero(testo)
        except ValueError:
            errori.append(f"{etichetta}: \"{testo}\" non è un numero")
            return None

    righe = []
    da_l, a_l, pr_l, ap_l = (p.getlist(k) for k in ("riga_da", "riga_a", "riga_premio", "riga_applicazione"))
    validi = {k for k, _ in ScaglioneRebate.APPLICAZIONI}
    for i, (da, a, pr, ap) in enumerate(zip(da_l, a_l, pr_l, ap_l), start=1):
        if not (da.strip() or a.strip() or pr.strip()):
            continue
        ap = ap if ap in validi else "totale"
        r = ScaglioneRebate(ordine=len(righe), applicazione=ap,
                            soglia=num(da, f"Riga {i}, da") or ZERO, soglia_fino=num(a, f"Riga {i}, a"))
        valore = num(pr, f"Riga {i}, premio")
        if valore is None and not pr.strip():
            errori.append(f"Riga {i}: manca il premio")
        if ap == "fisso":
            r.importo_fisso = valore
        else:
            r.percentuale = valore
        righe.append(r)
    dati = {
        "nome": p.get("nome", "").strip(),
        "righe": righe,
        "fatturato_manuale": num(p.get("fatturato_manuale", ""), "Fatturato YTD"),
        "previsione_manuale": num(p.get("previsione_manuale", ""), "Previsione al 31/12"),
        "note": p.get("note", "").strip(),
        "fornitori_ids": [int(x) for x in p.getlist("fornitore") if x.isdigit()],
        "aggiungi": p.get("aggiungi_fornitore", "").strip(),
    }
    if errori:
        raise _Errori(errori)
    return dati


def _fornitori_scelti(dati, crea=False):
    """I fornitori collegati: quelli spuntati + quello scritto in "Aggiungi" (registrato se è nuovo e crea=True)."""
    scelti = list(Fornitore.objects.filter(pk__in=dati["fornitori_ids"]))
    nuovo = None
    if dati["aggiungi"]:
        f = servizio.trova_fornitore(dati["aggiungi"])
        if f is None and crea:
            f, _ = servizio.registra_fornitore(dati["aggiungi"])
            nuovo = f
        if f is not None and f not in scelti:
            scelti.append(f)
    return scelti, nuovo


def _previsione_json(stato):
    return {
        "fatturato_calcolato": _euro(stato.fatturato_calcolato),
        "previsione_calcolata": _euro(stato.previsione_calcolata),
        "fatturato": _euro(stato.fatturato),
        "previsione": _euro(stato.previsione),
        "rebate_previsto": _euro(stato.rebate_previsto),
        "soglia_successiva": _euro(stato.soglia_successiva) if stato.soglia_successiva is not None
        else "Ultima soglia raggiunta",
        "rebate_soglia_successiva": _euro(stato.rebate_soglia_successiva),
        "mancante": _euro(stato.mancante),
        "aggiunta_fatturato": _aggiunta(stato.aggiunta_fatturato, stato.fatturato) if stato.fatturato_a_mano else "",
        "aggiunta_previsione": _aggiunta(stato.aggiunta_previsione, stato.previsione)
        if stato.previsione_a_mano else "",
    }


def _aggiunta(importo, totale):
    """Sotto un valore scritto a mano: le fatture registrate dopo che gli si sono sommate."""
    if not importo:
        return "le fatture registrate da adesso in poi si sommano"
    return f"+ {_euro(importo)} di fatture registrate dopo = {_euro(totale)}"


@login_required
def rebate_fornitore(request, pk=None):
    """Tabella delle soglie (da – a, premio, applicazione) e Previsione, tutto modificabile."""
    _solo_responsabili(request)
    acc = get_object_or_404(AccordoRebate.objects.prefetch_related("fornitori", "scaglioni"), pk=pk) if pk else None
    oggi = date.today()
    if request.method == "POST":
        try:
            dati = _leggi_scheda(request)
        except _Errori as e:
            for testo in e.args[0]:
                messages.error(request, testo)
            return _mostra(request, acc, oggi, request.POST)
        if not dati["nome"]:
            messages.error(request, "Scrivi il nome del fornitore.")
            return _mostra(request, acc, oggi, request.POST)
        doppio = AccordoRebate.objects.filter(nome__iexact=dati["nome"]).exclude(pk=acc.pk if acc else None).first()
        if doppio:
            messages.error(request, f"C'è già il rebate di \"{doppio.nome}\": aprilo dall'elenco.")
            return _mostra(request, acc, oggi, request.POST)
        with transaction.atomic():
            nuovo_accordo = acc is None
            acc = acc or AccordoRebate()
            acc.nome = dati["nome"][:150]
            acc.note = dati["note"]
            adesso = timezone.now()
            prima = (acc.fatturato_manuale, acc.previsione_manuale) if acc.anno_manuale == oggi.year else (None, None)
            # un valore scritto a mano cambiato riparte da adesso: si sommano le fatture registrate da qui in poi
            if dati["fatturato_manuale"] is None:
                acc.fatturato_manuale_il = None
            elif dati["fatturato_manuale"] != prima[0] or acc.fatturato_manuale_il is None:
                acc.fatturato_manuale_il = adesso
            if dati["previsione_manuale"] is None:
                acc.previsione_manuale_il = None
            elif dati["previsione_manuale"] != prima[1] or acc.previsione_manuale_il is None:
                acc.previsione_manuale_il = adesso
            acc.fatturato_manuale = dati["fatturato_manuale"]
            acc.previsione_manuale = dati["previsione_manuale"]
            acc.anno_manuale = oggi.year if (dati["fatturato_manuale"] is not None
                                             or dati["previsione_manuale"] is not None) else None
            acc.save()
            if nuovo_accordo and not dati["fornitori_ids"] and not dati["aggiungi"]:
                dati["aggiungi"] = dati["nome"]             # nuovo rebate: il fornitore è quello del nome
            scelti, registrato = _fornitori_scelti(dati, crea=True)
            acc.fornitori.set(scelti)
            acc.scaglioni.all().delete()
            for r in dati["righe"]:
                r.accordo = acc
            ScaglioneRebate.objects.bulk_create(dati["righe"])
        registra(request, "rebate", acc.nome, "nuovo" if nuovo_accordo else "modificato")
        messages.success(request, f"Rebate di {acc.nome} salvato.")
        if registrato:
            messages.info(request, f"Fornitore nuovo registrato: {registrato.denominazione}. Completalo in Fornitori.")
        return redirect("web:rebate_fornitore", pk=acc.pk)
    return _mostra(request, acc, oggi)


def _mostra(request, acc, oggi, dati_post=None):
    stato = servizio.stato_accordo(acc, oggi) if acc else None
    if dati_post is not None:                      # dopo un errore si rimostra quello che era stato scritto
        p = dati_post
        righe = [{"da": d, "a": a, "premio": pr, "applicazione": ap} for d, a, pr, ap in zip(
            p.getlist("riga_da"), p.getlist("riga_a"), p.getlist("riga_premio"), p.getlist("riga_applicazione"))]
        valori = {"nome": p.get("nome", ""), "fatturato_manuale": p.get("fatturato_manuale", ""),
                  "previsione_manuale": p.get("previsione_manuale", ""), "note": p.get("note", "")}
    else:
        righe = [{"da": _numero_campo(r.soglia), "a": _numero_campo(r.soglia_fino),
                  "premio": _numero_campo(r.importo_fisso if r.applicazione == "fisso" else r.percentuale),
                  "applicazione": r.applicazione} for r in (acc.scaglioni.all() if acc else [])]
        f_man, p_man = servizio.valori_manuali(acc, oggi.year) if acc else (None, None)
        valori = {"nome": acc.nome if acc else "", "fatturato_manuale": _numero_campo(f_man),
                  "previsione_manuale": _numero_campo(p_man), "note": acc.note if acc else ""}
    if not righe:
        righe = [{"da": "", "a": "", "premio": "", "applicazione": "totale"}]
    return render(request, "web/rebate_fornitore.html", {
        "acc": acc, "stato": stato, "righe": righe, "valori": valori, "oggi": oggi,
        "previsione": _previsione_json(stato) if stato else None,
        "applicazioni": ScaglioneRebate.APPLICAZIONI,
        "tutti_fornitori": Fornitore.objects.order_by("denominazione").values_list("denominazione", flat=True),
    })


@login_required
@require_POST
def rebate_calcola(request):
    """La Previsione con quello che è scritto adesso nella pagina (non salvato): la pagina si aggiorna da sola."""
    _solo_responsabili(request)
    try:
        dati = _leggi_scheda(request)
    except _Errori as e:
        return JsonResponse({"errori": e.args[0]})
    oggi = date.today()
    acc = AccordoRebate.objects.filter(pk=request.POST.get("pk") or 0).first() or AccordoRebate(nome=dati["nome"])
    if acc.pk is None and not dati["fornitori_ids"] and not dati["aggiungi"]:
        dati["aggiungi"] = dati["nome"]
    fornitori, _ = _fornitori_scelti(dati)
    fatturati = servizio.fatturati_fornitori(oggi.year, [f.pk for f in fornitori]) if fornitori else {}
    calcolato = sum((fatturati.get(f.pk, ZERO) for f in fornitori), ZERO)
    stato = servizio.calcola_stato(acc, dati["righe"], fornitori, calcolato, oggi, servizio.soglia_vicino(),
                                   dati["fatturato_manuale"], dati["previsione_manuale"],
                                   servizio.aggiunte(acc, fornitori, oggi.year, dati["fatturato_manuale"],
                                                     dati["previsione_manuale"]))
    return JsonResponse({"errori": [], **_previsione_json(stato)})


@login_required
@require_POST
def rebate_elimina(request, pk):
    _solo_responsabili(request)
    acc = get_object_or_404(AccordoRebate, pk=pk)
    nome = acc.nome
    acc.delete()
    registra(request, "rebate eliminato", nome)
    messages.success(request, f"Rebate di {nome} eliminato (il fornitore resta).")
    return redirect("web:rebate")


# ---------------------------------------------------------------- importazione Excel dei rebate

def _file_excel(request):
    f = request.FILES.get("file")
    if f is None:
        return None
    if f.size > 10 * 1024 * 1024 or not f.name.lower().endswith((".xlsx", ".xlsm")):
        messages.error(request, "Carica un file Excel (.xlsx) fino a 10 MB.")
        return None
    return f


@login_required
def importa_rebate(request):
    """Carica il file Excel dei rebate (FORNITORE | SOGLIA FATTURATO | PREMIO | APPLICAZIONE)."""
    _solo_responsabili(request)
    esito = None
    if request.method == "POST":
        f = _file_excel(request)
        if f is not None:
            try:
                esito = servizio.importa_rebate(f.name, f.read())
                registra(request, "rebate importati", f.name, f"{esito['creati']} nuovi, {esito['aggiornati']} aggiornati")
            except Exception as exc:
                messages.error(request, f"File non leggibile: {exc if isinstance(exc, ValueError) else type(exc).__name__}")
    return render(request, "web/importa_rebate.html", {"esito": esito})


# ---------------------------------------------------------------- regole trasporti

COLONNE_TRASPORTI = ["Fornitore", "Costo trasporto 1", "Costo trasporto 2", "Porto Franco", "Note", "Note LEO"]


def _fornitori_trasporti():
    from django.db.models import Q
    return (Fornitore.objects.filter(~Q(trasporto_costo="") | ~Q(trasporto_costo_2="") | Q(porto_franco__isnull=False)
                                     | ~Q(condizioni_note="") | ~Q(condizioni_trattativa=""))
            .order_by("denominazione"))


@login_required
def trasporti(request):
    """Tabella delle regole di trasporto dei fornitori, tutta modificabile. Sono gli stessi dati della voce
    Trasporti nella scheda di ogni fornitore."""
    _solo_responsabili(request)
    esito = None
    if request.method == "POST" and request.POST.get("azione") == "importa":
        f = _file_excel(request)
        if f is not None:
            try:
                esito = servizio.importa_condizioni(f.name, f.read())
                registra(request, "regole trasporti", f.name,
                         f"{esito['aggiornati']} fornitori aggiornati, {esito['creati']} registrati")
                messages.success(request, f"Importate le regole di {esito['aggiornati']} fornitori"
                                 + (f", {esito['creati']} fornitori nuovi registrati" if esito["creati"] else "") + ".")
            except Exception as exc:
                messages.error(request, f"File non leggibile: {exc if isinstance(exc, ValueError) else type(exc).__name__}")
        return redirect("web:trasporti")
    if request.method == "POST" and request.POST.get("azione") == "salva":
        return _salva_trasporti(request)
    return render(request, "web/trasporti.html", {
        "fornitori": _fornitori_trasporti(),
        "tutti_fornitori": Fornitore.objects.order_by("denominazione").values_list("denominazione", flat=True),
    })


def _porto_franco(testo):
    """'150' -> 150 · '' / 'No' -> None"""
    t = (testo or "").strip()
    if not t or t.lower() in ("no", "nessuno", "-", "—"):
        return None
    return servizio.leggi_numero(t)


def _salva_trasporti(request):
    p = request.POST
    errori, cambiati, registrati = [], 0, []
    with transaction.atomic():
        for pk in p.getlist("pk"):
            f = Fornitore.objects.filter(pk=pk).first()
            if f is None:
                continue
            if p.get(f"togli_{pk}"):
                f.trasporto_costo = f.trasporto_costo_2 = f.condizioni_note = f.condizioni_trattativa = ""
                f.porto_franco = None
                f.save()
                cambiati += 1
                continue
            try:
                porto = _porto_franco(p.get(f"porto_{pk}"))
            except ValueError:
                errori.append(f"{f.denominazione}: il porto franco \"{p.get(f'porto_{pk}')}\" non è un numero")
                continue
            nuovi = {"trasporto_costo": p.get(f"costo1_{pk}", "").strip()[:100],
                     "trasporto_costo_2": p.get(f"costo2_{pk}", "").strip()[:100],
                     "porto_franco": porto,
                     "condizioni_note": p.get(f"note_{pk}", "").strip(),
                     "condizioni_trattativa": p.get(f"noteleo_{pk}", "").strip()}
            if any(getattr(f, k) != v for k, v in nuovi.items()):
                for k, v in nuovi.items():
                    setattr(f, k, v)
                f.save()
                cambiati += 1
        # righe nuove
        for nome, c1, c2, porto, note, leo in zip(*(p.getlist(k) for k in (
                "nuovo_nome", "nuovo_costo1", "nuovo_costo2", "nuovo_porto", "nuovo_note", "nuovo_noteleo"))):
            if not nome.strip():
                continue
            try:
                porto_v = _porto_franco(porto)
            except ValueError:
                errori.append(f"{nome}: il porto franco \"{porto}\" non è un numero")
                continue
            f, creato = servizio.registra_fornitore(nome, origine="trasporti")
            if creato:
                registrati.append(f.denominazione)
            f.trasporto_costo, f.trasporto_costo_2 = c1.strip()[:100], c2.strip()[:100]
            f.porto_franco, f.condizioni_note, f.condizioni_trattativa = porto_v, note.strip(), leo.strip()
            f.save()
            cambiati += 1
    for e in errori:
        messages.error(request, e)
    if cambiati:
        registra(request, "regole trasporti", "modifica", f"{cambiati} fornitori")
        messages.success(request, f"Regole di trasporto salvate ({cambiati} fornitori).")
    elif not errori:
        messages.info(request, "Nessuna modifica da salvare.")
    if registrati:
        messages.info(request, f"Fornitori nuovi registrati: {', '.join(registrati)}. Completali in Fornitori.")
    return redirect("web:trasporti")


@login_required
def trasporti_excel(request):
    """Esporta le regole di trasporto in Excel, con le stesse colonne del file "Trasporti Acquisti"."""
    _solo_responsabili(request)
    import io

    import openpyxl
    from openpyxl.styles import Font

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Trasporti"
    ws.append(COLONNE_TRASPORTI)
    for c in ws[1]:
        c.font = Font(bold=True)
    for f in _fornitori_trasporti():
        ws.append([f.denominazione, f.trasporto_costo, f.trasporto_costo_2,
                   float(f.porto_franco) if f.porto_franco is not None else "No",
                   f.condizioni_note, f.condizioni_trattativa])
    for col, larghezza in zip("ABCDEF", (34, 24, 24, 14, 40, 40)):
        ws.column_dimensions[col].width = larghezza
    buf = io.BytesIO()
    wb.save(buf)
    resp = HttpResponse(buf.getvalue(),
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="Regole trasporti {date.today():%Y-%m-%d}.xlsx"'
    return resp
