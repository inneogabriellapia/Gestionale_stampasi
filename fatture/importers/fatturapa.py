"""Lettura delle fatture elettroniche XML (FatturaPA 1.2.x), anche firmate .p7m."""
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from xml.etree import ElementTree as ET

from .base import RigaEstratta, commesse_in


def _locale(tag):
    return tag.rsplit("}", 1)[-1]


def _trova(el, percorso):
    """Ricerca indipendente dai namespace: percorso tipo 'A/B/C'."""
    if el is None:
        return None
    nodi = [el]
    for parte in percorso.split("/"):
        nuovi = []
        for n in nodi:
            nuovi += [c for c in n if _locale(c.tag) == parte]
        nodi = nuovi
        if not nodi:
            return None
    return nodi[0]


def _tutti(el, nome):
    return [c for c in el.iter() if _locale(c.tag) == nome]


def _testo(el, percorso, default=""):
    n = _trova(el, percorso)
    return n.text.strip() if n is not None and n.text else default


def _dec(testo, default="0"):
    try:
        return Decimal(testo or default)
    except Exception:
        return Decimal(default)


def estrai_xml_da_p7m(dati: bytes) -> bytes:
    """Estrae l'XML contenuto in un file firmato .p7m (metodo semplice, valido per la maggior parte dei file SdI)."""
    if dati[:1] not in (b"<", b"\xef") and not dati.lstrip().startswith(b"<"):
        try:
            import base64
            decod = base64.b64decode(dati, validate=False)
            if b"FatturaElettronica" in decod:
                dati = decod
        except Exception:
            pass
    inizio = dati.find(b"<?xml")
    if inizio < 0:
        m = re.search(rb"<[\w]*:?FatturaElettronica[ >]", dati)
        inizio = m.start() if m else -1
    m_fine = list(re.finditer(rb"</[\w]*:?FatturaElettronica>", dati))
    if inizio < 0 or not m_fine:
        raise ValueError("XML non trovato nel file firmato")
    xml = dati[inizio:m_fine[-1].end()]
    # rimuove eventuali intestazioni di blocchi ASN.1 spezzati (byte non stampabili)
    xml = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", xml)
    return xml


@dataclass
class Soggetto:
    denominazione: str
    paese: str
    partita_iva: str
    codice_fiscale: str = ""
    indirizzo: str = ""
    cap: str = ""
    comune: str = ""
    provincia: str = ""


@dataclass
class FatturaXML:
    cedente: Soggetto
    cessionario: Soggetto
    tipo_documento: str
    numero: str
    data: date
    totale: Decimal
    valuta: str = "EUR"
    data_scadenza: date = None
    righe: list = field(default_factory=list)
    imposta: Decimal = Decimal("0")
    commesse: list = field(default_factory=list)
    avvisi: list = field(default_factory=list)


def _soggetto(nodo):
    anag = _trova(nodo, "DatiAnagrafici")
    den = _testo(anag, "Anagrafica/Denominazione") or (
        _testo(anag, "Anagrafica/Nome") + " " + _testo(anag, "Anagrafica/Cognome")).strip()
    sede = _trova(nodo, "Sede")
    return Soggetto(
        denominazione=den,
        paese=_testo(anag, "IdFiscaleIVA/IdPaese", "IT"),
        partita_iva=_testo(anag, "IdFiscaleIVA/IdCodice"),
        codice_fiscale=_testo(anag, "CodiceFiscale"),
        indirizzo=(_testo(sede, "Indirizzo") + " " + _testo(sede, "NumeroCivico")).strip(),
        cap=_testo(sede, "CAP"), comune=_testo(sede, "Comune"), provincia=_testo(sede, "Provincia"),
    )


def leggi(dati: bytes):
    """Restituisce la lista di FatturaXML contenute nel file (un file può contenere più corpi)."""
    if not dati.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        dati = estrai_xml_da_p7m(dati)
    radice = ET.fromstring(dati)
    header = _trova(radice, "FatturaElettronicaHeader")
    cedente = _soggetto(_trova(header, "CedentePrestatore"))
    cessionario = _soggetto(_trova(header, "CessionarioCommittente"))
    risultati = []
    for body in [c for c in radice if _locale(c.tag) == "FatturaElettronicaBody"]:
        dg = _trova(body, "DatiGenerali/DatiGeneraliDocumento")
        f = FatturaXML(
            cedente=cedente, cessionario=cessionario,
            tipo_documento=_testo(dg, "TipoDocumento", "TD01"),
            numero=_testo(dg, "Numero"),
            data=date.fromisoformat(_testo(dg, "Data")),
            totale=_dec(_testo(dg, "ImportoTotaleDocumento")),
            valuta=_testo(dg, "Divisa", "EUR"),
        )
        for nodo in _tutti(body, "DatiOrdineAcquisto") + _tutti(body, "DatiContratto") + _tutti(body, "DatiDDT"):
            for idd in _tutti(nodo, "IdDocumento") + _tutti(nodo, "NumeroDDT"):
                for c in commesse_in(idd.text or "") or ([idd.text.strip()] if idd.text else []):
                    if c not in f.commesse:
                        f.commesse.append(c)
        for linea in _tutti(body, "DettaglioLinee"):
            descr = _testo(linea, "Descrizione")
            cod = _testo(linea, "CodiceArticolo/CodiceValore")
            qta = _dec(_testo(linea, "Quantita"), "1")
            prezzo = _dec(_testo(linea, "PrezzoUnitario"))
            sconto = Decimal("0")
            sm = _trova(linea, "ScontoMaggiorazione")
            if sm is not None and _testo(sm, "Percentuale"):
                sconto = _dec(_testo(sm, "Percentuale"))
                if _testo(sm, "Tipo") == "MG":
                    sconto = -sconto
            trovate = commesse_in(descr)
            riga = RigaEstratta(
                codice=cod, descrizione=descr, quantita=qta, prezzo_unitario=prezzo,
                imponibile=_dec(_testo(linea, "PrezzoTotale")), unita_misura=_testo(linea, "UnitaMisura"),
                sconto_percentuale=sconto, commessa=trovate[0] if trovate else (f.commesse[0] if len(f.commesse) == 1 else ""),
            )
            riga.aliquota_iva = _dec(_testo(linea, "AliquotaIVA"))
            riga.natura = _testo(linea, "Natura")
            f.righe.append(riga)
        for rie in _tutti(body, "DatiRiepilogo"):
            f.imposta += _dec(_testo(rie, "Imposta"))
        scad = _tutti(body, "DataScadenzaPagamento")
        if scad and scad[0].text:
            f.data_scadenza = date.fromisoformat(scad[0].text.strip())
        risultati.append(f)
    return risultati
