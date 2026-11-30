"""Strutture comuni ai lettori di documenti dei fornitori."""
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional

NUM = r"-?(?:\d{1,3}(?: \d{3})+|\d+)(?:,\d+)?"
NUM_DEC = r"-?(?:\d{1,3}(?: \d{3})+|\d+),\d+"
RE_COMMESSA = re.compile(r"(?<!\d)(2\d{5})(?!\d)")  # i nostri numeri commessa: 6 cifre che iniziano con 2


class DocumentoNonRiconosciuto(Exception):
    pass


def numero_it(testo):
    """'1 714,00' → Decimal('1714.00') ; '-0,004' → Decimal('-0.004')"""
    if testo is None:
        return None
    t = str(testo).strip().replace(" ", "").replace(" ", "").replace(".", "").replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def data_anda(testo):
    """'2026. 11. 04.' → date"""
    m = re.search(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?", testo or "")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def data_eu(testo):
    """'30.10.2026' → date"""
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", testo or "")
    return date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None


def commesse_in(testo):
    return RE_COMMESSA.findall(testo or "")


@dataclass
class RigaEstratta:
    codice: str
    descrizione: str
    quantita: Decimal
    prezzo_unitario: Decimal
    imponibile: Decimal
    unita_misura: str = ""
    sconto_percentuale: Decimal = Decimal("0")
    commessa: str = ""
    accessoria: bool = False      # avviamento, stampa, trasporto...
    indice_principale: Optional[int] = None  # indice della riga articolo a cui attribuire il costo


@dataclass
class DocumentoEstratto:
    tipo: str                       # 'fattura' | 'ordine'
    parser: str                     # 'anda' | 'amgs'
    numero: str
    data: date
    tipo_documento: str = "TD01"
    data_scadenza: Optional[date] = None
    totale: Decimal = Decimal("0")
    valuta: str = "EUR"
    righe: list = field(default_factory=list)
    commesse: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    avvisi: list = field(default_factory=list)

    def somma_righe(self):
        return sum((r.imponibile for r in self.righe), Decimal("0"))

    def verifica_totale(self):
        diff = abs(self.somma_righe() - self.totale)
        if diff > Decimal("0.05"):
            self.avvisi.append(
                f"La somma delle righe ({self.somma_righe()}) non coincide con il totale del documento ({self.totale}): controllare."
            )
        return diff <= Decimal("0.05")


def testo_da_percorso(percorso):
    """Per i processi di lettura in parallelo: testo del PDF dato il percorso, None se non leggibile
    (in quel caso il file viene riletto normalmente e l'errore registrato come sempre)."""
    try:
        return leggi_testo_pdf(str(percorso))
    except Exception:
        return None


def leggi_testo_pdf(percorso_o_file):
    import pdfplumber

    with pdfplumber.open(percorso_o_file) as pdf:
        # pagine separate da "\f": serve a contarle (un elenco di 70 pagine non è una fattura)
        testo = "\n\f\n".join((p.extract_text() or "") for p in pdf.pages)
    # caratteri nulli (alcuni PDF li contengono) non possono essere salvati in PostgreSQL
    return testo.replace("\x00", "")
