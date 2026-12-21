"""Test automatici: python manage.py test"""
import io
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse

from anagrafiche.models import Azienda, Cliente, Fornitore
from anagrafiche.predefiniti import assicura_fornitore, carica_dati_iniziali
from fatture import fatturapa_export, timbro
from fatture.importers import amgs, anda, fatturapa
from fatture.importers.servizio import importa_file
from fatture.models import Fattura, RigaFattura
from margini.services import calcola_margini
from ordini.models import OrdineCliente
from prodotti import matching
from prodotti.models import Categoria, CodiceFornitore, Prodotto

TESTO_ANDA = """ANDA PRESENT Kft.
I N V O I C E
Vendor: Customer:
Anda Present Kft. STAMPASI SRL
External 217966
Document No.: Document Date: Fulfilment Date: Due Date: Payment Method:
AP-26/181439 2026. 11. 04. 2026. 11. 04. 2027. 01. 31. Bank transfer
Order No.: AP26/187493
Unit Pr. Unit Pr. Amount VAT Amount
No. Description QtyUoM. Dscnt% VAT %
(net) dscnted (net) Amount (gross)
Shipment No. S-26/228733:
Order No. BR26/199522
Ext. Doc. No. 217966
Edulis keyring USB
AP722043-01 CN 300 pcs 1,772 1% 1,754 526,284 0 0,00 526,284
charger cable
Tariff No. 8544429090
P-SETUP P setup cost/beáll.ktg 2 17,00 0,00 34,00 0 0,00 34,00
Tariff No. 1813
P1 Pad printing/Tampon 300 0,202 0,00 60,60 0 0,00 60,60
Tariff No. 1812
Kerekítés/Rounding 1 -0,004 0,00 -0,004 0 0,00 -0,004
Total EUR 620,88 0,00 620,88
Tracking No. 601385428
"""

TESTO_AMGS = """Invoice date:
SWIFT: WBKPPLPP
30.10.2026
Seller: Customer:
AMGS Group Sp. z o.o. StampaSi s.r.l.
Invoice 6771/SPR/2026 original
No. Code Item name Quantity Unit Discou Net price Tax Net value Tax Gross
Net price
nt [%] rate value value
1 S20.2.KR 18 178269 / Lanyard 216576 150,00 szt. 0,58 0,00 0,58 ue 87,00 0,00 87,00
Retissima- BLU
2 0001TR Transport / Delivery charge with 1,00 szt. 20,00 0,00 20,00 ue 20,00 0,00 20,00
packaging_GTU13
3 S15.2.KR.ZP178434 / Lanyard 216186 Ordine 1 500,00 szt. 0,82 0,00 0,82 ue 1 230,00 0,00 1 230,00
delle professioni 2
Continued on the next page Invoice 6771/SPR/2026 1
Total: in EUR 1 337,00 0,00 1 337,00
Due in: 14 days = 13.11.2026
"""


class ParserTest(TestCase):
    def test_anda(self):
        self.assertTrue(anda.riconosci(TESTO_ANDA))
        d = anda.estrai(TESTO_ANDA)
        self.assertEqual(d.numero, "AP-26/181439")
        self.assertEqual(d.data, date(2026, 11, 4))
        self.assertEqual(d.data_scadenza, date(2027, 1, 31))
        self.assertEqual(d.totale, Decimal("620.88"))
        self.assertEqual(len(d.righe), 4)
        self.assertEqual(d.righe[0].codice, "AP722043-01")
        self.assertEqual(d.righe[0].descrizione, "Edulis keyring USB charger cable")
        self.assertFalse(d.righe[0].accessoria)
        self.assertTrue(d.righe[1].accessoria)
        self.assertEqual(d.righe[0].commessa, "217966")
        self.assertEqual(d.avvisi, [])

    def test_amgs(self):
        self.assertTrue(amgs.riconosci(TESTO_AMGS))
        d = amgs.estrai(TESTO_AMGS)
        self.assertEqual(d.numero, "6771/SPR/2026")
        self.assertEqual(d.data, date(2026, 10, 30))
        self.assertEqual(len(d.righe), 3)
        self.assertEqual(d.righe[0].codice, "S20.2.KR 18")
        self.assertEqual(d.righe[0].commessa, "216576")
        self.assertEqual(d.righe[1].commessa, "216576")  # il trasporto segue l'articolo precedente
        self.assertTrue(d.righe[1].accessoria)
        self.assertEqual(d.righe[2].quantita, Decimal("1500.00"))
        self.assertEqual(d.commesse, ["216576", "216186"])
        self.assertEqual(d.avvisi, [])


class BaseDati(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        self.anda = assicura_fornitore("anda")
        self.cat = Categoria.objects.get(nome="Gadget")
        self.cliente = Cliente.objects.create(denominazione="Cliente Prova Srl", partita_iva="01234567890",
                                              comune="Milano", provincia="MI", cap="20100", indirizzo="Via Roma 1",
                                              codice_destinatario="ABC1234")
        self.prod = Prodotto.objects.create(codice="KEY-USB", descrizione="Portachiavi cavo USB", categoria=self.cat)


class MatchingTest(BaseDati):
    def test_regole_e_varianti(self):
        self.assertEqual(matching.abbina(self.anda, "P-SETUP", "setup").prodotto.codice, "AVVIAMENTO")
        self.assertEqual(matching.abbina(self.anda, "P1", "Pad printing").prodotto.codice, "STAMPA-TAMPO")
        e = matching.abbina(self.anda, "AP722043-01", "Edulis keyring")
        self.assertIsNone(e.prodotto)                         # nessun prodotto, ma una categoria c'è sempre
        self.assertEqual((e.stato, e.categoria.nome), ("confermato", "Gadget"))
        cf = CodiceFornitore.objects.get(fornitore=self.anda, codice_fornitore="AP722043-01")
        matching.conferma_codice(cf, self.prod)
        esito = matching.abbina(self.anda, "AP722043-05", "Edulis keyring")
        self.assertEqual(esito.prodotto, self.prod)
        self.assertEqual(esito.stato, "confermato")          # le varianti si collegano da sole

    def test_categoria(self):
        cf = CodiceFornitore.objects.create(fornitore=self.anda, codice_fornitore="XYZ", stato="da_abbinare")
        matching.conferma_codice(cf, None, self.cat)
        esito = matching.abbina(self.anda, "XYZ")
        self.assertIsNone(esito.prodotto)
        self.assertEqual(esito.categoria, self.cat)


class FattureTest(BaseDati):
    def _vendita(self, commessa, data=date(2026, 11, 10)):
        f = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=data, commessa=commessa)
        RigaFattura.objects.create(fattura=f, descrizione="Portachiavi", quantita=300, prezzo_unitario=Decimal("3"),
                                   prodotto=self.prod, commessa=commessa, aliquota_iva=22)
        RigaFattura.objects.create(fattura=f, descrizione="Spedizione", quantita=1, prezzo_unitario=Decimal("15"),
                                   prodotto=Prodotto.objects.get(codice="TRASPORTO"), commessa=commessa, accessoria=True)
        f.ricalcola_totali()
        f.refresh_from_db()
        return f

    def test_numerazione_progressiva(self):
        a = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=date(2026, 1, 5))
        b = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=date(2026, 1, 6))
        c = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=date(2027, 1, 2))
        self.assertEqual((a.numero, b.numero, c.numero), ("1/2026", "2/2026", "1/2027"))

    def test_totali_reverse_charge_e_xml(self):
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="AP-1", data=date(2026, 11, 4),
                                   reverse_charge=True)
        RigaFattura.objects.create(fattura=f, descrizione="x", quantita=1, prezzo_unitario=Decimal("620.88"))
        f.ricalcola_totali()
        f.refresh_from_db()
        self.assertEqual(f.iva_integrazione, Decimal("136.59"))
        self.assertEqual(f.protocollo, 1)
        self.assertEqual(f.protocollo_integrazione, 1)
        nome, xml = fatturapa_export.xml_integrazione(f)
        self.assertIn(b"<TipoDocumento>TD18</TipoDocumento>", xml)
        self.assertIn(b"<ImportoTotaleDocumento>757.47</ImportoTotaleDocumento>", xml)

    def test_xml_emessa_e_reimportazione(self):
        commessa = OrdineCliente.objects.create(numero="217966", data=date(2026, 11, 1), cliente=self.cliente)
        f = self._vendita(commessa)
        self.assertEqual(f.totale, Decimal("1116.30"))  # (900 + 15) * 1,22
        nome, xml = fatturapa_export.xml_fattura_emessa(f)
        self.assertTrue(nome.startswith("IT09734470967_"))
        letta = fatturapa.leggi(xml)[0]
        self.assertEqual(letta.numero, f.numero)
        self.assertEqual(letta.totale, Decimal("1116.30"))
        self.assertEqual(letta.cessionario.partita_iva, "01234567890")
        self.assertEqual(sum(r.imponibile for r in letta.righe), Decimal("915.00"))

    def test_import_xml_passivo(self):
        # una fattura di un fornitore italiano diretta a noi
        azienda = Azienda.corrente()
        f = self._vendita(None)
        _, xml = fatturapa_export.xml_fattura_emessa(f)
        xml = xml.replace(b"<IdCodice>09734470967</IdCodice>", b"<IdCodice>TMP</IdCodice>", 1)
        xml = xml.replace(b"<IdCodice>01234567890</IdCodice>", f"<IdCodice>{azienda.partita_iva}</IdCodice>".encode())
        xml = xml.replace(b"<IdCodice>TMP</IdCodice>", b"<IdCodice>01234567890</IdCodice>")
        esito = importa_file("fornitore.xml", xml)
        self.assertEqual(esito.stato, "creato", esito.descrizione)
        self.assertEqual(esito.oggetto.direzione, "passiva")
        self.assertEqual(esito.oggetto.imponibile, Decimal("915.00"))
        self.assertEqual(importa_file("fornitore.xml", xml).stato, "duplicato")

    def test_xml_sostituisce_pdf_e_completa_fornitore(self):
        azienda = Azienda.corrente()
        f = self._vendita(None)
        _, xml = fatturapa_export.xml_fattura_emessa(f)
        xml = xml.replace(b"<IdCodice>09734470967</IdCodice>", b"<IdCodice>TMP</IdCodice>", 1)
        xml = xml.replace(b"<IdCodice>01234567890</IdCodice>", f"<IdCodice>{azienda.partita_iva}</IdCodice>".encode())
        xml = xml.replace(b"<IdCodice>TMP</IdCodice>", b"<IdCodice>01234567890</IdCodice>")
        # fornitore creato dalla cartella OneDrive (senza partita IVA) e la stessa fattura letta prima dal PDF
        forn = Fornitore.objects.create(denominazione="STAMPASI", alias_riconoscimento="STAMPASI")
        Fattura.objects.create(direzione="passiva", fornitore=forn, numero=f.numero, data=f.data, fonte="pdf")
        esito = importa_file("fornitore.xml", xml)
        self.assertEqual(esito.stato, "creato", esito.descrizione)
        doppie = Fattura.objects.filter(direzione="passiva", numero=f.numero)
        self.assertEqual([x.fonte for x in doppie], ["xml"])
        forn.refresh_from_db()
        self.assertEqual(doppie[0].fornitore, forn)
        self.assertTrue(forn.partita_iva)

    def test_margine_solo_vendite_e_saldate(self):
        from margini.services import costi_non_collegati
        oggi = date.today()
        acq = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="X-1", data=oggi,
                                     data_scadenza=oggi - timedelta(days=1))
        RigaFattura.objects.create(fattura=acq, descrizione="merce in magazzino", quantita=1, prezzo_unitario=Decimal("500"))
        acq.ricalcola_totali()
        _, tutti = calcola_margini(oggi, oggi, gruppo="categoria", criterio="commessa")
        _, venduto = calcola_margini(oggi, oggi, gruppo="categoria", criterio="vendite")
        self.assertEqual((tutti.costi, venduto.costi), (Decimal("500.00"), Decimal("0.00")))
        self.assertEqual(costi_non_collegati(oggi, oggi), Decimal("500.00"))
        from fatture.importers import generico
        self.assertIsNone(generico.data_it(None, "14", "08", "2096"))
        User.objects.create_superuser("capo2", "c2@x.it", "pw-lunga-123")
        self.client.login(username="capo2", password="pw-lunga-123")
        self.client.post(reverse("web:fatture"), {"azione": "segna_saldate", "direzione": "passiva",
                                                  "fino_al": oggi.isoformat()})
        acq.refresh_from_db()
        self.assertEqual((acq.stato_pagamento, acq.importo_pagato), ("pagata", acq.totale))

    def test_margini_con_ripartizione(self):
        commessa = OrdineCliente.objects.create(numero="217966", data=date(2026, 11, 1), cliente=self.cliente)
        self._vendita(commessa)
        acq = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="AP-9", data=date(2026, 10, 28),
                                     reverse_charge=True, commessa=commessa)
        RigaFattura.objects.create(fattura=acq, codice_articolo="AP722043-01", descrizione="keyring", quantita=300,
                                   prezzo_unitario=Decimal("1.754"), prodotto=self.prod, commessa=commessa)
        RigaFattura.objects.create(fattura=acq, codice_articolo="P-SETUP", descrizione="setup", quantita=2,
                                   prezzo_unitario=Decimal("17"), commessa=commessa, accessoria=True,
                                   prodotto=Prodotto.objects.get(codice="AVVIAMENTO"))
        acq.ricalcola_totali()
        # per prodotto: il costo di avviamento va sul portachiavi; il trasporto venduto anche
        voci, tot = calcola_margini(date(2026, 11, 1), date(2026, 11, 30), gruppo="prodotto", granularita="mese")
        self.assertEqual(len(voci), 1)
        v = voci[0]
        self.assertEqual(v.ricavi, Decimal("915.00"))
        self.assertEqual(v.costi, Decimal("560.20"))  # 526,20 + 34
        self.assertEqual(v.quantita_venduta, Decimal("300"))
        # criterio "documento": il costo di ottobre resta in ottobre
        _, tot_doc = calcola_margini(date(2026, 11, 1), date(2026, 11, 30), criterio="documento")
        self.assertEqual(tot_doc.costi, Decimal("0"))
        # per categoria con filtro
        voci_cat, _ = calcola_margini(date(2026, 1, 1), date(2026, 12, 31), gruppo="categoria", categoria=self.cat)
        self.assertEqual(voci_cat[0].etichetta, "Gadget")
        # nota di credito del fornitore riduce i costi
        nc = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="APJ-1", tipo_documento="TD04",
                                    data=date(2026, 11, 20), reverse_charge=True, commessa=commessa)
        RigaFattura.objects.create(fattura=nc, descrizione="reso", quantita=1, prezzo_unitario=Decimal("60.20"),
                                   prodotto=self.prod, commessa=commessa)
        _, tot = calcola_margini(date(2026, 11, 1), date(2026, 11, 30))
        self.assertEqual(tot.costi, Decimal("500.00"))

    def test_timbro_pdf(self):
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        c.drawString(100, 750, "INVOICE")
        c.showPage()
        c.save()
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="AP-2", data=date(2026, 11, 4),
                                   reverse_charge=True)
        f.documento.save("prova.pdf", ContentFile(buf.getvalue()))
        RigaFattura.objects.create(fattura=f, descrizione="x", quantita=1, prezzo_unitario=Decimal("100"))
        f.ricalcola_totali()
        f.refresh_from_db()
        from pypdf import PdfReader
        testo = PdfReader(io.BytesIO(timbro.pdf_timbrato(f))).pages[0].extract_text()
        self.assertIn("INTEGRAZIONE DELLA FATTURA", testo)
        self.assertIn("122,00", testo)
        self.assertEqual(len(PdfReader(io.BytesIO(timbro.fascicolo_fronte_retro([f, f]))).pages), 4)


class PagineTest(BaseDati):
    def test_pagine_rispondono(self):
        User.objects.create_superuser("admin", "a@b.it", "pw")
        self.client.login(username="admin", password="pw")
        commessa = OrdineCliente.objects.create(numero="217000", data=date(2026, 11, 1), cliente=self.cliente)
        f = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=date(2026, 11, 2), commessa=commessa)
        urls = [reverse("web:cruscotto"), reverse("web:importa"), reverse("web:fatture"), f.get_absolute_url(),
                reverse("web:commesse"), commessa.get_absolute_url(), reverse("web:matching"),
                reverse("web:margini") + "?data_da=2026-01-01&data_a=2026-12-31&gruppo=prodotto&granularita=mese&criterio=commessa",
                reverse("web:fascicolo") + "?data_da=2026-01-01&data_a=2026-12-31&criterio_data=data",
                reverse("web:fattura_xml", args=[f.pk]), reverse("web:da_confermare"), reverse("web:utenti"),
                reverse("web:utente_nuovo"), reverse("web:rete"), reverse("web:cerca") + "?q=2170"]
        from web.crud import SCHEDE
        for chiave, s in SCHEDE.items():
            urls.append(reverse("web:scheda_elenco", args=[chiave]))
            if s.si_crea:
                urls.append(reverse("web:scheda_nuova", args=[chiave]))
        urls.append(reverse("web:scheda_modifica", args=["fatture", f.pk]))
        urls.append(reverse("web:scheda_modifica", args=["commesse", commessa.pk]))
        for u in urls:
            r = self.client.get(u, follow=True)
            self.assertEqual(r.status_code, 200, u)
        # le fatture non si creano a mano
        self.assertEqual(self.client.get(reverse("web:scheda_nuova", args=["fatture"])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("web:cruscotto")).status_code, 302)


class ReteTest(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        User.objects.create_superuser("admin", "a@b.it", "pw")

    def test_accesso_libero_senza_elenco(self):
        r = self.client.get(reverse("login"), REMOTE_ADDR="192.168.1.50")
        self.assertEqual(r.status_code, 200)

    def test_accesso_limitato_ai_computer_autorizzati(self):
        from web.middleware import svuota_cache
        from web.models import AccessoRete, ComputerAutorizzato
        ComputerAutorizzato.objects.create(nome="Ufficio", indirizzo="192.168.1.0/24")
        ComputerAutorizzato.objects.create(nome="Portatile", indirizzo="10.0.0.7")
        svuota_cache()
        self.assertEqual(self.client.get(reverse("login"), REMOTE_ADDR="192.168.1.50").status_code, 200)
        self.assertEqual(self.client.get(reverse("login"), REMOTE_ADDR="10.0.0.7").status_code, 200)
        r = self.client.get(reverse("login"), REMOTE_ADDR="10.0.0.8")
        self.assertEqual(r.status_code, 403)
        self.assertIn("10.0.0.8", r.content.decode())
        # il computer server resta sempre ammesso
        self.assertEqual(self.client.get(reverse("login"), REMOTE_ADDR="127.0.0.1").status_code, 200)
        self.assertTrue(AccessoRete.objects.get(ip="10.0.0.8").bloccato)
        self.assertIsNotNone(ComputerAutorizzato.objects.get(nome="Portatile").ultimo_accesso)

    def test_pagina_rete(self):
        self.client.login(username="admin", password="pw")
        r = self.client.get(reverse("web:rete"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "127.0.0.1")


def pdf_con_testo(righe):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for r in righe:
        c.drawString(40, y, r)
        y -= 16
    c.showPage()
    c.save()
    return buf.getvalue()


FATTURA_ITALIANA = [
    "Tipografia Rossi S.r.l.", "Via Verdi 3 - 20100 Milano", "P.IVA 01234567890",
    "Spett.le StampaSi S.r.l. P.IVA 09734470967",
    "FATTURA N. 125/2026 del 12/11/2026",
    "Descrizione: stampa biglietti da visita",
    "Imponibile 1.000,00", "IVA 22% 220,00", "Totale documento 1.220,00",
    "Scadenza 12/12/2026",
]
ORDINE_CLIENTE = [
    "Bianchi Eventi S.p.A.", "P.IVA 11122233344",
    "ORDINE DI ACQUISTO N. PO-7781 del 03/11/2026",
    "Spett.le StampaSi - Fornitore",
    "500 penne personalizzate", "Totale imponibile 750,00", "IVA 22% 165,00", "Totale ordine 915,00",
]


class GenericoTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        self.user = User.objects.create_superuser("admin", "a@b.it", "pw-lunga-123")
        self.client.login(username="admin", password="pw-lunga-123")

    def test_lettore_generico(self):
        from fatture.importers import generico
        info = generico.estrai("\n".join(FATTURA_ITALIANA), nostra_piva="09734470967")
        self.assertEqual(info["numero"], "125/2026")
        self.assertEqual(info["data"], "2026-11-12")
        self.assertEqual(info["imponibile"], "1000.00")
        self.assertEqual(info["totale"], "1220.00")
        self.assertEqual(info["aliquota"], "22")
        self.assertEqual(info["scadenza"], "2026-12-12")
        self.assertEqual(info["partite_iva"], ["IT01234567890"])
        self.assertEqual(generico.importo("1,234.56"), Decimal("1234.56"))
        # la partita IVA (nostra o del fornitore) non va scambiata per il numero della fattura
        info = generico.estrai("Mid Ocean Brands\nInvoice No. 09734470967\nVAT NL812345678B01\nInvoice number 9876543\n"
                               "Invoice date 21/08/2026\nTotal 120,00", nostra_piva="09734470967")
        self.assertEqual(info["numero"], "9876543")
        # date in inglese / formato americano, importi impossibili, "credit note" solo in fondo
        up = generico.estrai("INVOICE\nINVOICE # T884098096\nDATE Jan 18, 2026\nTOTAL AMOUNT $34.67\n"
                             "Invoice for 01/12/2026-01/18/2026 34.67", nostra_piva="09734470967")
        self.assertEqual((up["data"], up["numero"], up["totale"]), ("2026-01-18", "T884098096", "34.67"))
        self.assertEqual(generico.estrai("Fattura n. 5 del 3 febbraio 2026\nTotale 10,00")["data"], "2026-02-03")
        enorme = generico.estrai("Fattura n. 6 del 03/02/2026\nTotale 69.109.467,16\n" + "x\n" * 400 +
                                 "In caso di reso verrà emessa una credit note")
        self.assertEqual((enorme["totale"], enorme["tipo_documento"]), ("", "TD01"))
        from fatture.importers.servizio import nome_azienda_dal_testo
        self.assertEqual(nome_azienda_dal_testo("FREIGHT: 0.00 GROSS INC\nNet amount 10\nFattura WOT SRL\nVia Roma 1"), "WOT SRL")
        self.assertEqual(nome_azienda_dal_testo("StampaSi S.r.l.\nSpett.le Bianchi Eventi S.p.A."), "Bianchi Eventi S.p.A.")
        self.assertEqual(generico.importo("1 234,5"), Decimal("1234.50"))

    def test_fattura_sconosciuta_registrata_da_controllare(self):
        pdf = pdf_con_testo(FATTURA_ITALIANA)
        r = self.client.post(reverse("web:importa"), {"file": [_upload("fattura rossi.pdf", pdf)], "destinazione": "passiva",
                                                       "crea_commesse": "on"}, HTTP_X_REQUESTED_WITH="fetch")
        esito = r.json()["esiti"][0]
        self.assertEqual(esito["stato"], "creato", esito)
        # fornitore nuovo: creato dal documento e segnalato nell'avviso, ma la fattura NON va tra "da controllare"
        f = Fattura.objects.get(numero="125/2026")
        self.assertFalse(f.da_verificare)
        self.assertEqual(f.motivo_verifica, "")
        self.assertEqual(f.totale, Decimal("1220.00"))
        self.assertEqual((f.fornitore.denominazione, f.fornitore.partita_iva), ("Tipografia Rossi S.r.l.", "01234567890"))
        self.assertNotContains(self.client.get(reverse("web:da_confermare")), "125/2026")
        self.assertContains(self.client.get(reverse("web:cruscotto")), "Tipografia Rossi")
        # "segna controllato" funziona comunque su una fattura da controllare
        f.da_verificare = True; f.motivo_verifica = "prova"; f.save()
        self.assertContains(self.client.get(f.get_absolute_url()), "Da controllare:")
        r = self.client.post(reverse("web:segna_controllato", args=["fattura", f.pk]))
        self.assertEqual(r.status_code, 302)
        f.refresh_from_db()
        self.assertFalse(f.da_verificare)
        # seconda fattura della stessa azienda: riconosciuta per partita IVA e registrata senza dubbi
        seconda = pdf_con_testo([x.replace("125/2026", "130/2026") for x in FATTURA_ITALIANA])
        esito = importa_file("rossi2.pdf", seconda, destinazione="passiva")
        self.assertEqual(esito.stato, "creato", esito.descrizione)
        self.assertEqual(esito.oggetto.fornitore, f.fornitore)
        self.assertFalse(esito.oggetto.da_verificare)
        terza = pdf_con_testo([x.replace("125/2026", "131/2026") for x in FATTURA_ITALIANA])
        self.assertEqual(importa_file("rossi3.pdf", terza).oggetto.direzione, "passiva")
        # un report/elenco (non una fattura) non viene registrato
        report = pdf_con_testo(["90.930,78", "N. Ordine N. Fattura Articolo Quantita Costo Importo", "208476 ago-26 AMZtshirt 2 2",
                                "208476 Totale 4", "208474 ago-26 AMZbaby 2 2", "Totale 84.864,75"])
        self.assertEqual(importa_file("ago-26 check.pdf", report, destinazione="passiva").stato, "ignorato")
        # scansione senza testo: registrata lo stesso, da controllare
        from reportlab.pdfgen import canvas
        buf = io.BytesIO(); c = canvas.Canvas(buf); c.rect(10, 10, 100, 100); c.showPage(); c.save()
        e = importa_file("scansione 4455.pdf", buf.getvalue(), destinazione="passiva")
        self.assertEqual(e.stato, "da_confermare", e.descrizione)
        self.assertEqual((e.oggetto.numero, e.oggetto.da_verificare), ("4455", True))

    def test_ordine_cliente_crea_commessa(self):
        cliente = Cliente.objects.create(denominazione="Bianchi Eventi S.p.A.", partita_iva="11122233344")
        OrdineCliente.objects.create(numero="222900", data=date(2026, 11, 1))
        esito = importa_file("ordine bianchi.pdf", pdf_con_testo(ORDINE_CLIENTE), destinazione="commessa")
        self.assertEqual(esito.stato, "creato", esito.descrizione)
        c = esito.oggetto
        self.assertEqual(c.numero, "222901")
        self.assertEqual(c.cliente, cliente)
        self.assertEqual(c.riferimento_cliente, "PO-7781")
        self.assertEqual(c.totale, Decimal("750.00"))
        self.assertEqual(c.allegati.get().tipo, "ordine")
        # riconoscimento automatico: è un ordine
        esito2 = importa_file("altro.pdf", pdf_con_testo([x.replace("PO-7781", "PO-7790") for x in ORDINE_CLIENTE]))
        self.assertIsInstance(esito2.oggetto, OrdineCliente)

    def test_scheda_fattura_ricalcola(self):
        f = importa_file("x.pdf", pdf_con_testo(FATTURA_ITALIANA), destinazione="passiva")
        self.assertEqual(f.stato, "creato")
        forn = f.oggetto.fornitore
        fattura = importa_file("y.pdf", pdf_con_testo([x.replace("125/", "126/") for x in FATTURA_ITALIANA])).oggetto
        riga = fattura.righe.get()
        url = reverse("web:scheda_modifica", args=["fatture", fattura.pk])
        dati = {"tipo_documento": "TD01", "fornitore": forn.pk, "numero": fattura.numero, "data": "2026-11-12",
                "modalita_pagamento": "MP05", "importo_pagato": "0", "righe-TOTAL_FORMS": "1", "righe-INITIAL_FORMS": "1",
                "righe-MIN_NUM_FORMS": "0", "righe-MAX_NUM_FORMS": "1000", "righe-0-id": riga.pk,
                "righe-0-fattura": fattura.pk, "righe-0-descrizione": "stampa", "righe-0-quantita": "2",
                "righe-0-prezzo_unitario": "600", "righe-0-sconto_percentuale": "0", "righe-0-aliquota_iva": "22"}
        r = self.client.post(url, dati)
        self.assertEqual(r.status_code, 302, r.content[:3000])
        fattura.refresh_from_db()
        self.assertEqual(fattura.imponibile, Decimal("1200.00"))
        self.assertEqual(fattura.totale, Decimal("1464.00"))


def _upload(nome, dati):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(nome, dati, content_type="application/pdf")


class CruscottoTest(BaseDati):
    def test_periodi(self):
        from web.views import _periodi_cruscotto
        oggi = date.today()
        f = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=oggi)
        RigaFattura.objects.create(fattura=f, descrizione="x", quantita=1, prezzo_unitario=Decimal("100"))
        periodi = _periodi_cruscotto(oggi)
        self.assertEqual([p["nome"] for p in periodi], ["Oggi", "Questa settimana", "Questo mese", "Quest'anno"])
        for p in periodi:
            self.assertEqual(p["t"].ricavi, Decimal("100.00"))


class SicurezzaTest(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        User.objects.create_user("mario", "m@b.it", "password-giusta-1")

    def test_blocco_dopo_tentativi(self):
        for _ in range(5):
            self.client.post(reverse("login"), {"username": "mario", "password": "sbagliata"})
        r = self.client.post(reverse("login"), {"username": "mario", "password": "password-giusta-1"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(r, "Troppi tentativi")

    def test_intestazioni_e_documenti_protetti(self):
        r = self.client.get(reverse("login"))
        self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"])
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(self.client.get("/media/qualcosa.pdf").status_code, 302)  # serve l'accesso

    def test_file_travestito(self):
        from web.sicurezza import nome_sicuro, tipo_reale
        self.assertEqual(tipo_reale(b"<html><script>"), "sconosciuto")
        self.assertEqual(nome_sicuro("../../pagina.html", "pdf"), "pagina.html.pdf")
        self.assertEqual(importa_file("pagina.html", b"<html><script>alert(1)</script>").stato, "ignorato")

    def test_operatore_non_vede_impostazioni(self):
        self.client.login(username="mario", password="password-giusta-1")
        self.assertEqual(self.client.get(reverse("web:scheda_elenco", args=["computer"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("web:utenti")).status_code, 403)


class FintoS3:
    """Finto server S3 in memoria: controlla anche che ogni richiesta sia firmata."""

    def __init__(self):
        self.oggetti = {}
        self.richieste = []

    def __call__(self, client, metodo, chiave_oggetto="", query=None, corpo=b"", tipo=None, adesso=None):
        from datetime import datetime, timezone
        intest, _ = client._firma(metodo, client._percorso(chiave_oggetto), query or {}, "x", datetime.now(timezone.utc))
        assert intest["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=CHIAVE/")
        self.richieste.append((metodo, chiave_oggetto))
        if metodo == "PUT":
            self.oggetti[chiave_oggetto] = corpo
            return 200, {}, b""
        if metodo == "GET" and chiave_oggetto:
            if chiave_oggetto not in self.oggetti:
                return 404, {}, b""
            return 200, {}, self.oggetti[chiave_oggetto]
        if metodo == "HEAD":
            if chiave_oggetto not in self.oggetti:
                return 404, {}, b""
            return 200, {"Content-Length": str(len(self.oggetti[chiave_oggetto])),
                         "Last-Modified": "Tue, 17 Nov 2026 10:00:00 GMT"}, b""
        if metodo == "DELETE":
            self.oggetti.pop(chiave_oggetto, None)
            return 204, {}, b""
        if metodo == "GET":
            pref = (query or {}).get("prefix", "")
            chiavi = sorted(k for k in self.oggetti if k.startswith(pref))
            if (query or {}).get("delimiter") == "/":
                cartelle = sorted({pref + k[len(pref):].split("/", 1)[0] + "/" for k in chiavi if "/" in k[len(pref):]})
                chiavi = [k for k in chiavi if "/" not in k[len(pref):]]
                xml = "".join(f"<CommonPrefixes><Prefix>{c}</Prefix></CommonPrefixes>" for c in cartelle)
                xml += "".join(f"<Contents><Key>{k}</Key><Size>{len(self.oggetti[k])}</Size><LastModified>2026-11-17T10:00:00Z</LastModified></Contents>" for k in chiavi)
                return 200, {}, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>{xml}</ListBucketResult>'.encode()
            if (query or {}).get("max-keys"):
                chiavi = chiavi[:int(query["max-keys"])]
            xml = "".join(f"<Contents><Key>{k}</Key><Size>{len(self.oggetti[k])}</Size><LastModified>2026-11-17T10:00:00Z</LastModified></Contents>"
                          for k in chiavi)
            return 200, {}, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><IsTruncated>false</IsTruncated>{xml}</ListBucketResult>'.encode()
        return 400, {}, b""


class S3Test(TestCase):
    def setUp(self):
        from unittest import mock
        from django.test import override_settings
        import web.archivio_s3 as a
        self.finto = FintoS3()
        self.impostazioni = override_settings(
            S3_ENDPOINT="https://progetto.supabase.co/storage/v1/s3", S3_REGION="eu-central-1", S3_BUCKET="gestionale",
            S3_ACCESS_KEY_ID="CHIAVE", S3_SECRET_ACCESS_KEY="SEGRETO", S3_PREFISSO_DOCUMENTI="documenti",
            S3_PREFISSO_BACKUP="backup", BACKUP_DA_TENERE=2,
            STORAGES={"default": {"BACKEND": "web.archivio_s3.ArchivioS3"},
                      "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
        self.impostazioni.enable()
        a._client = None
        finto = self.finto
        self.patch = mock.patch.object(a.ClientS3, "richiesta", lambda c, *x, **k: finto(c, *x, **k))
        self.patch.start()
        carica_dati_iniziali()
        User.objects.create_superuser("admin", "a@b.it", "pw-lunga-123")

    def tearDown(self):
        import web.archivio_s3 as a
        self.patch.stop()
        self.impostazioni.disable()
        a._client = None

    def test_documenti_su_s3_e_visibili_solo_con_accesso(self):
        Fornitore.objects.create(denominazione="Tipografia Rossi", partita_iva="01234567890")
        esito = importa_file("rossi.pdf", pdf_con_testo(FATTURA_ITALIANA), destinazione="passiva")
        self.assertEqual(esito.stato, "creato", esito.descrizione)
        nome = esito.oggetto.documento.name
        self.assertIn(f"documenti/{nome}", self.finto.oggetti)
        url = esito.oggetto.documento.url
        self.assertTrue(url.startswith("/media/"))
        self.assertEqual(self.client.get(url).status_code, 302)       # senza accesso: alla pagina di login
        self.client.login(username="admin", password="pw-lunga-123")
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertEqual(self.client.get("/media/../segreti.txt").status_code, 404)
        # la scheda della fattura mostra l'anteprima
        self.assertContains(self.client.get(esito.oggetto.get_absolute_url()), "pdf-frame")

    def test_backup_su_s3_con_conservazione(self):
        from fatture.backup import backup_di_oggi_fatto, esegui_backup
        self.finto.oggetti["backup/stampasi_2026-01-01_0100.sqlite3"] = b"vecchio"
        self.finto.oggetti["backup/stampasi_2026-01-02_0100.sqlite3"] = b"vecchio"
        self.assertFalse(backup_di_oggi_fatto())
        posizione = esegui_backup()
        self.assertTrue(posizione.startswith("s3://gestionale/backup/stampasi_"))
        backup = sorted(k for k in self.finto.oggetti if k.startswith("backup/"))
        self.assertEqual(len(backup), 2)                                  # ne tiene solo 2
        self.assertNotIn("backup/stampasi_2026-01-01_0100.sqlite3", backup)
        self.assertTrue(backup_di_oggi_fatto())

    def test_firma_codifica_percorso(self):
        from web.archivio_s3 import ClientS3
        c = ClientS3("https://p.supabase.co/storage/v1/s3", "eu-central-1", "K", "S", "gestionale")
        self.assertEqual(c._percorso("documenti/a b(1).pdf"), "/storage/v1/s3/gestionale/documenti/a%20b%281%29.pdf")
        with self.assertRaises(Exception):
            ClientS3("http://p.supabase.co/storage/v1/s3", "eu-central-1", "K", "S", "gestionale")


class MatchingAutomaticoTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        self.anda = assicura_fornitore("anda")
        self.shopper = Categoria.objects.get(nome="Shopper")
        self.borsa = Prodotto.objects.create(codice="COD. SHC099", descrizione="Borsa shopping cotone naturale 130 g/m2 - 38X42 cm",
                                             categoria=self.shopper)
        self.borsa180 = Prodotto.objects.create(codice="SHC180", descrizione="Borsa shopping cotone naturale 180 g/m2 - 38X42 cm",
                                                categoria=self.shopper)

    def test_quattro_categorie(self):
        self.assertEqual(sorted(Categoria.objects.values_list("nome", flat=True)),
                         ["Abbigliamento", "Calendari", "Gadget", "Shopper"])
        self.assertEqual(self.borsa.codice, "SHC099")          # "COD." tolto da solo
        from prodotti.categorie import categoria_da_testo
        self.assertEqual(categoria_da_testo("Organic cotton T-shirt 150 gsm"), "Abbigliamento")
        self.assertEqual(categoria_da_testo("Calendario da tavolo 2027"), "Calendari")
        self.assertEqual(categoria_da_testo("Cotton shopping bag long handles"), "Shopper")
        self.assertIsNone(categoria_da_testo("Concil pencil"))

    def test_codici_diversi_collegati_dalla_descrizione(self):
        e = matching.abbina(self.anda, "AP002182-00", "Cotton shopping bag, natural, 130 gsm, 38x42cm")
        self.assertEqual(e.prodotto, self.borsa)
        self.assertEqual(e.stato, "confermato")     # descrizione molto simile e senza rivali: collegato da solo
        self.assertIn("molto simile", e.metodo)
        e = matching.abbina(self.anda, "AP002190-00", "Cotton shopping bag natural 180 g/m² 38 x 42 cm")
        self.assertEqual(e.prodotto, self.borsa180)              # stessa borsa, grammatura diversa: altro prodotto
        e = matching.abbina(self.anda, "AP002182-05", "Cotton shopping bag, red, 130 gsm")
        self.assertEqual(e.prodotto, self.borsa)                 # variante di colore dello stesso articolo
        e = matching.abbina(self.anda, "XX1", "Fornitura SHC099 personalizzata")
        self.assertEqual((e.prodotto, e.stato), (self.borsa, "confermato"))   # vostro codice nel testo

    def test_solo_categoria_e_ricalcolo_dopo_nuovo_prodotto(self):
        e = matching.abbina(self.anda, "AP700100-01", "Organic cotton T-shirt white 150 g/m2")
        self.assertIsNone(e.prodotto)
        self.assertEqual(e.categoria.nome, "Abbigliamento")
        tshirt = Prodotto.objects.create(codice="TSH150W", descrizione="T-shirt cotone biologico bianca 150 g/m2",
                                         categoria=Categoria.objects.get(nome="Abbigliamento"))
        self.assertGreaterEqual(matching.ricalcola_tutti(), 1)
        cf = CodiceFornitore.objects.get(codice_fornitore="AP700100-01")
        self.assertEqual((cf.prodotto, cf.stato), (tshirt, "confermato"))
        self.assertEqual(cf.categoria_effettiva().nome, "Abbigliamento")
        # spese accessorie: confermate senza categoria (ripartite sugli articoli)
        e = matching.abbina(self.anda, "SPED", "Spese di trasporto")
        self.assertEqual((e.stato, e.prodotto, e.categoria, e.trovato), ("confermato", None, None, True))
        # prodotto senza categoria: la riceve dal nome
        senza = Prodotto.objects.create(codice="BAG77", descrizione="Borsa juta naturale")
        matching.ricalcola_tutti()
        senza.refresh_from_db()
        self.assertEqual(senza.categoria.nome, "Shopper")

    def test_collegamento_manuale_non_viene_toccato(self):
        cf = CodiceFornitore.objects.create(fornitore=self.anda, codice_fornitore="ZZ1",
                                            descrizione_fornitore="Cotton shopping bag natural 130 gsm 38x42")
        matching.conferma_codice(cf, self.borsa180)
        matching.ricalcola_tutti()
        cf.refresh_from_db()
        self.assertEqual(cf.prodotto, self.borsa180)

    def test_importa_catalogo_excel_e_csv(self):
        from openpyxl import Workbook
        from prodotti.catalogo import importa_catalogo
        wb = Workbook()
        ws = wb.active
        ws.append(["Codice", "Nome prodotto", "Categoria", "Prezzo vendita"])
        ws.append(["COD. CAL001", "Calendario da muro 12 fogli 30x42 cm", "", "4,50"])
        ws.append(["SHC099", "Borsa shopping cotone naturale 130 g/m2 - 38X42 cm (nuovo nome)", "Shopper", "2,10"])
        buf = io.BytesIO()
        wb.save(buf)
        esito = importa_catalogo("catalogo.xlsx", buf.getvalue())
        self.assertEqual((esito["creati"], esito["aggiornati"]), (1, 1), esito)
        cal = Prodotto.objects.get(codice="CAL001")
        self.assertEqual((cal.categoria.nome, cal.prezzo_vendita), ("Calendari", Decimal("4.50")))
        csv_dati = "codice;descrizione\nGAD01;Portachiavi in metallo\n".encode("cp1252")
        self.assertEqual(importa_catalogo("c.csv", csv_dati)["creati"], 1)
        self.assertEqual(Prodotto.objects.get(codice="GAD01").categoria.nome, "Gadget")
        self.assertTrue(importa_catalogo("c.csv", b"colonna;altra\n1;2\n")["errori"])


class AiutoEPostgresTest(TestCase):
    def setUp(self):
        User.objects.create_superuser("admin", "a@b.it", "pw-lunga-123")
        self.client.login(username="admin", password="pw-lunga-123")

    def test_aiuto_su_ogni_pagina(self):
        from web.aiuto import ORDINE_GUIDA, PAGINE
        self.assertTrue(set(ORDINE_GUIDA) <= set(PAGINE))
        r = self.client.get(reverse("web:margini"))
        self.assertContains(r, "pannello-aiuto")
        self.assertContains(r, PAGINE["margini"]["serve"])
        r = self.client.get(reverse("web:aiuto"))
        self.assertContains(r, "Visual Studio Code")
        self.assertContains(r, "Run Task")
        for nome in ("web:onedrive", "web:archivio", "web:importa_catalogo"):
            self.assertEqual(self.client.get(reverse(nome)).status_code, 200, nome)

    def test_aggiorna_env(self):
        import tempfile
        from pathlib import Path
        from web.management.commands.passa_a_postgres import aggiorna_env
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text("S3_BUCKET=gestionale\nDB_ENGINE=sqlite\n# DB_ENGINE=postgresql\n# DB_PASSWORD=vecchia\n", encoding="utf-8")
            aggiorna_env(env, {"DB_ENGINE": "postgresql", "DB_PASSWORD": "nuova", "DB_NAME": "stampasi"})
            righe = env.read_text(encoding="utf-8").splitlines()
            self.assertIn("S3_BUCKET=gestionale", righe)
            self.assertEqual([r for r in righe if r.startswith("DB_ENGINE")], ["DB_ENGINE=postgresql"])
            self.assertIn("DB_PASSWORD=nuova", righe)
            self.assertIn("DB_NAME=stampasi", righe)
            self.assertFalse(any("vecchia" in r for r in righe))


class CopiaOneDriveTest(S3Test):
    def test_copia_cartelle_e_ripresa(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        from web.onedrive import avvia
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "Clienti" / "Rossi").mkdir(parents=True)
            (base / "Vuota").mkdir()
            (base / "Clienti" / "Rossi" / "preventivo 1.pdf").write_bytes(b"%PDF-1.4 x")
            (base / "desktop.ini").write_text("x")
            (base / "grande.bin").write_bytes(b"0" * 2_000_000)
            with override_settings(ONEDRIVE_MAX_MB=1):
                c = avvia(base, "test", in_background=False)
                self.assertEqual((c.stato, c.file_copiati, c.file_errori), ("completata", 1, 1))
                self.assertIn("onedrive/Clienti/Rossi/preventivo 1.pdf", self.finto.oggetti)
                self.assertIn("onedrive/Vuota/.cartella", self.finto.oggetti)
                self.assertNotIn("onedrive/desktop.ini", self.finto.oggetti)
                c2 = avvia(base, "test", in_background=False)
                self.assertEqual((c2.file_copiati, c2.file_saltati), (0, 1))      # ripresa: già copiato
        self.client.login(username="admin", password="pw-lunga-123")
        r = self.client.get(reverse("web:archivio") + "?p=Clienti/Rossi")
        self.assertContains(r, "preventivo 1.pdf")
        r = self.client.get(reverse("web:archivio_file") + "?k=Clienti/Rossi/preventivo%201.pdf")
        self.assertEqual(r.content, b"%PDF-1.4 x")


class ArchivioLocaleTest(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")
        User.objects.create_user("operatore", "o@x.it", "pw-lunga-123")

    def test_lettura_diretta_sicura(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as fuori:
            base = Path(d) / "OneDrive - Vivasi SRL"
            (base / "ANDA FATTURE").mkdir(parents=True)
            (base / "ANDA FATTURE" / "Fattura 123 2026.pdf").write_bytes(b"%PDF-1.4 anda")
            (base / "desktop.ini").write_text("x")
            (Path(fuori) / "segreto.txt").write_text("no")
            with override_settings(ONEDRIVE_DIR=str(base), ARCHIVIO_ONEDRIVE="locale"):
                self.client.login(username="operatore", password="pw-lunga-123")
                self.assertEqual(self.client.get(reverse("web:archivio")).status_code, 403)
                self.client.login(username="capo", password="pw-lunga-123")
                r = self.client.get(reverse("web:archivio"))
                self.assertContains(r, "ANDA FATTURE")
                self.assertNotContains(r, "desktop.ini")
                r = self.client.get(reverse("web:archivio") + "?q=fattura+123")
                self.assertContains(r, "Fattura 123 2026.pdf")
                r = self.client.get(reverse("web:archivio_file") + "?k=ANDA%20FATTURE/Fattura%20123%202026.pdf")
                self.assertEqual(b"".join(r.streaming_content), b"%PDF-1.4 anda")
                self.assertEqual(r["Content-Type"], "application/pdf")
                for cattivo in ("../segreto.txt", "ANDA FATTURE/../../segreto.txt", fuori + "/segreto.txt",
                                "desktop.ini", "C:/Windows/win.ini"):
                    self.assertEqual(self.client.get(reverse("web:archivio_file"), {"k": cattivo}).status_code, 404, cattivo)
                self.assertEqual(self.client.get(reverse("web:archivio"), {"p": "../"}).status_code, 200)
                self.assertEqual(self.client.get(reverse("web:archivio"), {"p": "NON ESISTE"}).status_code, 404)


class LetturaOneDriveTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")

    def test_legge_cartelle_e_registra(self):
        import tempfile
        from pathlib import Path
        from django.test import override_settings
        from ordini.models import OrdineFornitore
        from web.importa_onedrive import avvia, cartelle_principali, classifica
        from web.models import FileOneDrive

        self.assertEqual(classifica("MID OCEAN FATTURE +TIMBRO")["tipo"], "timbrate")
        self.assertEqual(classifica("PF CONCEPT ORDINI")["fornitore"], "PF CONCEPT")
        self.assertEqual(classifica("00. CODEX CHECK FATTURE E MARGINI")["tipo"], "altro")
        self.assertEqual(classifica("01. VENDITE")["tipo"], "vendite")
        cliente = Cliente.objects.create(denominazione="Bianchi Eventi S.p.A.", partita_iva="11122233344")
        ordine_fornitore = ["Mid Ocean Brands B.V.", "VAT BE0123456789", "ORDER CONFIRMATION No. 5550012",
                            "Order date 05/11/2026", "Net amount 400,00", "Total 400,00"]
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "OneDrive - Vivasi SRL"
            for cartella, nome, righe in [
                ("ROSSI FATTURE/2026", "fattura 125.pdf", FATTURA_ITALIANA),
                ("ROSSI FATTURE +TIMBRO", "fattura 125 timbrata.pdf", FATTURA_ITALIANA + ["INTEGRAZIONE"]),
                ("MID OCEAN ORDINI", "conferma 5550012.pdf", ordine_fornitore),
                ("01. VENDITE", "ordine bianchi.pdf", ORDINE_CLIENTE),
                ("00. CODEX CHECK FATTURE E MARGINI", "controllo.pdf", FATTURA_ITALIANA),
            ]:
                (base / cartella).mkdir(parents=True, exist_ok=True)
                (base / cartella / nome).write_bytes(pdf_con_testo(righe))
            (base / "ROSSI FATTURE" / "note.xlsx").write_bytes(b"PK")
            with override_settings(ONEDRIVE_DIR=str(base), ARCHIVIO_ONEDRIVE="locale"):
                scelte = [c["nome"] for c in cartelle_principali() if c["predefinita"]]
                self.assertEqual(sorted(scelte), ["MID OCEAN ORDINI", "ROSSI FATTURE"])
                scelte.append("01. VENDITE")
                imp = avvia(scelte, "test", in_background=False)
                self.assertEqual((imp.stato, imp.file_totali, imp.creati, imp.errori, imp.fornitori_nuovi),
                                 ("completata", 3, 3, 0, 2), imp.messaggi)
                # fattura ricevuta: fornitore creato dalla cartella, partita IVA imparata dal PDF
                f = Fattura.objects.get(numero="125/2026")
                self.assertEqual((f.fornitore.denominazione, f.fornitore.partita_iva), ("ROSSI", "01234567890"))
                self.assertEqual(f.totale, Decimal("1220.00"))
                self.assertEqual(f.documento.name, "od/ROSSI FATTURE/2026/fattura 125.pdf")
                # conferma d'ordine del fornitore estero
                o = OrdineFornitore.objects.get(numero_fornitore="5550012")
                self.assertEqual((o.fornitore.denominazione, o.fornitore.nazione, o.totale), ("MID OCEAN", "BE", Decimal("400.00")))
                # su OneDrive ci sono solo documenti ricevuti: niente fatture emesse né commesse da lì
                self.assertFalse(Fattura.objects.filter(direzione="attiva").exists())
                self.assertFalse(OrdineCliente.objects.filter(cliente=cliente).exists())
                self.assertTrue(OrdineFornitore.objects.filter(numero_fornitore="PO-7781").exists())
                self.assertEqual(FileOneDrive.objects.count(), 3)
                # il PDF si apre dal gestionale leggendo OneDrive (nessuna copia)
                self.client.login(username="capo", password="pw-lunga-123")
                r = self.client.get(f.documento.url)
                self.assertEqual(r.content, (base / "ROSSI FATTURE/2026/fattura 125.pdf").read_bytes())
                from fatture.timbro import pdf_timbrato
                self.assertTrue(pdf_timbrato(f).startswith(b"%PDF"))
                # una copia timbrata letta in passato (doppione) viene tolta alla lettura successiva
                timbrata = base / "ROSSI FATTURE +TIMBRO" / "fattura 125 timbrata.pdf"
                importa_file("x.pdf", pdf_con_testo(["Fattura n. 999 del 01/10/2026", "Totale 50,00"]), destinazione="passiva",
                             fornitore=f.fornitore, rif_onedrive="od/ROSSI FATTURE +TIMBRO/fattura 125 timbrata.pdf")
                self.assertTrue(timbrata.exists() and Fattura.objects.filter(numero="999").exists())
                # seconda lettura: niente di nuovo
                imp2 = avvia(scelte, "test", in_background=False)
                self.assertEqual((imp2.gia_letti, imp2.creati), (3, 0))
                self.assertFalse(Fattura.objects.filter(numero="999").exists())
                # un file nuovo viene letto
                (base / "ROSSI FATTURE" / "fattura 130.pdf").write_bytes(
                    pdf_con_testo([x.replace("125/2026", "130/2026") for x in FATTURA_ITALIANA]))

                # percorsi lunghi (oltre 100 caratteri) restano interi
                lunga = base / "ROSSI FATTURE" / ("sottocartella con un nome molto lungo " * 3).strip() / "fattura 140.pdf"
                lunga.parent.mkdir(parents=True)
                lunga.write_bytes(pdf_con_testo([x.replace("125/2026", "140/2026") for x in FATTURA_ITALIANA]))
                imp3 = avvia(scelte, "test", in_background=False)
                self.assertEqual((imp3.gia_letti, imp3.creati), (3, 2))
                f140 = Fattura.objects.get(numero="140/2026")
                self.assertTrue(f140.documento.name.endswith("/fattura 140.pdf") and len(f140.documento.name) > 100)
                self.assertEqual(self.client.get(f140.documento.url).status_code, 200)
                # cartella mista: fornitore dal nome del file, conferma d'ordine dal nome
                codex = base / "00. CODEX CHECK FATTURE E MARGINI" / "2026"
                codex.mkdir(parents=True)
                (codex / "MIDOCEAN_Solo midocean Conferma dell'ordine 3954928_2026-09-09.pdf").write_bytes(pdf_con_testo(
                    ["Order confirmation", "Order date 09/09/2026", "Net amount 250,00", "Total 250,00"]))
                (codex / "fattura misteriosa.pdf").write_bytes(pdf_con_testo(["Ditta Ignota", "Fattura n. 77 del 01/10/2026", "Totale 100,00"]))
                from fatture.models import DocumentoDaConfermare
                imp4 = avvia(["00. CODEX CHECK FATTURE E MARGINI"], "test", in_background=False)
                self.assertEqual((imp4.creati, imp4.da_controllare, imp4.fornitori_nuovi, imp4.errori, imp4.duplicati),
                                 (1, 1, 0, 0, 1), imp4.messaggi)
                o2 = OrdineFornitore.objects.get(numero_fornitore="3954928")
                self.assertEqual((o2.fornitore, o2.totale), (o.fornitore, Decimal("250.00")))
                # rileggendo, i documenti ancora da controllare non si duplicano
                imp5 = avvia(["00. CODEX CHECK FATTURE E MARGINI"], "test", in_background=False, rileggi=True)
                self.assertEqual((imp5.da_controllare, imp5.gia_letti), (0, 3))
                self.assertEqual(Fattura.objects.filter(da_verificare=True, numero="77").count(), 1)
                # rileggere da zero: cancella quanto registrato dalla cartella e lo rilegge (senza doppioni)
                n_prima = Fattura.objects.filter(documento__startswith="od/ROSSI FATTURE/").count()
                imp6 = avvia(["ROSSI FATTURE"], "test", in_background=False, da_zero=True)
                self.assertEqual((imp6.creati, imp6.gia_letti), (n_prima, 0))
                self.assertEqual(Fattura.objects.filter(documento__startswith="od/ROSSI FATTURE/").count(), n_prima)
                self.assertEqual(sorted(Fattura.objects.values_list("protocollo", flat=True)), [4, 5, 6, 7])
                r = self.client.get(reverse("web:importa_onedrive"), follow=True)     # ora è in Fatture ricevute
                self.assertContains(r, 'value="ROSSI FATTURE"')
                self.assertNotContains(r, 'value="ROSSI FATTURE +TIMBRO"')           # le +TIMBRO non si scelgono
                self.assertContains(self.client.get(reverse("web:fatture") + "?direzione=passiva"), "Leggi da OneDrive")


XML_SITO = """<?xml version="1.0" encoding="UTF-8"?>
<invoices>
<invoice><OrderCode>143464</OrderCode><IdCliente>45814</IdCliente><CustomersName>Maria</CustomersName><CustomersLastName>Rossi</CustomersLastName>
<date_purchased>2025-01-08 12:37:52</date_purchased><SubTotal>485</SubTotal><GrandTotal>591.70</GrandTotal><DocNumber>1</DocNumber>
<DocDate>2025-01-10 00:00:00</DocDate><PaymentMethod>Carta di credito</PaymentMethod>
<billing_address><billing_firstname><![CDATA[Maria]]></billing_firstname><billing_lastname><![CDATA[Rossi]]></billing_lastname>
<billing_company><![CDATA[Bar &amp;amp; Caff\xc3\xa8 Srl]]></billing_company><billing_vat>IT01234567890</billing_vat><billing_state>IT</billing_state></billing_address>
<articles>
<article><NumRiga>1</NumRiga><ProductCode>SHC099</ProductCode><ProductName><![CDATA[Borsa shopping cotone naturale 130 g/m2 - 38X42 cm]]></ProductName><ProductPrice>0.9</ProductPrice><ProductVat>22</ProductVat><ProductQta>500</ProductQta></article>
<article><NumRiga>2</NumRiga><ProductCode>SPE</ProductCode><ProductName><![CDATA[Spese di spedizione]]></ProductName><ProductPrice>45</ProductPrice><ProductVat>22</ProductVat><ProductQta>1</ProductQta></article>
<article><NumRiga>3</NumRiga><ProductCode>SCON</ProductCode><ProductName><![CDATA[Coupon sconto]]></ProductName><ProductPrice>-10</ProductPrice><ProductVat>22</ProductVat><ProductQta>1</ProductQta></article>
</articles></invoice>
<invoice><OrderCode>143500</OrderCode><IdCliente>777</IdCliente><CustomersName>Luca</CustomersName><CustomersLastName>Bianchi</CustomersLastName>
<date_purchased>2025-02-01 10:00:00</date_purchased><SubTotal>100</SubTotal><GrandTotal>122</GrandTotal><DocNumber>2</DocNumber>
<DocDate>2025-02-03 00:00:00</DocDate><PaymentMethod>Bonifico</PaymentMethod>
<articles>
<article><NumRiga>1</NumRiga><ProductCode>11380</ProductCode><ProductName><![CDATA[T shirt colorate economiche unisex in cotone 150 gr/m]]></ProductName><ProductPrice>2</ProductPrice><ProductVat>22</ProductVat><ProductQta>100</ProductQta></article>
<article><NumRiga>2</NumRiga><ProductCode>ACC</ProductCode><ProductName><![CDATA[ACCONTO]]></ProductName><ProductPrice>100</ProductPrice><ProductVat>22</ProductVat><ProductQta>1</ProductQta></article>
</articles></invoice>
<invoice><OrderCode>99999</OrderCode><IdCliente>777</IdCliente><SubTotal>50</SubTotal><GrandTotal>61</GrandTotal><DocNumber>9</DocNumber>
<DocDate>2024-12-30 00:00:00</DocDate><articles></articles></invoice>
</invoices>""".encode("latin-1").decode("utf-8").encode("utf-8")

XML_NC = b"""<?xml version="1.0" encoding="UTF-8"?><invoices><invoice><OrderCode>143464</OrderCode><IdCliente>45814</IdCliente>
<SubTotal>45</SubTotal><GrandTotal>54.90</GrandTotal><DocNumber>1</DocNumber><DocDate>2025-01-20 00:00:00</DocDate><DocSez></DocSez>
<article><NumRiga>1</NumRiga><ProductCode>NC</ProductCode><ProductName>Nota di credito</ProductName><ProductPrice>45</ProductPrice>
<ProductVat>22</ProductVat><ProductQta>1</ProductQta><ProductComment>storno spedizione</ProductComment></article></invoice></invoices>"""


class VenditeSitoTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")

    def test_importa_vendite_e_margine(self):
        import tempfile
        from pathlib import Path
        from margini.services import calcola_margini as cm
        from web.importa_vendite import esegui
        from web.models import ImportazioneVendite
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "fatture_2025.xml").write_bytes(XML_SITO)
            (Path(d) / "note_credito_2025.xml").write_bytes(XML_NC)
            (Path(d) / "fatture_2024.xml").write_bytes(XML_SITO)       # anno non richiesto: il file non si legge
            imp = ImportazioneVendite.objects.create(nome_file="x")
            esegui(Path(d), {2025}, imp)
            imp.refresh_from_db()
            self.assertEqual((imp.stato, imp.fatture, imp.note_credito, imp.altri_anni), ("completata", 2, 1, 1), imp.messaggi)
            self.assertEqual(imp.imponibile, Decimal("540.00"))     # 485 + 100 - 45
            f1 = Fattura.objects.get(sezionale="SITO", numero_progressivo=1)
            self.assertEqual((f1.imponibile, f1.totale, f1.stato_pagamento), (Decimal("485.00"), Decimal("591.70"), "pagata"))
            self.assertEqual(f1.cliente.denominazione, "Bar & Caffè Srl")
            self.assertEqual((f1.cliente.partita_iva, f1.cliente.codice_sito), ("01234567890", "45814"))
            self.assertEqual(f1.commessa.numero, "143464")
            self.assertEqual(sum(r.imponibile for r in f1.righe.all()), Decimal("485"))
            shc = Prodotto.objects.get(codice="SHC099")
            self.assertEqual(shc.categoria.nome, "Shopper")
            self.assertEqual(Prodotto.objects.get(codice="11380").categoria.nome, "Abbigliamento")
            # acconto: la riga di rettifica porta le righe all'imponibile del documento
            f2 = Fattura.objects.get(sezionale="SITO", numero_progressivo=2)
            self.assertEqual(sum(r.imponibile for r in f2.righe.all()), Decimal("100"))
            nc = Fattura.objects.get(sezionale="SITONC")
            self.assertEqual((nc.tipo_documento, nc.commessa, nc.cliente), ("TD04", f1.commessa, f1.cliente))
            # di nuovo: niente doppioni
            imp2 = ImportazioneVendite.objects.create(nome_file="x")
            esegui(Path(d), {2025}, imp2)
            imp2.refresh_from_db()
            self.assertEqual((imp2.fatture, imp2.gia_presenti), (0, 3))
        # un costo del fornitore sulla stessa commessa (numero d'ordine del sito) -> margine della commessa
        acq = Fattura.objects.create(direzione="passiva", fornitore=Fornitore.objects.first(), numero="F-1",
                                     data=date(2025, 1, 15), commessa=f1.commessa)
        RigaFattura.objects.create(fattura=acq, codice_articolo="SHC099", descrizione="cotton bag", quantita=500,
                                   prezzo_unitario=Decimal("0.40"), prodotto=shc, commessa=f1.commessa)
        acq.ricalcola_totali()
        _, mese = cm(date(2025, 1, 1), date(2025, 1, 31), gruppo="categoria", criterio="vendite")
        self.assertEqual((mese.ricavi, mese.costi), (Decimal("440.00"), Decimal("200.00")))
        voci, _ = cm(date(2025, 1, 6), date(2025, 1, 12), gruppo="prodotto", granularita="settimana")
        self.assertIn("SHC099", voci[0].etichetta)
        self.client.login(username="capo", password="pw-lunga-123")
        r = self.client.get(reverse("web:matching") + "?stato=venduti&anno=2025")
        self.assertContains(r, "SHC099")
        self.assertContains(r, "0,4000")       # costo medio d'acquisto
        self.assertEqual(self.client.get("/vendite-sito/").status_code, 404)        # pagina tolta
        r = self.client.get(reverse("web:margini"), {"data_da": "2025-01-01", "data_a": "2025-12-31", "gruppo": "prodotto",
                                                     "granularita": "mese", "criterio": "vendite", "prodotto": "SHC099"})
        self.assertContains(r, "Borsa shopping")
        url = reverse("web:scheda_modifica", args=["fatture", acq.pk])
        self.assertContains(self.client.get(url), 'value="SHC099"')


class LettoriFornitoriTest(TestCase):
    MID_OCEAN = ["FATTURA FAKTURA VAT", "Pagina 1 / 1", "STAMPASI SRL Fattura 120533355", "Italy Data 21.09.2026",
                 "Riferimento 210315-IT-6aa908cb96", "Descrizione Nomenclat. Quantita Prezzo p/u Importo",
                 "Burrocacao vegano in ABS 3304 9900 00 260 PC 0,28 PC EUR 72,80", "WMO6943-10 CN",
                 "Burrocacao vegano in ABS 3304 9900 00 750 PC 0,28 PC EUR 210,00", "WMO6943-11 CN",
                 "Costo prep. macchine 0,01", "Costo di stampa 151,50", "Trasporto 10,90",
                 "Costo totale IVA esclusa EUR 445,21", "I.V.A. %: 0,00", "Totale fattura: EUR 445,21",
                 "Solo midocean is a registered trade name of Mid Ocean Brands B.V.",
                 "Rabobank Utrecht NL, IBAN Code: NL45 RABO 0301 3437 13, BIC: RABONL2U"]
    FALK = ["Falk & Ross Group Italia Srl - Via Quaranta 45 - 20139 MILANO (MI)", "Fattura", "Nr. Documento 20261715516",
            "Data 09.09.2026", "Telefono +39 02 21118602 Il suo rif 209874 Paese estero",
            "61228 W412 Natural One Size 100pezzi 1,09 109,00", "Peso Totale 14,30 Quantita Totale 100 Imponibile EUR 109,00",
            "Spese Trasporto 12,00", "Imponibile 121,00", "Importo IVA 22,00 % 121,00 26,62", "Totale EUR 147,62",
            "IBAN: IT 32 A 01030 34211 000001534484 Capitale Sociale 10.000"]

    def setUp(self):
        carica_dati_iniziali()

    def test_mid_ocean_e_falk(self):
        from fatture.importers import fornitori as F
        t = "\n".join(self.MID_OCEAN)
        spec = F.riconosci(t)
        d = F.estrai(t, spec)[0]
        self.assertEqual((spec.chiave, d.numero, d.data, d.commesse), ("midocean", "120533355", date(2026, 9, 21), ["210315"]))
        self.assertEqual(sum(r.imponibile for r in d.righe), Decimal("445.21"))
        self.assertEqual([r.codice for r in d.righe if not r.accessoria], ["WMO6943-10", "WMO6943-11"])
        t = "\n".join(self.FALK)
        d = F.estrai(t, F.riconosci(t))[0]
        self.assertEqual((d.extra["imponibile"], d.extra["iva"], d.commesse), ("121.00", "26.62", ["209874"]))
        # registrazione: fornitore creato con P.IVA e paese, reverse charge per l'olandese, commessa collegata
        Fornitore.objects.create(denominazione="MID OCEAN", alias_riconoscimento="MID OCEAN")   # dalla cartella OneDrive
        Prodotto.objects.create(codice="MO6943", descrizione="Burrocacao vegano")
        e = importa_file("mid.pdf", pdf_con_testo(self.MID_OCEAN), destinazione="passiva")
        self.assertEqual(e.stato, "creato", e.descrizione)
        f = e.oggetto
        self.assertEqual((f.fornitore.denominazione, f.fornitore.nazione, f.reverse_charge, f.imponibile),
                         ("MID OCEAN", "NL", True, Decimal("445.21")))
        self.assertEqual(f.commessa.numero, "210315")
        righe = f.righe.filter(prodotto__codice="MO6943")
        self.assertEqual(righe.count(), 2)    # il vostro codice dentro WMO6943-10
        from prodotti.models import CodiceFornitore
        self.assertIn("vostro codice", CodiceFornitore.objects.get(codice_fornitore="WMO6943-10").metodo)
        e2 = importa_file("falk.pdf", pdf_con_testo(self.FALK), destinazione="passiva")
        self.assertEqual((e2.oggetto.imponibile, e2.oggetto.imposta, e2.oggetto.totale),
                         (Decimal("121.00"), Decimal("26.62"), Decimal("147.62")))


class AzzeraAcquistiTest(TestCase):
    def test_azzera(self):
        import io as _io
        from django.core.management import call_command
        from fatture.models import Numeratore
        carica_dati_iniziali()
        forn = Fornitore.objects.create(denominazione="FREIGHT: 0.00 GROSS INC", note="Creato automaticamente da un documento")
        c_auto = OrdineCliente.objects.create(numero="219999", data=date(2026, 10, 1),
                                              descrizione="Creata automaticamente dall'importazione documenti")
        c_venduta = OrdineCliente.objects.create(numero="219998", data=date(2026, 10, 1),
                                                 descrizione="Creata automaticamente dall'importazione documenti")
        cli = Cliente.objects.create(denominazione="Cliente")
        vendita = Fattura.objects.create(direzione="attiva", cliente=cli, data=date(2026, 10, 2), commessa=c_venduta)
        f = Fattura.objects.create(direzione="passiva", fornitore=forn, numero="1", data=date(2026, 10, 1), commessa=c_auto)
        self.assertEqual(f.protocollo, 1)
        out = _io.StringIO()
        call_command("azzera_acquisti", stdout=out)                       # solo anteprima
        self.assertTrue(Fattura.objects.filter(direzione="passiva").exists())
        call_command("azzera_acquisti", "--conferma", "--senza-backup", stdout=out)
        self.assertFalse(Fattura.objects.filter(direzione="passiva").exists())
        self.assertTrue(Fattura.objects.filter(pk=vendita.pk).exists())
        self.assertFalse(Fornitore.objects.filter(pk=forn.pk).exists())
        self.assertTrue(Fornitore.objects.filter(parser_pdf="anda").exists())
        self.assertEqual(list(OrdineCliente.objects.values_list("numero", flat=True)), ["219998"])
        self.assertEqual(Numeratore.objects.get(registro="ACQ", anno=date.today().year).ultimo, 0)


class MatchingCodiciTest(TestCase):
    def test_codici_dei_fornitori(self):
        from prodotti.matching import _cerca
        for codice in ("CA6424", "CAL003-PA670", "P762.88", "11380", "RC086X"):
            Prodotto.objects.create(codice=codice, descrizione=f"prodotto {codice}")
        casi = [("CA64240120", "CAMISETA ATOMIC", "CA6424"), ("PA670", "CALENDARIOSILHOUETTE", "CAL003-PA670"),
                ("P762.881", "Zaino porta PC", "P762.88"), ("WS11380-EA-L", "T Shirt", "11380"),
                ("38634", "RC086X Black One Size", "RC086X")]
        for codice, descr, atteso in casi:
            e = _cerca(None, codice, descr)
            self.assertEqual(e.prodotto.codice if e.prodotto else None, atteso, codice)
        self.assertIsNone(_cerca(None, "113805", "").prodotto)       # 11380 non vale dentro un numero più lungo


class RichiesteVarieTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        self.capo = User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")
        self.client.login(username="capo", password="pw-lunga-123")

    def test_duplicato_sostituisci(self):
        pdf = pdf_con_testo(LettoriFornitoriTest.FALK)
        r = self.client.post(reverse("web:importa"), {"file": [_upload("falk.pdf", pdf)], "destinazione": "passiva",
                                                       "crea_commesse": "on"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.json()["esiti"][0]["stato"], "creato")
        primo = Fattura.objects.get(direzione="passiva")
        r = self.client.post(reverse("web:importa"), {"file": [_upload("falk.pdf", pdf)], "destinazione": "passiva",
                                                       "crea_commesse": "on"}, HTTP_X_REQUESTED_WITH="fetch")
        esito = r.json()["esiti"][0]
        self.assertEqual(esito["stato"], "duplicato")
        self.assertIn("sostituirlo", esito["descrizione"])
        r = self.client.post(reverse("web:importa"), {"file": [_upload("falk.pdf", pdf)], "destinazione": "passiva",
                                                       "crea_commesse": "on", "sostituisci": "1"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.json()["esiti"][0]["stato"], "creato")
        self.assertEqual(Fattura.objects.filter(direzione="passiva").count(), 1)
        self.assertNotEqual(Fattura.objects.get(direzione="passiva").pk, primo.pk)
        # stesso numero, file diverso (es. copia ristampata): anche qui si può sostituire
        altro = pdf_con_testo(LettoriFornitoriTest.FALK + ["Copia"])
        self.assertEqual(importa_file("falk2.pdf", altro, destinazione="passiva").stato, "duplicato")
        self.assertEqual(importa_file("falk2.pdf", altro, destinazione="passiva", sostituisci=True).stato, "creato")
        self.assertEqual(Fattura.objects.filter(direzione="passiva").count(), 1)

    def test_elimina_utente(self):
        u = User.objects.create_user("vecchio", "v@x.it", "pw-lunga-123")
        self.client.post(reverse("web:utente_elimina", args=[u.pk]))
        self.assertFalse(User.objects.filter(pk=u.pk).exists())
        self.client.post(reverse("web:utente_elimina", args=[self.capo.pk]))       # non se stesso
        self.assertTrue(User.objects.filter(pk=self.capo.pk).exists())

    def test_margini_per_periodo(self):
        from web.forms import MarginiForm
        f = MarginiForm({"vista": "settimana", "settimana": "2026-10-15", "gruppo": "categoria", "criterio": "vendite"})
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual((f.cleaned_data["data_da"], f.cleaned_data["data_a"]), (date(2026, 10, 12), date(2026, 10, 18)))
        f = MarginiForm({"vista": "mese", "mese": "2", "anno": "2028", "gruppo": "categoria", "criterio": "vendite"})
        self.assertTrue(f.is_valid())
        self.assertEqual((f.cleaned_data["data_da"], f.cleaned_data["data_a"]), (date(2028, 2, 1), date(2028, 2, 29)))
        f = MarginiForm({"vista": "anno", "anno": "2026", "gruppo": "categoria", "criterio": "vendite"})
        self.assertTrue(f.is_valid())
        self.assertEqual(f.cleaned_data["granularita"], "mese")
        r = self.client.get(reverse("web:margini"))
        self.assertContains(r, "Cosa vuoi vedere")
        r = self.client.get(reverse("web:margini"), {"vista": "giorno", "giorno": "2026-10-15", "gruppo": "categoria",
                                                     "criterio": "vendite"})
        self.assertContains(r, "15/10/2026")

    def test_onedrive_automatico(self):
        from web.importa_onedrive import impostazioni_automatico
        self.client.post(reverse("web:importa_onedrive"), {"azione": "automatico", "minuti": "120"})
        self.assertEqual(impostazioni_automatico(), (False, 120))
        self.client.post(reverse("web:importa_onedrive"), {"azione": "automatico", "acceso": "1", "minuti": "60"})
        self.assertEqual(impostazioni_automatico(), (True, 60))


class MenuCartelleOneDriveTest(TestCase):
    def test_tutte_le_cartelle_o_una_sola(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from django.test import override_settings
        from web.importa_onedrive import cartelle_salvate
        from web.models import ImportazioneOneDrive
        User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")
        self.client.login(username="capo", password="pw-lunga-123")
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for n in ("ANDA FATTURE", "ANDA FATTURE +TIMBRO", "MID OCEAN ORDINI"):
                (base / n).mkdir()
            with override_settings(ONEDRIVE_DIR=str(base), ARCHIVIO_ONEDRIVE="locale"):
                html = self.client.get(reverse("web:fatture") + "?direzione=passiva").content.decode()
                self.assertIn("Tutte le cartelle", html)
                self.assertNotIn("Tutte le cartelle", self.client.get(reverse("web:fatture") + "?direzione=attiva")
                                 .content.decode())                       # non nelle fatture emesse
                self.assertIn('value="MID OCEAN ORDINI"', html)
                with mock.patch("web.importa_onedrive.avvia") as avvia:
                    self.client.post(reverse("web:importa_onedrive"), {"azione": "avvia", "cartella": "__tutte__"})
                self.assertEqual(avvia.call_args[0][0], ["ANDA FATTURE", "MID OCEAN ORDINI"])
                # leggere una sola cartella non restringe l'aggiornamento automatico
                ImportazioneOneDrive.objects.create(cartelle=["ANDA FATTURE", "MID OCEAN ORDINI"], stato="completata")
                ImportazioneOneDrive.objects.create(cartelle=["ANDA FATTURE"], stato="completata")
                self.assertEqual(sorted(cartelle_salvate()), ["ANDA FATTURE", "MID OCEAN ORDINI"])
                html = self.client.get(reverse("web:fatture") + "?direzione=passiva").content.decode()
                self.assertIn("leggono 2 cartelle:</b> ANDA FATTURE, MID OCEAN ORDINI", html)


class AutomaticoOneDriveTest(TestCase):
    def test_aggiorna_da_solo(self):
        import tempfile
        from datetime import timedelta as td
        from pathlib import Path
        from django.test import override_settings
        from django.utils import timezone
        from web.importa_onedrive import controlla_automatico
        from web.models import Impostazione, ImportazioneOneDrive
        carica_dati_iniziali()
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "ROSSI FATTURE").mkdir()
            (base / "ROSSI FATTURE" / "f1.pdf").write_bytes(pdf_con_testo(FATTURA_ITALIANA))
            with override_settings(ONEDRIVE_DIR=str(base), ARCHIVIO_ONEDRIVE="locale"):
                Impostazione.scrivi("onedrive_auto", "1")
                Impostazione.scrivi("onedrive_minuti", "60")
                fatta = ImportazioneOneDrive.objects.create(cartelle=["ROSSI FATTURE"], stato="completata",
                                                            finita_il=timezone.now())
                self.assertIsNone(controlla_automatico())                 # non è ancora ora
                ImportazioneOneDrive.objects.filter(pk=fatta.pk).update(finita_il=timezone.now() - td(minutes=61))
                imp = controlla_automatico()
                self.assertIsNotNone(imp)
                self.assertEqual((imp.automatica, imp.cartelle, imp.creati + imp.da_controllare), (True, ["ROSSI FATTURE"], 1))
                Impostazione.scrivi("onedrive_auto", "0")
                ImportazioneOneDrive.objects.update(finita_il=timezone.now() - td(hours=5))
                self.assertIsNone(controlla_automatico())                 # spento

    def test_riavvio_a_meta_non_blocca_l_automatico(self):
        import tempfile
        from datetime import timedelta as td
        from pathlib import Path
        from django.test import override_settings
        from django.utils import timezone
        from web.importa_onedrive import chiudi_letture_interrotte, controlla_automatico
        from web.models import Impostazione, ImportazioneOneDrive
        carica_dati_iniziali()
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "ROSSI FATTURE").mkdir()
            (base / "ROSSI FATTURE" / "f1.pdf").write_bytes(pdf_con_testo(FATTURA_ITALIANA))
            with override_settings(ONEDRIVE_DIR=str(base), ARCHIVIO_ONEDRIVE="locale"):
                Impostazione.scrivi("onedrive_auto", "1")
                Impostazione.scrivi("onedrive_minuti", "60")
                # lettura automatica a metà quando il server si spegne: alla riaccensione si chiude, non va in pausa
                auto = ImportazioneOneDrive.objects.create(cartelle=["ROSSI FATTURE"], automatica=True)
                chiudi_letture_interrotte()
                auto.refresh_from_db()
                self.assertEqual(auto.stato, "fermata")
                ImportazioneOneDrive.objects.filter(pk=auto.pk).update(finita_il=timezone.now() - td(minutes=61))
                self.assertIsNotNone(controlla_automatico())
                # una pausa lasciata lì blocca l'automatico solo per qualche ora, non per sempre
                ImportazioneOneDrive.objects.all().delete()
                ImportazioneOneDrive.objects.create(cartelle=["ROSSI FATTURE"], stato="in_pausa",
                                                    finita_il=timezone.now() - td(hours=2))
                self.assertIsNone(controlla_automatico())
                ImportazioneOneDrive.objects.update(finita_il=timezone.now() - td(hours=13))
                self.assertIsNotNone(controlla_automatico())


class AvvisoFornitoriTest(TestCase):
    def test_avviso_resta_fino_alla_x(self):
        carica_dati_iniziali()
        User.objects.create_superuser("capo", "c@x.it", "pw-lunga-123")
        self.client.login(username="capo", password="pw-lunga-123")
        testo = ["MATTIA E FILIPPO ARTIGRAFICHE SOCIETA' COOPERATIVA A R.L.", "Partita IVA 04090480718",
                 "FATTURA", "Fattura n. 486/E del 26/08/2026", "Totale imponibile 320,00", "Totale imposta 70,40",
                 "Totale documento 390,40"]
        e = importa_file("mattia.pdf", pdf_con_testo(testo), destinazione="passiva")
        self.assertEqual(e.oggetto.fornitore.denominazione, "MATTIA E FILIPPO ARTIGRAFICHE SOCIETA' COOPERATIVA A R.L.")
        self.assertEqual(e.oggetto.fornitore.partita_iva, "04090480718")
        Fornitore.objects.create(denominazione="Altro Fornitore Srl", note="Creato automaticamente dalla cartella OneDrive")
        r = self.client.get(reverse("web:cruscotto"))
        self.assertContains(r, "Ho aggiunto 2 fornitori nuovi")
        self.assertContains(r, "MATTIA E FILIPPO")
        self.assertContains(self.client.get(reverse("web:margini")), "Ho aggiunto 2 fornitori nuovi")   # su ogni pagina
        r = self.client.get(reverse("web:scheda_elenco", args=["fornitori"]) + "?nuovi=1")
        self.assertContains(r, "Altro Fornitore Srl")
        self.assertNotContains(r, "ANDA Present")
        from web.models import Avviso
        a = Avviso.objects.get(chiuso=False)
        self.client.post(reverse("web:chiudi_avviso", args=[a.pk]), {"next": "/"})
        self.assertNotContains(self.client.get(reverse("web:cruscotto")), "fornitori nuovi")
        Fornitore.objects.create(denominazione="Terzo Srl", note="Creato automaticamente da un documento")
        self.assertContains(self.client.get(reverse("web:cruscotto")), "Ho aggiunto 1 fornitore nuovo: Terzo Srl")
        Fornitore.objects.create(denominazione="Inserito a mano Srl")          # creato a mano: nessun avviso
        self.assertNotContains(self.client.get(reverse("web:cruscotto")), "Inserito a mano")


class FermaLetturaTest(TestCase):
    def test_lettura_bloccata_si_ferma_subito(self):
        from datetime import timedelta
        from django.utils import timezone
        from web.importa_onedrive import chiudi_letture_interrotte, ferma, in_corso
        from web.models import ImportazioneOneDrive
        bloccata = ImportazioneOneDrive.objects.create(cartelle=["a"])
        ImportazioneOneDrive.objects.filter(pk=bloccata.pk).update(aggiornata_il=timezone.now() - timedelta(minutes=2))
        attiva = ImportazioneOneDrive.objects.create(cartelle=["b"])
        ferma()
        bloccata.refresh_from_db(); attiva.refresh_from_db()
        self.assertEqual((bloccata.stato, attiva.stato), ("fermata", "fermata"))     # "Ferma" ferma subito
        self.assertEqual(chiudi_letture_interrotte(), 0)
        self.assertIsNone(in_corso())
        from web.importa_onedrive import _STOP
        _STOP.clear()


class GiroCategorieTest(TestCase):
    def test_categoria_in_giro_non_rompe_le_pagine(self):
        from prodotti.models import Categoria
        a = Categoria.objects.create(nome="Giro A")
        b = Categoria.objects.create(nome="Giro B", padre=a)
        Categoria.objects.filter(pk=a.pk).update(padre=b)
        a.refresh_from_db()
        self.assertIn("Giro A", str(a))
        u = User.objects.create_superuser("giro", "g@g.it", "x")
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse("web:matching")).status_code, 200)


class CruscottoStoricoTest(BaseDati):
    def test_consiglio_categoria_e_storico(self):
        from django.core.cache import cache
        from margini.services import riepilogo_storico
        from ordini.models import OrdineCliente
        from web.models import Impostazione
        cache.clear()
        shopper = Categoria.objects.get(nome="Shopper")
        borsa = Prodotto.objects.create(codice="BRS1", descrizione="Borsa cotone", categoria=shopper)
        oggi = date.today()
        for i, (prod, ricavo, costo) in enumerate([(self.prod, 100, 90), (borsa, 100, 40)]):
            c = OrdineCliente.objects.create(numero=f"9{i}", data=oggi, cliente=self.cliente)
            v = Fattura.objects.create(direzione="attiva", cliente=self.cliente, numero=f"V{i}", data=oggi, commessa=c)
            RigaFattura.objects.create(fattura=v, descrizione="x", quantita=1, prezzo_unitario=ricavo, prodotto=prod)
            a = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero=f"A{i}", data=oggi, commessa=c)
            RigaFattura.objects.create(fattura=a, descrizione="x", quantita=1, prezzo_unitario=costo, prodotto=prod)
        r = riepilogo_storico(oggi)
        self.assertEqual(r["consiglio"]["nome"], "Shopper")
        self.assertEqual(r["totale"].ricavi, Decimal("200.00"))
        self.assertEqual(Impostazione.leggi("categoria_consigliata"), str(shopper.pk))
        u = User.objects.create_superuser("cr", "c@c.it", "x")
        self.client.force_login(u)
        self.assertContains(self.client.get(reverse("web:cruscotto")), "conviene investire di più su")
        self.assertContains(self.client.get(reverse("web:scheda_elenco", args=["categorie"])), "riga-consigliata")

    def test_rimuovi_utente_non_entra_piu(self):
        admin = User.objects.create_superuser("capo", "a@a.it", "x")
        altro = User.objects.create_user("via", "v@v.it", "Password-lunga-123")
        c2 = self.client_class()
        c2.force_login(altro)
        self.assertEqual(c2.get(reverse("web:cruscotto")).status_code, 200)
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("web:utenti")), "Rimuovi")
        self.client.post(reverse("web:utente_elimina", args=[altro.pk]))
        self.assertFalse(User.objects.filter(username="via").exists())
        self.assertEqual(c2.get(reverse("web:cruscotto")).status_code, 302)      # rimandato al login

    def test_sconti_e_controllo_uno_alla_volta(self):
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="SC1", data=date.today(),
                                   da_verificare=True, motivo_verifica="prova")
        RigaFattura.objects.create(fattura=f, descrizione="Penne", quantita=10, prezzo_unitario=2, sconto_percentuale=10)
        RigaFattura.objects.create(fattura=f, descrizione="Sconto cliente", quantita=1, prezzo_unitario=-3)
        elenco, totale = f.sconti()
        self.assertEqual(totale, Decimal("5.00"))
        u = User.objects.create_superuser("sc", "s@s.it", "x")
        self.client.force_login(u)
        r = self.client.get(reverse("web:controlla_prossimo"))
        self.assertRedirects(r, f.get_absolute_url() + "?giro=1", fetch_redirect_response=False)
        pagina = self.client.get(f.get_absolute_url() + "?giro=1")
        self.assertContains(pagina, "Sconti applicati")
        self.assertContains(pagina, "Controllato e avanti")
        self.assertContains(self.client.get(reverse("web:da_confermare") + "?solo=fatture"), "SC1")
        r = self.client.get(reverse("web:controlla_prossimo") + f"?salta=fattura-{f.pk}")
        self.assertRedirects(r, reverse("web:da_confermare"), fetch_redirect_response=False)

    def test_prodotto_porta_al_sito(self):
        self.assertEqual(self.prod.url_sito, "/sito/prodotto/?codice=KEY-USB")
        riv = Prodotto(codice="RIV001", descrizione="Riviste f.to chiuso A5 16 facciate carta patinata opaca")
        self.assertEqual(riv.url_sito_da_nome(), "https://www.stampasi.it/riviste-fto-chiuso-a5-16-facciate-carta-patinata-opaca-riv001")
        # dal codice, con l'elenco delle pagine del sito (sitemap)
        import json, tempfile, time
        from pathlib import Path
        from unittest import mock
        from web import sito
        with tempfile.TemporaryDirectory() as d, self.settings(CARTELLA_LOCALE=d):
            Path(d, "sito_prodotti.json").write_text(json.dumps({"aggiornato": time.time(), "pagine": [
                "https://www.stampasi.it/borsa-portadocumenti-personalizzata-valley-pdc330",
                "https://www.stampasi.it/calendario-olandese-cal003-pa670",
                "https://www.stampasi.it/tappetino-mouse-calendar"]}))
            self.assertEqual(sito.pagina_per_codice("PDC330"), "https://www.stampasi.it/borsa-portadocumenti-personalizzata-valley-pdc330")
            self.assertEqual(sito.pagina_per_codice("CAL003-PA670"), "https://www.stampasi.it/calendario-olandese-cal003-pa670")
            self.assertEqual(sito.pagina_per_codice("ZZZ999"), "")
            Prodotto.objects.create(codice="PDC330", descrizione="Nome diverso nel gestionale")
            self.client.force_login(User.objects.create_superuser("sit", "s@i.it", "x"))
            r = self.client.get("/sito/prodotto/?codice=PDC330")
            self.assertEqual(r["Location"], "https://www.stampasi.it/borsa-portadocumenti-personalizzata-valley-pdc330")
        self.prod.pagina_sito = "https://www.stampasi.it/portachiavi-usb"
        self.prod.save()
        self.assertEqual(self.prod.url_sito, "https://www.stampasi.it/portachiavi-usb")
        u = User.objects.create_superuser("pr", "p@p.it", "x")
        self.client.force_login(u)
        self.assertContains(self.client.get(reverse("web:scheda_elenco", args=["prodotti"])), self.prod.url_sito.replace("&", "&amp;"))


class DoppioneTest(TestCase):
    def test_sostituisci_o_aggiungi(self):
        from fatture.importers.servizio import importa_file
        pdf = pdf_con_testo(FATTURA_ITALIANA)
        importa_file("a.pdf", pdf, destinazione="passiva")
        self.assertEqual(importa_file("a.pdf", pdf, destinazione="passiva").stato, "duplicato")
        e = importa_file("a.pdf", pdf, destinazione="passiva", aggiungi=True)       # No: aggiungi anche questa
        self.assertEqual(e.stato, "creato", e.descrizione)
        self.assertEqual(sorted(Fattura.objects.values_list("numero", flat=True)), ["125/2026", "125/2026 (2)"])
        e = importa_file("a.pdf", pdf, destinazione="passiva", sostituisci=True)    # Sì: sostituisci
        self.assertEqual(e.stato, "creato", e.descrizione)
        self.assertEqual(Fattura.objects.count(), 1)


class NuovoUtenteTest(TestCase):
    def test_crea_utente_e_rimuovi(self):
        admin = User.objects.create_superuser("capo2", "a@a.it", "x")
        self.client.force_login(admin)
        r = self.client.post(reverse("web:utente_nuovo"), {
            "u-username": "mario", "u-first_name": "Mario", "u-last_name": "Rossi", "u-email": "m@r.it",
            "u-is_active": "on", "p-password1": "Stampasi-Prova-2026", "p-password2": "Stampasi-Prova-2026"}, follow=True)
        self.assertContains(r, "Nuovo utente aggiunto: mario")
        mario = User.objects.get(username="mario")
        self.assertTrue(mario.check_password("Stampasi-Prova-2026"))
        r = self.client.post(reverse("web:utente_nuovo"), {"u-username": "luigi", "u-is_active": "on",
                                                           "p-password1": "abc", "p-password2": "abc"})
        self.assertContains(r, "Utente non salvato")
        self.client.post(reverse("web:utente_elimina", args=[mario.pk]))
        self.assertFalse(User.objects.filter(username="mario").exists())
        self.assertFalse(self.client_class().login(username="mario", password="Stampasi-Prova-2026"))


class StoppaRiprendiTest(TestCase):
    def test_stoppa_poi_riprendi_ferma_chiude(self):
        from web.importa_onedrive import _STOP, chiudi_letture_interrotte, da_riprendere, ferma, stoppa
        from web.models import ImportazioneOneDrive
        imp = ImportazioneOneDrive.objects.create(cartelle=["a"], file_totali=10, file_letti=4)
        stoppa()
        imp.refresh_from_db()
        self.assertEqual((imp.stato, imp.percentuale), ("in_pausa", 40))
        self.assertEqual(da_riprendere(), imp)                       # compare "Riprendi"
        ferma()
        imp.refresh_from_db()
        self.assertEqual(imp.stato, "fermata")
        self.assertIsNone(da_riprendere())                           # "Ferma" chiude del tutto
        altra = ImportazioneOneDrive.objects.create(cartelle=["a"])
        chiudi_letture_interrotte()                                  # server riavviato a metà: si può riprendere
        altra.refresh_from_db()
        self.assertEqual(altra.stato, "in_pausa")
        _STOP.clear()


class RileggiTuttoTest(TestCase):
    def test_rileggi_documento_da_controllare(self):
        from fatture.importers import rilettura
        from fatture.importers.servizio import importa_file
        e = importa_file("rossi.pdf", pdf_con_testo(FATTURA_ITALIANA), destinazione="passiva")
        f = e.oggetto
        Fattura.objects.filter(pk=f.pk).update(da_verificare=True, motivo_verifica="prova")
        r = rilettura.rileggi_tutto("test")
        self.assertEqual((r["totale"], r["risolti"]), (1, 1), r)
        self.assertFalse(Fattura.objects.get(numero="125/2026").da_verificare)
        self.assertIn("1 ora a posto", rilettura.stato())
        u = User.objects.create_superuser("rl", "r@r.it", "x")
        self.client.force_login(u)
        self.assertContains(self.client.get(reverse("web:da_confermare")), "Rileggi tutto")


class RicercaFornitoriTest(TestCase):
    def test_trova_anche_senza_spazi_e_simboli(self):
        from anagrafiche.models import Fornitore
        Fornitore.objects.create(denominazione="FALK&ROSS")
        Fornitore.objects.create(denominazione="MID OCEAN")
        Fornitore.objects.create(denominazione="Tipografia Città S.r.l.")
        u = User.objects.create_superuser("rf", "r@f.it", "x")
        self.client.force_login(u)
        url = reverse("web:scheda_elenco", args=["fornitori"])
        self.assertContains(self.client.get(url, {"q": "falk ross"}), "FALK&amp;ROSS")
        self.assertContains(self.client.get(url, {"q": "midocean"}), "MID OCEAN")
        self.assertContains(self.client.get(url, {"q": "citta srl"}), "Tipografia Città")
        self.assertContains(self.client.get(reverse("web:cerca"), {"q": "mid ocean"}), "MID OCEAN")

    def test_lavoro_stoppa_riprendi_ferma(self):
        import time
        from web.lavori import Lavoro
        fatti = []
        l = Lavoro("prova", "Prova", lambda: (None, list(range(50))), lambda c, x: (time.sleep(0.02), fatti.append(x))[1])
        l.avvia(); time.sleep(0.2); l.stoppa()
        self.assertEqual(l.stato, "in_pausa")
        n = len(fatti)
        time.sleep(0.1)
        self.assertEqual(len(fatti), n)
        l.riprendi()
        while l.attivo:
            time.sleep(0.02)
        self.assertEqual((l.stato, sorted(fatti)), ("finito", list(range(50))))
        l.avvia(); time.sleep(0.1); l.ferma()
        self.assertEqual(l.stato, "fermato")


class CaricaVenditeTest(TestCase):
    def test_vendite_riconosciute_da_carica_documenti(self):
        import io, zipfile
        from unittest import mock
        from web.importa_vendite import e_vendite_sito
        self.assertTrue(e_vendite_sito("fatture_2026.xml", XML_SITO))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("export/fatture_2026.xml", XML_SITO)
        self.assertTrue(e_vendite_sito("vendite.zip", buf.getvalue()))
        self.assertFalse(e_vendite_sito("fattura.xml", b"<?xml version='1.0'?><p:FatturaElettronica>"))
        self.assertTrue(e_vendite_sito("out.php", XML_SITO))          # scaricato da admin.stampasi.it
        u = User.objects.create_superuser("cv", "c@v.it", "x")
        self.client.force_login(u)
        with mock.patch("web.importa_vendite.avvia_da_caricamento") as avvia:
            r = self.client.post(reverse("web:importa"), {"file": [_upload("fatture_2026.xml", XML_SITO)],
                                                           "destinazione": "auto", "crea_commesse": "on"},
                                 HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(avvia.call_count, 1)
        self.assertIn("Vendite del sito", r.json()["esiti"][0]["descrizione"])


class PausaAutomaticaTest(TestCase):
    def test_lettura_automatica_in_pausa_si_riprende(self):
        from web.importa_onedrive import _STOP, da_riprendere, stoppa
        from web.models import ImportazioneOneDrive
        imp = ImportazioneOneDrive.objects.create(cartelle=["a"], automatica=True, file_totali=10, file_letti=3)
        stoppa()
        self.assertEqual(da_riprendere(), imp)
        _STOP.clear()


class CodiceSitoDoppioTest(TestCase):
    def test_codice_con_spazi_non_crea_doppioni(self):
        from fatture.importers.sito import Importatore
        Prodotto.objects.create(codice="ROLLUP", descrizione="Roll up")
        imp = Importatore(set(), lambda c: None)
        p = imp._prodotto({"codice": "Roll Up", "nome": "Roll up 85x200", "prezzo": Decimal("10")})
        self.assertEqual(p.codice, "ROLLUP")
        self.assertEqual(Prodotto.objects.filter(codice="ROLLUP").count(), 1)
        q = imp._prodotto({"codice": "cod. abc 12", "nome": "Nuovo", "prezzo": Decimal("1")})
        self.assertEqual(imp._prodotto({"codice": "ABC12", "nome": "Nuovo", "prezzo": Decimal("1")}), q)


class MetodoLungoTest(BaseDati):
    def test_codice_lunghissimo_non_blocca_il_matching(self):
        Prodotto.objects.create(codice="CODICE-PRODOTTO-MOLTO-LUNGO-DEL-SITO-0123456789-ABCDEFGHIJ",
                                descrizione="Borsa shopping cotone naturale manici lunghi", categoria=Categoria.objects.get(nome="Shopper"))
        e = matching.abbina(self.anda, "XX-1", "Borsa shopping cotone manici")
        self.assertTrue(e.trovato)
        self.assertEqual(matching.ricalcola_tutti() >= 0, True)


class VenditeAutomaticheTest(TestCase):
    def test_scarica_e_importa_dal_sito(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from web import vendite_automatiche as va
        from web.models import ImportazioneVendite
        richieste = []

        class Gestore(BaseHTTPRequestHandler):
            def do_GET(self):
                richieste.append(self.path)
                corpo = XML_SITO if "year=2025" in self.path else b"<invoices></invoices>"
                self.send_response(200); self.end_headers(); self.wfile.write(corpo)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Gestore)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_port}/out.php?action=invoices&number=11707&operand=from&year=2026"
        with self.settings(VENDITE_SITO_URL=url):
            self.assertIn("year=2026", va.indirizzo())
            self.assertIn("year=2025", va.indirizzo(2025))
            self.assertEqual(va.scarica(va.indirizzo(2025)).count(b"<invoice>"), XML_SITO.count(b"<invoice>"))
            self.assertEqual(va.scarica(va.indirizzo(2026)), b"")          # nessuna fattura nuova
            from unittest import mock
            with mock.patch("web.vendite_automatiche.indirizzo", lambda anno=None: url.replace("2026", "2025")), \
                    mock.patch("web.lavori.LAVORI") as lavori:
                testo = va.aggiorna("test")
            self.assertIn("fatture nuove", testo)
            self.assertEqual(ImportazioneVendite.objects.last().stato, "completata")
            self.assertIn("number=", va.indirizzo(2025))
        srv.shutdown()

    def test_pagina_di_accesso_spiegata(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from web import vendite_automatiche as va

        class Gestore(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(b"<html><form>password</form></html>")

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Gestore)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with self.assertRaisesMessage(RuntimeError, "pagina di accesso"):
            va.scarica(f"http://127.0.0.1:{srv.server_port}/out.php")
        srv.shutdown()


class CopiaDaiPCTest(TestCase):
    """Copia dai PC dell'ufficio: chiave, elenco dei file mancanti, invio, fine giro, pagina."""

    def _chiama(self, nome, chiave, **kw):
        return self.client.post(reverse(f"web:copia_pc_{nome}"), HTTP_X_CHIAVE=chiave, **kw)

    def test_giro_completo(self):
        import base64, json, os, tempfile
        from pathlib import Path
        from unittest import mock
        from web import copia_pc
        from web.models import FileOneDrive, PCCopia
        with tempfile.TemporaryDirectory() as d, self.settings(CARTELLA_LOCALE=d, ONEDRIVE_DIR=""), \
                mock.patch.object(copia_pc, "leggi_in_background") as lettura:
            os.environ.pop("OneDrive", None); os.environ.pop("OneDriveCommercial", None)
            pc, chiave = copia_pc.nuova_chiave("PC prova")
            self.assertNotIn(chiave, PCCopia.objects.get().chiave_hash)          # nel database solo l'impronta
            self.assertEqual(self.client.get(reverse("web:copia_pc_stato"), HTTP_X_CHIAVE="sbagliata").status_code, 403)
            self.assertEqual(self.client.get(reverse("web:copia_pc_stato"), HTTP_X_CHIAVE=chiave).json()["pc"], "PC prova")
            FileOneDrive.objects.create(percorso="od/AMGS FATTURE/vecchia.pdf", dimensione=5, modificato=1700000000)
            elenco = {"file": [
                {"p": "AMGS FATTURE/nuova è.pdf", "d": 9, "m": 1794301200},
                {"p": "AMGS FATTURE/vecchia.pdf", "d": 5, "m": 1700000000},
                {"p": "AMGS FATTURE +TIMBRO/x.pdf", "d": 5, "m": 1},          # timbrate: mai
                {"p": "Foto/x.jpg", "d": 5, "m": 1},                          # altre cartelle: mai
                {"p": "AMGS ORDINI/../../etc/passwd", "d": 5, "m": 1},        # fuori cartella: mai
                {"p": "AMGS ORDINI/~$bozza.docx", "d": 5, "m": 1}]}
            r = self._chiama("elenco", chiave, data=json.dumps(elenco), content_type="application/json").json()
            self.assertEqual(r, {"nuovi": ["AMGS FATTURE/nuova è.pdf"], "vecchi": ["AMGS FATTURE/vecchia.pdf"]})

            def manda(rel, corpo, m):
                return self._chiama("file", chiave, data=corpo, content_type="application/octet-stream",
                                    HTTP_X_PERCORSO=base64.b64encode(rel.encode()).decode(), HTTP_X_MODIFICATO=str(m))
            self.assertEqual(manda("AMGS FATTURE/nuova è.pdf", b"%PDF-nuova", 1794301200).status_code, 200)
            self.assertEqual(manda("AMGS FATTURE +TIMBRO/x.pdf", b"x", 1).status_code, 400)
            self.assertEqual(manda("../fuori.pdf", b"x", 1).status_code, 400)
            f = Path(d, "onedrive", "AMGS FATTURE", "nuova è.pdf")
            self.assertEqual(f.read_bytes(), b"%PDF-nuova")
            self.assertEqual(int(f.stat().st_mtime), 1794301200)
            elenco["file"][0]["d"] = 10
            r = self._chiama("elenco", chiave, data=json.dumps(elenco), content_type="application/json").json()
            self.assertEqual(r["nuovi"], [])                                   # già arrivato: non si rimanda
            self._chiama("fine", chiave, data=json.dumps({"inviati": 1, "errori": 0, "restano": 1}),
                         content_type="application/json")
            lettura.assert_called_once()
            pc.refresh_from_db()
            self.assertEqual(pc.file_ricevuti, 1)
            self.assertIn("1 file mandati", pc.ultimo_esito)
            from web.onedrive import cartella_onedrive
            self.assertEqual(cartella_onedrive(), Path(d, "onedrive"))
            pc.attivo = False; pc.save()
            self.assertEqual(manda("AMGS FATTURE/altra.pdf", b"x", 1).status_code, 403)   # chiave revocata

    def test_programma_vecchio_byte_come_numeri(self):
        """Il programma dei PC fino alla v55 mandava il JSON come "123 34 102 ...": va accettato lo stesso."""
        import json
        from unittest import mock
        from web import copia_pc
        with mock.patch.object(copia_pc, "leggi_in_background") as lettura:
            pc, chiave = copia_pc.nuova_chiave("PC vecchio")

            def come_numeri(dati):
                return " ".join(str(b) for b in json.dumps(dati).encode("utf-8"))
            r = self._chiama("elenco", chiave, data=come_numeri({"file": [{"p": "AMGS FATTURE/è.pdf", "d": 1, "m": 1}]}),
                             content_type="application/json; charset=utf-8")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["nuovi"], ["AMGS FATTURE/è.pdf"])
            self._chiama("fine", chiave, data=come_numeri({"inviati": 2, "errori": 0, "restano": 0}),
                         content_type="application/json")
            lettura.assert_called_once()
            pc.refresh_from_db()
            self.assertIn("2 file mandati", pc.ultimo_esito)
            r = self._chiama("elenco", chiave, data="1 2 999", content_type="application/json")
            self.assertEqual(r.status_code, 400)

    def test_programma_pc_manda_byte(self):
        """La funzione Json del programma per i PC deve restituire byte[] (la virgola prima dell'espressione)."""
        from pathlib import Path
        from django.conf import settings as s
        testo = (Path(s.BASE_DIR) / "attiva_copia_onedrive.cmd").read_text(encoding="ascii")
        self.assertIn("return ,([Text.Encoding]::UTF8.GetBytes(", testo)

    def test_pagine_impostazioni(self):
        u = User.objects.create_superuser("od", "o@d.it", "x")
        self.client.force_login(u)
        r = self.client.get(reverse("web:importa_onedrive"), follow=True)
        self.assertContains(r, "Copia dai PC dell'ufficio")
        r = self.client.post(reverse("web:importa_onedrive"), {"azione": "pc_aggiungi", "nome": "PC reception"}, follow=True)
        self.assertContains(r, "SPC-")                                    # la chiave si vede una volta
        self.assertNotContains(self.client.get(reverse("web:importa_onedrive"), follow=True), "SPC-")
        r = self.client.get(reverse("web:copia_pc_programma"))
        self.assertIn(b"#==PS1==", r.content)
        self.assertIn(b"\r\n", r.content)
        r = self.client.get(reverse("web:fatture") + "?direzione=attiva")
        self.assertContains(r, "Indirizzo dell'esportazione")
        self.client.post(reverse("web:fatture"), {"azione": "vendite_salva", "url": "https://admin.esempio.it/out.php?year=2026&number=1",
                                                  "ore": "6", "utente": "", "password": "segreta"})
        from web import vendite_automatiche as va
        self.assertTrue(va.configurato())
        self.assertEqual(va.password(), "segreta")
        r = self.client.get(reverse("web:fatture") + "?direzione=attiva")
        self.assertNotContains(r, "segreta")                       # la password non torna mai nella pagina


class MenuEVenditeOrarieTest(TestCase):
    def test_leggi_onedrive_nel_menu_anche_senza_cartella_e_vendite_ogni_ora(self):
        from web import vendite_automatiche as va
        u = User.objects.create_superuser("m", "m@d.it", "x")
        self.client.force_login(u)
        with self.settings(ONEDRIVE_DIR="", ARCHIVIO_ONEDRIVE="locale"):
            r = self.client.get(reverse("web:fatture") + "?direzione=passiva")
            self.assertContains(r, reverse("web:importa_onedrive"))           # Leggi da OneDrive nelle ricevute
            r = self.client.get(reverse("web:fatture") + "?direzione=attiva")
            self.assertNotContains(r, reverse("web:importa_onedrive"))
            self.assertContains(r, "ogni ora")                                # vendite del sito nelle emesse
        self.assertTrue(va.configurato())
        self.assertEqual(va.ore(), 1)
        self.assertIn("year=", va.indirizzo())


class RiquadriPercentualeTest(TestCase):
    def test_riquadro_solo_durante_il_lavoro_e_vai_a_pagina(self):
        from django.template.loader import render_to_string
        from web.lavori import Lavoro
        from web.vendite_automatiche import LavoroVendite
        l = Lavoro("prova", "Prova", lambda: (None, []), lambda c, x: None)
        for stato, visibile in (("in_corso", True), ("in_pausa", True), ("finito", False), ("fermato", False),
                                ("errore", False), ("fermo", False)):
            l.stato = stato
            self.assertEqual("Prova" in render_to_string("web/_lavoro.html", {"l": l}), visibile, stato)
        v = LavoroVendite()
        v.stato, v.totale, v.fatti = "in_corso", 200, 50
        self.assertEqual(v.percentuale, 25)
        self.assertIn("Aggiornamento dal sito", render_to_string("web/_lavoro.html", {"l": v}))
        from web.lavori import LAVORI
        self.assertIn("vendite_sito", LAVORI)

    def test_stoppa_e_ferma_le_vendite(self):
        from web.importa_vendite import Interrotta
        from web.vendite_automatiche import LavoroVendite
        v = LavoroVendite()
        v.stato, v.totale = "in_corso", 10
        v.controlla(3)
        self.assertEqual(v.messaggio, "3 di 10 fatture lette dal sito")
        v._stop.set()
        with self.assertRaises(Interrotta):
            v.controlla(4)
        self.assertTrue(v.ferma())
        self.assertEqual(v.stato, "fermato")

    def test_casella_aggiorna_ogni_ora_e_pagina(self):
        from web import vendite_automatiche as va
        u = User.objects.create_superuser("cv", "c@v.it", "x")
        self.client.force_login(u)
        self.client.post(reverse("web:fatture"), {"azione": "vendite_auto"})
        self.assertEqual(va.ore(), 0)
        self.client.post(reverse("web:fatture"), {"azione": "vendite_auto", "acceso": "1"})
        self.assertEqual(va.ore(), 1)
        r = self.client.get(reverse("web:fatture") + "?direzione=attiva")
        self.assertContains(r, "Aggiorna da solo ogni ora")
        from django.core.paginator import Paginator
        from django.template.loader import render_to_string
        from django.test import RequestFactory
        req = RequestFactory().get("/x/?q=abc&pagina=2")
        html = render_to_string("web/_pager.html", {"pagina": Paginator(range(200), 50).get_page(2), "request": req})
        self.assertIn('name="q" value="abc"', html)
        self.assertIn('name="pagina"', html)
        self.assertIn("di 4", html)


class UtentiAmministratoreTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("capo", "c@a.it", "password-del-capo-1")
        self.mario = User.objects.create_user("mario", "m@b.it", "password-di-mario-1")
        self.client.force_login(self.admin)

    def _dati(self, **altri):
        d = {"u-username": "mario", "u-first_name": "", "u-last_name": "", "u-email": "m@b.it", "u-is_active": "on",
             "p-new_password1": "", "p-new_password2": ""}
        d.update(altri)
        return d

    def test_password_vuota_resta_quella_di_prima(self):
        r = self.client.get(reverse("web:utente", args=[self.mario.pk]))
        self.assertNotContains(r, 'name="p-new_password1" autocomplete="new-password" required')
        self.assertNotIn(" required", r.content.decode().split('name="p-new_password1"')[1].split(">")[0])
        r = self.client.post(reverse("web:utente", args=[self.mario.pk]), self._dati(**{"u-first_name": "Mario"}))
        self.assertRedirects(r, reverse("web:utenti"))
        self.mario.refresh_from_db()
        self.assertEqual(self.mario.first_name, "Mario")
        self.assertTrue(self.mario.check_password("password-di-mario-1"))

    def test_password_cambiata_se_scritta(self):
        self.client.post(reverse("web:utente", args=[self.mario.pk]),
                         self._dati(**{"p-new_password1": "nuova-password-99", "p-new_password2": "nuova-password-99"}))
        self.mario.refresh_from_db()
        self.assertTrue(self.mario.check_password("nuova-password-99"))
        # una sola casella compilata: errore, password non cambiata
        r = self.client.post(reverse("web:utente", args=[self.mario.pk]), self._dati(**{"p-new_password1": "altra-pw-1234"}))
        self.assertEqual(r.status_code, 200)
        self.mario.refresh_from_db()
        self.assertTrue(self.mario.check_password("nuova-password-99"))

    def test_casella_amministratore(self):
        self.client.post(reverse("web:utente", args=[self.mario.pk]), self._dati(**{"u-is_superuser": "on"}))
        self.mario.refresh_from_db()
        self.assertTrue(self.mario.is_superuser)
        self.assertTrue(self.mario.is_staff)                # l'amministratore è anche responsabile
        # non ci si può togliere da soli il ruolo di amministratore
        self.client.post(reverse("web:utente", args=[self.admin.pk]),
                         self._dati(**{"u-username": "capo", "u-email": "c@a.it"}))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_superuser)


class RiepilogoEPrezziTest(BaseDati):
    def test_riepilogo_fattura_con_trasporto(self):
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="T1", data=date(2026, 11, 4))
        RigaFattura.objects.create(fattura=f, descrizione="Portachiavi", quantita=100, prezzo_unitario=2,
                                   imponibile=200, prodotto=self.prod)
        RigaFattura.objects.create(fattura=f, descrizione="Spese di trasporto", quantita=1, prezzo_unitario=15,
                                   imponibile=15, accessoria=True)
        RigaFattura.objects.create(fattura=f, descrizione="Stampa tampografica", quantita=1, prezzo_unitario=30,
                                   imponibile=30, accessoria=True)
        f.ricalcola_totali()
        f.refresh_from_db()
        r = f.riepilogo()
        self.assertEqual(r["trasporto"], Decimal("15.00"))
        self.assertEqual(r["merce"], f.imponibile - Decimal("15.00"))
        self.assertEqual(r["totale"], f.totale)
        self.client.force_login(User.objects.create_superuser("a", "a@a.it", "x"))
        pagina = self.client.get(f.get_absolute_url())
        self.assertContains(pagina, "Totale senza IVA e senza trasporto")

    def test_prezzo_acquisto_in_prodotti(self):
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="P1", data=date(2026, 10, 1))
        RigaFattura.objects.create(fattura=f, descrizione="vecchio", quantita=10, prezzo_unitario=3, imponibile=30,
                                   prodotto=self.prod)
        f2 = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="P2", data=date(2026, 11, 1))
        RigaFattura.objects.create(fattura=f2, descrizione="nuovo", quantita=4, prezzo_unitario=2.5, imponibile=9,
                                   prodotto=self.prod)          # con sconto: 9 / 4 = 2,25
        self.client.force_login(User.objects.create_superuser("a", "a@a.it", "x"))
        r = self.client.get(reverse("web:scheda_elenco", args=["prodotti"]))
        self.assertContains(r, "Prezzo di acquisto (ultima fattura)")
        self.assertContains(r, "2,25 · ")


class CommessaDaIndirizzoTest(BaseDati):
    def _fattura(self, testo_extra=""):
        f = Fattura.objects.create(direzione="passiva", fornitore=self.anda, numero="IND1", data=date(2026, 11, 20))
        RigaFattura.objects.create(fattura=f, descrizione="Articolo", quantita=1, prezzo_unitario=10, imponibile=10)
        return f

    def test_collega_la_commessa_piu_recente_con_nota(self):
        from fatture.importers.indirizzi import abbina_per_indirizzo
        OrdineCliente.objects.create(numero="300001", data=date(2026, 9, 1), indirizzo_consegna="Mario Rossi\nV.le Monza, 12\n20127 Milano")
        recente = OrdineCliente.objects.create(numero="300002", data=date(2026, 11, 10),
                                               indirizzo_consegna="Viale Monza 12, 20127 Milano MI")
        OrdineCliente.objects.create(numero="300003", data=date(2026, 11, 15), indirizzo_consegna="Via Torino 5\n10100 Torino")
        f = self._fattura()
        testo = "Invoice\nShipping Address:\nCliente Srl - VIALE MONZA, 12 - 20127 MILANO\nTotal 10,00"
        self.assertEqual(abbina_per_indirizzo(f, testo), recente)
        f.refresh_from_db()
        self.assertEqual(f.commessa, recente)
        self.assertTrue(f.da_verificare)
        self.assertIn("300002", f.motivo_verifica)
        self.assertIn("300001", f.note)                       # l'altra commessa possibile è citata nella nota
        self.assertEqual(f.righe.first().commessa, recente)

    def test_niente_se_gia_collegata_o_indirizzo_diverso(self):
        from fatture.importers.indirizzi import abbina_per_indirizzo
        c = OrdineCliente.objects.create(numero="300010", data=date(2026, 11, 10), indirizzo_consegna="Via Roma 31, 20100 Milano")
        f = self._fattura()
        self.assertIsNone(abbina_per_indirizzo(f, "consegna: Via Roma 3 - 20100 Milano"))   # 3 non è 31
        f.commessa = c
        f.save()
        self.assertIsNone(abbina_per_indirizzo(f, "Via Roma 31 20100 Milano"))

    def test_esclude_il_nostro_indirizzo(self):
        from fatture.importers.indirizzi import abbina_per_indirizzo
        az = Azienda.corrente()
        OrdineCliente.objects.create(numero="300020", data=date(2026, 11, 10),
                                     indirizzo_consegna=f"{az.indirizzo}\n{az.cap} {az.comune}")
        f = self._fattura()
        self.assertIsNone(abbina_per_indirizzo(f, f"StampaSi {az.indirizzo} {az.cap} {az.comune}"))


class AggiornaSubitoTest(TestCase):
    def test_caselle_si_salvano_da_sole(self):
        u = User.objects.create_superuser("cv", "c@v.it", "x")
        self.client.force_login(u)
        from web.models import Impostazione
        Impostazione.scrivi("vendite_url", "https://esempio.it/out.php?year=2026")
        r = self.client.get(reverse("web:fatture") + "?direzione=attiva")
        self.assertContains(r, 'name="acceso" value="1" data-salva-subito')
        # il modulo completo con "ogni quante ore" vuoto non cambia l'impostazione già scelta
        Impostazione.scrivi("vendite_ore", "1")
        self.client.post(reverse("web:fatture"), {"azione": "vendite_salva", "url": "https://esempio.it/x", "ore": ""})
        self.assertEqual(Impostazione.leggi("vendite_ore"), "1")


def _xlsx(righe, titolo="Foglio1"):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = titolo
    for r in righe:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class RebateTest(TestCase):
    def setUp(self):
        carica_dati_iniziali()
        self.anda = assicura_fornitore("anda")
        self.silan = Fornitore.objects.create(denominazione="Silan srl")
        self.mid = Fornitore.objects.create(denominazione="MID OCEAN BRANDS B.V")
        self.ita = Fornitore.objects.create(denominazione="Italian Distribution Srl")
        self.pf = Fornitore.objects.create(denominazione="PF Concept")
        self.admin = User.objects.create_superuser("capo", "c@a.it", "x")
        self.client.force_login(self.admin)

    RIGHE_FILE = [
        ("FORNITORE", "SOGLIA FATTURATO", "PREMIO", "APPLICAZIONE"),
        ("PF Concept - Loyalty", "650.000–775.168 €", "1,2% (9.302 €)", "Premio fisso, su base 2025"),
        ("PF Concept - Loyalty", "Da 775.169 €", "1,4% (10.852 €)", "Premio fisso, su base 2025"),
        ("PF Concept - Growth", "775.170–875.170 €", "3,3%", "Su crescita vs 2025"),
        ("PF Concept - Growth", "875.170–975.170 €", "4,5%", "Su crescita vs 2025"),
        ("PF Concept - Growth", "975.170–1.075.170 €", "5,4%", "Su crescita vs 2025"),
        ("Silicon", "Da 0 €", "2%", "Sul totale"),
        ("Silicon", "Da 200.000 €", "4%", "Sul totale"),
        ("Anda Present", "Da 0 €", "1%", "Sul totale"),
        ("Anda Present", "Da 100.000 €", "2%", "Sul totale"),
        ("Anda Present", "Oltre 200.000 €", "3%", "Sul totale"),
        ("Stricker", "Da 150.000 €", "1%", "Sul totale"),
        ("Stricker", "Da 250.000 €", "5%", "Sul totale"),
        ("Stricker", "Da 350.000 €", "10%", "Sul totale"),
        ("Camac", "Da 0 €", "1%", "Da chiarire: totale/scaglioni"),
        ("Camac", "Da 100.000 €", "2%", "Da chiarire: totale/scaglioni"),
        ("Camac", "Oltre 400.000 €", "3%", "Da chiarire: totale/scaglioni"),
        ("Promozionale Italiana", "Da 0 a 150.000 €", "1%", "Per scaglioni"),
        ("Promozionale Italiana", "Da 150.000 a 400.000 €", "2%", "Per scaglioni"),
        ("Promozionale Italiana", "Oltre 400.000 €", "5%", "Per scaglioni"),
        ("SIPEC", "Da 650.000 €", "1%", "Sul fatturato ammesso"),
        ("SIPEC", "Da 750.000 €", "2%", "Sul fatturato ammesso"),
        ("SIPEC", "Da 850.000 €", "3%", "Sul fatturato ammesso"),
        ("Mid Ocean + Italian Distr. - Volume", "Da 960.000 €", "4.500 €", "Premio fisso, non cumulabile"),
        ("Mid Ocean + Italian Distr. - Volume", "Da 1.050.000 €", "6.500 €", "Premio fisso, non cumulabile"),
        ("Mid Ocean + Italian Distr. - Volume", "Da 1.140.000 €", "9.500 €", "Premio fisso, non cumulabile"),
        ("Mid Ocean + Italian Distr. - Conversione", "Da 620.000 €", "2.500 €", "Premio fisso su stampati"),
        ("Mid Ocean + Italian Distr. - Conversione", "Da 740.000 €", "3.500 €", "Premio fisso su stampati"),
        ("Top-Tex", "Da 165.000 € (da chiarire)", "2%", "Sul totale*"),
    ]

    def _importa(self):
        from anagrafiche.rebate import importa_rebate
        return importa_rebate("REBATE_FORNITORI_2026.xlsx", _xlsx(self.RIGHE_FILE, "Rebate 2026"))

    def _fattura(self, fornitore, righe, data=date(2026, 6, 1), tipo="TD01"):
        f = Fattura.objects.create(direzione="passiva", fornitore=fornitore, numero=f"R{Fattura.objects.count()}",
                                   data=data, tipo_documento=tipo)
        for descr, imp in righe:
            RigaFattura.objects.create(fattura=f, descrizione=descr, quantita=1, prezzo_unitario=imp, imponibile=imp)
        f.ricalcola_totali()
        return f

    def test_importazione_una_scheda_per_fornitore(self):
        from anagrafiche.models import AccordoRebate
        esito = self._importa()
        nomi = set(AccordoRebate.objects.values_list("nome", flat=True))
        self.assertEqual(nomi, {"PF Concept", "Silicon", "Anda Present", "Stricker", "Camac", "Promozionale Italiana",
                                "SIPEC", "Mid Ocean + Italian Distr.", "Top-Tex"})          # niente anno nel nome
        self.assertEqual(esito["creati"], 9)
        # i fornitori che non c'erano vengono registrati (e compaiono tra i fornitori nuovi)
        for nome in ("Promozionale Italiana", "Top-Tex", "Camac", "SIPEC", "Stricker", "Silicon"):
            self.assertIn(nome, esito["fornitori_nuovi"])
            self.assertTrue(Fornitore.objects.filter(denominazione=nome, note__startswith="Creato automaticamente").exists())
        mid = AccordoRebate.objects.get(nome__startswith="Mid Ocean")
        self.assertEqual(set(mid.fornitori.all()), {self.mid, self.ita})       # i due fornitori sommati
        pf = AccordoRebate.objects.get(nome="PF Concept")
        righe = list(pf.scaglioni.all())                                         # una sotto l'altra come nel file
        self.assertEqual([(r.soglia, r.applicazione) for r in righe],
                         [(Decimal("650000"), "fisso"), (Decimal("775169"), "fisso"), (Decimal("775170"), "crescita"),
                          (Decimal("875170"), "crescita"), (Decimal("975170"), "crescita")])
        self.assertEqual((righe[0].soglia_fino, righe[0].importo_fisso), (Decimal("775168"), Decimal("9302.02")))
        self.assertEqual(righe[1].importo_fisso, Decimal("10852.37"))                  # 1,4% × 775.169 come nel foglio
        self.assertEqual(AccordoRebate.objects.get(nome="Camac").scaglioni.first().applicazione, "scaglioni")
        self.assertIn("Da chiarire", AccordoRebate.objects.get(nome="Top-Tex").note)
        # ricaricare il file aggiorna, non duplica, e non tocca i fornitori collegati a mano
        mid.fornitori.remove(self.ita)
        esito = self._importa()
        self.assertEqual((esito["creati"], esito["aggiornati"], esito["fornitori_nuovi"]), (0, 9, []))
        self.assertEqual(AccordoRebate.objects.count(), 9)
        self.assertEqual(list(mid.fornitori.all()), [self.mid])
        self.assertEqual(pf.scaglioni.count(), 5)

    def test_previsione_come_il_foglio_excel(self):
        """Gli stessi numeri del foglio "Previsione" dell'ufficio (data 09/12/2026)."""
        from anagrafiche.models import AccordoRebate
        from anagrafiche.rebate import calcola_stato
        self._importa()
        oggi = date(2026, 12, 9)

        def stato(nome, ytd):
            acc = AccordoRebate.objects.get(nome=nome)
            return calcola_stato(acc, list(acc.scaglioni.all()), [self.pf], Decimal("0"), oggi, 80,
                                 fatturato_manuale=Decimal(ytd))
        s = stato("PF Concept", "856561.61")
        self.assertEqual(s.previsione, Decimal("911501.42"))
        self.assertEqual(s.rebate_previsto, Decimal("15787.28"))                # 10.852 + 3.300 + 4,5% oltre 875.170
        self.assertEqual(s.soglia_successiva, Decimal("975170"))
        self.assertEqual(s.rebate_soglia_successiva, Decimal("18652.37"))
        self.assertEqual(s.mancante, Decimal("118608.39"))
        s = stato("SIPEC", "718322.76")
        self.assertEqual((s.previsione, s.rebate_previsto, s.soglia_successiva, s.rebate_soglia_successiva, s.mancante),
                         (Decimal("764395.94"), Decimal("15287.92"), Decimal("850000"), Decimal("25500.00"), Decimal("131677.24")))
        s = stato("Camac", "278913.58")                                          # a scaglioni
        self.assertEqual((s.previsione, s.rebate_previsto, s.soglia_successiva), (Decimal("296803.08"), Decimal("4936.06"), Decimal("400000")))
        self.assertEqual(s.rebate_soglia_successiva, Decimal("7000.00"))
        s = stato("Stricker", "223010.71")
        self.assertEqual((s.rebate_previsto, s.soglia_successiva, s.rebate_soglia_successiva, s.mancante),
                         (Decimal("2373.15"), Decimal("250000"), Decimal("12500.00"), Decimal("26989.29")))
        s = stato("Promozionale Italiana", "828603.81")                          # oltre l'ultima soglia
        self.assertEqual((s.rebate_previsto, s.soglia_successiva, s.mancante), (Decimal("30587.52"), None, None))
        s = stato("Mid Ocean + Italian Distr.", "1447548.12")                    # premio fisso: il più alto, non la somma
        self.assertEqual((s.rebate_previsto, s.soglia_successiva), (Decimal("9500.00"), None))
        # previsione scritta a mano: rebate e soglia si ricalcolano su quella
        acc = AccordoRebate.objects.get(nome="Stricker")
        s = calcola_stato(acc, list(acc.scaglioni.all()), [self.pf], Decimal("0"), oggi, 80,
                          fatturato_manuale=Decimal("223010.71"), previsione_manuale=Decimal("260000"))
        self.assertEqual((s.rebate_previsto, s.soglia_successiva, s.mancante),
                         (Decimal("13000.00"), Decimal("350000"), Decimal("126989.29")))

    def test_fatturato_e_avvisi(self):
        from anagrafiche.models import AccordoRebate
        from anagrafiche.rebate import fatturato_rebate, stato_accordo
        self._importa()
        # Anda: 90.000 di merce + trasporto (escluso) - nota di credito 5.000 = 85.000
        self._fattura(self.anda, [("Portachiavi", 60000), ("Stampa tampografica", 30000), ("Spese di trasporto", 800)])
        self._fattura(self.anda, [("Reso merce", 5000)], tipo="TD04")
        self._fattura(self.anda, [("Merce anno prima", 99999)], data=date(2025, 12, 1))
        self.assertEqual(fatturato_rebate([self.anda], 2026), Decimal("85000.00"))
        anda = AccordoRebate.objects.get(nome="Anda Present")
        s = stato_accordo(anda, oggi=date(2026, 12, 9), vicino_da=80)
        self.assertEqual(s.fatturato, Decimal("85000.00"))
        self.assertEqual(s.previsione, Decimal("90451.90"))                     # 85.000 × 365 / 343
        self.assertEqual(s.rebate_previsto, Decimal("904.52"))                  # 1% della previsione
        self.assertEqual(s.soglia_successiva, Decimal("100000"))
        self.assertEqual(s.mancante, Decimal("15000.00"))
        self.assertEqual(s.rebate_soglia_successiva, Decimal("2000.00"))        # 2% di 100.000
        self.assertTrue(s.vicino)                                               # 85% della soglia
        self.assertEqual(s.messaggio, "Mancano 15.000 € per sbloccare il premio 2% con Anda Present")
        # i valori scritti a mano valgono solo per il loro anno
        anda.fatturato_manuale, anda.anno_manuale = Decimal("150000"), 2025
        anda.save()
        self.assertEqual(stato_accordo(anda, oggi=date(2026, 12, 9)).fatturato, Decimal("85000.00"))
        anda.anno_manuale = 2026
        anda.save()
        self.assertEqual(stato_accordo(anda, oggi=date(2026, 12, 9)).fatturato, Decimal("150000"))
        anda.fatturato_manuale = None
        anda.save()
        # Cruscotto e pagina Rebate
        oggi = date.today()
        self._fattura(self.anda, [("Penne", 85000)], data=oggi)
        r = self.client.get(reverse("web:cruscotto"))
        self.assertContains(r, "Rebate vicini")
        self.assertContains(r, "con Anda Present")
        r = self.client.get(reverse("web:rebate"))
        self.assertContains(r, "Totale rebate previsto")
        self.assertContains(r, "Vicini alla soglia successiva")
        self.assertContains(r, "Anda Present")
        self.assertNotContains(r, "2026")                                        # niente anno nel nome
        # gli operatori non vedono rebate e avvisi
        op = User.objects.create_user("op", "o@p.it", "x")
        self.client.force_login(op)
        self.assertEqual(self.client.get(reverse("web:rebate")).status_code, 403)
        self.assertEqual(self.client.get(reverse("web:trasporti")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("web:cruscotto")), "Rebate vicini")

    def test_pagina_fornitore_modifica_e_calcolo(self):
        from anagrafiche.models import AccordoRebate
        r = self.client.post(reverse("web:importa_rebate"), {"file": ContentFile(
            _xlsx([("FORNITORE", "SOGLIA FATTURATO", "PREMIO", "APPLICAZIONE"), ("Silan", "Da 0 €", "2%", "Sul totale")]),
            name="rebate_2026.xlsx")})
        self.assertContains(r, "Fornitori nuovi nei rebate")
        acc = AccordoRebate.objects.get(nome="Silan")
        self.assertEqual(list(acc.fornitori.all()), [self.silan])
        for url in (reverse("web:rebate"), reverse("web:rebate_fornitore", args=[acc.pk]), reverse("web:rebate_nuovo"),
                    reverse("web:importa_rebate"), reverse("web:trasporti")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.get(reverse("web:rebate_fornitore", args=[acc.pk]))
        for testo in ("Soglia fatturato", "Premio", "Applicazione", "Previsione", "Fatturato YTD",
                      "Previsione fatturato al 31/12", "Rebate previsto", "Soglia successiva",
                      "Rebate raggiunta la soglia successiva", "Fatturato per raggiungere la soglia successiva"):
            self.assertContains(r, testo)
        dati = {"pk": acc.pk, "nome": "Silan", "fornitore": [self.silan.pk],
                "riga_da": ["0", "200.000", "400.000"], "riga_a": ["", "", ""], "riga_premio": ["2", "4", "5"],
                "riga_applicazione": ["totale", "totale", "totale"],
                "fatturato_manuale": "131.804,94", "previsione_manuale": "", "note": "da rinegoziare"}
        # calcolo al volo (senza salvare)
        j = self.client.post(reverse("web:rebate_calcola"), dati).json()
        self.assertEqual(j["errori"], [])
        self.assertEqual(j["soglia_successiva"], "200.000,00 €")
        self.assertEqual(j["mancante"], "68.195,06 €")
        self.assertEqual(AccordoRebate.objects.get(pk=acc.pk).scaglioni.count(), 1)   # non ancora salvato
        self.assertIn("non è un numero", self.client.post(reverse("web:rebate_calcola"), {**dati, "riga_premio": ["x", "4", "5"]}).json()["errori"][0])
        # salvataggio
        r = self.client.post(reverse("web:rebate_fornitore", args=[acc.pk]), dati)
        self.assertRedirects(r, reverse("web:rebate_fornitore", args=[acc.pk]))
        acc.refresh_from_db()
        self.assertEqual([s.soglia for s in acc.scaglioni.all()], [Decimal("0"), Decimal("200000"), Decimal("400000")])
        self.assertEqual((acc.fatturato_manuale, acc.anno_manuale, acc.note), (Decimal("131804.94"), date.today().year, "da rinegoziare"))
        # nuovo rebate con un fornitore che non c'è: viene registrato
        r = self.client.post(reverse("web:rebate_nuovo"), {"nome": "Fornitore Mai Visto", "riga_da": ["0"], "riga_a": [""],
                                                         "riga_premio": ["1,5"], "riga_applicazione": ["totale"]})
        nuovo = AccordoRebate.objects.get(nome="Fornitore Mai Visto")
        self.assertRedirects(r, reverse("web:rebate_fornitore", args=[nuovo.pk]))
        self.assertEqual(nuovo.fornitori.get().denominazione, "Fornitore Mai Visto")
        self.assertEqual(nuovo.scaglioni.get().percentuale, Decimal("1.5"))
        # la scheda del fornitore mostra i trasporti e il rebate
        r = self.client.get(reverse("web:scheda_modifica", args=["fornitori", self.silan.pk]))
        self.assertContains(r, "Trasporti")
        self.assertContains(r, "rebate previsto")
        self.client.post(reverse("web:rebate_elimina", args=[nuovo.pk]))
        self.assertFalse(AccordoRebate.objects.filter(pk=nuovo.pk).exists())

    def test_scritto_a_mano_poi_le_fatture_si_sommano(self):
        from anagrafiche.models import AccordoRebate, ScaglioneRebate
        from anagrafiche.rebate import stati, stato_accordo
        oggi = date.today()
        acc = AccordoRebate.objects.create(nome="Silan")
        acc.fornitori.add(self.silan)
        ScaglioneRebate.objects.create(accordo=acc, soglia=Decimal("0"), percentuale=Decimal("2"))
        self._fattura(self.silan, [("Penne", Decimal("1000"))], data=oggi)            # registrata PRIMA
        dati = {"pk": acc.pk, "nome": "Silan", "fornitore": [self.silan.pk], "riga_da": ["0"], "riga_a": [""],
                "riga_premio": ["2"], "riga_applicazione": ["totale"],
                "fatturato_manuale": "100.000", "previsione_manuale": "120.000", "note": ""}
        self.client.post(reverse("web:rebate_fornitore", args=[acc.pk]), dati)
        acc.refresh_from_db()
        s = stato_accordo(acc, oggi)
        self.assertEqual((s.fatturato, s.previsione, s.rebate_previsto),
                         (Decimal("100000"), Decimal("120000"), Decimal("2400.00")))  # la fattura di prima non conta
        # fatture registrate DOPO: si sommano al valore scritto a mano (le note di credito tolgono)
        self._fattura(self.silan, [("Shopper", Decimal("5000")), ("Spese di trasporto", Decimal("80"))], data=oggi)
        self._fattura(self.silan, [("Reso", Decimal("500"))], data=oggi, tipo="TD04")
        s = stato_accordo(acc, oggi)
        self.assertEqual((s.aggiunta_fatturato, s.fatturato, s.previsione, s.rebate_previsto),
                         (Decimal("4500.00"), Decimal("104500.00"), Decimal("124500.00"), Decimal("2490.00")))
        self.assertEqual(next(x for x in stati(oggi) if x.accordo == acc).rebate_previsto, Decimal("2490.00"))
        r = self.client.get(reverse("web:rebate_fornitore", args=[acc.pk]))
        self.assertContains(r, "4.500,00 € di fatture registrate dopo")
        # risalvare senza cambiare i numeri non azzera le fatture sommate
        self.client.post(reverse("web:rebate_fornitore", args=[acc.pk]), {**dati, "note": "ok"})
        self.assertEqual(stato_accordo(AccordoRebate.objects.get(pk=acc.pk), oggi).fatturato, Decimal("104500.00"))
        # scrivere un numero nuovo: è la nuova base, si riparte da lì
        self.client.post(reverse("web:rebate_fornitore", args=[acc.pk]), {**dati, "fatturato_manuale": "110.000"})
        s = stato_accordo(AccordoRebate.objects.get(pk=acc.pk), oggi)
        self.assertEqual((s.fatturato, s.previsione), (Decimal("110000"), Decimal("124500.00")))
        j = self.client.post(reverse("web:rebate_calcola"), {**dati, "fatturato_manuale": "110.000"}).json()
        self.assertEqual(j["previsione"], "124.500,00 €")


class CondizioniFornitoriTest(TestCase):
    def test_importa_trasporti(self):
        from anagrafiche.rebate import importa_condizioni
        anda = Fornitore.objects.create(denominazione="ANDA Present Kft.")
        mid = Fornitore.objects.create(denominazione="MID OCEAN BRANDS B.V")
        dati = _xlsx([
            ("Fornitore", "Costo trasporto 1", "Costo trasporto 2", "Porto Franco", "Note", "Note LEO"),
            ("ANDA PRESENT LTD.", "9,00 € fino a 2 kg", "15,00 € oltre 2 kg", 150, "controllate fatture", "ho contrattato 7,90", "Nota Credito?"),
            ("MID OCEAN BRANDS B.V", 10.9, None, "No", None, "rinegoziato a 7,90"),
            ("ZANGANI", 14, 40, None, "da preventivare", None),
        ])
        esito = importa_condizioni("Trasporti Acquisti.xlsx", dati, crea_mancanti=False)
        self.assertEqual((esito["aggiornati"], esito["non_trovati"]), (2, ["ZANGANI"]))
        anda.refresh_from_db()
        mid.refresh_from_db()
        self.assertEqual(anda.trasporto_costo, "9,00 € fino a 2 kg")
        self.assertEqual(anda.porto_franco, Decimal("150"))
        self.assertEqual(anda.condizioni_note, "controllate fatture")
        self.assertEqual(anda.condizioni_trattativa, "ho contrattato 7,90\nNota Credito?")
        self.assertEqual(mid.trasporto_costo, "10,90 €")
        self.assertIsNone(mid.porto_franco)
        self.assertIn("Nessun porto franco", mid.condizioni_note)
        esito = importa_condizioni("Trasporti Acquisti.xlsx", dati)                  # i fornitori nuovi si registrano
        self.assertEqual(esito["creati"], 1)
        self.assertEqual(Fornitore.objects.get(denominazione="ZANGANI").trasporto_costo_2, "40,00 €")

    def test_pagina_regole_trasporti(self):
        admin = User.objects.create_superuser("capo", "c@a.it", "x")
        self.client.force_login(admin)
        anda = Fornitore.objects.create(denominazione="ANDA Present Kft.", trasporto_costo="9,00 €", porto_franco=150)
        Fornitore.objects.create(denominazione="Senza regole Srl")
        r = self.client.get(reverse("web:trasporti"))
        for testo in ("Fornitore", "Costo trasporto 1", "Costo trasporto 2", "Porto franco", "Note Leo", "ANDA Present Kft."):
            self.assertContains(r, testo)
        self.assertNotContains(r, ">Senza regole Srl</a>")                        # solo tra i suggerimenti
        r = self.client.post(reverse("web:trasporti"), {
            "azione": "salva", "pk": [anda.pk], f"costo1_{anda.pk}": "7,90 €", f"costo2_{anda.pk}": "15 € oltre 2 kg",
            f"porto_{anda.pk}": "1.000", f"note_{anda.pk}": "ok", f"noteleo_{anda.pk}": "rinegoziato",
            "nuovo_nome": ["Corriere Nuovo Spa"], "nuovo_costo1": ["12"], "nuovo_costo2": [""], "nuovo_porto": ["No"],
            "nuovo_note": [""], "nuovo_noteleo": ["da sentire"]})
        self.assertRedirects(r, reverse("web:trasporti"))
        anda.refresh_from_db()
        self.assertEqual((anda.trasporto_costo, anda.trasporto_costo_2, anda.porto_franco, anda.condizioni_note,
                          anda.condizioni_trattativa), ("7,90 €", "15 € oltre 2 kg", Decimal("1000"), "ok", "rinegoziato"))
        nuovo = Fornitore.objects.get(denominazione="Corriere Nuovo Spa")
        self.assertEqual((nuovo.trasporto_costo, nuovo.porto_franco, nuovo.condizioni_trattativa), ("12", None, "da sentire"))
        self.assertTrue(nuovo.note.startswith("Creato automaticamente"))
        # la stessa regola si vede nella scheda del fornitore
        self.assertContains(self.client.get(reverse("web:scheda_modifica", args=["fornitori", anda.pk])), "7,90 €")
        # esporta Excel con le colonne del file
        import io
        import openpyxl
        r = self.client.get(reverse("web:trasporti_excel"))
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        righe = list(ws.iter_rows(values_only=True))
        self.assertEqual(righe[0], ("Fornitore", "Costo trasporto 1", "Costo trasporto 2", "Porto Franco", "Note", "Note LEO"))
        self.assertIn(("ANDA Present Kft.", "7,90 €", "15 € oltre 2 kg", 1000, "ok", "rinegoziato"), righe)
        self.assertIn(("Corriere Nuovo Spa", "12", None, "No", None, "da sentire"), righe)
        # togliere le regole: il fornitore resta
        self.client.post(reverse("web:trasporti"), {"azione": "salva", "pk": [nuovo.pk], f"togli_{nuovo.pk}": "1"})
        nuovo.refresh_from_db()
        self.assertEqual((nuovo.trasporto_costo, nuovo.condizioni_trattativa), ("", ""))


class MarginiModiTest(BaseDati):
    def test_iva_e_trasporti(self):
        """Calcolo totale, senza IVA, senza trasporti, senza trasporti e IVA: per ricavi e costi."""
        admin = User.objects.create_superuser("capo", "c@a.it", "x")
        self.client.force_login(admin)
        oggi = date.today()
        commessa = OrdineCliente.objects.create(numero="M1", cliente=self.cliente, data=oggi)
        v = Fattura.objects.create(direzione="attiva", cliente=self.cliente, data=oggi, commessa=commessa)
        RigaFattura.objects.create(fattura=v, descrizione="Portachiavi", quantita=1, prezzo_unitario=1000, imponibile=1000,
                                   aliquota_iva=22, categoria=self.cat)
        RigaFattura.objects.create(fattura=v, descrizione="Spese di spedizione", quantita=1, prezzo_unitario=100,
                                   imponibile=100, aliquota_iva=22, categoria=self.cat)
        c = Fattura.objects.create(direzione="passiva", fornitore=self.anda, data=oggi, commessa=commessa)
        RigaFattura.objects.create(fattura=c, descrizione="Portachiavi", quantita=1, prezzo_unitario=600, imponibile=600,
                                   aliquota_iva=22, categoria=self.cat)
        RigaFattura.objects.create(fattura=c, descrizione="Trasporto corriere", quantita=1, prezzo_unitario=50,
                                   imponibile=50, aliquota_iva=22, categoria=self.cat)
        attesi = {"senza_iva": ("1100.00", "650.00"), "totale": ("1342.00", "793.00"),
                  "senza_trasporti": ("1220.00", "732.00"), "senza_trasporti_iva": ("1000.00", "600.00")}
        for modo, (ricavi, costi) in attesi.items():
            _, t = calcola_margini(oggi, oggi, gruppo="categoria", criterio="vendite", modo=modo)
            self.assertEqual((t.ricavi, t.costi), (Decimal(ricavi), Decimal(costi)), modo)
            r = self.client.get(reverse("web:margini"), {"vista": "giorno", "giorno": oggi.isoformat(), "modo": modo})
            self.assertEqual((r.context["totale"].ricavi, r.context["totale"].costi), (Decimal(ricavi), Decimal(costi)))
        r = self.client.get(reverse("web:margini"))
        self.assertNotContains(r, "Una riga per")
        self.assertNotContains(r, "Dividi il periodo")
        for testo in ("Quali costi contare", "Calcolo totale", "Senza IVA", "Senza trasporti e senza IVA"):
            self.assertContains(r, testo)
