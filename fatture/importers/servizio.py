"""
Importazione dei documenti: PDF fornitori (ANDA, AMGS), PDF di qualunque altra azienda (lettore generico),
XML FatturaPA, immagini/visual.

Uso:  importa_file(nome_file, contenuto_bytes, destinazione="auto") -> EsitoImport
      destinazione: "auto" | "passiva" (fattura ricevuta) | "attiva" (fattura emessa) | "commessa" (ordine cliente)
"""
import contextlib
import contextvars
import hashlib
import io
import logging
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Max

from anagrafiche.models import Azienda, Cliente, Fornitore
from anagrafiche.predefiniti import assicura_fornitore
from ordini.models import AllegatoCommessa, OrdineCliente, OrdineFornitore, RigaOrdineCliente, RigaOrdineFornitore
from prodotti import matching
from web.sicurezza import nome_sicuro, tipo_reale, troppo_grande

from ..models import DocumentoDaConfermare, Fattura, RigaFattura
from . import amgs, anda, fatturapa, fornitori, generico
from .base import commesse_in, leggi_testo_pdf

PARSER = {"anda": anda, "amgs": amgs}
log = logging.getLogger("stampasi")

# Documento letto da OneDrive: invece di copiarlo nello storage si salva solo il riferimento "od/<percorso>"
# (il file resta su OneDrive e viene aperto da lì, vedi web.archivio_locale.leggi_documento).
_RIF_ONEDRIVE = contextvars.ContextVar("rif_onedrive", default="")
# data del file (ultima modifica su OneDrive): si usa quando nel documento la data non si trova
_DATA_FILE = contextvars.ContextVar("data_file", default=None)
# documento già presente: con "sostituisci" quello vecchio viene cancellato e si registra di nuovo
_SOSTITUISCI = contextvars.ContextVar("sostituisci", default=False)
# documento già presente e l'utente sceglie "aggiungi": si registra anche questo, senza toccare quello di prima
_AGGIUNGI = contextvars.ContextVar("aggiungi", default=False)


def _numero_libero(numero, esiste):
    """Con "aggiungi" il numero già usato riceve un suffisso: 125/2026 → 125/2026 (2), (3)…
    esiste(numero) -> bool"""
    if not _AGGIUNGI.get() or not numero or not esiste(numero):
        return numero
    for k in range(2, 100):
        prova = f"{numero[:52]} ({k})"
        if not esiste(prova):
            return prova
    return numero


def _gia_presente(nome, esistente, descrizione):
    """Restituisce l'esito "duplicato" (l'utente può scegliere di sostituire), oppure None se si deve sostituire:
    in quel caso il documento vecchio è già stato cancellato."""
    if _SOSTITUISCI.get():
        esistente.delete()
        return None
    if _AGGIUNGI.get():
        return None
    return EsitoImport(nome, "duplicato", f"{descrizione}: puoi sostituirlo con questo file oppure aggiungere anche questo",
                       esistente)


def _data_ripiego(nome):
    return _data_da_nome(nome) or _DATA_FILE.get() or date.today()


@contextlib.contextmanager
def da_onedrive(rif):
    token = _RIF_ONEDRIVE.set(rif if (rif or "").startswith("od/") else "")
    try:
        yield
    finally:
        _RIF_ONEDRIVE.reset(token)


def _allega(campo, nome_file, dati):
    rif = _RIF_ONEDRIVE.get()
    if rif:
        campo.name = rif[:campo.field.max_length]
    else:
        campo.save(nome_file, ContentFile(dati), save=False)


@dataclass
class EsitoImport:
    file: str
    stato: str            # creato | duplicato | allegato | da_confermare | ignorato | errore
    descrizione: str = ""
    oggetto: object = None
    avvisi: list = field(default_factory=list)

    @property
    def url(self):
        if self.oggetto is not None and hasattr(self.oggetto, "get_absolute_url"):
            return self.oggetto.get_absolute_url()
        if isinstance(self.oggetto, (OrdineFornitore, AllegatoCommessa)) and self.oggetto.commessa_id:
            return self.oggetto.commessa.get_absolute_url()
        return ""

    def come_dict(self):
        return {"file": self.file, "stato": self.stato, "descrizione": self.descrizione, "url": self.url,
                "avvisi": self.avvisi}


def _hash(dati):
    return hashlib.sha256(dati).hexdigest()


def _data_da_nome(nome):
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", nome)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def prossimo_numero_commessa():
    """Numero commessa successivo al più alto numerico esistente (es. 222823)."""
    numeri = [int(n) for n in OrdineCliente.objects.values_list("numero", flat=True) if str(n).isdigit()]
    return str(max(numeri) + 1) if numeri else "200001"


def commessa_per_numero(numero, data=None, crea=True, stato="confermato", cliente=None):
    numero = (numero or "").strip()
    if not numero:
        return None
    trovate = commesse_in(numero)
    chiave = trovate[0] if trovate else numero[:30]
    obj = OrdineCliente.objects.filter(numero=chiave).first()
    if obj is None and crea:
        obj = OrdineCliente.objects.create(
            numero=chiave, data=data or date.today(), stato=stato, cliente=cliente,
            descrizione="Creata automaticamente dall'importazione documenti")
    return obj


def _gia_importato(h):
    for model, campo in ((Fattura, "hash_documento"), (OrdineFornitore, "hash_documento"),
                         (AllegatoCommessa, "hash_file")):
        obj = model.objects.filter(**{campo: h}).first()
        if obj:
            return obj
    bozza = DocumentoDaConfermare.objects.filter(hash_file=h).exclude(stato="scartato").first()
    return bozza


def importa_zip(dati, crea_commesse=True, destinazione="auto", utente=""):
    """Importa i file di un archivio, con limiti contro archivi malevoli (troppi file o troppo grandi)."""
    esiti = []
    with zipfile.ZipFile(io.BytesIO(dati)) as zf:
        voci = [i for i in zf.infolist() if not i.is_dir()]
        if len(voci) > settings.ZIP_MAX_FILE:
            return [EsitoImport("archivio", "errore", f"Troppi file nell'archivio (massimo {settings.ZIP_MAX_FILE})")]
        if sum(i.file_size for i in voci) > settings.ZIP_MAX_MB_TOTALI * 1024 * 1024:
            return [EsitoImport("archivio", "errore", f"Archivio troppo grande (massimo {settings.ZIP_MAX_MB_TOTALI} MB)")]
        for info in sorted(voci, key=lambda i: i.filename):
            nome = info.filename
            base = nome.rsplit("/", 1)[-1]
            if base.startswith((".", "~$")) or "__MACOSX" in nome or base.lower() == "desktop.ini":
                continue
            if info.file_size > settings.MAX_MB_PER_FILE * 1024 * 1024:
                esiti.append(EsitoImport(base, "errore", "File troppo grande"))
                continue
            contenuto = zf.read(info)
            if tipo_reale(contenuto, base) == "zip":
                esiti.append(EsitoImport(base, "ignorato", "Archivio dentro un archivio: estrarlo prima"))
                continue
            esiti.append(importa_file(nome, contenuto, crea_commesse=crea_commesse, destinazione=destinazione,
                                      utente=utente))
    return esiti


def importa_file(nome, dati, crea_commesse=True, destinazione="auto", utente="", fornitore=None, rif_onedrive="",
                 data_file=None, sostituisci=False, testo_pdf=None, aggiungi=False):
    """testo_pdf: testo del PDF già estratto (la lettura OneDrive lo estrae in parallelo su più processori).
    fornitore: fornitore già noto (es. dal nome della cartella OneDrive); rif_onedrive: "od/<percorso>"
    per collegare il documento al file su OneDrive senza copiarlo.
    Destinazioni in più per OneDrive: "ordine_fornitore" (conferme d'ordine) e "vendite" (fattura emessa o ordine cliente)."""
    token = _DATA_FILE.set(data_file)
    token_s = _SOSTITUISCI.set(bool(sostituisci))
    token_a = _AGGIUNGI.set(bool(aggiungi) and not sostituisci)
    try:
        with da_onedrive(rif_onedrive):
            return _importa_file(nome, dati, crea_commesse, destinazione, utente, fornitore, testo_pdf)
    finally:
        _DATA_FILE.reset(token)
        _SOSTITUISCI.reset(token_s)
        _AGGIUNGI.reset(token_a)


def _importa_file(nome, dati, crea_commesse, destinazione, utente, fornitore, testo_pdf=None):
    nome_breve = nome.replace("\\", "/").rsplit("/", 1)[-1][:200]
    tipo = tipo_reale(dati, nome_breve)
    if tipo == "zip" and len(dati) > settings.ZIP_MAX_MB_TOTALI * 1024 * 1024:
        return EsitoImport(nome_breve, "errore", f"Archivio troppo grande (massimo {settings.ZIP_MAX_MB_TOTALI} MB)")
    if tipo != "zip" and troppo_grande(dati):
        return EsitoImport(nome_breve, "errore", f"File troppo grande (massimo {settings.MAX_MB_PER_FILE} MB)")
    if tipo == "zip":
        esiti = importa_zip(dati, crea_commesse, destinazione, utente)
        creati = sum(1 for e in esiti if e.stato in ("creato", "allegato", "da_confermare"))
        return EsitoImport(nome_breve, "creato" if creati else "ignorato",
                           f"Archivio: {len(esiti)} file, {creati} nuovi documenti", avvisi=[
                               f"{e.file}: {e.stato} {e.descrizione}" for e in esiti])
    h = _hash(dati)
    esistente = _gia_importato(h)
    if esistente is not None and not _AGGIUNGI.get():
        if _SOSTITUISCI.get():
            # lo stesso file era già stato caricato: si toglie tutto quello che ne era nato e si rilegge
            for model, campo in ((Fattura, "hash_documento"), (OrdineFornitore, "hash_documento"),
                                 (AllegatoCommessa, "hash_file"), (DocumentoDaConfermare, "hash_file")):
                model.objects.filter(**{campo: h}).delete()
        else:
            return EsitoImport(nome_breve, "duplicato",
                               f"Questo file è già stato importato ({esistente}): puoi sostituirlo o aggiungerlo comunque",
                               esistente)
    try:
        # il testo del PDF si estrae PRIMA di aprire la transazione: è la parte lenta e, con il database bloccato
        # in scrittura per tutto quel tempo, le pagine del gestionale non riuscirebbero a salvare nulla
        if tipo != "pdf":
            testo_pdf = None
        elif testo_pdf is None:
            testo_pdf = leggi_testo_pdf(io.BytesIO(dati))
        with transaction.atomic():
            if tipo == "pdf":
                return _importa_pdf(nome_breve, dati, h, crea_commesse, destinazione, utente, fornitore, testo=testo_pdf)
            if tipo in ("jpg", "png"):
                return _importa_allegato(nome_breve, dati, h, tipo, crea_commesse)
            if tipo in ("xml", "p7m"):
                return _abbina_indirizzo(_importa_xml(nome_breve, dati, h, crea_commesse),
                                         dati.decode("utf-8", errors="ignore"))
            return EsitoImport(nome_breve, "ignorato", "Tipo di file non gestito (sono accettati PDF, XML/P7M, JPG, PNG, ZIP)")
    except Exception as exc:  # l'errore su un file non deve bloccare gli altri
        log.exception("Importazione non riuscita: %s", nome_breve)
        return EsitoImport(nome_breve, "errore", f"Documento non leggibile ({type(exc).__name__})")


# ---------------------------------------------------------------- PDF

def _importa_pdf(nome, dati, h, crea_commesse, destinazione="auto", utente="", fornitore_noto=None, testo=None):
    if testo is None:
        testo = leggi_testo_pdf(io.BytesIO(dati))
    esito = _importa_pdf_testo(nome, dati, h, crea_commesse, destinazione, utente, fornitore_noto, testo)
    try:
        from .reverse_charge import controlla_fattura
        from .scadenze import completa_pagamento
        if isinstance(esito.oggetto, Fattura):
            controlla_fattura(esito.oggetto, testo)
            completa_pagamento(esito.oggetto, testo)
    except Exception:
        log.exception("Controllo IVA UE / pagamento non riuscito: %s", nome)
    return _abbina_indirizzo(esito, testo)


def _abbina_indirizzo(esito, testo):
    """Senza numero d'ordine: prova a collegare la commessa dall'indirizzo di consegna (vedi indirizzi.py)."""
    from .indirizzi import abbina_per_indirizzo
    if esito.stato in ("creato", "da_confermare") and isinstance(esito.oggetto, Fattura):
        try:
            with transaction.atomic():
                commessa = abbina_per_indirizzo(esito.oggetto, testo)
            if commessa is not None:
                esito.stato = "da_confermare"
                esito.avvisi = list(esito.avvisi or []) + [
                    f"commessa {commessa.numero} collegata dall'indirizzo di consegna (nessun numero d'ordine)"]
        except Exception:
            log.exception("Collegamento commessa dall'indirizzo non riuscito: %s", esito.file)
    return esito


def _importa_pdf_testo(nome, dati, h, crea_commesse, destinazione, utente, fornitore_noto, testo):
    chiave = next((k for k, mod in PARSER.items() if mod.riconosci(testo)), None)
    if chiave is None:
        spec = fornitori.riconosci(testo)
        if spec is not None:
            documenti = fornitori.estrai(testo, spec)
            if documenti:
                return _registra_documenti_fornitore(nome, dati, h, documenti, spec, crea_commesse)
    if chiave is None:
        if len(testo.strip()) < 40:
            # PDF senza testo (immagine/scansione): se il nome contiene la commessa è un visual
            if commesse_in(nome) and destinazione in ("auto", "commessa", "vendite"):
                return _importa_allegato(nome, dati, h, "pdf", crea_commesse)
            if destinazione == "ordine_fornitore" and fornitore_noto is not None:
                return _crea_ordine_generico(nome, dati, h, fornitore_noto, {"commesse": commesse_in(nome)[:1]},
                                             "PDF senza testo (scansione): importo da inserire a mano")
            destinazione = {"vendite": "attiva", "ordine_fornitore": "passiva", "auto": "passiva"}.get(destinazione, destinazione)
            info = {"partite_iva": [], "commesse": commesse_in(nome)[:1], "numero": "", "data": "", "totale": ""}
            controparte = fornitore_noto if destinazione == "passiva" else None
            return _registra(nome, dati, h, destinazione, info, "", controparte, "cartella OneDrive",
                             ["PDF senza testo (scansione): inserire numero, data e importi"])
        return _importa_generico(nome, dati, h, testo, destinazione, utente, fornitore_noto)
    if chiave == "anda" and len(set(re.findall(r"(?m)^(APJ?-\d{2}/\d+)\s+\d{4}\.", testo))) > 1:
        return EsitoImport(nome, "ignorato", "Il PDF contiene più fatture insieme: caricare i singoli file")

    doc = PARSER[chiave].estrai(testo)
    if doc.data is None:
        doc.data = _data_ripiego(nome)
    if not doc.commesse:
        doc.commesse = commesse_in(nome)[:1]
        for r in doc.righe:
            r.commessa = r.commessa or (doc.commesse[0] if doc.commesse else "")
    fornitore = assicura_fornitore(chiave)
    if doc.tipo == "fattura":
        return _crea_fattura_passiva(nome, dati, h, doc, fornitore, f"pdf_{chiave}", crea_commesse)
    return _crea_ordine_fornitore(nome, dati, h, doc, fornitore, crea_commesse)


def fornitore_da_scheda(spec, sostituto=None):
    """Il fornitore di un lettore dedicato: cercato per partita IVA, poi per nome (anche quello creato dalla cartella
    OneDrive); se non c'è viene creato. Partita IVA e paese vengono completati (servono per il reverse charge)."""
    from web.importa_onedrive import _norm
    chiave, denominazione, piva, nazione = sostituto or (spec.chiave, spec.denominazione, spec.partita_iva, spec.nazione)
    f = Fornitore.objects.filter(partita_iva=piva).first() if piva else None
    if f is None:
        nomi = {_norm(denominazione)} if sostituto else {_norm(x) for x in [denominazione, *spec.alias.split(",")] if _norm(x)}
        for c in Fornitore.objects.all():
            propri = {_norm(x) for x in [c.denominazione, *c.alias_riconoscimento.split(",")] if _norm(x)}
            if nomi & propri and (not piva or not c.partita_iva):
                f = c
                break
    if f is None:
        return Fornitore.objects.create(denominazione=denominazione, partita_iva=piva, nazione=nazione,
                                        alias_riconoscimento=("" if sostituto else spec.alias)[:300],
                                        note="Creato automaticamente dal lettore delle fatture")
    campi = []
    if piva and not f.partita_iva:
        f.partita_iva = piva
        campi.append("partita_iva")
    if (f.nazione or "IT") != nazione and (not f.partita_iva or f.partita_iva == piva):
        f.nazione = nazione
        campi.append("nazione")
    if not sostituto and not f.alias_riconoscimento:
        f.alias_riconoscimento = spec.alias[:300]
        campi.append("alias_riconoscimento")
    if campi:
        f.save(update_fields=campi)
    return f


RE_RETTIFICA = re.compile(r"righe lette € (-?[\d.]+), imponibile € (-?[\d.]+)")


def _rettifica_grande(avvisi, soglia=Decimal("0.25")):
    """True se una riga di rettifica supera il 25% dell'imponibile (righe probabilmente lette male)."""
    for a in avvisi or []:
        m = RE_RETTIFICA.search(a)
        if m:
            somma, imponibile = Decimal(m.group(1)), Decimal(m.group(2))
            if abs(somma - imponibile) > abs(imponibile) * soglia:
                return True
    return False


def _registra_documenti_fornitore(nome, dati, h, documenti, spec, crea_commesse):
    """Registra le fatture lette da un lettore dedicato (anche più fatture nello stesso PDF)."""
    esiti = []
    for doc in documenti:
        if doc.data is None:
            doc.data = _data_ripiego(nome)
            doc.avvisi.append("data presa dal nome o dalla data del file")
        fornitore = fornitore_da_scheda(spec, doc.extra.get("fornitore"))
        esito = _crea_fattura_passiva(nome, dati, h, doc, fornitore, f"pdf_{spec.chiave}"[:10], crea_commesse)
        if esito.stato == "creato" and isinstance(esito.oggetto, Fattura):
            f = esito.oggetto
            iva = doc.extra.get("iva")
            if iva not in (None, "") and not f.reverse_charge:
                # IVA e totale come sul documento (la somma riga per riga può differire di qualche centesimo)
                Fattura.objects.filter(pk=f.pk).update(imposta=Decimal(iva), totale=f.imponibile + Decimal(iva))
            if _rettifica_grande(doc.avvisi):
                # l'imponibile è quello del documento (giusto); si controlla solo se le righe lette sono molto
                # diverse, cioè se il dettaglio per prodotto potrebbe essere sbagliato
                segna_da_verificare(f, "; ".join(doc.avvisi)[:300])
                esito.stato = "da_confermare"
        esiti.append(esito)
    if len(esiti) == 1:
        return esiti[0]
    creati = [e for e in esiti if e.stato in ("creato", "da_confermare")]
    stato = "creato" if creati else esiti[0].stato
    return EsitoImport(nome, stato, f"{len(creati)} fatture {spec.denominazione} su {len(esiti)} nel PDF",
                       creati[0].oggetto if creati else esiti[0].oggetto, [f"{e.descrizione}" for e in esiti])


def _crea_fattura_passiva(nome, dati, h, doc, fornitore, fonte, crea_commesse):
    f = Fattura.objects.filter(direzione="passiva", fornitore=fornitore, numero=doc.numero, anno=doc.data.year).first()
    if f is not None:
        esito = _gia_presente(nome, f, f"La fattura {doc.numero} di {fornitore} è già registrata")
        if esito:
            return esito

    commesse = {}
    for rif in doc.commesse:
        c = commessa_per_numero(rif, doc.data, crea=crea_commesse)
        if c:
            commesse[rif] = c
    fattura = Fattura(
        direzione="passiva", tipo_documento=doc.tipo_documento, fornitore=fornitore,
        numero=_numero_libero(doc.numero, lambda n: Fattura.objects.filter(
            direzione="passiva", fornitore=fornitore, numero=n, anno=doc.data.year).exists()),
        data=doc.data, data_scadenza=doc.data_scadenza,
        reverse_charge=fornitore.is_ue, riferimento_esterno=", ".join(doc.commesse)[:200],
        commessa=next(iter(commesse.values()), None), fonte=fonte, hash_documento=h,
        dati_estratti={**doc.extra, "totale_documento": str(doc.totale), "avvisi": doc.avvisi},
    )
    _allega(fattura.documento, nome_sicuro(nome, tipo_reale(dati, nome)), dati)
    fattura.save()
    _crea_righe_fattura(fattura, doc.righe, fornitore, commesse, crea_commesse)
    fattura.ricalcola_totali()

    # aggiorna gli ordini fornitore delle stesse commesse
    OrdineFornitore.objects.filter(fornitore=fornitore, commessa__in=list(commesse.values())).exclude(
        stato="annullato").update(stato="fatturato")
    da_abbinare = fattura.righe.filter(stato_match="da_abbinare").count()
    avvisi = list(doc.avvisi)
    if da_abbinare:
        avvisi.append(f"{da_abbinare} righe con codice da abbinare")
    tipo = "Nota di credito" if doc.tipo_documento == "TD04" else "Fattura"
    return EsitoImport(nome, "creato", f"{tipo} {fornitore} n. {doc.numero} – € {fattura.imponibile}", fattura, avvisi)


def _crea_righe_fattura(fattura, righe, fornitore, commesse, crea_commesse):
    for i, r in enumerate(righe, start=1):
        commessa = commesse.get(r.commessa) if r.commessa else None
        if r.commessa and commessa is None:
            commessa = commessa_per_numero(r.commessa, fattura.data, crea=crea_commesse)
        riga = RigaFattura(
            fattura=fattura, numero_riga=i, codice_articolo=r.codice[:80], descrizione=r.descrizione[:500],
            quantita=r.quantita or 0, unita_misura=r.unita_misura[:10], prezzo_unitario=r.prezzo_unitario or 0,
            sconto_percentuale=r.sconto_percentuale or 0, imponibile=r.imponibile or 0,
            aliquota_iva=getattr(r, "aliquota_iva", 0) or 0, natura=getattr(r, "natura", "") or ("N3.2" if fattura.reverse_charge else ""),
            commessa=commessa, accessoria=r.accessoria,
        )
        if fornitore is not None:
            matching.applica_a_riga(riga, fornitore)
            if riga.prodotto_id and riga.prodotto.tipo != "merce":
                riga.accessoria = True
        riga.save()


def _crea_ordine_fornitore(nome, dati, h, doc, fornitore, crea_commesse):
    o = OrdineFornitore.objects.filter(fornitore=fornitore, numero_fornitore=doc.numero).first() if doc.numero else None
    if o is not None:
        esito = _gia_presente(nome, o, f"La conferma d'ordine {doc.numero} è già registrata")
        if esito:
            return esito
    commessa = commessa_per_numero(doc.commesse[0], doc.data, crea=crea_commesse) if doc.commesse else None
    ordine = OrdineFornitore(fornitore=fornitore, commessa=commessa, numero_fornitore=doc.numero,
                             data=doc.data, stato="confermato", hash_documento=h,
                             note="\n".join(doc.avvisi))
    _allega(ordine.documento, nome_sicuro(nome, "pdf"), dati)
    ordine.save()
    for r in doc.righe:
        riga = RigaOrdineFornitore(ordine=ordine, codice_articolo=r.codice, descrizione=r.descrizione[:300],
                                   quantita=r.quantita or 0, prezzo_unitario=r.prezzo_unitario or 0,
                                   importo=r.imponibile or 0, accessoria=r.accessoria)
        matching.applica_a_riga(riga, fornitore)
        riga.save()
    if commessa and commessa.stato in ("preventivo", "visual"):
        commessa.stato = "confermato"
        commessa.save(update_fields=["stato"])
    return EsitoImport(nome, "creato", f"Conferma d'ordine {fornitore} {doc.numero} – € {ordine.totale}", ordine,
                       doc.avvisi)


# ---------------------------------------------------------------- immagini / visual

def _importa_allegato(nome, dati, h, estensione, crea_commesse):
    numeri = commesse_in(nome)
    if not numeri:
        return EsitoImport(nome, "ignorato", "Immagine senza numero di commessa nel nome del file")
    data_file = _data_da_nome(nome)
    commessa = commessa_per_numero(numeri[0], data_file, crea=crea_commesse, stato="visual")
    if commessa is None:
        return EsitoImport(nome, "ignorato", f"Commessa {numeri[0]} inesistente")
    upper = nome.upper()
    tipo = ("foto_campione" if "FOTO" in upper or "CAMPIONE" in upper
            else "preventivo" if "QUOTAZ" in upper or "PREVENT" in upper
            else "visual" if "VISUAL" in upper else "altro")
    fornitore = None
    for f in Fornitore.objects.exclude(alias_riconoscimento=""):
        if any(upper.startswith(a.upper() + "_") or upper.startswith(a.upper() + " ") for a in f.alias_list()):
            fornitore = f
            break
    nome_file = nome_sicuro(nome, estensione)
    allegato = AllegatoCommessa(commessa=commessa, fornitore=fornitore, tipo=tipo, nome_originale=nome,
                                hash_file=h, data=data_file)
    _allega(allegato.file, nome_file, dati)
    allegato.save()
    return EsitoImport(nome, "allegato", f"{allegato.get_tipo_display()} allegato alla commessa {commessa.numero}", allegato)


# ---------------------------------------------------------------- XML FatturaPA

def _norm_nome(testo):
    testo = re.sub(r"\b(s\.?r\.?l|s\.?p\.?a|b\.?v|n\.?v|gmbh|kft|ltd|limited|sp\.?\s?z\s?o\.?o|s\.?a\.?s|s\.?n\.?c)\b\.?", "",
                   (testo or "").lower())
    return re.sub(r"[^a-z0-9]", "", testo)


def _per_nome(Modello, sogg):
    """Azienda già creata (es. dal nome della cartella OneDrive, senza partita IVA) con lo stesso nome dell'XML:
    la si completa con i dati dell'XML invece di crearne una doppia."""
    n = _norm_nome(sogg.denominazione)
    if len(n) < 3:
        return None
    for c in Modello.objects.filter(partita_iva=""):
        nomi = [_norm_nome(x) for x in [c.denominazione, *getattr(c, "alias_riconoscimento", "").split(",")] if x.strip()]
        if any(x and (x == n or (len(x) >= 4 and n.startswith(x))) for x in nomi):
            c.partita_iva, c.nazione = sogg.partita_iva or "", sogg.paese or c.nazione
            c.codice_fiscale = c.codice_fiscale or sogg.codice_fiscale or ""
            c.save(update_fields=["partita_iva", "nazione", "codice_fiscale"])
            return c
    return None


def _importa_xml(nome, dati, h, crea_commesse):
    azienda = Azienda.corrente()
    fatture = fatturapa.leggi(dati)
    creati, ultimo = [], None
    for fx in fatture:
        if fx.cessionario.partita_iva == azienda.partita_iva or fx.cessionario.codice_fiscale == azienda.codice_fiscale:
            direzione = "passiva"
            sogg = fx.cedente
            controparte = Fornitore.objects.filter(partita_iva=sogg.partita_iva).first() if sogg.partita_iva else None
            if controparte is None:
                controparte = _per_nome(Fornitore, sogg)
            if controparte is None:
                controparte = Fornitore.objects.create(
                    denominazione=sogg.denominazione or sogg.partita_iva, partita_iva=sogg.partita_iva,
                    codice_fiscale=sogg.codice_fiscale, nazione=sogg.paese, indirizzo=sogg.indirizzo,
                    cap=sogg.cap, comune=sogg.comune, provincia=sogg.provincia[:2],
                    note="Creato automaticamente da una fattura elettronica XML")
        elif fx.cedente.partita_iva == azienda.partita_iva:
            direzione = "attiva"
            sogg = fx.cessionario
            controparte = Cliente.objects.filter(partita_iva=sogg.partita_iva).first() if sogg.partita_iva else None
            if controparte is None and sogg.codice_fiscale:
                controparte = Cliente.objects.filter(codice_fiscale=sogg.codice_fiscale).first()
            if controparte is None:
                controparte = _per_nome(Cliente, sogg)
            if controparte is None:
                controparte = Cliente.objects.create(
                    denominazione=sogg.denominazione or sogg.codice_fiscale, partita_iva=sogg.partita_iva,
                    codice_fiscale=sogg.codice_fiscale, nazione=sogg.paese, indirizzo=sogg.indirizzo,
                    cap=sogg.cap, comune=sogg.comune, provincia=sogg.provincia[:2])
        else:
            return EsitoImport(nome, "ignorato", "La fattura XML non riguarda la nostra partita IVA")

        filtro = dict(direzione=direzione, numero=fx.numero, anno=fx.data.year)
        filtro["fornitore" if direzione == "passiva" else "cliente"] = controparte
        esistente = Fattura.objects.filter(**filtro).first()
        if esistente is not None and esistente.fonte.startswith("pdf"):
            # la stessa fattura era stata letta da un PDF (dati approssimativi): l'XML è più preciso e la sostituisce
            esistente.delete()
            esistente = None
        if esistente is not None:
            esito = _gia_presente(nome, esistente, f"La fattura {fx.numero} è già registrata")
            if esito:
                return esito

        tipo_doc = fx.tipo_documento if fx.tipo_documento in dict(Fattura.TIPO_DOC_CHOICES) else "TD01"
        commesse = {}
        for rif in fx.commesse:
            c = commessa_per_numero(rif, fx.data, crea=crea_commesse,
                                    cliente=controparte if direzione == "attiva" else None)
            if c:
                commesse[rif] = c
        fattura = Fattura(
            direzione=direzione, tipo_documento=tipo_doc,
            numero=_numero_libero(fx.numero, lambda n: Fattura.objects.filter(**{**filtro, "numero": n}).exists()),
            data=fx.data,
            data_scadenza=fx.data_scadenza, fonte="xml", hash_documento=h if len(fatture) == 1 else "",
            riferimento_esterno=", ".join(fx.commesse)[:200], commessa=next(iter(commesse.values()), None),
            dati_estratti={"tipo_documento_xml": fx.tipo_documento},
        )
        if direzione == "passiva":
            fattura.fornitore = controparte
        else:
            fattura.cliente = controparte
            # numero progressivo: se il numero è nel formato "N/..." lo riusa
            m = re.match(r"^(\d+)", fx.numero)
            fattura.numero_progressivo = int(m.group(1)) if m else None
            if fattura.numero_progressivo and Fattura.objects.filter(
                    direzione="attiva", anno=fx.data.year, sezionale="", numero_progressivo=fattura.numero_progressivo).exists():
                fattura.sezionale = "IMP"
        _allega(fattura.documento, nome_sicuro(nome, tipo_reale(dati, nome)), dati)
        fattura.save()
        _crea_righe_fattura(fattura, fx.righe, controparte if direzione == "passiva" else None, commesse, crea_commesse)
        if direzione == "attiva":
            for riga in fattura.righe.all():
                if riga.codice_articolo and not riga.prodotto_id:
                    from prodotti.models import Prodotto
                    p = Prodotto.objects.filter(codice__iexact=riga.codice_articolo).first()
                    if p:
                        riga.prodotto, riga.categoria, riga.stato_match = p, p.categoria, "confermato"
                        riga.accessoria = p.tipo != "merce"
                        riga.save()
        fattura.ricalcola_totali()
        creati.append(fattura)
        ultimo = fattura
    return EsitoImport(nome, "creato", f"{len(creati)} fattura/e XML importate", ultimo)


# ---------------------------------------------------------------- PDF di qualunque azienda

def _importa_generico(nome, dati, h, testo, destinazione, utente, fornitore_noto=None):
    azienda = Azienda.corrente()
    info = generico.estrai(testo, nome, nostra_piva=re.sub(r"\D", "", azienda.partita_iva))
    fornitore, come_f = generico.trova_controparte(testo, info["partite_iva"], Fornitore)
    cliente, come_c = generico.trova_controparte(testo, info["partite_iva"], Cliente)
    if fornitore_noto is not None and destinazione in ("passiva", "ordine_fornitore"):
        # la cartella/il nome del file dice di chi è il documento: vale più di quanto letto nel testo
        fornitore, come_f = fornitore_noto, "cartella OneDrive"
        impara_partita_iva(fornitore, info["partite_iva"])
        if destinazione == "passiva" and info["sembra_ordine"]:
            destinazione = "ordine_fornitore"
        if not info.get("numero"):
            info["numero"] = _numero_da_nome(nome)
        if not info.get("data") and _data_da_nome(nome):
            info["data"] = _data_da_nome(nome).isoformat()
        if fornitore.is_ue and info.get("totale"):
            # fornitore UE: fattura senza IVA italiana (reverse charge), l'imponibile è il totale
            info["imponibile"] = info.get("imponibile") or info["totale"]
            info["aliquota"], info["iva"], info["importi_coerenti"] = "0", "0", True
    if destinazione == "ordine_fornitore" or (destinazione == "passiva" and _RIF_ONEDRIVE.get() and info["sembra_ordine"]):
        # conferma d'ordine: se il fornitore non è noto lo si crea dal documento (mai una fattura ricevuta finta)
        if fornitore is None:
            fornitore = controparte_provvisoria(Fornitore, info, testo)
        return _crea_ordine_generico(nome, dati, h, fornitore, info)
    if destinazione == "vendite":
        destinazione = "commessa" if info["sembra_ordine"] else "attiva"
    if destinazione == "auto":
        if info["sembra_ordine"] and not (fornitore and not cliente):
            destinazione = "commessa"
        elif cliente and not fornitore:
            destinazione = "attiva"
        else:
            destinazione = "passiva"
    controparte = fornitore if destinazione == "passiva" else cliente
    info["controparte_id"] = controparte.pk if controparte else None
    info["riconosciuta_per"] = (come_f if destinazione == "passiva" else come_c) if controparte else ""

    # documenti che non sono fatture/ordini (report, estratti, elenchi di controllo): non si registrano
    pagine = testo.count("\f") + 1
    if destinazione in ("passiva", "attiva") and (
            (controparte is None and not info.get("numero") and not info.get("data"))
            or (pagine > 20 and not info.get("numero"))):
        return EsitoImport(nome, "ignorato", "Non sembra una fattura (mancano numero, data e azienda, o è un elenco di "
                                             f"{pagine} pagine): resta consultabile nell'Archivio OneDrive")

    mancanti = []
    if destinazione in ("passiva", "attiva"):
        for campo, etichetta in (("numero", "numero"), ("data", "data"), ("totale", "totale")):
            if not info.get(campo):
                mancanti.append(f"{etichetta} non trovato")
        if not info["importi_coerenti"]:
            mancanti.append("importi da verificare")
        if info["imponibile"] and not info["aliquota"] and info["iva"] not in ("", "0.00"):
            mancanti.append("aliquota IVA non chiara")
        if info.get("totale") and Decimal(info["totale"]) == 0:
            mancanti.append("totale pari a zero")
    return _registra(nome, dati, h, destinazione, info, testo, controparte, info["riconosciuta_per"], mancanti)


def _numero_da_nome(nome):
    m = re.search(r"(?<![\d-])(\d{3,}(?:[/-]\d+)?)", nome.rsplit(".", 1)[0])
    return m.group(1) if m else ""


RE_FORMA_GIURIDICA = re.compile(
    r"^(.{2,70}?(?:\b(?:s\.?\s?r\.?\s?l\.?s?|s\.?\s?p\.?\s?a\.?|s\.?n\.?c\.?|s\.?a\.?s\.?|b\.\s?v\.?|bv|n\.\s?v\.?|gmbh|kft\.?|"
    r"sp\.?\s?z\s?o\.?\s?o\.?|ltd\.?|limited|sarl|s\.l\.u?|inc\.|a/s|soc(?:iet[àa]'?)?\.?\s*coop(?:erativa)?\.?"
    r"(?:\s+a\s+r\.?\s?l\.?)?|cooperativa|a\s+r\.\s?l\.?|s\.?\s?r\.?\s?l\.?\s?s\.?|ditta)|\s&\s?c\.?))(?![\w])", re.I)
PAROLE_NON_AZIENDA = re.compile(
    r"credito emiliano|\b(?:banca|banco|bank|r\.b\.|ri\.?ba|freight|gross|net|totale?|total|imponibile|iva|vat|amount|"
    r"importo|shipping|spedizione|trasporto|sconto|discount|pagamento|payment|iban|scadenza|qty|quantit\w*|prezzo|price)\b",
    re.I)


def nome_azienda_dal_testo(testo):
    """Prova a leggere la ragione sociale dell'altra azienda (riga con S.r.l., S.p.A., B.V., GmbH...)."""
    azienda = Azienda.corrente()
    nostri = {re.sub(r"[^a-z0-9]", "", x.lower()) for x in (azienda.ragione_sociale, "stampasi") if x}
    for riga in (testo or "").splitlines()[:80]:
        riga = " ".join(riga.split())
        # righe di importi o etichette ("FREIGHT: 0.00 GROSS INC") non sono ragioni sociali
        if ":" in riga or "=" in riga or sum(c.isdigit() for c in riga) > 2 or PAROLE_NON_AZIENDA.search(riga):
            continue
        m = RE_FORMA_GIURIDICA.search(riga)
        if not m:
            continue
        nome = m.group(1).strip(" ,;:-")
        nome = re.sub(r"^(?:(?:spett\.?(?:le)?|gent\.?(?:mo|mi)?|messrs\.?|to|a|da|from|fornitore|cliente|destinatario|"
                      r"intestatario|ragione sociale|fattura|invoice|documento|nota di credito|ordine|order)[\s:.,]+)+",
                      "", nome, flags=re.I).strip()
        n = re.sub(r"[^a-z0-9]", "", nome.lower())
        if len(n) >= 3 and not any(x and x in n for x in nostri):
            return nome[:200]
    return ""


def controparte_provvisoria(Modello, info, testo):
    """Fornitore/cliente non ancora registrato: lo crea con la partita IVA e il nome letti dal documento
    (o "da identificare"), così il documento si registra subito. Basta correggerne il nome una volta."""
    piva = (info.get("partite_iva") or [""])[0]
    paese, numero = (piva[:2], piva[2:]) if piva else ("IT", "")
    if numero:
        esistente = Modello.objects.filter(partita_iva=numero).first()
        if esistente:
            return esistente
    nome = nome_azienda_dal_testo(testo)
    tipo = "Fornitore" if Modello is Fornitore else "Cliente"
    if not nome:
        nome = f"{tipo} da identificare" + (f" (P.IVA {piva})" if numero else "")
    if not numero:
        esistente = Modello.objects.filter(denominazione__iexact=nome).first()
        if esistente:
            return esistente
    return Modello.objects.create(denominazione=nome, partita_iva=numero[:30], nazione=paese,
                                  note="Creato automaticamente da un documento: verificare i dati")


def segna_da_verificare(oggetto, motivo):
    oggetto.da_verificare = True
    oggetto.motivo_verifica = motivo[:300]
    oggetto.save(update_fields=["da_verificare", "motivo_verifica"])


def _registra(nome, dati, h, destinazione, info, testo, controparte, come, mancanti):
    """Registra il documento anche se mancano dati: in quel caso resta segnato "da controllare"."""
    if controparte is None:
        # azienda nuova: viene registrata da sola (nome e partita IVA dal documento) e segnalata nell'avviso in cima
        # alle pagine. La fattura va "da controllare" solo se dal documento non si ricava né il nome né la P.IVA.
        controparte = controparte_provvisoria(Fornitore if destinazione == "passiva" else Cliente, info, testo)
        come = "nuova azienda creata dal documento"
        if controparte.denominazione.endswith("da identificare"):
            mancanti = mancanti + ["azienda da identificare (nome e partita IVA non trovati nel documento)"]
    if destinazione in ("passiva", "attiva"):
        if not info.get("numero"):
            info["numero"] = _numero_da_nome(nome) or nome.rsplit(".", 1)[0][:60]
        if not info.get("data"):
            info["data"] = _data_ripiego(nome).isoformat()
    valori = valori_da_info(info)
    if destinazione == "passiva" and controparte.is_ue:
        valori["reverse_charge"], valori["aliquota"] = True, Decimal("0")
    if destinazione in ("passiva", "attiva") and valori["numero"]:
        filtro = {"direzione": destinazione, "numero": valori["numero"][:60], "anno": valori["data"].year,
                  ("fornitore" if destinazione == "passiva" else "cliente"): controparte}
        esistente = Fattura.objects.filter(**filtro).first()
        if esistente:
            esito = _gia_presente(nome, esistente, f"La fattura {valori['numero']} di {controparte} è già registrata")
            if esito:
                return esito
            valori["numero"] = _numero_libero(valori["numero"][:60], lambda n: Fattura.objects.filter(
                **{**filtro, "numero": n}).exists())
    oggetto = registra_documento(destinazione, controparte, valori, nome, dati, h, provvisorio=bool(mancanti))
    if mancanti:
        motivo = "; ".join(mancanti)
        segna_da_verificare(oggetto, motivo)
        return EsitoImport(nome, "da_confermare", f"{_descrivi(oggetto)} – {controparte}: registrata, da controllare ({motivo})",
                           oggetto)
    return EsitoImport(nome, "creato", f"{_descrivi(oggetto)} – {controparte} (riconosciuta per {come})", oggetto)


def impara_partita_iva(fornitore, partite_iva):
    """Se il fornitore non ha ancora la partita IVA e nel documento ce n'è una sola (oltre alla nostra), la memorizza:
    dalla volta successiva il fornitore viene riconosciuto anche fuori dalla sua cartella."""
    if fornitore.partita_iva or not partite_iva:
        return
    estere = [p for p in partite_iva if not p.startswith("IT")]
    scelta = partite_iva[0] if len(partite_iva) == 1 else (estere[0] if len(estere) == 1 else None)
    if scelta is None:
        return
    paese, numero = scelta[:2], scelta[2:]
    if Fornitore.objects.filter(partita_iva=numero).exclude(pk=fornitore.pk).exists():
        return
    fornitore.partita_iva, fornitore.nazione = numero[:30], paese
    fornitore.save(update_fields=["partita_iva", "nazione"])


def _crea_ordine_generico(nome, dati, h, fornitore, info, avviso=""):
    """Conferma d'ordine di un fornitore senza lettore dedicato: un ordine con il totale del documento."""
    numero = (info.get("numero_ordine") or info.get("numero") or nome.rsplit(".", 1)[0])[:80]
    esistente = OrdineFornitore.objects.filter(fornitore=fornitore, numero_fornitore=numero).first()
    if esistente:
        esito = _gia_presente(nome, esistente, f"La conferma d'ordine {numero} è già registrata")
        if esito:
            return esito
    data_doc = date.fromisoformat(info["data"]) if info.get("data") else _data_ripiego(nome)
    commesse = info.get("commesse") or []
    commessa = commessa_per_numero(commesse[0], data_doc) if commesse else None
    importo = Decimal(info.get("imponibile") or info.get("totale") or "0")
    ordine = OrdineFornitore(fornitore=fornitore, commessa=commessa, numero_fornitore=numero, data=data_doc,
                             stato="confermato", hash_documento=h, note=avviso)
    _allega(ordine.documento, nome_sicuro(nome, "pdf"), dati)
    ordine.save()
    if importo:
        RigaOrdineFornitore.objects.create(ordine=ordine, descrizione=f"Ordine {numero} – come da documento allegato"[:300],
                                           quantita=1, prezzo_unitario=importo, importo=importo)
    avvisi = [avviso] if avviso else ([] if importo else ["importo non trovato nel documento"])
    return EsitoImport(nome, "creato", f"Conferma d'ordine {fornitore} {numero} – € {importo}", ordine, avvisi)


def valori_da_info(info):
    def dec(x):
        return Decimal(x) if x not in (None, "") else None

    def dt(x):
        return date.fromisoformat(x) if x else None

    imponibile = dec(info.get("imponibile"))
    totale = dec(info.get("totale"))
    iva = dec(info.get("iva"))
    if imponibile is None:
        imponibile = totale if totale is not None else Decimal("0")
    aliquota = dec(info.get("aliquota"))
    if aliquota is None:
        aliquota = Decimal("0") if not iva else Decimal("22")
    return {
        "tipo_documento": info.get("tipo_documento") or "TD01",
        "numero": info.get("numero", ""),
        "numero_ordine": info.get("numero_ordine", ""),
        "data": dt(info.get("data")) or date.today(),
        "scadenza": dt(info.get("scadenza")),
        "imponibile": imponibile,
        "aliquota": aliquota,
        "commessa": (info.get("commesse") or [""])[0],
        "descrizione": "",
        "reverse_charge": False,
    }


def _descrivi(oggetto):
    if isinstance(oggetto, Fattura):
        tipo = "Nota di credito" if oggetto.tipo_documento == "TD04" else "Fattura"
        verso = "ricevuta" if oggetto.direzione == "passiva" else "emessa"
        return f"{tipo} {verso} n. {oggetto.numero} – € {oggetto.totale}"
    return f"Commessa {oggetto.numero}"


def registra_documento(destinazione, controparte, v, nome, dati, h, provvisorio=False):
    """Registra fattura o commessa con i valori indicati (letti dal PDF o corretti dall'utente)."""
    if destinazione in ("passiva", "attiva"):
        filtro = {"direzione": destinazione, "numero": v["numero"], "anno": v["data"].year,
                  ("fornitore" if destinazione == "passiva" else "cliente"): controparte}
        if v["numero"] and Fattura.objects.filter(**filtro).exists():
            raise ValueError(f"La fattura {v['numero']} di {controparte} è già registrata")
        commessa = commessa_per_numero(v.get("commessa"), v["data"],
                                       cliente=controparte if destinazione == "attiva" else None) if v.get("commessa") else None
        rc = bool(v.get("reverse_charge"))
        fattura = Fattura(direzione=destinazione, tipo_documento=v["tipo_documento"], numero=v["numero"][:60],
                          data=v["data"], data_scadenza=v.get("scadenza"), reverse_charge=rc, fonte="pdf",
                          hash_documento=h, commessa=commessa, riferimento_esterno=(v.get("commessa") or "")[:200])
        if destinazione == "passiva":
            fattura.fornitore = controparte
        else:
            fattura.cliente = controparte
            m = re.match(r"^(\d+)", v["numero"] or "")
            if m:
                progressivo = int(m.group(1))
                if Fattura.objects.filter(direzione="attiva", anno=v["data"].year, sezionale="",
                                          numero_progressivo=progressivo).exists():
                    if not provvisorio:
                        raise ValueError(f"Il numero {progressivo}/{v['data'].year} è già usato da un'altra fattura emessa")
                else:
                    fattura.numero_progressivo = progressivo
        _allega(fattura.documento, nome_sicuro(nome, "pdf"), dati)
        fattura.save()
        aliquota = Decimal("0") if rc else v["aliquota"]
        RigaFattura.objects.create(
            fattura=fattura, numero_riga=1, descrizione=(v.get("descrizione") or "Come da documento allegato")[:500],
            quantita=1, prezzo_unitario=v["imponibile"], imponibile=v["imponibile"], aliquota_iva=aliquota,
            natura="" if aliquota else ("N3.2" if rc else "N2.2"), commessa=commessa, stato_match="manuale")
        fattura.ricalcola_totali()
        fattura.refresh_from_db()
        return fattura

    # ordine del cliente -> commessa
    numero = (v.get("commessa") or "").strip() or prossimo_numero_commessa()
    commessa = OrdineCliente.objects.filter(numero=numero).first()
    if commessa is None:
        commessa = OrdineCliente.objects.create(
            numero=numero, cliente=controparte, data=v["data"], stato="confermato",
            riferimento_cliente=(v.get("numero_ordine") or v.get("numero") or "")[:100],
            descrizione=(v.get("descrizione") or "Da ordine del cliente")[:300],
            data_consegna_prevista=v.get("scadenza"))
    elif commessa.cliente_id is None and controparte is not None:
        commessa.cliente = controparte
        commessa.save(update_fields=["cliente"])
    if v.get("imponibile") and not commessa.righe.exists():
        rif = v.get("numero_ordine") or v.get("numero") or ""
        RigaOrdineCliente.objects.create(
            ordine=commessa, descrizione=(v.get("descrizione") or f"Ordine {rif} – come da documento allegato")[:300],
            quantita=1, prezzo_unitario=v["imponibile"], aliquota_iva=v.get("aliquota") or 22)
    allegato = AllegatoCommessa(commessa=commessa, tipo="ordine", nome_originale=nome[:255], hash_file=h, data=v["data"])
    _allega(allegato.file, nome_sicuro(nome, "pdf"), dati)
    allegato.save()
    return commessa


def _crea_bozza(nome, dati, h, destinazione, info, motivo, utente):
    bozza = DocumentoDaConfermare(nome_originale=nome[:255], hash_file=h, destinazione=destinazione, dati=info,
                                  motivo=motivo[:300], creato_da=utente[:150])
    _allega(bozza.file, nome_sicuro(nome, "pdf"), dati)
    bozza.save()
    return EsitoImport(nome, "da_confermare", f"Da controllare: {motivo}", bozza)
