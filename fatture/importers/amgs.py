"""Lettore dei documenti PDF di AMGS Group Sp. z o.o. (Danzica): fatture e conferme d'ordine."""
import re
from decimal import Decimal

from .base import NUM, NUM_DEC, DocumentoEstratto, RigaEstratta, commesse_in, data_eu, numero_it

RE_RIGA_FATTURA = re.compile(
    rf"^(?P<n>\d+)\s+(?P<head>.+?)\s+(?P<qty>{NUM_DEC})\s+(?P<um>\S+)\s+(?P<price>{NUM_DEC})\s+(?P<disc>{NUM_DEC})\s+"
    rf"(?P<pnet>{NUM_DEC})\s+(?P<rate>\S+)\s+(?P<net>{NUM_DEC})\s+(?P<tax>{NUM_DEC})\s+(?P<gross>{NUM_DEC})$"
)
RE_RIGA_ORDINE = re.compile(
    rf"^(?P<n>\d+)\s+(?:(?P<desc>.+?)\s+)?(?P<qty>{NUM})\s+(?P<cur>[A-Z]{{3}})\s+(?P<price>{NUM_DEC})\s+(?P<net>{NUM_DEC})\s+(?P<gross>{NUM_DEC})$"
)
RE_TESTA_ARTICOLO = re.compile(r"^(?P<code>.*?)\s*(?P<prod>\d{6})\s*/\s*(?P<name>.*)$")
ACCESSORI = re.compile(r"(?i)transport|delivery|dostawa|fedex|ups|dhl|tnt|shipping|kurier|setup|matryc|impianto")


def riconosci(testo):
    t = testo.lower()
    return "amgs" in t and ("invoice" in t and "/spr/" in t or "order confirmation" in t)


def _accessoria(testo):
    return bool(ACCESSORI.search(testo))


def estrai(testo):
    if "order confirmation" in testo.lower() and "/SPR/" not in testo:
        return _estrai_ordine(testo)
    return _estrai_fattura(testo)


def _estrai_fattura(testo):
    m = re.search(r"(?:Invoice|Correcting invoice)\s+(\d+/SPR/\d{4})", testo)
    numero = m.group(1) if m else ""
    correttiva = bool(re.search(r"(?i)correct(ing|ive) invoice|korekta", testo))
    m_data = re.search(r"Invoice date:(.*?)(\d{1,2}\.\d{1,2}\.\d{4})", testo, re.S)
    data_doc = data_eu(m_data.group(2)) if m_data else None
    m_sc = re.search(r"Due in:.*?=\s*(\d{1,2}\.\d{1,2}\.\d{4})", testo)
    doc = DocumentoEstratto(tipo="fattura", parser="amgs", numero=numero, data=data_doc,
                            tipo_documento="TD04" if correttiva else "TD01",
                            data_scadenza=data_eu(m_sc.group(1)) if m_sc else None)

    ultima, indice_articolo = None, None
    in_tabella = False
    for linea in (l.strip() for l in testo.splitlines()):
        if not linea:
            continue
        if linea.startswith("No. Code Item name"):
            in_tabella = True
            continue
        if linea.startswith(("Continued on the next page", "Tax rate", "Podatek", "BDO:")) or linea.startswith("Invoice "):
            in_tabella = False
            continue
        if not in_tabella:
            continue
        if linea in ("Net price", "nt [%] rate value value"):
            continue
        mr = RE_RIGA_FATTURA.match(linea)
        if mr:
            head = mr.group("head")
            mt = RE_TESTA_ARTICOLO.match(head)
            if mt:
                codice = re.sub(r"\s+", " ", mt.group("code")).strip(" .")
                descr = mt.group("name").strip()
                rif_produzione = mt.group("prod")
            else:
                parti = head.split(" ", 1)
                codice, descr, rif_produzione = parti[0], (parti[1] if len(parti) > 1 else ""), ""
            accessoria = _accessoria(descr) or codice == "0001TR"
            commesse = commesse_in(descr)
            if accessoria and ultima is not None:
                commessa = ultima.commessa
            else:
                commessa = commesse[0] if commesse else ""
            riga = RigaEstratta(
                codice=codice, descrizione=descr, quantita=numero_it(mr.group("qty")),
                prezzo_unitario=numero_it(mr.group("pnet")), imponibile=abs(numero_it(mr.group("net"))),
                unita_misura="pz" if mr.group("um") == "szt." else mr.group("um"),
                sconto_percentuale=numero_it(mr.group("disc")) or Decimal("0"),
                commessa=commessa, accessoria=accessoria,
                indice_principale=indice_articolo if accessoria else None,
            )
            if rif_produzione:
                riga.descrizione = f"{descr} (prod. AMGS {rif_produzione})"
            doc.righe.append(riga)
            if not accessoria:
                indice_articolo = len(doc.righe) - 1
            if commessa and commessa not in doc.commesse:
                doc.commesse.append(commessa)
            ultima = riga
            continue
        if ultima is not None and not linea.startswith("No."):
            # continuazione della descrizione (es. "Retissima- BLU"); può contenere il numero commessa
            if "(prod. AMGS" in ultima.descrizione:
                base, prod = ultima.descrizione.rsplit(" (prod. AMGS", 1)
                ultima.descrizione = f"{base} {linea} (prod. AMGS{prod}"
            else:
                ultima.descrizione = f"{ultima.descrizione} {linea}"
            if not ultima.commessa and not ultima.accessoria:
                trovate = commesse_in(linea)
                if trovate:
                    ultima.commessa = trovate[0]
                    if trovate[0] not in doc.commesse:
                        doc.commesse.append(trovate[0])

    m_tot = re.search(rf"Total: in EUR\s+({NUM_DEC})", testo)
    if m_tot:
        doc.totale = abs(numero_it(m_tot.group(1)))
    doc.verifica_totale()
    return doc


def _estrai_ordine(testo):
    m = re.search(r"(AMGS/\d{4}/\d{2}/\d{2}/\d+(?:/\d+)?)", testo)
    m_data = re.search(r"Order confirmation date\s+(\d{1,2}\.\d{1,2}\.\d{4})", testo)
    doc = DocumentoEstratto(tipo="ordine", parser="amgs", numero=m.group(1) if m else "",
                            data=data_eu(m_data.group(1)) if m_data else None)
    m_off = re.search(r"Offer date:\s*(\d{1,2}\.\d{1,2}\.\d{4})", testo)
    if m_off:
        doc.extra["data_offerta"] = m_off.group(1)
    indice_articolo, commessa = None, ""
    linee = [l.strip() for l in testo.splitlines()]
    in_tabella = False
    for i, linea in enumerate(linee):
        if linea.startswith("No. Product"):
            in_tabella = True
            continue
        if linea.startswith("Total"):
            in_tabella = False
        if not in_tabella:
            continue
        mr = RE_RIGA_ORDINE.match(linea)
        if not mr:
            continue
        descr = (mr.group("desc") or "").strip()
        if not descr:
            # descrizione andata a capo sopra e sotto la riga dei numeri
            sopra = linee[i - 1] if i > 0 and not RE_RIGA_ORDINE.match(linee[i - 1]) and "NETTO" not in linee[i - 1] else ""
            sotto = linee[i + 1] if i + 1 < len(linee) and not RE_RIGA_ORDINE.match(linee[i + 1]) \
                and not linee[i + 1].startswith(("0% VAT", "Total")) else ""
            descr = f"{sopra} {sotto}".strip()
        accessoria = _accessoria(descr)
        trovate = commesse_in(descr)
        if not accessoria:
            commessa = trovate[0] if trovate else commessa
        doc.righe.append(RigaEstratta(
            codice="", descrizione=descr, quantita=numero_it(mr.group("qty")),
            prezzo_unitario=numero_it(mr.group("price")), imponibile=numero_it(mr.group("net")),
            commessa=commessa, accessoria=accessoria, indice_principale=indice_articolo if accessoria else None,
        ))
        if not accessoria:
            indice_articolo = len(doc.righe) - 1
        if commessa and commessa not in doc.commesse:
            doc.commesse.append(commessa)
    m_tot = re.search(rf"Total\s+EUR\s+({NUM_DEC})", testo)
    if m_tot:
        doc.totale = numero_it(m_tot.group(1))
        doc.verifica_totale()
    if not doc.commesse:
        doc.avvisi.append("Numero commessa non trovato nella conferma d'ordine: collegarla a mano.")
    return doc
