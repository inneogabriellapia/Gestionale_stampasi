"""Copia dai PC dell'ufficio: i PC con OneDrive sincronizzato mandano al server i file nuovi delle cartelle
FATTURE e ORDINI (programma attiva_copia_onedrive.cmd, ogni ora). Il server li tiene con gli stessi percorsi
di OneDrive, così la lettura riconosce i file già letti in passato.

Ogni PC ha una sua chiave: permette SOLO di mandare file in questa cartella (niente lettura né cancellazione).
"""
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

log = logging.getLogger(__name__)

MAX_MB = int(os.environ.get("COPIA_PC_MAX_MB", "200"))
_ESCLUSI = re.compile(r"(^~\$|^\.|\.(tmp|lnk|ini)$)", re.I)


def cartella_copia() -> Path:
    return Path(settings.CARTELLA_LOCALE) / "onedrive"


def cartella_da_copiare(nome: str) -> bool:
    n = nome.upper()
    return ("FATTUR" in n or "ORDIN" in n) and "TIMBR" not in n


def percorso_valido(rel: str):
    """Il percorso sicuro dentro la cartella copia, oppure None (fuori cartella, cartella non ammessa, file escluso)."""
    rel = (rel or "").replace("\\", "/").strip()
    parti = rel.split("/")
    if not rel or len(rel) > 900 or rel.startswith("/") or len(parti) < 2:
        return None
    if any(p in ("", ".", "..") or ":" in p or "\x00" in p for p in parti):
        return None
    if not cartella_da_copiare(parti[0]) or _ESCLUSI.search(parti[-1]):
        return None
    base = cartella_copia().resolve()
    p = (base / Path(*parti)).resolve()
    return p if base in p.parents else None


# --------------------------------------------------------------------------------- chiavi dei PC
def _hash(chiave: str) -> str:
    return hashlib.sha256(chiave.strip().encode()).hexdigest()


def nuova_chiave(nome: str):
    """Crea un PC e restituisce (pc, chiave). La chiave si vede solo adesso: nel database resta solo l'impronta."""
    from .models import PCCopia
    chiave = "SPC-" + secrets.token_urlsafe(18)
    pc = PCCopia.objects.create(nome=(nome.strip() or "PC")[:100], chiave_hash=_hash(chiave))
    return pc, chiave


def _pc(request):
    from .models import PCCopia
    chiave = request.META.get("HTTP_X_CHIAVE", "")
    if not chiave:
        return None
    pc = PCCopia.objects.filter(chiave_hash=_hash(chiave), attivo=True).first()
    if pc:
        pc.ultimo_contatto = timezone.now()
        pc.ultimo_ip = getattr(request, "ip_client", "")[:45]
        pc.save(update_fields=["ultimo_contatto", "ultimo_ip"])
    return pc


def _vietato():
    return JsonResponse({"errore": "chiave non valida o revocata: generane una nuova in Leggi da OneDrive"}, status=403)


# --------------------------------------------------------------------------------- servizi chiamati dai PC
@csrf_exempt
def stato(request):
    pc = _pc(request)
    if not pc:
        return _vietato()
    return JsonResponse({"pc": pc.nome, "versione": settings.VERSIONE_GESTIONALE, "max_mb": MAX_MB})


def _gia_presente(p: Path, dimensione, modificato):
    try:
        st = p.stat()
    except OSError:
        return False
    return st.st_size == dimensione and abs(st.st_mtime - modificato) <= 2


def _json_corpo(request):
    """Il corpo JSON mandato dal programma dei PC. Il programma fino alla v55 lo mandava per errore come numeri
    separati da spazi ("123 34 102 ..." = i byte del JSON): si accetta anche così, per non dover reinstallare i PC."""
    corpo = request.body.strip()
    if corpo[:1].isdigit() and re.fullmatch(rb"[0-9\s]+", corpo):
        corpo = bytes(int(x) for x in corpo.split())      # oltre 255 -> ValueError: "non leggibile"
    return json.loads(corpo.decode("utf-8") or "{}")


@csrf_exempt
def elenco(request):
    """Il PC manda l'elenco dei suoi file ({file: [{p, d, m}]}); il server risponde con quelli che gli mancano:
    prima quelli mai letti ("nuovi"), poi quelli già letti in passato ma senza copia qui ("vecchi")."""
    from .models import FileOneDrive
    if request.method != "POST":
        return JsonResponse({"errore": "usa POST"}, status=405)
    if not _pc(request):
        return _vietato()
    try:
        voci = _json_corpo(request).get("file") or []
        if not isinstance(voci, list):
            raise ValueError("file non è un elenco")
    except (ValueError, UnicodeDecodeError, AttributeError):
        log.warning("Copia dai PC: elenco non leggibile (%s byte, inizio %r)", len(request.body), request.body[:60])
        return JsonResponse({"errore": "elenco non leggibile"}, status=400)
    mancanti = []
    for v in voci[:5000]:
        try:
            rel, dim, mod = str(v["p"]), int(v["d"]), float(v["m"])
        except (KeyError, TypeError, ValueError):
            continue
        p = percorso_valido(rel)
        if p is None or dim > MAX_MB * 1024 * 1024 or _gia_presente(p, dim, mod):
            continue
        mancanti.append((rel, dim, mod))
    letti = set(FileOneDrive.objects.filter(percorso__in=[f"od/{r}" for r, _, _ in mancanti] + [r for r, _, _ in mancanti])
                .values_list("percorso", flat=True))
    nuovi, vecchi = [], []
    for rel, dim, mod in mancanti:
        (vecchi if (f"od/{rel}" in letti or rel in letti) else nuovi).append(rel)
    return JsonResponse({"nuovi": nuovi, "vecchi": vecchi})


@csrf_exempt
def ricevi(request):
    """Un file: corpo = contenuto, X-Percorso = percorso in base64 (UTF-8), X-Modificato = data (secondi Unix)."""
    if request.method != "POST":
        return JsonResponse({"errore": "usa POST"}, status=405)
    pc = _pc(request)
    if not pc:
        return _vietato()
    try:
        rel = base64.b64decode(request.META.get("HTTP_X_PERCORSO", "")).decode("utf-8")
        mod = float(request.META.get("HTTP_X_MODIFICATO", "0"))
        lunghezza = int(request.META.get("CONTENT_LENGTH") or 0)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"errore": "intestazioni non valide"}, status=400)
    p = percorso_valido(rel)
    if p is None:
        return JsonResponse({"errore": "percorso non ammesso (solo cartelle FATTURE e ORDINI, niente TIMBRO)"}, status=400)
    if lunghezza > MAX_MB * 1024 * 1024:
        return JsonResponse({"errore": f"file oltre {MAX_MB} MB"}, status=413)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".arrivo_", dir=p.parent)
    ricevuti = 0
    try:
        with os.fdopen(fd, "wb") as f:
            while ricevuti < lunghezza:
                blocco = request.read(min(1024 * 1024, lunghezza - ricevuti))
                if not blocco:
                    break
                f.write(blocco)
                ricevuti += len(blocco)
        if ricevuti != lunghezza:
            raise OSError(f"file arrivato a metà ({ricevuti} di {lunghezza} byte)")
        os.utime(tmp, (mod, mod))
        os.replace(tmp, p)                    # due PC insieme: vince l'ultimo, il file è comunque intero
    except OSError as exc:
        Path(tmp).unlink(missing_ok=True)
        return JsonResponse({"errore": str(exc)}, status=500)
    from django.db.models import F

    from .models import PCCopia
    PCCopia.objects.filter(pk=pc.pk).update(file_ricevuti=F("file_ricevuti") + 1)
    return JsonResponse({"ok": True})


@csrf_exempt
def fine(request):
    """Il PC ha finito il giro: si salva l'esito e, se sono arrivati file, parte la lettura."""
    if request.method != "POST":
        return JsonResponse({"errore": "usa POST"}, status=405)
    pc = _pc(request)
    if not pc:
        return _vietato()
    try:
        dati = _json_corpo(request)
        if not isinstance(dati, dict):
            dati = {}
    except (ValueError, UnicodeDecodeError):
        dati = {}
    inviati, errori, restano = (int(dati.get(k) or 0) for k in ("inviati", "errori", "restano"))
    testo = f"{timezone.localtime():%d/%m %H:%M} · {inviati} file mandati"
    if restano:
        testo += f", {restano} da mandare al prossimo giro"
    if errori:
        testo += f", {errori} non riusciti"
    pc.ultimo_esito = testo[:300]
    pc.save(update_fields=["ultimo_esito"])
    if inviati:
        leggi_in_background()
    return JsonResponse({"ok": True})


def leggi_in_background():
    """Lettura automatica dei file arrivati (solo nuovi o cambiati), se non ce n'è già una in corso."""
    def lavoro():
        from django.db import close_old_connections

        from .importa_onedrive import avvia, cartelle_salvate, in_corso
        try:
            close_old_connections()
            presenti = sorted(c.name for c in cartella_copia().iterdir() if c.is_dir())
            cartelle = [c for c in cartelle_salvate() if c in presenti] or presenti
            if cartelle and not in_corso():
                avvia(cartelle, "copia dai PC", automatica=True, in_background=False)
        except Exception:
            log.exception("Lettura dopo la copia dai PC non riuscita")
        finally:
            close_old_connections()

    threading.Thread(target=lavoro, name="lettura-copia-pc", daemon=True).start()


def programma(request):
    """Il programma da lanciare una volta su ogni PC (uguale per tutti: la chiave si inserisce all'avvio)."""
    file = Path(settings.BASE_DIR) / "attiva_copia_onedrive.cmd"
    if not file.exists():
        return HttpResponse("Il programma per i PC non è sul server: chiedilo a chi gestisce il gestionale.",
                            content_type="text/plain; charset=utf-8", status=404)
    testo = file.read_bytes()
    r = HttpResponse(testo, content_type="application/octet-stream")
    r["Content-Disposition"] = 'attachment; filename="attiva_copia_onedrive.cmd"'
    return r
