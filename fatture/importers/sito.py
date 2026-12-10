"""
Importazione delle vendite del negozio online (esportazione XML "fatture_AAAA.xml" e "note_credito_AAAA.xml").

Per ogni documento:
- fattura emessa (o nota di credito, TD04) con imponibile = <SubTotal> e totale = <GrandTotal>;
- cliente riconosciuto dal codice del sito (<IdCliente>), creato se nuovo;
- commessa = numero d'ordine del sito (<OrderCode>): è lo stesso numero che compare sui documenti dei fornitori,
  quindi ricavi e costi della stessa commessa si incontrano nel margine;
- righe con il codice e il nome del prodotto; i prodotti che non esistono vengono creati nel catalogo con la
  categoria riconosciuta dal nome (Abbigliamento, Calendari, Gadget, Shopper);
- coupon (SCON), spedizione (SPE), contrassegno (CON) e acconti (ACC) sono righe accessorie: nel margine per
  prodotto vengono ripartite sugli articoli della stessa fattura. Se la somma delle righe non torna con il
  SubTotal (acconti già fatturati, arrotondamenti) si aggiunge una riga di rettifica, così l'imponibile della
  fattura è sempre quello del documento.

Le fatture del sito sono già incassate: vengono registrate come saldate.
Il file può essere molto grande (100 MB, 30.000 fatture): si legge a pezzi e si salva a blocchi.
"""
import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.db import transaction

log = logging.getLogger("stampasi")
SEZIONALE_FATTURE = "SITO"
SEZIONALE_NOTE = "SITONC"
BLOCCO = 1000
CENT = Decimal("0.01")
# codici del sito che non sono articoli: (nome, tipo prodotto)
CODICI_SPECIALI = {
    "SCON": ("Coupon sconto", "servizio"),
    "SPE": ("Spese di spedizione", "trasporto"),
    "CON": ("Diritti di contrassegno", "servizio"),
    "ACC": ("Acconto / rettifica", "servizio"),
    "NC": ("Nota di credito", "servizio"),
}


def _dec(testo, default="0"):
    try:
        return Decimal((testo or default).strip().replace(",", "."))
    except InvalidOperation:
        return Decimal(default)


def _testo(el, tag):
    return html.unescape(html.unescape((el.findtext(tag) or "").strip()))


def _data(testo):
    """Date del sito in tutti i formati visti: 2026-11-24, 2026-11-24 10:30:00, 24/11/2026, 24-11-2026, 24.11.2026."""
    t = (testo or "").strip()
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", t)
    if m:
        a, me, g = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", t)
        if not m:
            return None
        g, me, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return datetime(a, me, g).date()
    except ValueError:
        return None


def leggi(origine):
    """Genera un dizionario per ogni documento del file (percorso o file aperto), senza caricarlo tutto in memoria."""
    for _, el in ET.iterparse(origine, events=("end",)):
        if el.tag != "invoice":
            continue
        fatturazione = el.find("billing_address")
        b = (lambda t: _testo(fatturazione, t)) if fatturazione is not None else (lambda t: "")
        righe = []
        for a in el.iter("article"):
            sconto_perc = _dec(a.findtext("ProductDiscountPerc"))
            sconto = _dec(a.findtext("ProductDiscount"))
            qta, prezzo = _dec(a.findtext("ProductQta"), "1"), _dec(a.findtext("ProductPrice"))
            valore = qta * prezzo
            if sconto_perc:
                valore = valore * (1 - sconto_perc / 100)
            elif sconto:
                valore -= sconto
            righe.append({
                "codice": _testo(a, "ProductCode")[:60], "nome": _testo(a, "ProductName")[:300],
                "qta": qta, "prezzo": prezzo, "sconto_perc": sconto_perc, "imponibile": valore.quantize(Decimal("0.0001")),
                "iva": _dec(a.findtext("ProductVat") or a.findtext("CodVat"), "22"),
                "nota": _testo(a, "ProductComment")[:200],
            })
        nome = " ".join(x for x in (b("billing_firstname") or _testo(el, "CustomersName"),
                                     b("billing_lastname") or _testo(el, "CustomersLastName")) if x).strip()
        yield {
            "ordine": _testo(el, "OrderCode"), "id_cliente": _testo(el, "IdCliente"),
            "numero": _testo(el, "DocNumber"), "sezionale": _testo(el, "DocSez"),
            "data": _data(el.findtext("DocDate")) or _data(el.findtext("InvoiceDate")) or _data(el.findtext("date"))
            or _data(el.findtext("date_purchased")),
            "data_ordine": _data(el.findtext("date_purchased")),
            "imponibile": _dec(el.findtext("SubTotal")).quantize(CENT),
            "totale": _dec(el.findtext("GrandTotal")).quantize(CENT),
            "pagamento": _testo(el, "PaymentMethod")[:60],
            "cliente": {
                "denominazione": (b("billing_company") or nome or _testo(el, "CustomerEmail") or "Cliente del sito")[:200],
                "partita_iva": re.sub(r"[^0-9A-Za-z]", "", b("billing_vat"))[:30],
                "codice_fiscale": b("billing_cf")[:20].upper(),
                "indirizzo": b("billing_street_address")[:200], "comune": b("billing_city")[:100],
                "provincia": b("billing_province")[:2].upper(), "cap": b("billing_postcode")[:10],
                "nazione": (b("billing_state") or "IT")[:2].upper(),
                "email": (b("billing_email") or _testo(el, "CustomerEmail"))[:254],
                "telefono": b("billing_phone")[:30], "pec": b("billing_pec")[:254],
                "codice_destinatario": (b("billing_sdi") or "0000000")[:7],
            },
            "righe": righe,
        }
        el.clear()


def _pulisci_piva(piva, nazione):
    piva = piva.upper()
    if len(piva) > 2 and piva[:2].isalpha():
        return piva[2:]
    return piva


class Importatore:
    """Importa uno o più file del sito; anni = insieme di anni da tenere (vuoto = tutti)."""

    def __init__(self, anni=None, avanzamento=None, controllo=None):
        """controllo(documenti_letti): chiamato a ogni documento letto (percentuale; può interrompere)."""
        from prodotti.models import Prodotto
        from anagrafiche.models import Cliente
        from ordini.models import OrdineCliente

        self.anni = set(anni or [])
        self.avanzamento = avanzamento
        self.controllo = controllo
        self.conteggi = {"documenti_letti": 0, "fatture": 0, "note_credito": 0, "gia_presenti": 0, "altri_anni": 0,
                         "clienti_nuovi": 0, "prodotti_nuovi": 0, "commesse_nuove": 0, "imponibile": Decimal("0")}
        self.messaggi = []
        self.clienti = {c.codice_sito: c for c in Cliente.objects.exclude(codice_sito="")}
        self.clienti_piva = {c.partita_iva: c for c in Cliente.objects.exclude(partita_iva="")}
        self.prodotti = {p.codice.upper(): p for p in Prodotto.objects.all()}   # codici già "puliti" dal modello
        self.commesse = dict(OrdineCliente.objects.values_list("numero", "pk"))
        self.categorie = {}

    # ------------------------------------------------------------ anagrafiche

    def _categoria(self, nome_prodotto):
        from prodotti.categorie import categoria_da_testo, categoria_oggetto
        nome = categoria_da_testo(nome_prodotto) or "Gadget"
        if nome not in self.categorie:
            self.categorie[nome] = categoria_oggetto(nome)
        return self.categorie[nome]

    def _prodotto(self, riga):
        from prodotti.models import Prodotto
        from prodotti.models import pulisci_codice
        codice = riga["codice"] or "SENZA-CODICE"
        # stessa pulizia del modello ("Roll Up" e "ROLLUP" sono lo stesso codice): niente doppioni
        chiave = pulisci_codice(codice) or "SENZA-CODICE"
        p = self.prodotti.get(chiave)
        if p is None:
            p = Prodotto.objects.filter(codice=chiave).first()
            if p is not None:
                self.prodotti[chiave] = p
        if p is None:
            speciale = CODICI_SPECIALI.get(chiave)
            if speciale:
                p = Prodotto.objects.create(codice=codice, descrizione=speciale[0], tipo=speciale[1], categoria=None)
            else:
                p = Prodotto.objects.create(codice=codice, descrizione=riga["nome"] or codice,
                                            categoria=self._categoria(riga["nome"]), prezzo_vendita=riga["prezzo"])
            self.prodotti[chiave] = p
            self.conteggi["prodotti_nuovi"] += 1
        return p

    def _cliente(self, doc):
        from anagrafiche.models import Cliente
        dati = doc["cliente"]
        c = self.clienti.get(doc["id_cliente"]) if doc["id_cliente"] else None
        piva = _pulisci_piva(dati["partita_iva"], dati["nazione"])
        if c is None and piva:
            c = self.clienti_piva.get(piva)
            if c is not None and doc["id_cliente"] and not c.codice_sito:
                c.codice_sito = doc["id_cliente"][:20]
                c.save(update_fields=["codice_sito"])
        if c is None:
            c = Cliente.objects.create(**{**dati, "partita_iva": piva, "codice_sito": doc["id_cliente"][:20],
                                          "giorni_pagamento": 0})
            self.conteggi["clienti_nuovi"] += 1
        if doc["id_cliente"]:
            self.clienti[doc["id_cliente"]] = c
        if piva:
            self.clienti_piva[piva] = c
        return c

    def _commesse(self, docs):
        """Crea in blocco le commesse (numero d'ordine del sito) che non esistono."""
        from ordini.models import OrdineCliente
        nuove = {}
        for d, cliente in docs:
            n = d["ordine"][:30]
            if n and n not in self.commesse and n not in nuove:
                nuove[n] = OrdineCliente(numero=n, cliente=cliente, data=d["data_ordine"] or d["data"],
                                         stato="fatturato", descrizione="Ordine del negozio online")
        if nuove:
            OrdineCliente.objects.bulk_create(nuove.values(), ignore_conflicts=True)
            self.commesse.update(OrdineCliente.objects.filter(numero__in=list(nuove)).values_list("numero", "pk"))
            self.conteggi["commesse_nuove"] += len(nuove)

    # ------------------------------------------------------------ documenti

    def importa(self, origine, nota_credito=False):
        blocco = []
        for doc in leggi(origine):
            self.conteggi["documenti_letti"] += 1
            if self.controllo:
                self.controllo(self.conteggi["documenti_letti"])
            if doc["data"] is None:
                self.messaggi.append(f"Documento {doc['numero']} senza data: saltato")
                self.conteggi["senza_data"] = self.conteggi.get("senza_data", 0) + 1
                continue
            self.conteggi["anni_letti"] = sorted(set(self.conteggi.get("anni_letti", [])) | {doc["data"].year})
            if self.anni and doc["data"].year not in self.anni:
                self.conteggi["altri_anni"] += 1
                continue
            blocco.append(doc)
            if len(blocco) >= BLOCCO:
                self._salva(blocco, nota_credito)
                blocco = []
        if blocco:
            self._salva(blocco, nota_credito)

    @transaction.atomic
    def _salva(self, docs, nota_credito):
        from fatture.models import Fattura, Numeratore, RigaFattura

        sezionale = SEZIONALE_NOTE if nota_credito else SEZIONALE_FATTURE
        anni = {d["data"].year for d in docs}
        esistenti = set(Fattura.objects.filter(direzione="attiva", sezionale=sezionale, anno__in=anni)
                        .values_list("anno", "numero_progressivo"))
        nuovi = []
        for d in docs:
            try:
                progressivo = int(re.sub(r"\D", "", d["numero"]) or 0)
            except ValueError:
                progressivo = 0
            if not progressivo:
                self.messaggi.append(f"Documento del {d['data']:%d/%m/%Y} senza numero: saltato")
                continue
            if (d["data"].year, progressivo) in esistenti:
                self.conteggi["gia_presenti"] += 1
                continue
            esistenti.add((d["data"].year, progressivo))
            nuovi.append((d, progressivo, self._cliente(d)))
        if not nuovi:
            return
        self._commesse([(d, c) for d, _, c in nuovi])

        fatture = []
        for d, progressivo, cliente in nuovi:
            imposta = (d["totale"] - d["imponibile"]).quantize(CENT)
            fatture.append(Fattura(
                direzione="attiva", tipo_documento="TD04" if nota_credito else "TD01", cliente=cliente,
                anno=d["data"].year, sezionale=sezionale, numero_progressivo=progressivo,
                numero=f"{progressivo}/{'NC' if nota_credito else 'W'}/{d['data'].year}", data=d["data"],
                commessa_id=self.commesse.get(d["ordine"][:30]), riferimento_esterno=f"Ordine sito {d['ordine']}"[:200],
                imponibile=d["imponibile"], imposta=imposta, totale=d["totale"],
                data_scadenza=d["data"], stato_pagamento="pagata", importo_pagato=d["totale"], data_pagamento=d["data"],
                modalita_pagamento="MP08" if "carta" in d["pagamento"].lower() else "MP05",
                fonte="sito", dati_estratti={"pagamento": d["pagamento"], "ordine_sito": d["ordine"]},
            ))
        Fattura.objects.bulk_create(fatture, batch_size=500)
        # su alcuni database bulk_create non restituisce gli id: li si rilegge
        if any(f.pk is None for f in fatture):
            ids = dict(Fattura.objects.filter(direzione="attiva", sezionale=sezionale,
                                              anno__in=anni).values_list("numero", "pk"))
            for f in fatture:
                f.pk = ids.get(f.numero)

        righe = []
        for f, (d, _, _) in zip(fatture, nuovi):
            commessa_id = f.commessa_id
            somma, n = Decimal("0"), 0
            for r in d["righe"]:
                if r["codice"].upper() == "ACC":
                    continue      # l'acconto si ricalcola sotto come differenza con il SubTotal
                p = self._prodotto(r)
                n += 1
                somma += r["imponibile"]
                righe.append(RigaFattura(
                    fattura_id=f.pk, numero_riga=n, codice_articolo=r["codice"][:80],
                    descrizione=(r["nome"] + (f" – {r['nota']}" if r["nota"] else ""))[:500],
                    quantita=r["qta"], prezzo_unitario=r["prezzo"], sconto_percentuale=r["sconto_perc"],
                    imponibile=r["imponibile"], aliquota_iva=r["iva"], natura="" if r["iva"] else "N3.1",
                    prodotto=p, categoria_id=p.categoria_id, stato_match="confermato", commessa_id=commessa_id,
                    accessoria=p.tipo != "merce"))
            rettifica = (d["imponibile"] - somma).quantize(Decimal("0.0001"))
            if abs(rettifica) >= CENT or any(r["codice"].upper() == "ACC" for r in d["righe"]):
                p = self._prodotto({"codice": "ACC", "nome": "", "prezzo": Decimal("0")})
                righe.append(RigaFattura(
                    fattura_id=f.pk, numero_riga=n + 1, codice_articolo="ACC",
                    descrizione="Acconto / rettifica (differenza con l'imponibile del documento)",
                    quantita=1, prezzo_unitario=rettifica, imponibile=rettifica, aliquota_iva=22,
                    prodotto=p, stato_match="confermato", commessa_id=commessa_id, accessoria=True))
            self.conteggi["note_credito" if nota_credito else "fatture"] += 1
            self.conteggi["imponibile"] += d["imponibile"] * (-1 if nota_credito else 1)
        RigaFattura.objects.bulk_create(righe, batch_size=2000)

        # il contatore della numerazione non deve restare indietro
        for anno in anni:
            massimo = max((p for d, p, _ in nuovi if d["data"].year == anno), default=0)
            num, _ = Numeratore.objects.get_or_create(registro="VEN", sezionale=sezionale, anno=anno)
            if num.ultimo < massimo:
                num.ultimo = massimo
                num.save(update_fields=["ultimo"])
        if self.avanzamento:
            self.avanzamento(self.conteggi)


def e_nota_credito(nome_file):
    return bool(re.search(r"note?[_\- ]?(?:di[_\- ]?)?credito|credit", nome_file, re.I))


def anno_dal_nome(nome_file):
    m = re.search(r"(20\d{2})", nome_file)
    return int(m.group(1)) if m else None
