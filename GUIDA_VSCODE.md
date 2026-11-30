# Gestionale StampaSi in Visual Studio Code

Per leggere questa guida impaginata premi **Ctrl+Shift+V**.

---

## 1. Aprire il progetto: il passaggio più importante

1. **File → Open Folder…** (Apri cartella)
2. Scegli la cartella che contiene `manage.py`:
   `Desktop\gestionale_stampasi (1)\gestionale_stampasi`
3. **Non** aprire la cartella esterna `gestionale_stampasi (1)`: i comandi pronti non comparirebbero e il terminale partirebbe nel posto sbagliato.
4. Se VS Code chiede *"Do you trust the authors?"* rispondi **Yes**. Se propone l'estensione **Python**, installala.

## 2. I comandi pronti (senza scrivere niente)

Menu **Terminal → Run Task…** (Esegui attività), oppure **Ctrl+Shift+P** → scrivi `Run Task` → Invio. Poi scegli:

| Comando | Cosa fa |
|---|---|
| **1. Avvia il gestionale** | lo accende. Lascia aperto quel terminale |
| **2. Apri il gestionale nel browser** | apre http://127.0.0.1:8000 |
| **3. Controlla collegamenti** | verifica database e Supabase (devono risultare **OK**) |
| **4. Installa aggiornamento** | prende l'ultimo `aggiornamento_*.zip` dal **Desktop** o da **Download** e lo installa |
| **5. Passa a PostgreSQL** | crea database e utente, copia tutti i dati, aggiorna il `.env` (chiede la password di *postgres*) |
| **6. OneDrive: analisi** | conta file e spazio da copiare |
| **7. OneDrive: copia tutto su Supabase** | copia cartelle e file (si può anche fare dalla pagina *Copia da OneDrive*) |
| **8. Backup del database adesso** | copia di sicurezza su Supabase |
| **9. Sposta i documenti locali su Supabase** | per i documenti salvati prima del collegamento |
| **10. Crea un utente amministratore** | nuovo accesso con tutti i permessi |
| Prima installazione | crea l'ambiente `.venv` e installa tutto (solo su un PC nuovo) |
| Aggiorna librerie e database | dopo aver copiato a mano dei file nuovi |

## 3. Il terminale

- Si apre dal menu **View → Terminal**. Il **+** in alto a destra del pannello apre un secondo terminale.
- Il terminale dove gira il gestionale resta "fermo": è normale. **Non premere Ctrl+C lì**, altrimenti il gestionale si spegne.
- Per gli altri comandi usa un secondo terminale. La riga deve finire con `...\gestionale_stampasi>`.
- Se non è così: `cd "$HOME\Desktop\gestionale_stampasi (1)\gestionale_stampasi"`

## 4. Il file `.env`

- Lo trovi nell'elenco dei file a sinistra. Ogni riga è `NOME=valore`, senza spazi e senza virgolette. Le righe che iniziano con `#` sono commenti.
- Dopo una modifica salva (**Ctrl+S**) e riavvia il gestionale.
- Contiene password e chiavi: non mandarlo, non fotografarlo, non metterlo su OneDrive.
- Riga temporanea per la copia da OneDrive (va tolta a copia finita):
  `ONEDRIVE_DIR=C:\Users\gabriella.inneo\OneDrive - Vivasi SRL`

## 5. Problemi frequenti

| Cosa vedi | Cosa fare |
|---|---|
| `'py' non è riconosciuto` | reinstalla Python da python.org spuntando **Add python.exe to PATH**, poi riapri VS Code |
| `Impossibile caricare il modulo '.venv'` | manca `.venv`: esegui il comando pronto **Prima installazione** |
| `Unknown command` o `manage.py` non trovato | sei nella cartella sbagliata (vedi il punto 3) |
| La pagina non si apre | il gestionale è spento: comando **1. Avvia il gestionale** |
| S3 `getaddrinfo failed` | `S3_ENDPOINT` sbagliato nel `.env` |
| S3 `SignatureDoesNotMatch` | regione o chiavi S3 sbagliate: ricopiale da Supabase |
| Grafica vecchia dopo un aggiornamento | **Ctrl+F5** nel browser |

Dentro il gestionale, il pulsante **?** in alto spiega la pagina che stai guardando. La guida completa è nel menu, alla voce **Guida e aiuto**.
