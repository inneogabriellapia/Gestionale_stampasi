"""
Timbro di integrazione IVA sulle fatture estere (reverse charge) e fascicolo da stampare fronte/retro.

Il timbro riporta: riferimenti normativi, imponibile, IVA 22%, totale, protocollo nel registro
acquisti e nel registro vendite. La posizione si imposta per fornitore (in mm).
"""
import io

from django.core.files.base import ContentFile
from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import Color, black
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

LARGHEZZA, ALTEZZA = 82 * mm, 34 * mm


def _euro(valore):
    s = f"{valore:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _disegna_timbro(c, x, y, fattura):
    blu = Color(0.05, 0.15, 0.45)
    c.setStrokeColor(blu)
    c.setFillColor(blu)
    c.setLineWidth(1.2)
    c.roundRect(x, y, LARGHEZZA, ALTEZZA, 2 * mm, stroke=1, fill=0)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(x + 3 * mm, y + ALTEZZA - 5 * mm, "INTEGRAZIONE DELLA FATTURA AI SENSI")
    c.setFont("Helvetica", 6.5)
    tipo = fattura.fornitore.tipo_integrazione
    norme = [
        ("art. 17, commi 5 e 6, D.P.R. 633/72", tipo == "TD19"),
        ("art. 17, comma 2 / art. 7-ter D.P.R. 633/72", tipo == "TD17"),
        ("art. 46 D.L. 331/1993 (acquisti intra-UE)", tipo == "TD18"),
    ]
    yy = y + ALTEZZA - 9 * mm
    for testo, scelto in norme:
        c.rect(x + 3 * mm, yy - 0.3 * mm, 2.4 * mm, 2.4 * mm, stroke=1, fill=1 if scelto else 0)
        c.drawString(x + 7 * mm, yy, testo)
        yy -= 3.3 * mm
    segno = -1 if fattura.tipo_documento == "TD04" else 1
    c.setFont("Helvetica", 7.5)
    righe = [
        ("Imponibile", _euro(fattura.imponibile * segno)),
        (f"IVA {fattura.aliquota_integrazione:.0f}%", _euro(fattura.iva_integrazione * segno)),
        ("Totale fattura", _euro((fattura.imponibile + fattura.iva_integrazione) * segno)),
    ]
    yy = y + 10 * mm
    for etichetta, valore in righe:
        c.drawString(x + 3 * mm, yy, etichetta)
        c.drawRightString(x + 38 * mm, yy, valore)
        yy -= 3.6 * mm
    anno = (fattura.data_registrazione or fattura.data).year
    c.setFont("Helvetica", 7)
    c.drawString(x + 42 * mm, y + 10 * mm, f"Prot. reg. fatt. ricev.: {fattura.protocollo or '-'}/{anno}")
    c.drawString(x + 42 * mm, y + 6.4 * mm, f"Prot. reg. fatt. emesse: {fattura.protocollo_integrazione or '-'}/{anno}")
    if fattura.data_registrazione:
        c.drawString(x + 42 * mm, y + 2.8 * mm, f"Registrata il {fattura.data_registrazione:%d/%m/%Y}")
    c.setFillColor(black)


def pdf_timbrato(fattura):
    """Restituisce i byte del PDF della fattura con il timbro sulla prima pagina."""
    if not fattura.documento:
        raise ValueError("La fattura non ha il PDF originale allegato")
    from web.archivio_locale import leggi_documento
    lettore = PdfReader(io.BytesIO(leggi_documento(fattura.documento.name)))
    prima = lettore.pages[0]
    larg, alt = float(prima.mediabox.width), float(prima.mediabox.height)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(larg, alt))
    x = min(fattura.fornitore.timbro_x_mm * mm, larg - LARGHEZZA - 5)
    y = min(fattura.fornitore.timbro_y_mm * mm, alt - ALTEZZA - 5)
    _disegna_timbro(c, x, y, fattura)
    c.save()
    buf.seek(0)
    sovrapposizione = PdfReader(buf).pages[0]
    scrittore = PdfWriter()
    for pagina in lettore.pages:
        scrittore.add_page(pagina)
    # il timbro si applica alla pagina già nel PDF nuovo (pypdf 7 non permette di modificare quella letta)
    scrittore.pages[0].merge_page(sovrapposizione)
    out = io.BytesIO()
    scrittore.write(out)
    return out.getvalue()


def salva_pdf_timbrato(fattura):
    dati = pdf_timbrato(fattura)
    nome = f"{fattura.fornitore.denominazione.split()[0]}_{fattura.numero.replace('/', '_')}_timbrata.pdf"
    if fattura.documento_timbrato:
        fattura.documento_timbrato.delete(save=False)
    fattura.documento_timbrato.save(nome, ContentFile(dati), save=True)
    return fattura.documento_timbrato


def fascicolo_fronte_retro(fatture):
    """Unisce più fatture timbrate in un solo PDF; aggiunge una pagina bianca dopo i documenti
    con pagine dispari, così ogni fattura inizia su un foglio nuovo in stampa fronte/retro."""
    scrittore = PdfWriter()
    for f in fatture:
        lettore = PdfReader(io.BytesIO(pdf_timbrato(f)))
        for pagina in lettore.pages:
            scrittore.add_page(pagina)
        if len(lettore.pages) % 2:
            p0 = lettore.pages[0]
            scrittore.add_blank_page(width=float(p0.mediabox.width), height=float(p0.mediabox.height))
    out = io.BytesIO()
    scrittore.write(out)
    return out.getvalue()
