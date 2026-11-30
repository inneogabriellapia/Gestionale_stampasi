# =====================================================================
#  Installazione del gestionale StampaSi su una VM Windows
#
#  Uso (PowerShell aperto COME AMMINISTRATORE, nella cartella con manage.py):
#     powershell -ExecutionPolicy Bypass -File .\installa_vm.ps1 -Backup "C:\percorso\backup.dump"
#  -Backup  : il file .dump fatto sul PC attuale (facoltativo: senza, il database parte vuoto)
#  -Porta   : porta del gestionale (predefinita 8000)
#
#  Cosa fa: installa Python e PostgreSQL se mancano, prepara l'ambiente, crea il database con una
#  password casuale, ripristina il backup, avvia il gestionale da solo all'accensione della VM e apre la
#  porta SOLO ai computer della rete locale.
# =====================================================================
param([string]$Backup = "", [int]$Porta = 8000)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Passo($testo) { Write-Host "`n=== $testo" -ForegroundColor Cyan }
function Errore($testo) { Write-Host "`nERRORE: $testo" -ForegroundColor Red; exit 1 }
function AggiornaPath {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}
function LeggiEnv {
    $e = @{}
    if (Test-Path .env) {
        Get-Content .env -Encoding UTF8 | Where-Object { $_ -match '^\s*[A-Z_]+\s*=' } | ForEach-Object {
            $k, $v = $_ -split '=', 2; $e[$k.Trim()] = $v.Trim().Trim('"').Trim("'")
        }
    }
    return $e
}
function ScriviEnv($chiave, $valore) {
    $righe = [System.Collections.Generic.List[string]](Get-Content .env -Encoding UTF8)
    $trovata = $false
    for ($i = 0; $i -lt $righe.Count; $i++) {
        if ($righe[$i] -match "^\s*#?\s*$chiave\s*=") { $righe[$i] = "$chiave=$valore"; $trovata = $true; break }
    }
    if (-not $trovata) { $righe.Add("$chiave=$valore") }
    [IO.File]::WriteAllLines((Join-Path $PSScriptRoot ".env"), $righe)     # UTF-8 senza BOM
}

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Errore "apri PowerShell con il tasto destro -> 'Esegui come amministratore' e riprova." }
if (-not (Test-Path manage.py)) { Errore "lancia lo script dalla cartella che contiene manage.py." }
if ($Backup -and -not (Test-Path $Backup)) { Errore "non trovo il file di backup $Backup" }

# ---------------------------------------------------------------- 1. Python
Passo "1/7 Python 3.12"
AggiornaPath
$haPython = $false
try { & py -3.12 --version | Out-Null; $haPython = ($LASTEXITCODE -eq 0) } catch { }
if (-not $haPython) {
    Write-Host "Installo Python 3.12..."
    winget install -e --id Python.Python.3.12 --scope machine --accept-package-agreements --accept-source-agreements
    AggiornaPath
    try { & py -3.12 --version | Out-Null } catch { Errore "installa Python 3.12 da https://www.python.org (spunta 'Add to PATH') e rilancia lo script." }
}
& py -3.12 --version

# ---------------------------------------------------------------- 2. PostgreSQL
Passo "2/7 PostgreSQL"
$pgbin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin" -Directory -ErrorAction SilentlyContinue |
    Sort-Object { [int]($_.Parent.Name -replace '\D', '') } | Select-Object -Last 1
if (-not $pgbin) {
    Write-Host "Installo PostgreSQL 16. Durante l'installazione scegli una password per l'utente 'postgres' e ANNOTALA." -ForegroundColor Yellow
    winget install -e --id PostgreSQL.PostgreSQL.16 --accept-package-agreements --accept-source-agreements
    $pgbin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin" -Directory -ErrorAction SilentlyContinue | Select-Object -Last 1
    if (-not $pgbin) { Errore "installa PostgreSQL da https://www.postgresql.org/download/windows/ e rilancia lo script." }
}
$psql = Join-Path $pgbin.FullName "psql.exe"
$pgrestore = Join-Path $pgbin.FullName "pg_restore.exe"
Write-Host "PostgreSQL: $($pgbin.FullName)"

# ---------------------------------------------------------------- 3. ambiente Python
Passo "3/7 Ambiente del gestionale"
if (-not (Test-Path .venv\Scripts\python.exe)) { & py -3.12 -m venv .venv }
& .venv\Scripts\python -m pip install --upgrade pip -q
& .venv\Scripts\pip install -r requirements.txt -q
if ($LASTEXITCODE -ne 0) { Errore "installazione dei pacchetti non riuscita (serve la connessione a internet)." }

# ---------------------------------------------------------------- 4. .env
Passo "4/7 File .env"
if (-not (Test-Path .env)) {
    Copy-Item .env.example .env
    Write-Host "Creato .env dal modello."
}
$env_ = LeggiEnv
if (-not $env_["DB_PASSWORD"] -or $env_["DB_PASSWORD"] -like "metti-qui*") {
    ScriviEnv "DB_PASSWORD" ([guid]::NewGuid().ToString("N"))
    Write-Host "Password del database generata (casuale) e scritta nel .env."
}
ScriviEnv "DB_ENGINE" "postgresql"
if (-not $env_["DB_NAME"]) { ScriviEnv "DB_NAME" "stampasi" }
if (-not $env_["DB_USER"]) { ScriviEnv "DB_USER" "stampasi" }
if (-not $env_["DB_HOST"]) { ScriviEnv "DB_HOST" "localhost" }
ScriviEnv "DEBUG" "0"
$env_ = LeggiEnv
if (-not $env_["S3_ACCESS_KEY_ID"]) {
    Write-Host "Mancano le chiavi di Supabase (righe S3_...). Si apre il Blocco note: copiale dal .env del PC attuale, salva e chiudi." -ForegroundColor Yellow
    Start-Process notepad.exe .env -Wait
    $env_ = LeggiEnv
}

# ---------------------------------------------------------------- 5. database
Passo "5/7 Database"
$admin_pw = Read-Host "Password dell'utente 'postgres' (scelta all'installazione di PostgreSQL)" -AsSecureString
$env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($admin_pw))
$db = $env_["DB_NAME"]; $utente = $env_["DB_USER"]; $pw = $env_["DB_PASSWORD"].Replace("'", "''")
$esiste = & $psql -h localhost -U postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname='$utente'"
if ($LASTEXITCODE -ne 0) { Remove-Item Env:PGPASSWORD; Errore "password di 'postgres' sbagliata." }
if ($esiste -ne "1") { & $psql -h localhost -U postgres -c "CREATE ROLE `"$utente`" LOGIN PASSWORD '$pw'" | Out-Null }
else { & $psql -h localhost -U postgres -c "ALTER ROLE `"$utente`" LOGIN PASSWORD '$pw'" | Out-Null }
$esiste = & $psql -h localhost -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$db'"
if ($esiste -ne "1") { & $psql -h localhost -U postgres -c "CREATE DATABASE `"$db`" OWNER `"$utente`" ENCODING 'UTF8'" | Out-Null }
Remove-Item Env:PGPASSWORD

if ($Backup) {
    Write-Host "Ripristino il backup $Backup ..."
    $env:PGPASSWORD = $env_["DB_PASSWORD"]
    & $pgrestore -h localhost -U $utente -d $db --no-owner --no-privileges --clean --if-exists $Backup
    Remove-Item Env:PGPASSWORD
}
& .venv\Scripts\python manage.py migrate
if ($LASTEXITCODE -ne 0) { Errore "aggiornamento del database non riuscito." }
& .venv\Scripts\python manage.py collectstatic --noinput | Out-Null
if (-not $Backup) {
    Write-Host "Database nuovo: crea l'utente amministratore del gestionale." -ForegroundColor Yellow
    & .venv\Scripts\python manage.py createsuperuser
}

# ---------------------------------------------------------------- 6. avvio automatico
Passo "6/7 Avvio automatico all'accensione della VM"
Write-Host "Il gestionale girerà con l'utente Windows indicato qui (serve per leggere la sua OneDrive)."
$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Utente e password Windows con cui far girare il gestionale"
$azione = New-ScheduledTaskAction -Execute (Join-Path $PSScriptRoot ".venv\Scripts\python.exe") -Argument "avvia_server.py $Porta" -WorkingDirectory $PSScriptRoot
$avvio = New-ScheduledTaskTrigger -AtStartup
$opzioni = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable
Register-ScheduledTask -TaskName "Gestionale StampaSi" -Action $azione -Trigger $avvio -Settings $opzioni `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Highest -Force | Out-Null

# ---------------------------------------------------------------- 7. rete
Passo "7/7 Firewall: porta $Porta aperta solo alla rete locale"
Get-NetFirewallRule -DisplayName "Gestionale StampaSi" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName "Gestionale StampaSi" -Direction Inbound -Protocol TCP -LocalPort $Porta `
    -RemoteAddress LocalSubnet -Action Allow -Profile Any | Out-Null

Start-ScheduledTask -TaskName "Gestionale StampaSi"
Start-Sleep -Seconds 8
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" }).IPAddress
Write-Host "`nFATTO. Il gestionale si avvia da solo a ogni accensione della VM." -ForegroundColor Green
Write-Host "Indirizzo da aprire nel browser dagli altri computer:"
$ip | ForEach-Object { Write-Host "   http://$($_):$Porta/" -ForegroundColor Green }
Write-Host "Ricorda: OneDrive deve essere installato e collegato sulla VM con l'utente aziendale (vedi GUIDA_VM.md)."
