from django.urls import path

from . import copia_pc, crud, views, viste_rebate

app_name = "web"

urlpatterns = [
    path("", views.cruscotto, name="cruscotto"),
    path("importa/", views.importa, name="importa"),
    path("cerca/", views.cerca, name="cerca"),
    path("aiuto/", views.aiuto, name="aiuto"),
    path("da-confermare/", views.da_confermare, name="da_confermare"),
    path("da-confermare/<int:pk>/", views.conferma_documento, name="conferma_documento"),
    path("da-confermare/prossimo/", views.controlla_prossimo, name="controlla_prossimo"),
    path("lavori/<slug:chiave>/", views.lavoro, name="lavoro"),
    path("sito/prodotto/", views.apri_sito, name="apri_sito"),
    path("controllato/<str:tipo>/<int:pk>/", views.segna_controllato, name="segna_controllato"),
    path("fatture/", views.fatture, name="fatture"),
    path("fatture/<int:pk>/", views.fattura, name="fattura"),
    path("fatture/<int:pk>/xml/", views.fattura_xml, name="fattura_xml"),
    path("fatture/<int:pk>/timbrata.pdf", views.fattura_timbrata, name="fattura_timbrata"),
    path("fatture/<int:pk>/pagamento/", views.fattura_pagamento, name="fattura_pagamento"),
    path("fatture/fascicolo/", views.fascicolo, name="fascicolo"),
    path("commesse/", views.commesse, name="commesse"),
    path("commesse/<int:pk>/", views.commessa, name="commessa"),
    path("matching/", views.matching_view, name="matching"),
    path("margini/", views.margini, name="margini"),
    path("rebate/", viste_rebate.rebate, name="rebate"),
    path("rebate/importa/", viste_rebate.importa_condizioni, name="importa_condizioni"),
    path("rete/", views.rete, name="rete"),
    path("prodotti/importa/", views.importa_catalogo, name="importa_catalogo"),
    path("onedrive/", views.onedrive, name="onedrive"),
    path("archivio/", views.archivio, name="archivio"),
    path("archivio/leggi/", views.importa_onedrive, name="importa_onedrive"),
    # copia dai PC dell'ufficio (chiamate dal programma attiva_copia_onedrive.cmd, con la chiave del PC)
    path("copia-pc/stato/", copia_pc.stato, name="copia_pc_stato"),
    path("copia-pc/elenco/", copia_pc.elenco, name="copia_pc_elenco"),
    path("copia-pc/file/", copia_pc.ricevi, name="copia_pc_file"),
    path("copia-pc/fine/", copia_pc.fine, name="copia_pc_fine"),
    path("copia-pc/programma/", views.programma_copia_pc, name="copia_pc_programma"),
    path("archivio/file/", views.archivio_file, name="archivio_file"),
    path("utenti/", views.utenti, name="utenti"),
    path("utenti/nuovo/", views.utente, name="utente_nuovo"),
    path("utenti/<int:pk>/", views.utente, name="utente"),
    path("utenti/<int:pk>/elimina/", views.utente_elimina, name="utente_elimina"),
    path("avvisi/<int:pk>/chiudi/", views.chiudi_avviso, name="chiudi_avviso"),
    # archivi (clienti, fornitori, prodotti, categorie, commesse, ordini fornitori, fatture, ...)
    path("archivi/<slug:chiave>/", crud.elenco, name="scheda_elenco"),
    path("archivi/<slug:chiave>/nuovo/", crud.modifica, name="scheda_nuova"),
    path("archivi/<slug:chiave>/<int:pk>/", crud.modifica, name="scheda_modifica"),
    path("archivi/<slug:chiave>/<int:pk>/elimina/", crud.elimina, name="scheda_elimina"),
]
