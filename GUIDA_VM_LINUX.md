# Gestionale StampaSi sulla macchina virtuale Linux (Ubuntu)

## Cosa serve dall'IT

1. **sudo per l'utente `stadm`**, oppure che l'IT installi `python3-venv` e `postgresql`. Senza sudo il gestionale funziona lo stesso con il database SQLite.
2. **Un modo per copiare i file sulla VM**: caricamento file di Guacamole (SFTP) oppure una cartella condivisa.
3. **La porta 8000** raggiungibile dai computer dell'ufficio, solo dalla rete interna o dalla VPN, mai da internet.
4. Senza sudo: `sudo loginctl enable-linger stadm`, una volta sola, così il gestionale resta acceso anche quando chiudi Guacamole.

## Sul PC di adesso: esportare i dati

Nella finestra di PowerShell del gestionale, a server fermo (Ctrl + C):

```powershell
.venv\Scripts\python manage.py esporta_per_vm
```

Crea `archivio\dati_per_vm.json.gz`. Contiene dati dei clienti: non mandarlo per email e cancellalo dopo il passaggio.

## Sulla VM: installare

1. Copia sulla VM lo zip dell'aggiornamento e `dati_per_vm.json.gz`, per esempio nella cartella home di `stadm`.
2. Nel terminale della VM:

```bash
cd ~
python3 -m zipfile -e aggiornamento_v49_completo.zip .
cd gestionale_stampasi
bash installa_vm_linux.sh ~/dati_per_vm.json.gz
```

Alla fine lo script scrive l'indirizzo da aprire nel browser, per esempio `http://10.61.61.14:8000`. Entri con gli stessi utenti e password del PC.

## Aggiornamenti successivi

```bash
cd ~
python3 -m zipfile -e aggiornamento_vNN_completo.zip .
cd gestionale_stampasi
bash installa_vm_linux.sh
```

Lo script non cancella e non duplica i dati, e riavvia il gestionale da solo.

## Controllare che funzioni

- Con sudo: `systemctl status gestionale-stampasi` e gli errori con `journalctl -u gestionale-stampasi -n 50`.
- Senza sudo: `systemctl --user status gestionale-stampasi`, oppure `tail -50 gestionale.log`.

## OneDrive

Su Linux OneDrive non si sincronizza da solo. Finché l'IT non configura un collegamento a OneDrive sulla VM, la lettura delle cartelle OneDrive continua a farla il PC. I PDF letti da OneDrive si aprono dal PC, mentre i dati (fatture, importi, margini) sono già tutti sulla VM.
