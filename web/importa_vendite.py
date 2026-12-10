"""Importazione in sottofondo dei file XML del negozio online (vedi fatture.importers.sito)."""
import logging
import shutil
import tempfile
import threading
import zipfile
from datetime import timedelta
from pathlib import Path

from django.db import close_old_connections
from django.urls import reverse
from django.utils import timezone

from .models import ImportazioneVendite

log = logging.getLogger("stampasi")
MAX_MB_ARCHIVIO = 2048     # dimensione massima dei file estratti da uno zip


class Interrotta(Exception):
    """Lettura fermata dall'utente (Stoppa o Ferma): le fatture già salvate restano."""


def file_xml(cartella: Path):
    """Elenca i file XML di una cartella (anche dentro gli zip), ordinati: prima le fatture, poi le note di credito."""
    from fatture.importers.sito import e_nota_credito
    trovati = []
    for p in sorted(cartella.rglob("*")):
        if p.suffix.lower() == ".zip":
            dest = p.with_suffix("")
            with zipfile.ZipFile(p) as zf:
                voci = [i for i in zf.infolist() if i.filename.lower().endswith(".xml") and ".." not in i.filename]
                if sum(i.file_size for i in voci) > MAX_MB_ARCHIVIO * 1024 * 1024:
                    raise ValueError("Archivio troppo grande")
                for i in voci:
                    nome = Path(i.filename).name
                    dest.mkdir(exist_ok=True)
                    with zf.open(i) as src, open(dest / nome, "wb") as out:
                        shutil.copyfileobj(src, out)
                    trovati.append(dest / nome)
        elif p.suffix.lower() == ".xml" and p.is_file():
            trovati.append(p)
    return sorted(set(trovati), key=lambda p: (e_nota_credito(p.name), p.name))


def esegui(cartella: Path, anni, imp: ImportazioneVendite, cancella_cartella=False, matching_in_sottofondo=False,
           avviso_se_niente=True, controllo=None):
    """avviso_se_niente=False (aggiornamento automatico): il messaggio in alto compare solo se arrivano fatture nuove.
    controllo(documenti_letti): per la percentuale; se solleva Interrotta la lettura si ferma (le fatture già salvate restano)."""
    from fatture.importers.sito import Importatore, anno_dal_nome, e_nota_credito

    from .models import Avviso
    class _Nessuno:
        pk = None
    avviso = (Avviso.objects.create(tipo="vendite_sito", link="", testo="Vendite del sito: importazione in corso…")
              if avviso_se_niente else _Nessuno())
    ultimo = [0.0]

    def avanzamento(c):
        import time
        for k, v in c.items():
            if k in ("senza_data", "anni_letti"):
                continue
            setattr(imp, k, v)
        imp.save()
        if time.monotonic() - ultimo[0] > 2:      # il messaggio in alto mostra l'avanzamento
            ultimo[0] = time.monotonic()
            Avviso.objects.filter(pk=avviso.pk).update(testo=(
                f"Vendite del sito: importazione in corso… {imp.documenti_letti} documenti letti, "
                f"{imp.fatture} fatture e {imp.note_credito} note di credito nuove, {imp.gia_presenti} già presenti. "
                "Ricarica la pagina per aggiornare.")[:1000])

    try:
        imp_s = Importatore(anni, avanzamento, controllo)
        for p in file_xml(cartella):
            anno = anno_dal_nome(p.name)
            if anni and anno and anno not in anni:
                imp_s.messaggi.append(f"{p.name}: saltato (anno {anno} non richiesto)")
                continue
            imp_s.messaggi.append(f"{p.name}: letto")
            imp.messaggi = "\n".join(imp_s.messaggi[-200:])
            imp.save(update_fields=["messaggi"])
            imp_s.importa(str(p), nota_credito=e_nota_credito(p.name))
        avanzamento(imp_s.conteggi)
        imp.stato = "completata"
        imp.messaggi = "\n".join(imp_s.messaggi[-200:])
        c = imp_s.conteggi
        anni = ", ".join(str(a) for a in c.get("anni_letti", [])) or "nessuno"
        if avviso.pk is None and (imp.fatture or imp.note_credito):
            avviso = Avviso.objects.create(tipo="vendite_sito", link="", testo="")
        Avviso.objects.filter(pk=avviso.pk).update(link=reverse("web:margini"), testo=(
            f"Vendite del sito importate: {c['documenti_letti']} documenti nel file (anni: {anni}) · "
            f"{imp.fatture} fatture e {imp.note_credito} note di credito nuove · già presenti {imp.gia_presenti}"
            + (f" · {c['senza_data']} senza data leggibile (saltati)" if c.get("senza_data") else "")
            + f" · imponibile nuovo € {imp.imponibile}.")[:1000])
        log.warning("Vendite del sito importate: %s fatture, %s note di credito, %s già presenti",
                    imp.fatture, imp.note_credito, imp.gia_presenti)
        try:      # i prodotti nuovi del catalogo aiutano ad abbinare i codici dei fornitori
            if matching_in_sottofondo:
                from .lavori import LAVORI
                LAVORI["matching"].avvia()
            else:
                from prodotti import matching
                matching.ricalcola_tutti()
        except Exception:
            log.exception("Matching dopo l'importazione vendite non riuscito")
    except Interrotta:
        imp.stato = "errore"
        imp.messaggi = "Fermata a mano: le fatture già lette restano, le altre si leggono al prossimo aggiornamento.\n" + imp.messaggi
        if avviso.pk is not None:
            Avviso.objects.filter(pk=avviso.pk).delete()
    except Exception as exc:
        log.exception("Importazione vendite non riuscita")
        imp.stato = "errore"
        imp.messaggi = f"Interrotta da un errore ({type(exc).__name__}): {exc}\n" + imp.messaggi
        if avviso.pk is None:
            avviso = Avviso.objects.create(tipo="vendite_sito", link="", testo="")
        Avviso.objects.filter(pk=avviso.pk).update(testo=(
            f"Vendite del sito: importazione interrotta da un errore ({type(exc).__name__}: {exc}). "
            "Le fatture già lette restano; ricarica il file per completare.")[:1000])
    imp.finita_il = timezone.now()
    imp.save()
    if cancella_cartella:
        shutil.rmtree(cartella, ignore_errors=True)


def e_vendite_sito(nome, dati):
    """True se il file (XML o ZIP) contiene le vendite esportate dal sito (fatture_AAAA.xml, note_credito_AAAA.xml)."""
    import io
    import re
    testa = dati[:4000]
    if testa[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(dati)) as zf:
                for i in zf.infolist():
                    if re.search(r"(?i)(fatture|note_credito)_\d{4}\.xml$", i.filename):
                        return True
                    if i.filename.lower().endswith(".xml"):
                        with zf.open(i) as f:
                            if _testa_sito(f.read(4000)):
                                return True
        except zipfile.BadZipFile:
            return False
        return False
    # anche senza estensione .xml (es. file scaricato da admin.stampasi.it/out.php): conta il contenuto
    return _testa_sito(testa)


def _testa_sito(testa):
    return b"<invoice" in testa and (b"<DocNumber" in testa or b"<OrderCode" in testa or b"<GrandTotal" in testa
                                     or b"<IdCliente" in testa)


def avvia_da_caricamento(files, anni, utente):
    """files: file caricati dal browser (.xml o .zip). Si salvano in una cartella temporanea e si importano in sottofondo."""
    if ImportazioneVendite.objects.filter(stato="in_corso", aggiornata_il__gte=timezone.now() - timedelta(minutes=5)).exists():
        raise RuntimeError("C'è già un'importazione delle vendite in corso: aspetta il messaggio in alto.")
    cartella = Path(tempfile.mkdtemp(prefix="vendite_"))
    nomi = []
    for n, f in enumerate(files, 1):
        nome = Path(f.name).name
        if Path(nome).suffix.lower() not in (".xml", ".zip"):
            testa = f.read(4000)
            f.seek(0)
            if not _testa_sito(testa):
                continue
            # file delle vendite scaricato con un altro nome (es. out.php): si importa come fatture
            nome = f"fatture_sito_{n}.xml"
        with open(cartella / nome, "wb") as out:
            for pezzo in f.chunks():
                out.write(pezzo)
        nomi.append(nome)
    if not nomi:
        shutil.rmtree(cartella, ignore_errors=True)
        raise RuntimeError("Carica i file .xml (o uno .zip che li contiene). I file .rar non sono supportati: estraili prima.")
    imp = ImportazioneVendite.objects.create(nome_file=", ".join(nomi)[:255], anni=", ".join(map(str, sorted(anni))),
                                             utente=utente[:150])

    def lavoro():
        close_old_connections()
        try:
            esegui(cartella, anni, imp, cancella_cartella=True, matching_in_sottofondo=True)
        finally:
            close_old_connections()

    threading.Thread(target=lavoro, name="importa-vendite", daemon=True).start()
    return imp


def chiudi_interrotte():
    """All'avvio del server: le importazioni rimaste "in corso" (server spento a metà) risultano interrotte."""
    from .models import Avviso
    n = ImportazioneVendite.objects.filter(stato="in_corso").update(
        stato="errore", messaggi="Interrotta: il server è stato spento. Ricarica il file.")
    Avviso.objects.filter(tipo="vendite_sito", chiuso=False, testo__startswith="Vendite del sito: importazione in corso").update(
        testo="Vendite del sito: importazione interrotta (server spento a metà). Ricarica il file da Carica documenti.")
    return n
