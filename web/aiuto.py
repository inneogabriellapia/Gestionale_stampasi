"""Testi dello sportello Aiuto: uno per ogni pagina, più la guida a Visual Studio Code e le domande frequenti."""

PAGINE = {
    "cruscotto": {
        "titolo": "Cruscotto",
        "serve": "È la pagina iniziale: in un colpo d'occhio vedi cosa c'è da fare e come vanno i margini.",
        "passi": [
            "In alto ci sono le 4 cose da fare: documenti da controllare, codici da abbinare, fatture scadute, commesse da fatturare. Cliccando su un riquadro vai alla pagina giusta.",
            "Sotto c'è il margine di oggi, della settimana, del mese e dell'anno, con la percentuale rispetto al periodo precedente (verde se migliora, rosso se peggiora).",
            "Il grafico mostra ricavi (blu), costi (arancio) e margine (linea verde) delle ultime 12 settimane: passa il mouse su una colonna per vedere i numeri.",
            "Liquidità e scadenze: quanto c'è da incassare e da pagare e le fatture che scadono nei prossimi 14 giorni.",
        ],
        "consigli": ["Cliccando su un riquadro del margine si apre l'analisi dettagliata di quel periodo."],
    },
    "importa": {
        "titolo": "Carica documenti",
        "serve": "Fa entrare nel gestionale fatture, ordini e foto dei campioni, leggendoli in automatico.",
        "passi": [
            "Premi il pulsante blu \"Carica documenti\" in alto (c'è su ogni pagina) oppure trascina i file direttamente sulla pagina.",
            "Scegli che documenti sono (o lascia \"Riconosci da solo\"): fatture ricevute, fatture emesse, ordini dei clienti.",
            "Il programma legge partita IVA, numero, data, importi e commessa e registra il documento.",
            "Se l'azienda è nuova il documento va in \"Da controllare\": la registri una volta e dalla volta dopo entra da sola.",
        ],
        "consigli": ["Accetta PDF, XML/P7M della fattura elettronica, ZIP con tanti file e foto JPG/PNG.",
                     "Lo stesso file o lo stesso numero di fattura non viene mai registrato due volte."],
    },
    "controllo": {
        "titolo": "Da controllare",
        "serve": "Raccoglie i documenti che il programma non ha potuto registrare da solo (di solito: azienda mai vista).",
        "passi": [
            "Premi \"Controlla\": a sinistra vedi il PDF, a destra i dati già letti.",
            "Scegli l'azienda dall'elenco oppure scrivi la ragione sociale per registrarla (la partita IVA viene memorizzata).",
            "Correggi numero, data o importo se serve e premi \"Registra\". Passi automaticamente al documento successivo.",
            "Se il documento non serve premi \"Scarta\".",
        ],
        "consigli": ["Dopo la prima conferma, i PDF della stessa azienda verranno riconosciuti e registrati senza passare di qui."],
    },
    "ricevute": {
        "titolo": "Fatture ricevute",
        "serve": "Elenco delle fatture dei fornitori, con scadenze, pagamenti e IVA da integrare per i fornitori UE.",
        "passi": [
            "Usa la ricerca e le date per filtrare; \"Pagamento\" mostra solo le aperte, le scadute o le saldate.",
            "Clicca su una fattura per aprirla: vedi il PDF originale affiancato ai dati e le righe con prodotto e commessa.",
            "Nella scheda registri il pagamento (anche parziale) e per i fornitori UE scarichi il PDF con il timbro e l'XML di integrazione TD18.",
            "Se un dato letto è sbagliato premi \"Correggi i dati\".",
        ],
        "consigli": ["Le fatture non si creano a mano: si caricano dal PDF o dall'XML."],
    },
    "emesse": {
        "titolo": "Fatture emesse",
        "serve": "Le fatture fatte ai clienti con il vostro programma di fatturazione, caricate qui per i margini e gli incassi.",
        "passi": [
            "Fai la fattura come sempre con il vostro programma, poi trascina qui il PDF (o l'XML).",
            "Se nel documento c'è il numero di commessa, la fattura si collega da sola alla commessa.",
            "Apri la fattura per registrare l'incasso.",
        ],
        "consigli": ["Dalla scheda della commessa puoi caricare la fattura del cliente: viene collegata a quella commessa."],
    },
    "commesse": {
        "titolo": "Commesse",
        "serve": "Ogni ordine del cliente è una commessa: tiene insieme ordini ai fornitori, fatture, visual e margine.",
        "passi": [
            "Trascina il PDF dell'ordine del cliente: la commessa viene creata con cliente, numero d'ordine e importo.",
            "Apri una commessa per vedere ricavi, costi e margine, gli ordini ai fornitori, le fatture collegate e i visual.",
            "\"Solo da fatturare\" mostra le commesse che hanno già costi ma nessuna fattura al cliente.",
        ],
        "consigli": ["Il numero di commessa (es. 216136) è quello che i fornitori riportano nei loro documenti: così tutto si collega da solo."],
    },
    "ordini-fornitore": {
        "titolo": "Ordini a fornitori",
        "serve": "Le conferme d'ordine dei fornitori (es. AMGS), collegate alla commessa.",
        "passi": ["Si creano da sole caricando il PDF della conferma d'ordine.", "Clicca su un ordine per vederne o correggerne le righe."],
        "consigli": [],
    },
    "timbrate": {
        "titolo": "Stampa timbrate",
        "serve": "Crea un unico PDF da stampare fronte/retro con le fatture dei fornitori UE e il timbro di integrazione IVA.",
        "passi": ["Scegli il periodo (e se vuoi il fornitore) e premi \"Mostra\".", "Premi \"Scarica PDF\": ogni fattura inizia su un foglio nuovo."],
        "consigli": ["Il timbro riporta imponibile, IVA 22%, totale e i protocolli del registro acquisti e vendite."],
    },
    "archivio": {
        "titolo": "Archivio OneDrive",
        "serve": "Tutte le cartelle e i file della OneDrive aziendale, letti direttamente dal PC dove gira il gestionale. Niente copie: è sempre aggiornato e non usa spazio su Supabase.",
        "passi": [
            "Clicca sulle cartelle per entrare, sui file per aprirli (PDF e immagini) o scaricarli.",
            "Il percorso in alto ti riporta alle cartelle superiori.",
            "Con \"Cerca\" trovi un file per nome: in tutta OneDrive dalla pagina iniziale, oppure solo nella cartella in cui sei.",
        ],
        "consigli": [
            "Visibile solo agli amministratori. È in sola lettura: per aggiungere o modificare file usate OneDrive come sempre.",
            "Sul PC del gestionale, in OneDrive, imposta le cartelle su \"Mantieni sempre su questo dispositivo\": i file si aprono subito.",
            "Ogni file aperto viene annotato nel registro operazioni.",
        ],
    },
    "importa_onedrive": {
        "titolo": "Leggi da OneDrive",
        "serve": "Registra da sola fatture ricevute, conferme d'ordine, fatture emesse, commesse e fornitori leggendo i PDF e gli XML delle cartelle OneDrive. Margini, cruscotto e matching si aggiornano di conseguenza.",
        "passi": [
            "Si trova in Fatture ricevute, riquadro \"Leggi da OneDrive\". Nel menu a tendina scegli \"Tutte le cartelle\" oppure una sola: il programma capisce dal nome cosa contengono (es. \"ANDA FATTURE\" = fatture ricevute da ANDA, \"MID OCEAN ORDINI\" = conferme d'ordine, \"01. VENDITE\" = vendite).",
            "Premi \"Leggi\": la pagina mostra l'avanzamento. Puoi continuare a lavorare.",
            "Alla fine apri \"Da controllare\": lì trovi i documenti a cui mancava qualche dato. Conferma o correggi.",
            "Dopo la prima lettura il gestionale ricontrolla da solo le stesse cartelle (di base ogni 60 minuti) e legge solo i file nuovi.",
        ],
        "consigli": [
            "I fornitori che non esistono vengono creati con il nome della cartella; la partita IVA viene presa dal primo documento. Puoi completarli in Archivi → Fornitori.",
            "Le cartelle \"+TIMBRO\" sono copie delle stesse fatture: non si leggono mai (anche con \"Tutte le cartelle\").",
            "I file non vengono copiati: fatture e ordini restano collegati al PDF su OneDrive. Se spostate o rinominate un file, il collegamento si perde.",
            "Ogni quanto ricontrollare si sceglie accanto a \"Aggiorna da solo ogni\". Leggere una sola cartella non cambia quelle dell'aggiornamento automatico.",
        ],
    },
    "onedrive": {
        "titolo": "Copia da OneDrive (temporaneo)",
        "serve": "Copia una volta tutte le cartelle e i file del vostro OneDrive su Supabase.",
        "passi": [
            "Controlla che la cartella di origine sia giusta (riga ONEDRIVE_DIR nel file .env).",
            "Premi \"Analizza\": vedi quanti file e quanto spazio servono e quali sono troppo grandi per il piano Supabase.",
            "Premi \"Avvia copia\": la pagina mostra l'avanzamento. Puoi continuare a lavorare.",
            "Se la copia si interrompe, premi di nuovo \"Avvia copia\": riprende saltando i file già copiati.",
            "Finito, togli la riga ONEDRIVE_DIR dal file .env: i file restano consultabili da \"Archivio OneDrive\".",
        ],
        "consigli": ["In OneDrive conviene impostare la cartella \"Mantieni sempre su questo dispositivo\", così i file sono già scaricati."],
    },
    "margini": {
        "titolo": "Margini",
        "serve": "Analizza ricavi, costi e margine per categoria, in qualunque periodo.",
        "passi": [
            "In \"Cosa vuoi vedere\" scegli un giorno, una settimana (indica un giorno qualsiasi di quella settimana), un mese, un anno oppure \"Dal… al…\", poi \"Calcola\".",
            "\"Quali costi contare\": Senza IVA (imponibili, come il Cruscotto), Calcolo totale (IVA e trasporti compresi), Senza trasporti (IVA compresa), Senza trasporti e senza IVA. La scelta vale sia per le vendite sia per gli acquisti.",
            "Puoi limitare a un prodotto, una categoria (Abbigliamento, Calendari, Gadget, Shopper) o un cliente.",
            "\"Esporta per Excel\" scarica la tabella.",
        ],
        "consigli": [
            "Avviamenti, stampa e trasporti vengono distribuiti sugli articoli della stessa commessa.",
            "Si contano i costi delle commesse già fatturate al cliente, alla data della vendita: è il margine sulle vendite, come nel Cruscotto.",
            "\"Senza trasporti\" toglie le righe di trasporto/spedizione/corriere sia dalle fatture di vendita sia da quelle dei fornitori.",
            "Senza fatture emesse (ricavi) il margine non si può calcolare: caricate le fatture di vendita, meglio in XML.",
            "La voce \"Non abbinato\" si riduce completando il matching dei codici.",
        ],
    },
    "matching": {
        "titolo": "Matching codici",
        "serve": "Collega i codici dei fornitori ai vostri prodotti, anche quando i codici sono diversi.",
        "passi": [
            "Il collegamento è automatico: il programma confronta la descrizione del fornitore con il nome dei vostri prodotti (materiale, colore, misure, grammatura, anche in inglese).",
            "\"Da verificare\" mostra solo i casi incerti: scegli il prodotto (puoi scrivere per cercarlo) e premi \"Collega\".",
            "Se il prodotto non esiste ancora, usa \"Crea un nuovo prodotto da questo codice\".",
            "Collegato un codice, le sue varianti (es. -01, -05) si collegano da sole.",
        ],
        "consigli": [
            "Nel campo \"altri nomi / parole chiave\" del prodotto scrivi come lo chiamano i fornitori (es. cotton bag): il matching migliora.",
            "Se le misure o la grammatura sono diverse (es. 130 g/m² contro 180) non viene collegato: è un altro articolo.",
            "\"Ricalcola\" rifà il collegamento automatico; i collegamenti fatti a mano non vengono mai cambiati.",
        ],
    },
    "prodotti": {
        "titolo": "Prodotti",
        "serve": "Il vostro catalogo: nome completo del prodotto e vostro codice (es. Borsa shopping cotone naturale 130 g/m2 - 38X42 cm · COD. SHC099).",
        "passi": [
            "\"Importa catalogo (Excel)\" carica tutti i prodotti in una volta; scarica il modello per vedere le colonne.",
            "\"Nuovo prodotto\" per aggiungerne uno: nome completo, codice, categoria, prezzo.",
            "Nella scheda del prodotto, in fondo, vedi i codici dei fornitori collegati e puoi aggiungerne a mano.",
        ],
        "consigli": ["Più il nome è completo (materiale, grammatura, misure, colore) più il matching automatico è preciso.",
                     "Dopo ogni salvataggio il matching viene rifatto da solo."],
    },
    "categorie": {
        "titolo": "Categorie",
        "serve": "Le quattro categorie: Abbigliamento, Calendari, Gadget, Shopper.",
        "passi": ["Ogni prodotto appartiene a una categoria; i margini si possono vedere per categoria."],
        "consigli": ["Le righe dei fornitori senza prodotto vengono comunque assegnate a una categoria leggendo le parole (borsa → Shopper, t-shirt → Abbigliamento, calendario → Calendari)."],
    },
    "clienti": {
        "titolo": "Clienti",
        "serve": "Le aziende a cui vendete. Registrate una volta, vengono riconosciute nei PDF per partita IVA o nome.",
        "passi": ["\"Nuovo cliente\" per aggiungerne uno, oppure si crea da solo confermando un documento.", "Nel campo \"alias\" puoi scrivere altri nomi con cui compare nei documenti."],
        "consigli": [],
    },
    "fornitori": {
        "titolo": "Fornitori",
        "serve": "Le aziende da cui comprate, con termini di pagamento e impostazioni per i fornitori UE.",
        "passi": ["Si creano da soli dai documenti o con \"Nuovo fornitore\".", "Nella scheda di ogni fornitore, in alto, c'è la voce Trasporti (costi, porto franco, note, note Leo) e i rebate. Le regole di trasporto di tutti i fornitori si vedono e si cambiano insieme in \"Regole trasporti\".", "Per i fornitori UE: tipo di integrazione (TD18 beni, TD17 servizi) e posizione del timbro sul PDF."],
        "consigli": [],
    },
    "rebate": {
        "titolo": "Rebate",
        "serve": "I premi di fine anno dei fornitori: il totale del rebate previsto, chi è vicino alla soglia successiva e, per ogni fornitore, soglie, premi e previsione.",
        "passi": [
            "Carica il file Excel dei rebate con \"Importa da Excel\" (colonne FORNITORE, SOGLIA FATTURATO, PREMIO, APPLICAZIONE). I fornitori che non ci sono vengono registrati.",
            "Clicca l'icona di un fornitore: la tabella ha la soglia di fatturato (da – a), il premio e l'applicazione; sotto c'è la Previsione.",
            "Il fatturato YTD è l'imponibile delle fatture ricevute dal 1° gennaio, senza trasporto, spese di incasso e SIAE, meno le note di credito. Si calcola sempre dalle fatture: ogni fattura registrata (anche quelle future) lo aggiorna da sola. Se scrivi un numero nel campo, la pagina ricalcola previsione e rebate con quello, come prova: non viene salvato.",
            "Previsione al 31/12 = fatturato YTD × giorni dell'anno ÷ giorno di oggi. Soglia successiva = la prima sopra la previsione. Fatturato per raggiungerla = soglia − fatturato YTD.",
        ],
        "consigli": ["Quando un fornitore arriva vicino alla soglia (80% di serie, si cambia in fondo alla pagina) compare un avviso nel Cruscotto.",
                     "Mentre scrivi nella pagina del fornitore la Previsione si ricalcola da sola; per tenerla premi Salva."],
    },
    "trasporti": {
        "titolo": "Regole trasporti",
        "serve": "Costo trasporto 1 e 2, porto franco, note e note Leo di ogni fornitore, in una sola tabella modificabile.",
        "passi": [
            "Scrivi direttamente nelle caselle e premi Salva. \"Aggiungi fornitore\" aggiunge una riga (se il fornitore non c'è viene registrato).",
            "\"Importa\" in fondo alla pagina carica il file Excel dei trasporti; \"Esporta Excel\" lo scarica con le stesse colonne.",
        ],
        "consigli": ["Sono gli stessi dati della voce Trasporti nella scheda del fornitore."],
    },
    "regole": {
        "titolo": "Regole di matching",
        "serve": "Dicono al programma come riconoscere le righe che non sono articoli (avviamenti, stampa, trasporti, arrotondamenti), che ogni fornitore chiama in modo diverso.",
        "passi": [
            "Ogni regola dice: per questo fornitore (o per tutti), se il CODICE o la DESCRIZIONE della riga corrisponde a questo schema, collegala a questo prodotto (o categoria).",
            "Esempio già presente: per ANDA, i codici \"P-SETUP\", \"C-SETUP\"... → Avviamento; \"P1\", \"P2\"... → Stampa tampografica; \"FUVAR\" → Trasporto.",
            "La priorità più bassa viene controllata per prima.",
        ],
        "consigli": [
            "Di solito non vanno toccate: gli articoli si abbinano dal codice (es. Gor Factory CA64240120 → vostro CA6424) e dalle conferme fatte in Matching codici.",
            "Lo schema è un'espressione regolare: ^ vuol dire \"inizia con\", $ \"finisce con\", \\d \"una cifra\". In caso di dubbio chiedi prima di aggiungerne.",
        ],
    },
    "azienda": {"titolo": "Dati azienda", "serve": "Ragione sociale, partita IVA, IBAN, PEC e codice destinatario SdI di StampaSi.",
                "passi": ["Compila i campi e salva: vengono usati negli XML e per riconoscere i documenti."], "consigli": []},
    "rete": {
        "titolo": "Rete e computer",
        "serve": "Mostra l'indirizzo per aprire il gestionale dagli altri PC e permette di limitare l'accesso a computer precisi.",
        "passi": ["Sugli altri PC apri il browser all'indirizzo indicato (es. http://192.168.1.10:8000).",
                  "\"Autorizza questo computer\" aggiunge il PC che stai usando; dal primo computer autorizzato in poi gli altri vengono bloccati."],
        "consigli": ["Il computer server è sempre ammesso. Da fuori ufficio si accede solo tramite VPN."],
    },
    "utenti": {"titolo": "Utenti", "serve": "Ogni persona ha il proprio utente e ruolo.",
               "passi": ["Operatore: lavoro quotidiano. Responsabile: impostazioni e cancellazioni. Amministratore: anche gli utenti.",
                         "Per cambiare la password apri l'utente e compila i due campi in fondo.",
                         "Per eliminare un account che non serve più: apri l'utente e premi \"Elimina questo utente\" (non puoi eliminare te stesso né l'unico amministratore)."],
               "consigli": ["Dopo 5 password sbagliate l'accesso si blocca per 15 minuti."]},
    "registro": {"titolo": "Registro operazioni", "serve": "Chi ha fatto cosa e quando: accessi, importazioni, modifiche, cancellazioni.",
                 "passi": ["Usa la ricerca per filtrare per utente o operazione."], "consigli": []},
    "cerca": {"titolo": "Cerca", "serve": "Trova fatture, commesse, clienti, fornitori e prodotti da un'unica casella.",
              "passi": ["Scrivi nella barra in alto (scorciatoia: tasto /) e premi Invio."], "consigli": []},
}

GUIDA_VSCODE = {
    "titolo": "Visual Studio Code",
    "serve": "Il programma con cui si avvia, si aggiorna e si controlla il gestionale. I comandi sono già pronti: non serve scriverli.",
    "sezioni": [
        ("Aprire il progetto (fondamentale)", [
            "File → Open Folder… (Apri cartella) e scegli la cartella che contiene manage.py: Desktop\\gestionale_stampasi (1)\\gestionale_stampasi.",
            "Non aprire la cartella esterna \"gestionale_stampasi (1)\": i comandi pronti non comparirebbero e il terminale partirebbe nel posto sbagliato.",
            "Se VS Code chiede se ti fidi dell'autore, rispondi Sì. Se propone l'estensione Python, installala.",
        ]),
        ("Usare i comandi pronti (senza scrivere niente)", [
            "Menu Terminal → Run Task… (Esegui attività), oppure Ctrl+Shift+P e scrivi \"Run Task\".",
            "Scegli il comando dall'elenco: si apre un terminale e lo esegue.",
            "1. Avvia il gestionale — lo accende (lascia aperto quel terminale).",
            "2. Apri il gestionale nel browser.",
            "3. Controlla collegamenti — database e Supabase devono risultare OK.",
            "4. Installa aggiornamento — prende l'ultimo aggiornamento_*.zip dal Desktop o da Download e lo installa.",
            "5. Passa a PostgreSQL — crea il database e copia i dati (chiede la password di postgres).",
            "6/7. OneDrive: analisi e copia su Supabase.",
            "8. Backup adesso · 9. Sposta i documenti locali su Supabase · 10. Crea un amministratore.",
        ]),
        ("Il terminale", [
            "Si apre dal menu View → Terminal (Visualizza → Terminale). Il \"+\" in alto a destra del pannello apre un secondo terminale.",
            "Il terminale dove gira il gestionale resta \"fermo\": è normale. Non premere Ctrl+C lì, altrimenti il gestionale si spegne.",
            "Per altri comandi usa un secondo terminale. La riga deve finire con ...\\gestionale_stampasi>.",
        ]),
        ("Il file .env (impostazioni e password)", [
            "Si apre dall'elenco file a sinistra. Ogni riga è NOME=valore, senza spazi e senza virgolette; le righe con # sono commenti.",
            "Dopo una modifica salva (Ctrl+S) e riavvia il gestionale.",
            "Contiene password e chiavi: non mandarlo e non fotografarlo.",
        ]),
        ("Leggere le guide", [
            "Apri GUIDA_VSCODE.md o README.md e premi Ctrl+Shift+V per vederli impaginati.",
        ]),
    ],
}

PROBLEMI = [
    ("'py' non è riconosciuto", "Python non è installato o non è nel PATH. Reinstallalo da python.org spuntando \"Add python.exe to PATH\", poi chiudi e riapri VS Code."),
    ("Impossibile caricare il modulo '.venv'", "Manca la cartella .venv: nel terminale scrivi  py -m venv .venv  e poi  .venv\\Scripts\\pip install -r requirements.txt."),
    ("Unknown command / No such file manage.py", "Il terminale è nella cartella sbagliata: scrivi  cd \"$HOME\\Desktop\\gestionale_stampasi (1)\\gestionale_stampasi\"."),
    ("La pagina non si apre (connessione negata)", "Il gestionale è spento: avvialo con l'attività \"1. Avvia il gestionale\" e lascia aperto quel terminale."),
    ("Storage S3: getaddrinfo failed", "L'indirizzo S3_ENDPOINT nel file .env è sbagliato: copialo da Supabase → Storage → Settings → S3 Connection."),
    ("Storage S3: SignatureDoesNotMatch / 403", "Regione o chiavi S3 sbagliate: ricopia Region e crea una nuova access key su Supabase."),
    ("La grafica sembra vecchia dopo un aggiornamento", "Premi Ctrl+F5 nel browser."),
    ("Troppi tentativi sbagliati", "Aspetta 15 minuti, oppure un amministratore può cambiare la password dalla pagina Utenti."),
]

ORDINE_GUIDA = ["cruscotto", "importa", "controllo", "ricevute", "emesse", "commesse", "ordini-fornitore", "timbrate",
                "margini", "matching", "prodotti", "categorie", "clienti", "fornitori", "rebate", "trasporti", "archivio", "importa_onedrive", "regole",
                "azienda", "rete", "utenti", "registro", "cerca"]
