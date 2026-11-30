"""Dati iniziali: fornitori già noti, categorie e regole di matching di base."""

FORNITORI = {
    "anda": dict(
        denominazione="ANDA Present Kft.", partita_iva="12084230", nazione="HU",
        indirizzo="Könyves Kálmán krt. 48-52", cap="1087", comune="Budapest",
        email="info@andapresent.hu", giorni_pagamento=60, parser_pdf="anda",
        alias_riconoscimento="Anda Present, ANDA", nostro_codice_cliente="CU024566",
        timbro_x_mm=112, timbro_y_mm=72,
    ),
    "amgs": dict(
        denominazione="AMGS Group Sp. z o.o.", partita_iva="5833278093", nazione="PL",
        indirizzo="Aleja gen. Józefa Hallera 134/223", cap="80-416", comune="Gdańsk",
        email="marek@amgsgroup.com", giorni_pagamento=14, parser_pdf="amgs",
        alias_riconoscimento="AMGS", timbro_x_mm=20, timbro_y_mm=40,
    ),
}

# Servizi: senza categoria, nei margini vengono ripartiti sugli articoli della stessa commessa
# (codice, descrizione, tipo, categoria)
PRODOTTI_SERVIZIO = [
    ("AVVIAMENTO", "Avviamento / impianto stampa", "avviamento", None),
    ("STAMPA-TAMPO", "Stampa tampografica", "lavorazione", None),
    ("STAMPA-SERI", "Stampa serigrafica", "lavorazione", None),
    ("STAMPA-ALTRO", "Altra personalizzazione (incisione, ricamo, transfer...)", "lavorazione", None),
    ("TRASPORTO", "Trasporto e imballo", "trasporto", None),
    ("ARROTONDAMENTO", "Arrotondamenti", "servizio", None),
]

CATEGORIE_MERCE = ["Abbigliamento", "Calendari", "Gadget", "Shopper"]

# (fornitore, campo, espressione, codice prodotto o None, categoria o None, priorità)
REGOLE = [
    ("anda", "codice", r"^[A-Z]{1,2}-SETUP$", "AVVIAMENTO", None, 10),
    ("anda", "codice", r"^P\d+$", "STAMPA-TAMPO", None, 10),
    ("anda", "codice", r"^S\d+$", "STAMPA-SERI", None, 10),
    ("anda", "codice", r"^(RS|E|L|T|D|EMB|TR)\d*$", "STAMPA-ALTRO", None, 20),
    ("anda", "codice", r"^FUVAR$", "TRASPORTO", None, 10),
    ("anda", "descrizione", r"(?i)rounding|kerek", "ARROTONDAMENTO", None, 10),
    ("amgs", "codice", r"^0001TR$", "TRASPORTO", None, 10),
    ("amgs", "descrizione", r"(?i)^dostawa|delivery charge", "TRASPORTO", None, 10),
    ("amgs", "descrizione", r"(?i)lanyard|wristband|smycz|badge|holder|foulard|buff", None, "Gadget", 90),
    ("amgs", "codice", r"^(S\d|OS\d|ET\.)", None, "Gadget", 95),
]


def assicura_fornitore(chiave):
    from anagrafiche.models import Fornitore

    dati = FORNITORI[chiave]
    forn = Fornitore.objects.filter(parser_pdf=chiave).first() or Fornitore.objects.filter(
        partita_iva=dati["partita_iva"]).first()
    if forn is None:
        forn = Fornitore.objects.create(**dati)
    return forn


def carica_dati_iniziali():
    from anagrafiche.models import Azienda
    from prodotti.models import Categoria, Prodotto, RegolaMatching

    Azienda.corrente()
    fornitori = {k: assicura_fornitore(k) for k in FORNITORI}
    for nome in CATEGORIE_MERCE:
        Categoria.objects.get_or_create(nome=nome)
    for codice, descr, tipo, cat in PRODOTTI_SERVIZIO:
        categoria = Categoria.objects.get_or_create(nome=cat)[0] if cat else None
        Prodotto.objects.get_or_create(codice=codice, defaults=dict(
            descrizione=descr, tipo=tipo, categoria=categoria, unita_misura="pz"))
    creati = 0
    for forn, campo, espr, cod, cat, prio in REGOLE:
        prodotto = Prodotto.objects.filter(codice=cod).first() if cod else None
        categoria = Categoria.objects.get_or_create(nome=cat)[0] if cat else None
        _, nuovo = RegolaMatching.objects.get_or_create(
            fornitore=fornitori[forn], campo=campo, espressione=espr,
            defaults=dict(prodotto=prodotto, categoria=categoria, priorita=prio))
        creati += nuovo
    return creati
