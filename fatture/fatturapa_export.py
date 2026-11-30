"""
Generazione XML FatturaPA (formato FPR12, versione 1.2.2).

- fattura emessa (TD01/TD04/TD05/TD24) → XML da inviare al cliente tramite SdI
- fattura ricevuta da fornitore UE in reverse charge → integrazione TD17/TD18/TD19

Il file prodotto va inviato tramite il proprio intermediario/canale SdI (che di norma
lo valida prima dell'invio). Prima della messa in produzione verificare con il commercialista
le scelte su Natura IVA, TipoDocumento e numerazione delle integrazioni.
"""
from collections import defaultdict
from decimal import Decimal
from xml.etree import ElementTree as ET

from anagrafiche.models import Azienda

from .models import arrotonda

NS = "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2"


def _sub(padre, tag, testo=None):
    el = ET.SubElement(padre, tag)
    if testo is not None:
        el.text = str(testo)
    return el


def _fmt(valore, decimali=2):
    q = Decimal(1).scaleb(-decimali)
    return str(Decimal(valore).quantize(q))


def _anagrafica(padre, denominazione, paese, piva, cf, indirizzo, cap, comune, provincia, regime=None):
    dati = _sub(padre, "DatiAnagrafici")
    if piva:
        idf = _sub(dati, "IdFiscaleIVA")
        _sub(idf, "IdPaese", (paese or "IT").upper())
        _sub(idf, "IdCodice", piva)
    if cf and (paese or "IT").upper() == "IT":
        _sub(dati, "CodiceFiscale", cf)
    an = _sub(dati, "Anagrafica")
    _sub(an, "Denominazione", denominazione[:80])
    if regime:
        _sub(dati, "RegimeFiscale", regime)
    sede = _sub(padre, "Sede")
    _sub(sede, "Indirizzo", (indirizzo or "-")[:60])
    estero = (paese or "IT").upper() != "IT"
    _sub(sede, "CAP", "00000" if estero or not cap else cap[:5])
    _sub(sede, "Comune", (comune or "-")[:60])
    if provincia and not estero:
        _sub(sede, "Provincia", provincia.upper()[:2])
    _sub(sede, "Nazione", (paese or "IT").upper())


def _azienda_come(padre, azienda, cedente):
    _anagrafica(padre, azienda.ragione_sociale, azienda.nazione, azienda.partita_iva, azienda.codice_fiscale,
                azienda.indirizzo, azienda.cap, azienda.comune, azienda.provincia,
                regime=azienda.regime_fiscale if cedente else None)
    if cedente and azienda.rea_numero and azienda.rea_ufficio:
        rea = _sub(padre, "IscrizioneREA")
        _sub(rea, "Ufficio", azienda.rea_ufficio)
        _sub(rea, "NumeroREA", azienda.rea_numero)
        _sub(rea, "StatoLiquidazione", "LN")


def _controparte(padre, c, regime=None):
    _anagrafica(padre, c.denominazione, c.nazione, c.partita_iva, c.codice_fiscale, c.indirizzo, c.cap,
                c.comune, c.provincia, regime=regime)


def _progressivo(fattura, prefisso=""):
    n, alfabeto, out = fattura.pk, "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ", ""
    while n:
        n, r = divmod(n, 36)
        out = alfabeto[r] + out
    return (prefisso + out.rjust(5, "0"))[-5:]


def _header(radice, azienda, progressivo, codice_destinatario, pec=""):
    header = _sub(radice, "FatturaElettronicaHeader")
    dt = _sub(header, "DatiTrasmissione")
    idt = _sub(dt, "IdTrasmittente")
    _sub(idt, "IdPaese", "IT")
    _sub(idt, "IdCodice", azienda.codice_fiscale or azienda.partita_iva)
    _sub(dt, "ProgressivoInvio", progressivo)
    _sub(dt, "FormatoTrasmissione", "FPR12")
    _sub(dt, "CodiceDestinatario", codice_destinatario or "0000000")
    if pec and (codice_destinatario or "0000000") == "0000000":
        _sub(dt, "PECDestinatario", pec)
    return header


def _linee_e_riepilogo(body_beni, righe, aliquota_forzata=None, segno=Decimal("1")):
    riepilogo = defaultdict(lambda: Decimal("0"))
    for i, r in enumerate(righe, start=1):
        aliquota = Decimal(aliquota_forzata if aliquota_forzata is not None else r.aliquota_iva)
        natura = "" if aliquota > 0 else (r.natura or "N2.2")
        imponibile = r.imponibile * segno
        linea = _sub(body_beni, "DettaglioLinee")
        _sub(linea, "NumeroLinea", i)
        if r.codice_articolo:
            ca = _sub(linea, "CodiceArticolo")
            _sub(ca, "CodiceTipo", "INTERNO" if aliquota_forzata is None else "FORNITORE")
            _sub(ca, "CodiceValore", r.codice_articolo[:35])
        _sub(linea, "Descrizione", (r.descrizione or "-")[:1000])
        if r.quantita:
            _sub(linea, "Quantita", _fmt(r.quantita, 2 if r.quantita == r.quantita.to_integral() else 4))
            if r.unita_misura:
                _sub(linea, "UnitaMisura", r.unita_misura[:10])
            prezzo = (imponibile / r.quantita) if r.sconto_percentuale else r.prezzo_unitario * segno
        else:
            prezzo = imponibile
        _sub(linea, "PrezzoUnitario", _fmt(prezzo, 6 if abs(prezzo) < 1 else 2))
        _sub(linea, "PrezzoTotale", _fmt(imponibile))
        _sub(linea, "AliquotaIVA", _fmt(aliquota))
        if natura:
            _sub(linea, "Natura", natura)
        riepilogo[(aliquota, natura)] += imponibile
    totale_iva = Decimal("0")
    for (aliquota, natura), imponibile in sorted(riepilogo.items()):
        rie = _sub(body_beni, "DatiRiepilogo")
        _sub(rie, "AliquotaIVA", _fmt(aliquota))
        if natura:
            _sub(rie, "Natura", natura)
        imposta = arrotonda(imponibile * aliquota / 100)
        totale_iva += imposta
        _sub(rie, "ImponibileImporto", _fmt(imponibile))
        _sub(rie, "Imposta", _fmt(imposta))
        if aliquota > 0:
            _sub(rie, "EsigibilitaIVA", "I")
        elif natura.startswith("N6"):
            _sub(rie, "RiferimentoNormativo", "Inversione contabile")
    return sum(riepilogo.values(), Decimal("0")), totale_iva


def _serializza(radice):
    ET.register_namespace("p", NS)
    ET.register_namespace("ds", "http://www.w3.org/2000/09/xmldsig#")
    ET.indent(radice, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(radice, encoding="utf-8")


def _radice():
    return ET.Element(f"{{{NS}}}FatturaElettronica", {"versione": "FPR12"})


def nome_file(azienda, progressivo):
    return f"IT{azienda.codice_fiscale or azienda.partita_iva}_{progressivo}.xml"


def xml_fattura_emessa(fattura):
    if fattura.direzione != "attiva":
        raise ValueError("Questa funzione genera l'XML delle sole fatture emesse")
    azienda = Azienda.corrente()
    cliente = fattura.cliente
    progressivo = _progressivo(fattura)
    radice = _radice()
    codice_dest = "XXXXXXX" if cliente.is_estero else (cliente.codice_destinatario or "0000000")
    header = _header(radice, azienda, progressivo, codice_dest, cliente.pec)
    _azienda_come(_sub(header, "CedentePrestatore"), azienda, cedente=True)
    _controparte(_sub(header, "CessionarioCommittente"), cliente)

    body = _sub(radice, "FatturaElettronicaBody")
    dg = _sub(_sub(body, "DatiGenerali"), "DatiGeneraliDocumento")
    _sub(dg, "TipoDocumento", fattura.tipo_documento)
    _sub(dg, "Divisa", fattura.valuta)
    _sub(dg, "Data", fattura.data.isoformat())
    _sub(dg, "Numero", fattura.numero)
    beni = _sub(body, "DatiBeniServizi")
    imponibile, iva = _linee_e_riepilogo(beni, list(fattura.righe.all()))
    # ImportoTotaleDocumento va dopo Numero: lo inseriamo nella posizione corretta
    tot = ET.Element("ImportoTotaleDocumento")
    tot.text = _fmt(imponibile + iva)
    dg.insert(list(dg).index(dg.find("Numero")) + 1, tot)
    if fattura.commessa_id:
        doa = ET.Element("DatiOrdineAcquisto")
        _sub(doa, "IdDocumento", fattura.commessa.riferimento_cliente or fattura.commessa.numero)
        dg_parent = body.find("DatiGenerali")
        dg_parent.append(doa)
    if fattura.data_scadenza:
        pag = _sub(body, "DatiPagamento")
        _sub(pag, "CondizioniPagamento", "TP02")
        det = _sub(pag, "DettaglioPagamento")
        _sub(det, "ModalitaPagamento", fattura.modalita_pagamento or "MP05")
        _sub(det, "DataScadenzaPagamento", fattura.data_scadenza.isoformat())
        _sub(det, "ImportoPagamento", _fmt(imponibile + iva))
        if azienda.iban:
            _sub(det, "IBAN", azienda.iban.replace(" ", ""))
    return nome_file(azienda, progressivo), _serializza(radice)


def xml_integrazione(fattura):
    """Integrazione/autofattura per acquisti da fornitori UE (TD17/TD18/TD19)."""
    if fattura.direzione != "passiva" or not fattura.reverse_charge:
        raise ValueError("L'integrazione si genera solo per fatture ricevute in reverse charge")
    azienda = Azienda.corrente()
    fornitore = fattura.fornitore
    progressivo = _progressivo(fattura, "R")
    radice = _radice()
    header = _header(radice, azienda, progressivo, azienda.codice_destinatario)
    _controparte(_sub(header, "CedentePrestatore"), fornitore, regime="RF18")
    _azienda_come(_sub(header, "CessionarioCommittente"), azienda, cedente=False)

    body = _sub(radice, "FatturaElettronicaBody")
    dgen = _sub(body, "DatiGenerali")
    dg = _sub(dgen, "DatiGeneraliDocumento")
    _sub(dg, "TipoDocumento", fornitore.tipo_integrazione or "TD18")
    _sub(dg, "Divisa", "EUR")
    data_int = fattura.data_registrazione or fattura.data
    _sub(dg, "Data", data_int.isoformat())
    _sub(dg, "Numero", f"INT-{fattura.protocollo_integrazione or fattura.pk}/{data_int.year}")
    segno = fattura.segno
    beni = _sub(body, "DatiBeniServizi")
    imponibile, iva = _linee_e_riepilogo(beni, list(fattura.righe.all()),
                                         aliquota_forzata=fattura.aliquota_integrazione, segno=segno)
    tot = ET.Element("ImportoTotaleDocumento")
    tot.text = _fmt(imponibile + iva)
    dg.insert(list(dg).index(dg.find("Numero")) + 1, tot)
    caus = ET.Element("Causale")
    caus.text = f"Integrazione fattura {fattura.numero} del {fattura.data:%d/%m/%Y} - art. 46 D.L. 331/1993"[:200]
    dg.append(caus)
    fc = _sub(dgen, "DatiFattureCollegate")
    _sub(fc, "IdDocumento", fattura.numero[:20])
    _sub(fc, "Data", fattura.data.isoformat())
    return nome_file(azienda, progressivo), _serializza(radice)
