# OneDrive e vendite del sito sulla VM (versione 55)

Da questa versione **non serve aggiungere file sulla VM**: tutto si imposta dalle pagine del gestionale.

## 1. Vendite del sito (fatture emesse 2026)

1. Apri **Fatture → Fatture emesse** e apri il riquadro **Vendite del sito** (visibile agli amministratori).
2. In *Indirizzo dell'esportazione* incolla
   `https://admin.stampasi.it/out.php?action=invoices&number=11707&operand=from&year=2026`
3. *Ogni quante ore*: `1` (già così di base: rilegge ogni ora come OneDrive; 0 = solo quando premi il pulsante).
4. Premi **Prova il collegamento**: deve dire quante fatture ha trovato.
   - Se dice che il sito chiede di entrare, chiedi a chi gestisce il sito un utente di sola lettura per l'esportazione e scrivilo in *Utente* e *Password*. La password non viene mai mostrata nella pagina.
5. Premi **Salva**, poi **Aggiorna dal sito** per la prima lettura.

Anno e numero si aggiornano da soli: ogni volta il gestionale chiede le fatture dell'anno in corso a partire dall'ultima già importata.

## 2. OneDrive: copia dai PC dell'ufficio

La VM non ha OneDrive. I PC dell'ufficio sì: un piccolo programma, su uno o più PC, manda ogni ora alla VM i file
nuovi o cambiati delle cartelle **FATTURE** e **ORDINI** (mai le **+TIMBRO**). La VM poi li legge da sola.
Basta che **un** PC sia acceso, in ufficio o in VPN, con l'accesso a Windows fatto (va bene anche lo schermo bloccato).
Nessuna password Microsoft, nessuna app da registrare.

### Una volta per ogni PC
1. Nel gestionale: **Leggi da OneDrive → Copia dai PC dell'ufficio** (superutente).
2. Scrivi il nome del PC e premi **Crea la chiave**: la chiave (`SPC-…`) si vede una volta sola.
3. Premi **Scarica il programma per i PC** (oppure prendi `attiva_copia_onedrive.cmd` dallo zip dell'aggiornamento).
4. Sul PC fai doppio clic su `attiva_copia_onedrive.cmd`. Se Windows dice "PC protetto": *Ulteriori informazioni → Esegui comunque*.
5. Invio per l'indirizzo proposto, poi incolla la chiave. Deve dire "Collegato al gestionale come: …".

Da lì un'attività pianificata di Windows ("StampaSi copia OneDrive") copia ogni ora. Ogni giro dura al massimo
50 minuti: la prima volta, con tutti i file vecchi, ci vogliono più giri (prima i file mai letti, poi i vecchi).
I file "solo online" vengono scaricati per la copia e poi rimessi solo online.

- Registro sul PC: `%LOCALAPPDATA%\StampaSiCopiaOneDrive\registro.txt`
- Per toglierlo: doppio clic di nuovo sul programma e scrivi `togli`.
- Nel gestionale si vede, per ogni PC, l'ultimo contatto e quanti file ha mandato. **Revoca** blocca subito la chiave.
- Se nessun PC copia da 24 ore compare un avviso.

## Sicurezza
- Il programma sui PC legge soltanto OneDrive: non modifica e non cancella niente. Se un file sparisce da OneDrive, sulla VM resta.
- La chiave di un PC permette solo di mandare file nella cartella OneDrive della VM (non legge dati, non cancella).
- Non mandare mai via chat o email password, il file `.env` o le esportazioni con i dati dei clienti.
- L'indirizzo `out.php` dell'area admin, se si apre senza login, espone dati dei clienti: segnalarlo all'informatico.
