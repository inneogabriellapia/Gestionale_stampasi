# Gestionale StampaSi – Fase 1 (versione 3)

## Novità della versione 2
- **Cruscotto**: margine di oggi, settimana, mese e anno, con il confronto rispetto al periodo precedente.
- **Trascina i PDF** su qualunque pagina: le fatture (ricevute o emesse) e gli ordini dei clienti di **qualunque azienda** vengono
  letti e registrati da soli. Se l'azienda è nuova, il documento va in *Da controllare*: la registri **una volta** e da lì in poi
  viene riconosciuta automaticamente (per partita IVA o nome).
- Le fatture **non si creano più a mano**: si fanno con il vostro programma di fatturazione e qui si trascina il PDF.
- Tutte le schede (clienti, fornitori, prodotti, commesse, ordini, utenti, impostazioni) si aprono **dentro il gestionale**,
  con il menu laterale. Il menu si chiude e si riapre con il pulsante ☰.
- **PostgreSQL** come database.
- **Supabase Storage (S3)**: documenti e backup giornalieri in un bucket privato (la v2 usava OneDrive).
- **Nuova interfaccia (v3)**: menu a icone riducibile, barra in alto con ricerca globale e "Carica documenti", cruscotto con
  attività da fare, margini, grafico, liquidità e scadenze, anteprima del PDF accanto ai dati, tema chiaro/scuro, versione per telefono.
- **Sicurezza**: blocco dopo 5 accessi sbagliati, sessione di 8 ore, password di almeno 10 caratteri, ruoli
  (operatore / responsabile / amministratore), registro delle operazioni, controllo del tipo reale dei file, protezioni del browser.


Software web multiutente (Python/Django) per StampaSi S.r.l. Si usa dal browser, su un PC o su un server
aziendale.

La **fase 1** copre il nucleo del lavoro: **ordini/commesse, fatture, prodotti con matching dei codici, margini**.
Contabilità, magazzino, impegni di spesa, report avanzati e stato patrimoniale sono nelle fasi successive
(vedi in fondo).

---

## Cosa fa

### Importazione documenti (menu *Importa documenti*)
Si possono caricare molti file insieme, oppure uno .zip:

| Documento | Cosa succede |
|---|---|
| Fattura / nota di credito PDF **ANDA Present** | Legge numero, date, scadenza, righe (codice, descrizione, q.tà, prezzo, sconto), tracking, destinatario. Collega ogni riga alla commessa (`Ext. Doc. No.`) |
| Fattura PDF **AMGS Group** | Legge le righe e prende il numero commessa dalla descrizione (es. *Lanyard 216576*). Il trasporto segue l'articolo precedente |
| Conferma d'ordine PDF **AMGS** | Crea l'ordine a fornitore collegato alla commessa |
| Visual / foto campione (JPG, anche con estensione .pdf) | Li allega alla commessa letta dal nome del file |
| Fattura elettronica **XML / P7M** | Riconosce da sola se è ricevuta o emessa (dalla partita IVA), crea il cliente o il fornitore se manca |

- I **doppioni** vengono riconosciuti (stesso file o stesso numero di fattura) e saltati.
- Le **commesse mancanti** vengono create in automatico (si può disattivare).
- Se la somma delle righe non coincide con il totale del documento compare un avviso.

Verifica sui vostri file: su 45 fatture ANDA/AMGS di prova il totale letto coincide al centesimo con il PDF;
i 5 PDF *fronte_retro* (più fatture in un unico file) vengono scartati con un messaggio, perché vanno caricate le fatture singole.

### Fatture
- **Emesse**: si fanno con il vostro programma di fatturazione, poi si **trascina il PDF** (o l'XML): il gestionale lo legge e lo registra.
  Non si creano a mano qui dentro.
- **Ricevute**: protocollo progressivo del registro acquisti assegnato all'importazione.
- **Fornitori UE (reverse charge)**: calcolo automatico dell'IVA di integrazione al 22%, secondo protocollo nel registro vendite,
  **PDF con timbro di integrazione** (imponibile, IVA, totale, protocolli) e **XML di integrazione TD18** (o TD17/TD19,
  da impostare sul fornitore).
- **Stampa timbrate**: un unico PDF fronte/retro con tutte le fatture estere di un periodo, già timbrate. Fa lo stesso lavoro
  dei vostri file *ANDA_gg-mm-aaaa_fronte_retro.pdf*.
- **Scadenze e pagamenti**: data di scadenza, pagamenti parziali o totali, elenco delle fatture scadute.
- Le note di credito (TD04) riducono costi o ricavi.

### Commesse e ordini
- La commessa (es. `216136`) collega ordine del cliente, ordini e conferme ai fornitori, fatture di acquisto e di vendita, visual e foto campione.
- La scheda commessa mostra subito **ricavi, costi e margine**.
- Filtro *Commesse con costi non ancora fatturate*: commesse che hanno già costi registrati ma nessuna fattura al cliente.

### Prodotti e matching dei codici
Ogni codice del fornitore (es. ANDA `AP722043-01`, AMGS `S20.2.KR 18`) si collega **una sola volta** a un vostro
**prodotto** oppure a una **categoria**. Da quel momento tutte le righe, passate e future, con quel codice vengono abbinate da sole.

Il matching automatico prova nell'ordine:
1. abbinamenti già confermati;
2. **regole** per famiglie di codici, basate su espressioni regolari (già pronte: `P-SETUP`/`S-SETUP` → avviamento, `P1`/`P2` → stampa tampografica,
   `S1` → serigrafia, `FUVAR`/`0001TR`/`Dostawa` → trasporto, *Lanyard/Wristband* → categoria *Lanyard e braccialetti*);
3. codice identico a un codice aziendale;
4. **varianti** dello stesso articolo (es. `AP781755-05` quando `AP781755-07` è già confermato);
5. descrizione simile.

I casi 3-5 restano *proposti* finché non li confermi. Nella pagina *Matching codici* puoi confermare, scegliere una categoria
oppure **creare il prodotto aziendale direttamente dal codice del fornitore**.

### Margini
Menu *Margini*:
- raggruppati per **prodotto, categoria (con le sottocategorie), commessa, cliente o fornitore**;
- con periodo **giornaliero, settimanale, mensile o annuale**;
- filtrabili per singolo prodotto, categoria o cliente;
- per ogni voce: ricavi, costi, margine, margine %, ricarico %, quantità venduta e margine unitario;
- esportazione in CSV, che si apre con Excel.

Due regole di calcolo:
- **Ripartizione dei costi accessori**: avviamenti, stampa e trasporto vengono distribuiti sugli articoli della stessa commessa, in proporzione
  all'importo. Così il margine di un articolo comprende anche la sua personalizzazione.
- **Data dei costi**: con l'opzione *Come la fattura di vendita della commessa* (consigliata) i costi di una commessa cadono nello stesso
  periodo della sua vendita. In alternativa si usa la data della fattura del fornitore.

---

## Installazione

Serve **Python 3.11 o superiore** ([python.org](https://www.python.org/downloads/); su Windows spuntare *Add Python to PATH*).

### Uso in rete: un computer fa da server, gli altri si collegano con il suo IP
Il gestionale si installa su **un solo computer**, il "server": un PC sempre acceso in ufficio, un mini-PC o un server.
Gli altri computer **non devono installare niente**: aprono il browser all'indirizzo IP del server.

1. Sul computer server:
   - **Windows**: tasto destro su `avvia_windows.bat` → *Esegui come amministratore*. Serve solo la prima volta, per aprire
     la porta 8000 nel firewall.
   - **Mac/Linux**: `./avvia_mac_linux.sh`

   Al primo avvio lo script installa tutto, prepara il database, carica i dati iniziali e chiede di creare l'utente amministratore.
   Poi mostra gli indirizzi, per esempio:
   ```
     Su questo computer:      http://127.0.0.1:8000/
     Dagli altri computer:    http://192.168.1.10:8000/
   ```
   La finestra deve restare aperta: chiudendola il gestionale si ferma.
2. Sugli altri PC: aprire Chrome, Edge o Firefox su `http://192.168.1.10:8000` (l'IP mostrato dal server) e salvare la pagina nei preferiti.
   Ogni persona entra con il proprio utente, creato da *Amministrazione → Utenti*.
3. Dal router conviene assegnare al server un **IP fisso**, così l'indirizzo non cambia. Per farlo partire da solo all'accensione
   si può mettere `avvia_windows.bat` in *Esecuzione automatica* (Windows) oppure configurare un servizio.

L'indirizzo da usare si vede sempre anche nel programma, alla pagina **Rete e computer**.

Il server di rete è *waitress*, che gestisce più utenti contemporanei. Con SQLite funziona bene fino a circa 5-10 persone;
oltre conviene passare a PostgreSQL (vedi sotto). Dall'esterno dell'ufficio ci si collega solo tramite VPN: **non** aprire la porta 8000 su Internet.

### Limitare l'accesso solo ad alcuni computer (per IP)
Se nessun computer è in elenco, qualunque PC della rete vede la pagina di accesso, ma per entrare servono comunque utente e password.
Per far entrare **solo computer precisi**:
- pagina **Rete e computer** → *Autorizza questo computer*, da ogni PC da abilitare; oppure
- *Amministrazione → Computer autorizzati*: si inserisce un IP (`192.168.1.25`) o un'intera rete (`192.168.1.0/24`); oppure
- *Amministrazione → Accessi dalla rete*: selezionare i computer già collegati e scegliere *Autorizza i computer selezionati*.

Appena c'è almeno un computer autorizzato, gli altri ricevono la pagina "Computer non autorizzato" con il loro IP.
Il computer server è **sempre ammesso**, così non si rischia di restare chiusi fuori. Gli IP ammessi si possono indicare anche nel file `.env`
(`IP_CONSENTITI=192.168.1.0/24`). Ogni computer che si collega viene registrato con IP, utente e orario.

### Con Visual Studio Code
1. *File → Apri cartella…* e scegli la cartella `gestionale_stampasi`. Accetta l'installazione dell'estensione **Python** quando VS Code la propone.
2. *Terminale → Esegui attività…* → **1. Installa (primo avvio)**, poi **2. Crea utente amministratore**.
3. In basso a destra scegli l'interprete `.venv` (oppure Ctrl+Shift+P → *Python: Select Interpreter*).
4. Premi **F5** e scegli *Gestionale - solo questo PC* oppure *Gestionale - in rete*. Apri il browser su <http://127.0.0.1:8000>.

### Installazione manuale
```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip ...
cp .env.example .env                              # e modifica SECRET_KEY, ALLOWED_HOSTS
python manage.py migrate
python manage.py inizializza
python manage.py createsuperuser
python avvia_server.py 8000          # mostra gli indirizzi e accetta collegamenti da tutta la rete
```

### Importare un archivio di documenti già esistenti
```bash
python manage.py importa_documenti "percorso/ANDA FATTURE +TIMBRO.zip" "percorso/AMGS ORDINI.zip" --dettaglio
```

### Messa in produzione (server aziendale, consigliata con più utenti)
1. Database PostgreSQL: in `.env` impostare `DB_ENGINE=postgresql` e i dati di accesso, poi `pip install "psycopg[binary]"`.
2. `ALLOWED_HOSTS` con il nome del server. Gli IP di rete e il nome del computer vengono aggiunti da soli.
   La chiave segreta si genera da sola al primo avvio (file `.secret_key`).
3. Per HTTPS: nginx davanti a `avvia_server.py`, con `DIETRO_PROXY=1` nel `.env` in modo che il controllo IP veda l'indirizzo vero.
4. **Backup giornaliero** del database e della cartella `media/` (o `MEDIA_ROOT`), dove si trovano tutti i PDF e gli XML.

### Test automatici
```bash
python manage.py test web
```

---

## Uso quotidiano
1. **Importa documenti**: trascina le fatture e le conferme d'ordine arrivate.
2. **Matching codici**: abbina i codici nuovi (il cruscotto indica quanti sono).
3. **Commessa**: controlla i costi, inserisci le righe d'ordine del cliente e crea la fattura di vendita, poi scarica l'XML.
4. **Stampa timbrate**: a fine giornata o settimana scarica il fascicolo fronte/retro delle fatture estere.
5. **Fatture ricevute / emesse**: registra pagamenti e incassi.
6. **Margini**: analizza per prodotto o categoria e per periodo.

Archivi, utenti e permessi si gestiscono da *Amministrazione*. Ogni utente ha le sue credenziali e si possono creare gruppi
con permessi limitati, per esempio solo lettura delle fatture.

---

## PostgreSQL
1. Installare PostgreSQL da <https://www.postgresql.org/download/windows/>. Durante l'installazione si sceglie la password
   dell'utente `postgres`.
2. Aprire **SQL Shell (psql)** dal menu Start, entrare come `postgres` e creare database e utente dedicato:
   ```sql
   CREATE USER stampasi WITH PASSWORD 'una-password-lunga-e-diversa';
   CREATE DATABASE stampasi OWNER stampasi ENCODING 'UTF8';
   ```
3. Nel file `.env` impostare `DB_ENGINE=postgresql` e la password scelta (vedi `.env.example`).
4. `.venv\Scripts\pip install -r requirements.txt` poi `.venv\Scripts\python manage.py migrate`.

In alternativa si può usare il database PostgreSQL del progetto Supabase: `DB_HOST=db.<id>.supabase.co`, `DB_USER=postgres`,
`DB_SSLMODE=require` e la password del database del progetto.

## Archivio documenti su Supabase Storage (S3)
I PDF, gli XML, i visual e i backup del database vanno in un **bucket privato** di Supabase:
1. Pannello Supabase → **Storage** → *New bucket* → nome `gestionale`, **Public bucket disattivato**.
2. **Project Settings → Storage → S3 Connection**: copia *Endpoint* e *Region*, poi crea una **New access key**
   (Access key ID + Secret access key: il segreto si vede una volta sola).
3. Inserisci i valori nel file `.env` (`S3_ENDPOINT`, `S3_REGION`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`).
4. Controlla con `manage.py stato_sistema`: deve dire *Storage S3 OK*.
5. Se avevi già documenti salvati in locale o su OneDrive: `manage.py carica_su_s3` (oppure indica la cartella, es.
   `manage.py carica_su_s3 "C:\Users\...\OneDrive\Gestionale StampaSi\Documenti"`).

Come funziona: i file non hanno link pubblici. Il gestionale li legge dal bucket e li mostra solo a chi ha fatto l'accesso.
Il collegamento è sempre cifrato (HTTPS) e ogni richiesta è firmata con la chiave. Non servono librerie aggiuntive.
Il backup del database viene fatto **una volta al giorno** e caricato in `backup/` nel bucket, dove restano le ultime 30 copie.

## Sicurezza: cosa è attivo
- Accesso solo con utente e password personali. Password di almeno 10 caratteri, blocco di 15 minuti dopo 5 tentativi sbagliati.
  Uscita automatica dopo 8 ore o alla chiusura del browser.
- Ruoli: **operatore** (lavoro quotidiano), **responsabile** (impostazioni, computer autorizzati, cancellazioni),
  **amministratore** (anche gli utenti).
- Facoltativo: accesso consentito solo ai computer autorizzati, per IP.
- Documenti visibili solo agli utenti collegati. Ogni file viene controllato dal contenuto e non dall'estensione.
  Ci sono limiti di dimensione e di numero di file, anche negli zip.
- Protezioni del browser: niente script esterni, niente incorporamento in altri siti, niente cache delle pagine con dati.
- Registro operazioni (*Impostazioni → Registro operazioni*): accessi, importazioni, modifiche, cancellazioni, con utente e IP.
- Da fare voi: password di Windows sul server, aggiornamenti di Windows attivi, `.env` non condiviso, bucket Supabase privato,
  porta 8000 **mai** aperta su Internet (da fuori solo VPN), backup controllati ogni tanto.

---

## Note importanti su IVA e SdI (da verificare con il commercialista)
- Gli XML generati seguono il tracciato FatturaPA 1.2.2. Prima dell'invio vanno validati dal vostro intermediario, che di solito lo fa da sé.
  Questo software **non invia** direttamente allo SdI.
- Per le integrazioni dei fornitori UE il tipo predefinito è **TD18** (acquisto di beni intra-UE); si cambia sulla scheda del fornitore.
  La numerazione delle integrazioni segue il registro `INT` (vedi *Amministrazione → Numeratori*).
- Le righe delle fatture estere importate hanno natura `N3.2`; nell'integrazione si applica l'aliquota del 22%.
- Il timbro sul PDF serve come documento cartaceo di appoggio, come fate oggi. Non sostituisce la registrazione contabile.
- Dati dell'azienda (IBAN, REA, PEC, proprio codice destinatario): *Amministrazione → Azienda*.

---

## Struttura del codice
```
config/        impostazioni e indirizzi
avvia_server.py  avvio in modalità rete (waitress)
anagrafiche/   azienda, clienti, fornitori (+ dati iniziali in predefiniti.py)
prodotti/      categorie, prodotti, codici fornitore, regole e motore di matching (matching.py)
ordini/        commesse (ordini clienti), ordini a fornitori, allegati/visual
fatture/       fatture e righe, numeratori, importatori (importers/), export XML, timbro PDF
margini/       calcolo margini (services.py)
web/           pagine dell'interfaccia, controllo IP dei computer (middleware.py), test automatici
templates/     pagine HTML;  static/  foglio di stile
```
Per un nuovo fornitore con PDF di formato diverso: aggiungere un lettore in `fatture/importers/`
(sullo schema di `anda.py` o `amgs.py`) e registrarlo in `PARSER` dentro `servizio.py`. In alternativa usare gli XML SdI, che si leggono già.

---

## Fasi successive (proposta)
- **Fase 2 – Contabilità e impegni**: piano dei conti, registrazioni in partita doppia generate dalle fatture (costi, ricavi, IVA,
  debiti/crediti verso fornitori e clienti), scadenzario, riconciliazione bancaria, impegni di spesa con budget e controllo
  dello speso rispetto al previsto.
- **Fase 3 – Magazzino**: carichi da fatture/DDT, scarichi da vendite, giacenze, valorizzazione (costo medio), inventario.
- **Fase 4 – Report e stato patrimoniale**: analisi giornaliere, settimanali e annuali, conto economico, stato patrimoniale e
  esportazioni per il commercialista.
