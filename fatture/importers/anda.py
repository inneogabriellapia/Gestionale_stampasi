"""Lettore delle fatture e note di credito PDF di ANDA Present Kft. (Budapest)."""
import re
from decimal import Decimal

from .base import NUM_DEC, DocumentoEstratto, RigaEstratta, commesse_in, data_anda, numero_it

RE_RIGA = re.compile(
    rf"^(?P<head>.*?)(?:^|\s)(?P<qty>-?(?:\d{{1,3}}(?: \d{{3}})+|\d+)(?:,\d+)?)\s+(?:(?P<um>[a-zA-Z]{{1,4}})\s+)?"
    rf"(?P<price>{NUM_DEC})\s+(?:(?P<disc>\d+)%\s+)?(?P<pdisc>{NUM_DEC})\s+(?P<amount>{NUM_DEC})\s+"
    rf"(?P<vatp>\d{{1,2}})\s+(?P<vat>{NUM_DEC})\s+(?P<gross>{NUM_DEC})$"
)
RE_DOC = re.compile(r"\b(APJ?-\d{2}/\d+)\b")
RE_DATA = re.compile(r"\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.")
RE_CODICE = re.compile(r"^(?=.*[A-Z0-9]{2})[A-Z0-9][A-Z0-9\-_.]{0,24}$")
RE_TOTALE = re.compile(rf"Total EUR\s+(?P<net>{NUM_DEC})")

ACCESSORI = re.compile(r"(?i)fuvar|setup|printing|nyomtat|tampon|engrav|grav|embroid|transfer|doming|rounding|kerek|freight|transport|delivery|szita")


def riconosci(testo):
    return "anda present" in testo.lower() and bool(RE_DOC.search(testo))


def _codice_e_descrizione(testo, da_colonna_codice=False):
    testo = re.sub(r"\s+", " ", testo).strip()
    parti = testo.split(" ", 1)
    if parti and RE_CODICE.match(parti[0]) and (
            da_colonna_codice or any(c.isdigit() for c in parti[0]) or "-" in parti[0] or len(parti[0]) <= 3):
        codice, descr = parti[0], parti[1] if len(parti) > 1 else ""
    else:
        codice, descr = "", testo
    descr = re.sub(r"(^|\s+)[A-Z]{2}$", "", descr)      # paese di origine (CN, HU...) finito in coda
    descr = re.sub(r"^[A-Z]{2}\s+(?=[A-Z][a-z])", "", descr)
    return codice, descr.strip()


def estrai(testo):
    righe_testo = [r.strip() for r in testo.splitlines()]

    m = RE_DOC.search(testo)
    numero = m.group(1)
    nota_credito = numero.startswith("APJ")

    # date: la prima dopo il numero è la data documento, l'ultima del blocco la scadenza
    pos = m.end()
    date_trovate = RE_DATA.findall(testo[pos:pos + 250])
    data_doc = data_anda(date_trovate[0]) if date_trovate else None
    scadenza = data_anda(date_trovate[2]) if len(date_trovate) >= 3 else None

    doc = DocumentoEstratto(
        tipo="fattura", parser="anda", numero=numero, data=data_doc,
        tipo_documento="TD04" if nota_credito else "TD01", data_scadenza=scadenza,
    )

    m_ord = re.search(r"Order No\.:\s*(\S+)", testo)
    if m_ord:
        doc.extra["ordine_fornitore"] = m_ord.group(1)
    m_trk = re.search(r"Tracking No\.\s*(\S+)", testo)
    if m_trk:
        doc.extra["tracking"] = m_trk.group(1)
    m_inv = re.search(r"Invoice No\.:\s*(\S+)", testo)
    if m_inv:
        doc.extra["fattura_rettificata"] = m_inv.group(1)
    m_ship = re.search(r"Shipping Address:\s*\n(.+)", testo)
    if m_ship:
        doc.extra["destinatario"] = m_ship.group(1).strip()

    # --- righe ---
    in_tabella = False
    commessa = ""
    prefisso = []
    ultima = None             # ultima riga creata (per aggiungere descrizione successiva)
    chiusa = True             # True dopo 'Tariff No.' / 'Ext. Doc.' -> il testo seguente è della riga successiva
    indice_articolo = None

    for linea in righe_testo:
        if not linea:
            continue
        if linea.startswith("(net)") or linea.startswith("No.:") or (linea.startswith("No.") and "Description" in linea):
            in_tabella = True
            continue
        if not in_tabella:
            continue
        if linea.startswith("Total EUR"):
            in_tabella = False
            continue
        if linea.startswith("Ext. Doc. No."):
            rif = linea.replace("Ext. Doc. No.", "").strip()
            trovate = commesse_in(rif)
            commessa = trovate[0] if trovate else rif
            if rif and rif not in doc.commesse:
                doc.commesse.append(rif)
            prefisso, chiusa, indice_articolo = [], True, None
            continue
        if linea.startswith(("Shipment No.", "Order No.", "Invoice No.", "Unit Pr.", "No. ", "(pcs)")):
            prefisso, chiusa = [], True
            continue
        if linea.startswith("Tariff No."):
            chiusa = True
            continue

        mr = RE_RIGA.match(linea)
        if mr:
            head = mr.group("head").strip()
            codice, descr = _codice_e_descrizione(head, True) if head else ("", "")
            if codice:
                descr = " ".join(prefisso + [descr]).strip()
            else:
                codice, descr = _codice_e_descrizione(" ".join(prefisso + [head]))
            imponibile = numero_it(mr.group("amount"))
            quantita = numero_it(mr.group("qty"))
            prezzo = numero_it(mr.group("price"))
            if nota_credito:  # in FatturaPA le note di credito hanno importi positivi
                imponibile, quantita = abs(imponibile), abs(quantita)
            accessoria = bool(ACCESSORI.search(descr)) or codice.endswith("SETUP") or bool(re.fullmatch(r"[A-Z]{1,2}\d", codice))
            riga = RigaEstratta(
                codice=codice, descrizione=descr, quantita=quantita, prezzo_unitario=prezzo,
                imponibile=imponibile, unita_misura=mr.group("um") or "",
                sconto_percentuale=Decimal(mr.group("disc") or 0), commessa=commessa,
                accessoria=accessoria, indice_principale=indice_articolo if accessoria else None,
            )
            doc.righe.append(riga)
            if not accessoria:
                indice_articolo = len(doc.righe) - 1
            ultima, prefisso, chiusa = riga, [], False
            continue

        # testo descrittivo
        if not chiusa and ultima is not None:
            ultima.descrizione = f"{ultima.descrizione} {linea}".strip()
            if not ultima.codice:
                c, d = _codice_e_descrizione(ultima.descrizione)
                if c:
                    ultima.codice, ultima.descrizione = c, d
        else:
            prefisso.append(linea)

    mt = RE_TOTALE.search(testo)
    if mt:
        doc.totale = abs(numero_it(mt.group("net")))
    doc.verifica_totale()
    if doc.data is None:
        doc.avvisi.append("Data del documento non trovata.")
    return doc
