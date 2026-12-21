"""
Lettura automatica delle cartelle OneDrive: ogni PDF/XML viene passato all'importazione documenti come se fosse
stato trascinato nel gestionale, con in più le informazioni date dal nome della cartella.

  "ANDA FATTURE"            -> fatture ricevute dal fornitore ANDA
  "ANDA FATTURE +TIMBRO"    -> copie timbrate delle stesse fatture: escluse di base (sarebbero doppioni)
  "MID OCEAN ORDINI"        -> conferme d'ordine del fornitore MID OCEAN
  "01. VENDITE"             -> fatture emesse e ordini dei clienti
  altre cartelle            -> riconoscimento automatico (escluse di base)

- I fornitori che non esistono ancora vengono creati dal nome della cartella; la partita IVA viene imparata
  dal primo documento che la contiene.
- I documenti NON vengono copiati: fatture e ordini restano collegati al file su OneDrive ("od/<percorso>").
- Ogni file letto è annotato (FileOneDrive): alla lettura successiva si leggono solo i file nuovi o cambiati.
- Finita la lettura si rifà il matching dei codici; margini e cruscotto si aggiornano da soli.
"""
import logging
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from .archivio_locale import PREFISSO_DOC, radice
from .models import FileOneDrive, ImportazioneOneDrive
from .onedrive import _da_ignorare

log = logging.getLogger("stampasi")
ESTENSIONI = {".pdf", ".xml", ".p7m", ".jpg", ".jpeg", ".png"}
RE_CARTELLA = re.compile(
    r"^(?P<nome>.+?)\s+(?P<tipo>FATTUR[AE]|ORDIN[IE]|CONFERM[AE](?:\s+D.?\s*ORDINE)?)(?P<timbro>\s*\+?\s*TIMBR\w*)?\s*$",
    re.I)
TIPI = {
    "fatture": ("Fatture ricevute", "passiva", True),
    "timbrate": ("Copie timbrate: non si leggono (sarebbero doppioni)", "", False),
    "ordini": ("Conferme d'ordine fornitore", "ordine_fornitore", True),
    # su OneDrive ci sono solo documenti RICEVUTI: tutto si legge come fattura ricevuta (o conferma d'ordine)
    "vendite": ("Documenti ricevuti (fatture dei fornitori)", "passiva", False),
    "altro": ("Documenti ricevuti: fornitore dal nome del file o dal testo", "passiva", False),
}
_lock = threading.Lock()


def classifica(nome):
    """{tipo, fornitore, etichetta, destinazione, predefinita} per una cartella principale di OneDrive."""
    m = RE_CARTELLA.match(nome.strip())
    if m:
        tipo = "timbrate" if m.group("timbro") else ("fatture" if m.group("tipo").upper().startswith("FATTUR") else "ordini")
        fornitore = m.group("nome").strip(" -_.")
    elif re.search(r"vendit|clienti|commesse", nome, re.I):
        tipo, fornitore = "vendite", ""
    else:
        tipo, fornitore = "altro", ""
    etichetta, destinazione, predefinita = TIPI[tipo]
    return {"tipo": tipo, "fornitore": fornitore, "etichetta": etichetta, "destinazione": destinazione,
            "predefinita": predefinita}


def cartelle_principali():
    base = radice()
    if base is None:
        return []
    out = []
    try:
        voci = sorted(os.scandir(base), key=lambda v: v.name.lower())
    except OSError:
        return []
    for v in voci:
        try:
            if v.is_dir() and not v.is_symlink() and not v.name.startswith("."):
                out.append({"nome": v.name, **classifica(v.name)})
        except OSError:
            continue
    return out


def _norm(testo):
    return re.sub(r"[^a-z0-9]", "", (testo or "").lower())


def fornitore_per_cartella(nome):
    """Il fornitore che corrisponde al nome della cartella; se non esiste lo crea. -> (fornitore, creato)"""
    from anagrafiche.models import Fornitore
    from anagrafiche.predefiniti import FORNITORI, assicura_fornitore

    n = _norm(nome)
    if not n:
        return None, False
    if n in FORNITORI:
        return assicura_fornitore(n), False
    for f in Fornitore.objects.all():
        nomi = [_norm(x) for x in [f.denominazione, *f.alias_riconoscimento.split(",")] if _norm(x)]
        if n in nomi or (len(n) >= 4 and any(x.startswith(n) for x in nomi)):
            return f, False
    f = Fornitore.objects.create(denominazione=nome.strip()[:200], alias_riconoscimento=nome.strip()[:300],
                                 note="Creato automaticamente dalla cartella OneDrive")
    return f, True


RE_ORDINE = re.compile(r"conferma|ordin|order|\bod[ _-]|\boc[ _-]", re.I)
RE_FATTURA = re.compile(r"fattur|invoice|rechnung|factur|nota[ _-]?(?:di[ _-])?credito|credit[ _-]?note", re.I)


def nomi_fornitori():
    """Nomi normalizzati -> nome da usare: dalle cartelle "<FORNITORE> FATTURE/ORDINI" e dai fornitori registrati."""
    from anagrafiche.models import Fornitore

    nomi = {}
    for f in Fornitore.objects.filter(attivo=True):
        for x in [f.denominazione.split()[0] if f.denominazione else "", *f.alias_riconoscimento.split(",")]:
            if len(_norm(x)) >= 4:
                nomi.setdefault(_norm(x), x.strip())
    for c in cartelle_principali():
        if c["fornitore"] and len(_norm(c["fornitore"])) >= 3:
            nomi[_norm(c["fornitore"])] = c["fornitore"]
    return sorted(nomi.items(), key=lambda x: -len(x[0]))


def fornitore_da_percorso(rel, nomi):
    """Nome del fornitore citato nel nome del file o delle sue cartelle (es. "MIDOCEAN_… .pdf" -> "MID OCEAN")."""
    parti = rel.split("/")
    for parte in reversed(parti):
        n = _norm(parte)
        for chiave, nome in nomi:
            if n.startswith(chiave) or (len(chiave) >= 5 and chiave in n):
                return nome
    return ""


def destinazione_file(info, rel, nomi):
    """(destinazione, nome fornitore) per un file, combinando cartella principale e nome del file."""
    if info["destinazione"] == "passiva" and not info["fornitore"]:
        fornitore = fornitore_da_percorso(rel, nomi)
        nome_file = rel.rsplit("/", 1)[-1]
        if RE_ORDINE.search(nome_file) and not RE_FATTURA.search(nome_file):
            return "ordine_fornitore", fornitore
        return "passiva", fornitore
    if info["destinazione"] in ("passiva", "ordine_fornitore"):
        nome_file = rel.rsplit("/", 1)[-1]
        if info["destinazione"] == "passiva" and RE_ORDINE.search(nome_file) and not RE_FATTURA.search(nome_file):
            return "ordine_fornitore", info["fornitore"]
        return info["destinazione"], info["fornitore"]
    if info["destinazione"] == "auto":
        fornitore = fornitore_da_percorso(rel, nomi)
        if fornitore:
            nome_file = rel.rsplit("/", 1)[-1]
            if RE_ORDINE.search(nome_file) and not RE_FATTURA.search(nome_file):
                return "ordine_fornitore", fornitore
            return "passiva", fornitore
    return info["destinazione"], ""


def _file_della_cartella(base: Path, nome_cartella):
    for cartella, sotto, nomi in os.walk(base / nome_cartella):
        sotto[:] = [s for s in sotto if not s.startswith(".") and not os.path.islink(os.path.join(cartella, s))]
        for n in nomi:
            if _da_ignorare(n) or n.startswith(".") or Path(n).suffix.lower() not in ESTENSIONI:
                continue
            p = Path(cartella, n)
            try:
                st = p.stat()
            except OSError:
                continue
            yield p, p.relative_to(base).as_posix(), st.st_size, st.st_mtime


# la lettura che sta girando adesso in questo server (None = nessuna)
_VIVA = {"pk": None}


def in_corso():
    # una lettura ferma da 15 minuti è rimasta aperta da un server spento: si chiude. Quella che gira davvero in
    # questo server no, anche se un passaggio lungo (es. il matching dopo tante fatture nuove) non la aggiorna
    limite = timezone.now() - timedelta(minutes=15)
    ImportazioneOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop"], aggiornata_il__lt=limite).exclude(
        pk=_VIVA["pk"] or 0).update(stato="fermata", finita_il=timezone.now())
    return ImportazioneOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop"]).first()


def rimetti_da_rileggere(cartelle):
    """I documenti di queste cartelle ancora "da controllare" vengono riletti (con le regole aggiornate)."""
    from fatture.models import DocumentoDaConfermare

    n = 0
    for cartella in cartelle:
        for b in DocumentoDaConfermare.objects.filter(stato="aperto", file__startswith=f"{PREFISSO_DOC}{cartella}/"):
            FileOneDrive.objects.filter(percorso=b.file.name[len(PREFISSO_DOC):]).delete()
            b.delete()      # il file è su OneDrive: nello storage non c'è niente da cancellare
            n += 1
    return n


def cancella_registrati(cartelle):
    """Cancella tutto quello che è stato registrato leggendo queste cartelle (fatture, ordini, allegati,
    documenti da controllare) e il ricordo dei file letti, per rileggerle da zero con le regole aggiornate.
    I file su OneDrive NON vengono toccati. Restituisce il numero di fatture cancellate."""
    from django.db import transaction
    from django.db.models import Max

    from fatture.models import DocumentoDaConfermare, Fattura, Numeratore
    from ordini.models import AllegatoCommessa, OrdineFornitore

    from anagrafiche.models import Cliente, Fornitore

    n = 0
    with transaction.atomic():
        for cartella in cartelle:
            pref = f"{PREFISSO_DOC}{cartella}/"
            n += Fattura.objects.filter(documento__startswith=pref).count()
            Fattura.objects.filter(documento__startswith=pref).delete()
            OrdineFornitore.objects.filter(documento__startswith=pref).delete()
            AllegatoCommessa.objects.filter(file__startswith=pref).delete()
            DocumentoDaConfermare.objects.filter(file__startswith=pref).delete()
            FileOneDrive.objects.filter(percorso__startswith=f"{cartella}/").delete()
        # aziende create in automatico dai documenti e rimaste senza documenti
        for Modello in (Fornitore, Cliente):
            for a in Modello.objects.filter(note__startswith="Creato automaticamente"):
                if not any(r.get_accessor_name() and getattr(a, r.get_accessor_name()).exists()
                           for r in Modello._meta.related_objects if not r.one_to_one):
                    a.delete()
        # i protocolli ripartono dall'ultimo rimasto (niente buchi in fondo alla numerazione)
        for num in Numeratore.objects.filter(registro__in=["ACQ", "INT"]):
            campo = "protocollo" if num.registro == "ACQ" else "protocollo_integrazione"
            ultimo = Fattura.objects.filter(direzione="passiva", data_registrazione__year=num.anno).aggregate(
                m=Max(campo))["m"] or 0
            if ultimo < num.ultimo:
                num.ultimo = ultimo
                num.save(update_fields=["ultimo"])
    return n


def avvia(cartelle, utente="", automatica=False, in_background=True, rileggi=False, da_zero=False):
    if radice() is None:
        raise RuntimeError("Cartella OneDrive non trovata su questo PC.")
    principali = cartelle_principali()
    valide = {c["nome"] for c in principali if c["tipo"] != "timbrate"}
    timbrate = [c["nome"] for c in principali if c["tipo"] == "timbrate"]
    cartelle = [c for c in cartelle if c in valide]
    if not cartelle:
        raise RuntimeError("Scegli almeno una cartella da leggere.")
    with _lock:
        if in_corso():
            raise RuntimeError("C'è già una lettura in corso.")
        if not automatica:
            # da OneDrive non arrivano fatture emesse: quelle registrate così in passato si tolgono
            from fatture.models import Fattura
            Fattura.objects.filter(direzione="attiva", documento__startswith=PREFISSO_DOC).delete()
        if not automatica and timbrate:
            # le copie timbrate eventualmente lette in passato sono doppioni: si tolgono
            cancella_registrati(timbrate)
        if da_zero:
            cancella_registrati(cartelle)
        elif rileggi:
            rimetti_da_rileggere(cartelle)
        imp = ImportazioneOneDrive.objects.create(utente=utente[:150], automatica=automatica, cartelle=cartelle)
    if not in_background:
        _esegui(imp.pk, thread=False)
        imp.refresh_from_db()
        return imp
    threading.Thread(target=_esegui, args=(imp.pk,), name="importa-onedrive", daemon=True).start()
    return imp


# segnale di arresto per la lettura che gira in questo server: la ferma subito, anche a metà di un file lento
_STOP = threading.Event()


def ferma():
    """"Ferma": chiude del tutto la lettura (anche se era in pausa). Si ferma subito, anche a metà di un file."""
    n = ImportazioneOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop", "in_pausa"]).update(
        stato="fermata", finita_il=timezone.now())
    _STOP.set()          # dopo aver scritto lo stato: la lettura lo rilegge appena si ferma
    log.warning("Lettura OneDrive: FERMA premuto (%s letture chiuse)", n)
    return n


def stoppa():
    """"Stoppa": mette in pausa. La percentuale resta e il pulsante diventa "Riprendi"."""
    n = ImportazioneOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop"]).update(
        stato="in_pausa", finita_il=timezone.now())
    _STOP.set()
    log.warning("Lettura OneDrive: STOPPA premuto (%s letture messe in pausa)", n)
    return n


def da_riprendere():
    """L'ultima lettura fatta a mano messa in pausa (o interrotta da un errore), oppure None."""
    if in_corso():
        return None
    # anche una lettura automatica (ogni ora) messa in pausa si riprende con "Riprendi"
    ultima = ImportazioneOneDrive.objects.exclude(cartelle=[]).first()
    if ultima and ultima.stato in ("in_pausa", "errore"):
        return ultima
    return None


def riprendi(utente=""):
    """Rilancia la lettura sulle stesse cartelle dell'ultima: i file già letti si saltano, riparte da dove era."""
    ultima = da_riprendere()
    if ultima is None:
        raise RuntimeError("Non c'è una lettura da riprendere.")
    return avvia(ultima.cartelle, utente or ultima.utente, automatica=ultima.automatica)


def chiudi_letture_interrotte():
    """All'avvio del server nessuna lettura può essere ancora in corso: quelle rimaste aperte (server spento,
    computer riavviato) fatte a mano vanno in pausa, così si riprendono con "Riprendi". Quelle automatiche si
    chiudono: le rifà da sola l'aggiornamento automatico (i file già letti si saltano). Se restassero in pausa
    bloccherebbero per sempre l'aggiornamento automatico."""
    aperte = ImportazioneOneDrive.objects.filter(stato__in=["in_corso", "richiesta_stop"])
    adesso = timezone.now()
    return (aperte.filter(automatica=True).update(stato="fermata", finita_il=adesso)
            + aperte.filter(automatica=False).update(stato="in_pausa", finita_il=adesso))


CONTATORI = ["file_totali", "file_letti", "gia_letti", "creati", "duplicati", "da_controllare", "ignorati", "errori",
             "fornitori_nuovi", "ultimo_file", "messaggi", "aggiornata_il"]
ESITI = {"creato": "creati", "allegato": "creati", "duplicato": "duplicati", "da_confermare": "da_controllare",
         "ignorato": "ignorati", "errore": "errori"}


class _PdfTroppoLento(Exception):
    pass


def _stato_dopo_stop(pk):
    stato = ImportazioneOneDrive.objects.filter(pk=pk).values_list("stato", flat=True).first()
    return stato if stato in ("fermata", "in_pausa") else "fermata"


class _Fermata(Exception):
    """Premuto "Ferma" durante la lettura."""


def _processi_lettura():
    n = getattr(settings, "ONEDRIVE_PROCESSI", 0) or 0
    if n <= 0:
        n = min(6, max(2, (os.cpu_count() or 2) - 1))
    return n


class _Estrattore:
    """Estrae in parallelo (processi separati) il testo dei PDF che verranno registrati a breve."""

    ANTICIPO = 4          # file in lettura per ogni processo
    ATTESA_MAX = 300      # secondi: un PDF che non si legge in 5 minuti viene saltato (segnato in errore)

    def __init__(self, elenco, posizioni):
        self.elenco = elenco
        self.posizioni = posizioni
        self.prossimo = 0
        self.in_corso = {}
        self.pool = None
        processi = _processi_lettura()
        if processi > 1 and len(posizioni) > 3:
            try:
                from concurrent.futures import ProcessPoolExecutor
                self.pool = ProcessPoolExecutor(max_workers=processi)
                self.massimo = processi * self.ANTICIPO
            except Exception:
                log.exception("Lettura in parallelo non disponibile: si legge un file alla volta")
                self.pool = None

    def _riempi(self):
        from fatture.importers.base import testo_da_percorso
        while self.pool and self.prossimo < len(self.posizioni) and len(self.in_corso) < self.massimo:
            pos = self.posizioni[self.prossimo]
            self.prossimo += 1
            try:
                self.in_corso[pos] = self.pool.submit(testo_da_percorso, str(self.elenco[pos][2]))
            except Exception:
                log.exception("Lettura in parallelo interrotta: si continua un file alla volta")
                self.chiudi()

    def testo(self, posizione):
        """-> (testo o None, problema o ""). Solleva _Fermata se nel frattempo è stato premuto "Ferma"."""
        self._riempi()
        futuro = self.in_corso.pop(posizione, None)
        if futuro is None:
            return None, ""
        from concurrent.futures import TimeoutError as Scaduto
        try:
            # si aspetta a piccoli passi per accorgersi subito del tasto "Ferma"
            limite = time.monotonic() + self.ATTESA_MAX
            while True:
                if _STOP.is_set():
                    raise _Fermata()
                try:
                    return futuro.result(timeout=0.3), ""
                except Scaduto:
                    if time.monotonic() > limite:
                        raise
        except Scaduto:
            futuro.cancel()
            return None, f"PDF troppo lento da leggere (oltre {self.ATTESA_MAX // 60} minuti): saltato"
        except Exception:
            return None, ""     # si rilegge normalmente
        finally:
            self._riempi()

    def chiudi(self, subito=False):
        if self.pool is not None:
            processi = list(getattr(self.pool, "_processes", {}).values()) if subito else []
            try:
                self.pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            for pr in processi:          # "Ferma": i processi che stanno ancora leggendo un PDF vengono chiusi
                try:
                    pr.terminate()
                except Exception:
                    pass
            self.pool = None
        self.in_corso = {}


def _esegui(pk, thread=True):
    if thread:
        close_old_connections()
    imp = ImportazioneOneDrive.objects.get(pk=pk)
    _VIVA["pk"] = pk
    try:
        _esegui_lettura(imp, thread)
    finally:
        _VIVA["pk"] = None


def _esegui_lettura(imp, thread):
    from fatture.importers.servizio import importa_file

    _STOP.clear()
    base = radice()
    messaggi = []
    limite = settings.MAX_MB_PER_FILE * 1024 * 1024
    try:
        elenco = []
        for nome in imp.cartelle:
            info = classifica(nome)
            elenco.extend((info, nome, *f) for f in _file_della_cartella(base, nome))
        imp.file_totali = len(elenco)
        imp.save(update_fields=["file_totali", "aggiornata_il"])
        noti = {f.percorso: f for f in FileOneDrive.objects.all()}
        nomi = nomi_fornitori()
        fornitori = {}
        ultimo_salvataggio = time.monotonic()

        def gia_letto(rel, dim, mtime):
            vecchio = noti.get(rel)
            return bool(vecchio and vecchio.dimensione == dim and abs(vecchio.modificato - mtime) < 2
                        and vecchio.esito != "errore")

        # il testo dei PDF (la parte lenta) si estrae in parallelo su più processori, qualche file più avanti
        # rispetto a quello che si sta registrando; la registrazione nel database resta una alla volta
        pdf_da_leggere = [i for i, (_, _, p, rel, dim, mtime) in enumerate(elenco)
                          if p.suffix.lower() == ".pdf" and dim <= limite and not gia_letto(rel, dim, mtime)]
        estrattore = _Estrattore(elenco, pdf_da_leggere)
        for posizione, (info, cartella, p, rel, dim, mtime) in enumerate(elenco):
            if _STOP.is_set():
                imp.stato = _stato_dopo_stop(imp.pk)
                break
            imp.ultimo_file = rel[:500]
            if gia_letto(rel, dim, mtime):
                imp.gia_letti += 1
            else:
                if time.monotonic() - ultimo_salvataggio > 3:   # si vede subito su quale file sta lavorando
                    imp.save(update_fields=["ultimo_file", "aggiornata_il"])
                fornitore = None
                destinazione, nome_fornitore = destinazione_file(info, rel, nomi)
                if nome_fornitore:
                    if nome_fornitore not in fornitori:
                        fornitori[nome_fornitore], creato = fornitore_per_cartella(nome_fornitore)
                        if creato:
                            imp.fornitori_nuovi += 1
                            messaggi.append(f"Nuovo fornitore: {fornitori[nome_fornitore]}")
                    fornitore = fornitori[nome_fornitore]
                if dim > limite:
                    stato, descrizione, url = "errore", f"File troppo grande (oltre {settings.MAX_MB_PER_FILE} MB)", ""
                else:
                    try:
                        testo, problema = estrattore.testo(posizione)
                        if problema:
                            raise _PdfTroppoLento(problema)
                        dati = p.read_bytes()
                        e = importa_file(rel, dati, destinazione=destinazione, utente=imp.utente or "OneDrive",
                                         fornitore=fornitore, rif_onedrive=PREFISSO_DOC + rel,
                                         data_file=date.fromtimestamp(mtime), testo_pdf=testo)
                        stato, descrizione, url = e.stato, e.descrizione, e.url
                    except _Fermata:
                        imp.stato = _stato_dopo_stop(imp.pk)
                        break
                    except _PdfTroppoLento as exc:
                        stato, descrizione, url = "errore", str(exc), ""
                    except Exception as exc:  # un file illeggibile non deve fermare gli altri
                        log.exception("Lettura OneDrive non riuscita: %s", rel)
                        stato, descrizione, url = "errore", f"Non leggibile ({type(exc).__name__})", ""
                descrizione = (descrizione or "").replace("\x00", "")
                campo = ESITI.get(stato, "ignorati")
                setattr(imp, campo, getattr(imp, campo) + 1)
                imp.file_letti += 1
                if stato in ("errore", "da_confermare"):
                    messaggi.append(f"{rel}: {descrizione}"[:400])
                try:
                    FileOneDrive.objects.update_or_create(percorso=rel[:900], defaults={
                        "dimensione": dim, "modificato": mtime, "esito": stato[:20], "descrizione": descrizione[:300],
                        "url": (url or "")[:200]})
                except Exception as exc:   # un nome di file strano non deve fermare la lettura
                    log.exception("Registro file OneDrive non riuscito: %s", rel)
                    messaggi.append(f"{rel}: non annotato ({type(exc).__name__})"[:400])
            if time.monotonic() - ultimo_salvataggio > 3:
                imp.messaggi = "\n".join(messaggi[-300:])
                imp.save(update_fields=CONTATORI)
                ultimo_salvataggio = time.monotonic()
                imp.refresh_from_db(fields=["stato"])
                if imp.stato in ("richiesta_stop", "fermata", "in_pausa"):
                    imp.stato = "fermata" if imp.stato == "richiesta_stop" else imp.stato
                    break
        else:
            imp.stato = "completata"
        if imp.creati:
            from prodotti import matching
            try:
                matching.ricalcola_tutti()
            except Exception:
                log.exception("Matching dopo la lettura OneDrive non riuscito")
    except Exception as exc:
        log.exception("Lettura OneDrive interrotta")
        imp.stato = "errore"
        messaggi.insert(0, f"Lettura interrotta da un errore ({type(exc).__name__}): {exc}"[:600])
    # quello che l'utente ha deciso con i pulsanti vince sempre: "Stoppa" resta in pausa, "Ferma" resta fermata
    stato_db = ImportazioneOneDrive.objects.filter(pk=imp.pk).values_list("stato", flat=True).first()
    if stato_db in ("fermata", "in_pausa") and imp.stato != "errore":
        imp.stato = stato_db
    log.warning("Lettura OneDrive n. %s: %s (%s file letti, %s già letti su %s)", imp.pk, imp.get_stato_display(),
                imp.file_letti, imp.gia_letti, imp.file_totali)
    try:
        estrattore.chiudi(subito=imp.stato in ("fermata", "in_pausa"))
    except NameError:
        pass
    imp.messaggi = "\n".join(messaggi[-300:])
    imp.finita_il = timezone.now()
    imp.save()
    if thread:
        close_old_connections()


# ---------------------------------------------------------------- aggiornamento automatico

# una lettura lasciata in pausa ferma l'aggiornamento automatico al massimo per queste ore
PAUSA_MASSIMA_ORE = 12


def impostazioni_automatico():
    """(acceso, minuti) dell'aggiornamento automatico: si cambiano dalla pagina "Leggi da OneDrive"."""
    from .models import Impostazione
    acceso = Impostazione.leggi("onedrive_auto", "1" if settings.ONEDRIVE_AUTO_MINUTI > 0 else "0") == "1"
    try:
        minuti = max(15, int(Impostazione.leggi("onedrive_minuti", str(settings.ONEDRIVE_AUTO_MINUTI or 60))))
    except ValueError:
        minuti = 60
    return acceso, minuti


def cartelle_salvate():
    """Le cartelle da rileggere: quelle dell'ultima lettura fatta a mano con "Tutte le cartelle".
    Una lettura di una sola cartella (scelta nel menu a tendina) non restringe l'aggiornamento automatico."""
    principali = cartelle_principali()
    nomi = {c["nome"] for c in principali}
    leggibili = [c for c in nomi if not classifica(c)["tipo"] == "timbrate"]
    ultima = None
    for imp in ImportazioneOneDrive.objects.filter(automatica=False).exclude(cartelle=[])[:50]:
        if len(imp.cartelle) > 1 or len(leggibili) <= 1:
            ultima = imp
            break
    salvate = [c for c in (ultima.cartelle if ultima else []) if c in nomi]
    return salvate or [c["nome"] for c in principali if c["predefinita"]]


def prossimo_aggiornamento():
    acceso, minuti = impostazioni_automatico()
    if not acceso:
        return None
    ultima = ImportazioneOneDrive.objects.exclude(stato__in=["in_corso", "richiesta_stop"]).first()
    base = (ultima.finita_il or ultima.avviata_il) if ultima else timezone.now()
    return base + timedelta(minutes=minuti)


def controlla_automatico():
    """Se è ora, fa l'aggiornamento automatico (solo file nuovi). Restituisce la lettura fatta, oppure None."""
    quando = prossimo_aggiornamento()
    if quando is None or timezone.now() < quando or radice() is None or in_corso():
        return None
    ultima = ImportazioneOneDrive.objects.first()
    if (ultima and ultima.stato == "in_pausa"
            and timezone.now() - (ultima.finita_il or ultima.avviata_il) < timedelta(hours=PAUSA_MASSIMA_ORE)):
        return None          # l'hai messa in pausa tu: riparte con "Riprendi" (o da sola dopo qualche ora)
    log.info("OneDrive: aggiornamento automatico avviato")
    imp = avvia(cartelle_salvate(), "automatico", automatica=True, in_background=False)
    log.info("OneDrive: aggiornamento automatico finito (%s nuovi, %s già letti)", imp.creati, imp.gia_letti)
    return imp


def avvia_automatico():
    """Controlla ogni minuto: se l'aggiornamento automatico è acceso e sono passati i minuti scelti dall'ultima
    lettura, rilegge le cartelle (solo i file nuovi o cambiati)."""
    def ciclo():
        time.sleep(60)
        while True:
            try:
                close_old_connections()
                controlla_automatico()
            except Exception:
                log.exception("Aggiornamento automatico da OneDrive non riuscito")
            finally:
                close_old_connections()
            time.sleep(60)

    try:
        n = chiudi_letture_interrotte()
        if n:
            log.warning("Letture OneDrive rimaste aperte da un avvio precedente: chiuse (%s)", n)
    except Exception:
        log.exception("Controllo delle letture interrotte non riuscito")
    threading.Thread(target=ciclo, name="onedrive-automatico", daemon=True).start()
    return True
