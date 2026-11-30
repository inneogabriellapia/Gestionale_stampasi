"""Importazione del catalogo prodotti da Excel (.xlsx) o CSV.

Colonne riconosciute (l'ordine non conta, basta l'intestazione):
  codice · nome (o descrizione) · categoria · prezzo di vendita · costo · unità di misura · IVA · parole chiave
Il prefisso "COD." nei codici viene tolto da solo. I prodotti già presenti (stesso codice) vengono aggiornati.
"""
import csv
import io
from decimal import Decimal, InvalidOperation

from django.db import transaction

from .categorie import CATEGORIE, categoria_da_testo, categoria_oggetto
from .models import Prodotto, pulisci_codice

COLONNE = {
    "codice": ["codice", "cod", "sku", "articolo", "code", "item"],
    "nome": ["nome", "descrizione", "prodotto", "description", "name", "denominazione"],
    "categoria": ["categoria", "category", "famiglia"],
    "prezzo_vendita": ["prezzo", "listino", "vendita", "price"],
    "costo_standard": ["costo", "acquisto", "cost"],
    "unita_misura": ["um", "u.m", "unità", "unita", "unit"],
    "aliquota_iva": ["iva", "aliquota", "vat"],
    "parole_chiave": ["parole", "alias", "sinonimi", "keywords", "altri nomi"],
}
MODELLO_CSV = ("codice;nome;categoria;prezzo vendita;costo;um;iva;parole chiave\n"
               "SHC099;Borsa shopping cotone naturale 130 g/m2 - 38X42 cm;Shopper;2,10;1,20;pz;22;cotton bag, tote bag\n"
               "TSH150W;T-shirt cotone bianca 150 g/m2;Abbigliamento;3,50;2,10;pz;22;\n")


def _colonna(intestazione):
    h = (intestazione or "").strip().lower()
    for campo, nomi in COLONNE.items():
        if any(h == n or h.startswith(n + " ") or h.startswith(n) and len(n) >= 4 for n in nomi):
            return campo
    return None


def _righe(nome_file, dati):
    if nome_file.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(dati), read_only=True, data_only=True)
        foglio = wb.active
        for riga in foglio.iter_rows(values_only=True):
            yield ["" if v is None else str(v) for v in riga]
        wb.close()
        return
    testo = None
    for codifica in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            testo = dati.decode(codifica)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialetto = csv.Sniffer().sniff(testo[:4000], delimiters=";,\t")
    except csv.Error:
        class dialetto(csv.excel):
            delimiter = ";"
    yield from csv.reader(io.StringIO(testo), dialetto)


def _decimale(v):
    t = str(v or "").strip().replace("€", "").replace("%", "").replace(" ", "")
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def importa_catalogo(nome_file, dati):
    righe = _righe(nome_file, dati)
    try:
        intestazione = next(righe)
    except StopIteration:
        return {"creati": 0, "aggiornati": 0, "errori": ["Il file è vuoto"]}
    mappa = {i: _colonna(h) for i, h in enumerate(intestazione)}
    if "codice" not in mappa.values() or "nome" not in mappa.values():
        return {"creati": 0, "aggiornati": 0,
                "errori": ["Servono almeno le colonne 'codice' e 'nome' (o 'descrizione') nella prima riga"]}
    creati = aggiornati = 0
    errori = []
    with transaction.atomic():
        for n, riga in enumerate(righe, start=2):
            valori = {mappa[i]: v.strip() for i, v in enumerate(riga) if i in mappa and mappa[i]}
            codice = pulisci_codice(valori.get("codice"))
            nome = valori.get("nome", "")
            if not codice and not nome:
                continue
            if not codice or not nome:
                errori.append(f"Riga {n}: manca il codice o il nome")
                continue
            cat_testo = valori.get("categoria", "")
            cat_nome = next((c for c in CATEGORIE if c.lower() == cat_testo.lower()), None) \
                or categoria_da_testo(cat_testo) or categoria_da_testo(nome) or "Gadget"
            campi = {"descrizione": nome[:300], "categoria": categoria_oggetto(cat_nome), "tipo": "merce"}
            for campo in ("prezzo_vendita", "costo_standard", "aliquota_iva"):
                d = _decimale(valori.get(campo))
                if d is not None:
                    campi[campo] = d
            if valori.get("unita_misura"):
                campi["unita_misura"] = valori["unita_misura"][:10]
            if valori.get("parole_chiave"):
                campi["parole_chiave"] = valori["parole_chiave"][:300]
            _, nuovo = Prodotto.objects.update_or_create(codice=codice, defaults=campi)
            creati += nuovo
            aggiornati += not nuovo
    return {"creati": creati, "aggiornati": aggiornati, "errori": errori[:50]}
