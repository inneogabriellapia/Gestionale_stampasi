# Portare il gestionale su una VM Windows

## Cosa chiedere a chi gestisce la VM (IT o fornitore)

1. **Come entrarci**: indirizzo per *Desktop remoto* (RDP), nome utente e password di un utente **amministratore**.
2. **Dove si trova**: in ufficio (rete interna) o nel cloud (Azure, AWS, Aruba...).
3. **Chi deve usare il gestionale**: solo i PC dell'ufficio, oppure anche da fuori. Da fuori serve una **VPN**:
   il gestionale NON va mai esposto direttamente su internet.
4. Che la VM abbia almeno **4 GB di RAM**, **2 processori** e **40 GB** liberi.

## Prima: sul PC attuale

1. Fai il backup del database (comando usato per l'azzeramento: crea `backup_prima_azzeramento.dump`, o rifallo
   con un altro nome subito prima del trasloco).
2. Copia sulla VM (con Desktop remoto puoi trascinare i file, oppure una chiavetta / cartella condivisa):
   - la cartella `gestionale_stampasi` interna (quella con `manage.py`) **senza** `.venv`, `db.sqlite3` e `.env`;
   - il file `.dump` del backup.
3. Tieni aperto il `.env` del PC attuale: sulla VM ti serviranno le righe `S3_...` (chiavi di Supabase).
   **Non mandarle via email o chat.**

## Sulla VM

1. Menu Start → scrivi *PowerShell* → tasto destro → **Esegui come amministratore**.
2. Entra nella cartella copiata, ad esempio:
   ```
   cd C:\gestionale_stampasi
   ```
3. Lancia l'installazione indicando il backup:
   ```
   powershell -ExecutionPolicy Bypass -File .\installa_vm.ps1 -Backup "C:\backup_prima_azzeramento.dump"
   ```
   Lo script, passo per passo:
   - installa Python 3.12 e PostgreSQL 16 se mancano (per PostgreSQL ti fa scegliere la password dell'utente
     `postgres`: annotala);
   - prepara il gestionale e crea il `.env` con una password del database casuale;
   - apre il Blocco note per incollare le righe `S3_...` di Supabase;
   - crea il database, ripristina il backup e lo aggiorna;
   - fa partire il gestionale **da solo a ogni accensione** della VM (ti chiede utente e password Windows);
   - apre la porta 8000 **solo ai computer della rete locale**.
4. Alla fine mostra l'indirizzo, es. `http://10.0.0.15:8000/`: aprilo dagli altri PC.

## OneDrive sulla VM

Per "Leggi da OneDrive" il gestionale legge la OneDrive **del PC su cui gira**:
1. Accedi alla VM con l'utente indicato al passo 6 dello script e apri **OneDrive** con l'account aziendale.
2. Sulla cartella OneDrive: tasto destro → **Mantieni sempre su questo dispositivo**.
3. Se la cartella non viene trovata da sola, scrivi nel `.env` la riga `ONEDRIVE_DIR=C:\Users\...\OneDrive - Vivasi SRL`.

## Comandi utili sulla VM

- Fermare / riavviare il gestionale: **Utilità di pianificazione** → *Gestionale StampaSi* → Termina / Esegui.
- Aggiornamenti: come sul PC (Expand-Archive + Copy-Item + `migrate`), poi riavvia l'attività.
