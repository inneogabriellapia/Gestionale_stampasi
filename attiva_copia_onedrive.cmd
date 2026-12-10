@echo off
rem ======================================================================
rem  Gestionale StampaSi - copia di OneDrive dal PC al server (VM)
rem  Lancialo con doppio clic UNA volta su ogni PC che deve copiare.
rem  Non servono permessi di amministratore. Per toglierlo: lancialo di
rem  nuovo e scegli "togli".
rem ======================================================================
chcp 65001 >nul
set "SORGENTE=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=Join-Path $env:LOCALAPPDATA 'StampaSiCopiaOneDrive'; New-Item -ItemType Directory -Force -Path $d | Out-Null; $t=[IO.File]::ReadAllText($env:SORGENTE); $m='#'+'==PS1=='; $i=$t.LastIndexOf($m); [IO.File]::WriteAllText((Join-Path $d 'copia.ps1'), $t.Substring($i+$m.Length), (New-Object Text.UTF8Encoding $true))"
powershell -NoProfile -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\StampaSiCopiaOneDrive\copia.ps1" -Installa
echo.
pause
exit /b
#==PS1==
param([switch]$Installa)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$D = Join-Path $env:LOCALAPPDATA 'StampaSiCopiaOneDrive'
$Conf = Join-Path $D 'impostazioni.json'
$Log = Join-Path $D 'registro.txt'
$Ps1 = Join-Path $D 'copia.ps1'
$NomeAttivita = 'StampaSi copia OneDrive'
$MinutiMax = 50          # ogni giro dura al massimo 50 minuti: il resto al giro dopo

function Scrivi($testo) {
    $riga = (Get-Date -Format 'dd/MM/yyyy HH:mm:ss') + '  ' + $testo
    Write-Host $riga
    try {
        if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 2MB) { Move-Item $Log ($Log + '.vecchio') -Force }
        Add-Content -Path $Log -Value $riga -Encoding UTF8
    } catch {}
}

function TrovaOneDrive {
    $candidati = @()
    $candidati += Get-ChildItem $env:USERPROFILE -Directory -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'OneDrive - STAMPASI*' } | ForEach-Object { $_.FullName }
    if ($env:OneDriveCommercial) { $candidati += $env:OneDriveCommercial }
    foreach ($c in $candidati) {
        if ($c -and (Test-Path -LiteralPath $c)) {
            $ok = Get-ChildItem -LiteralPath $c -Directory -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match 'FATTUR|ORDIN' }
            if ($ok) { return $c }
        }
    }
    return $null
}

function Chiama($c, $percorso, $corpo, $tipo) {
    $param = @{ Uri = ($c.indirizzo.TrimEnd('/') + $percorso); Headers = @{ 'X-Chiave' = $c.chiave };
                UseBasicParsing = $true; TimeoutSec = 600 }
    if ($null -ne $corpo) {
        $param.Method = 'Post'; $param.Body = $corpo; $param.ContentType = $tipo
    }
    return Invoke-RestMethod @param
}

function Dettaglio($err) {
    $t = $err.Exception.Message
    try { if ($err.ErrorDetails -and $err.ErrorDetails.Message) {
        $d = ($err.ErrorDetails.Message -replace '<[^>]+>', ' ' -replace '\s+', ' ').Trim()
        if ($d.Length -gt 300) { $d = $d.Substring(0, 300) }
        $t += ' | ' + $d } } catch {}
    return $t
}

function Codice($err) {
    try { return [int]$err.Exception.Response.StatusCode } catch { return 0 }
}

function Json($oggetto) {
    # la virgola serve: senza, PowerShell restituisce i byte uno per uno (Object[]) e Invoke-RestMethod
    # li manda come testo "123 34 102 ..." -> il gestionale risponde "elenco non leggibile"
    return ,([Text.Encoding]::UTF8.GetBytes(($oggetto | ConvertTo-Json -Depth 5 -Compress)))
}

# ------------------------------------------------------------------ installazione (doppio clic)
if ($Installa) {
    Write-Host ''
    Write-Host '=== Gestionale StampaSi: copia di OneDrive verso il server ===' -ForegroundColor Cyan
    Write-Host ''
    $esistente = Get-ScheduledTask -TaskName $NomeAttivita -ErrorAction SilentlyContinue
    if ($esistente) {
        $s = Read-Host 'La copia e'' gia'' attiva su questo PC. Scrivi "togli" per toglierla, oppure premi Invio per reimpostarla'
        if ($s -eq 'togli') {
            Unregister-ScheduledTask -TaskName $NomeAttivita -Confirm:$false
            Remove-Item $Conf -ErrorAction SilentlyContinue
            Write-Host 'Copia tolta da questo PC.' -ForegroundColor Green
            exit 0
        }
    }
    $od = TrovaOneDrive
    if (-not $od) {
        Write-Host 'Non trovo la cartella "OneDrive - STAMPASI S.r.l" con le cartelle FATTURE/ORDINI su questo PC.' -ForegroundColor Red
        Write-Host 'Controlla che OneDrive sia sincronizzato e riprova.'
        exit 1
    }
    Write-Host "Cartella OneDrive trovata: $od"
    $prima = $null
    if (Test-Path $Conf) { try { $prima = Get-Content $Conf -Raw -Encoding UTF8 | ConvertFrom-Json } catch {} }
    $indPrima = 'http://10.61.61.14/gestionale'
    if ($prima -and $prima.indirizzo) { $indPrima = $prima.indirizzo }
    $ind = Read-Host "Indirizzo del gestionale (Invio = $indPrima)"
    if (-not $ind) { $ind = $indPrima }
    if ($prima -and $prima.chiave) {
        $chiave = (Read-Host 'Chiave di questo PC (Invio = tieni quella gia'' salvata)').Trim()
        if (-not $chiave) { $chiave = $prima.chiave }
    } else {
        $chiave = (Read-Host 'Chiave di questo PC (Leggi da OneDrive > Copia dai PC > Crea la chiave)').Trim()
    }
    $c = [pscustomobject]@{ indirizzo = $ind.TrimEnd('/'); chiave = $chiave; onedrive = $od }
    try {
        $r = Chiama $c '/copia-pc/stato/' $null $null
    } catch {
        Write-Host ('Collegamento al gestionale non riuscito: ' + (Dettaglio $_)) -ForegroundColor Red
        Write-Host 'Controlla indirizzo e chiave, e che il PC sia in ufficio o in VPN.'
        exit 1
    }
    Write-Host "Collegato al gestionale come: $($r.pc)" -ForegroundColor Green
    $c | ConvertTo-Json | Set-Content -Path $Conf -Encoding UTF8
    # la chiave resta leggibile solo da questo utente
    try { icacls $Conf /inheritance:r /grant:r "$($env:USERNAME):(F)" | Out-Null } catch {}

    $vbs = Join-Path $D 'avvia.vbs'
    $riga = 'CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""' + $Ps1 + '""", 0, False'
    Set-Content -Path $vbs -Value $riga -Encoding Unicode
    $azione = New-ScheduledTaskAction -Execute 'wscript.exe' -Argument ('"' + $vbs + '"')
    $quando = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 3650)
    $opzioni = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Register-ScheduledTask -TaskName $NomeAttivita -Action $azione -Trigger $quando -Settings $opzioni -Description 'Copia i file nuovi delle cartelle FATTURE e ORDINI di OneDrive sul gestionale StampaSi' -Force | Out-Null
    Start-ScheduledTask -TaskName $NomeAttivita
    Write-Host ''
    Write-Host 'Fatto. La copia e'' partita adesso in sottofondo e si ripete da sola ogni ora.' -ForegroundColor Green
    Write-Host 'La prima volta ci vuole piu'' tempo (manda prima i file nuovi, poi quelli vecchi).'
    Write-Host "Registro: $Log"
    exit 0
}

# ------------------------------------------------------------------ giro di copia (ogni ora)
$blocco = $null
try { $blocco = [IO.File]::Open((Join-Path $D 'in_corso.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
catch { exit 0 }      # c'e' gia' un giro in corso

try {
    $c = Get-Content $Conf -Raw -Encoding UTF8 | ConvertFrom-Json
    $root = $c.onedrive
    if (-not (Test-Path -LiteralPath $root)) { $root = TrovaOneDrive }
    if (-not $root) { Scrivi 'Cartella OneDrive non trovata: niente da copiare.'; exit 1 }
    $root = $root.TrimEnd('\')
    $inizio = Get-Date
    $epoca = [datetime]::new(1970, 1, 1, 0, 0, 0, [DateTimeKind]::Utc)
    try { $info = Chiama $c '/copia-pc/stato/' $null $null } catch { Scrivi ('Gestionale non raggiungibile: ' + (Dettaglio $_)); exit 1 }
    Scrivi 'Giro iniziato: preparo l''elenco dei file.'
    $maxByte = [int64]$info.max_mb * 1MB

    # 1. elenco dei file (le cartelle solo online non vengono scaricate per fare l'elenco)
    $tutti = @{}
    $voci = New-Object System.Collections.ArrayList
    Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match 'FATTUR|ORDIN' -and $_.Name -notmatch 'TIMBR' } | ForEach-Object {
            Get-ChildItem -LiteralPath $_.FullName -Recurse -File -Force -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -notlike '~$*' -and $_.Name -notlike '.*' -and $_.Name -notmatch '\.(tmp|lnk|ini)$' -and $_.Length -le $maxByte } |
                ForEach-Object {
                    $rel = $_.FullName.Substring($root.Length + 1).Replace('\', '/')
                    $m = [math]::Floor(($_.LastWriteTimeUtc - $epoca).TotalSeconds)
                    $tutti[$rel] = @($_.FullName, $m)
                    [void]$voci.Add([pscustomobject]@{ p = $rel; d = $_.Length; m = $m })
                }
        }

    # 2. il server dice quali gli mancano (prima i mai letti, poi i vecchi)
    Scrivi ("Trovati $($voci.Count) file nelle cartelle FATTURE e ORDINI: chiedo al gestionale quali mancano.")
    $nuovi = New-Object System.Collections.ArrayList
    $vecchi = New-Object System.Collections.ArrayList
    $rifiutati = 0
    function Chiedi($parte) {
        try {
            $r = Chiama $c '/copia-pc/elenco/' (Json @{ file = @($parte) }) 'application/json; charset=utf-8'
            foreach ($x in @($r.nuovi)) { if ($x) { [void]$nuovi.Add($x) } }
            foreach ($x in @($r.vecchi)) { if ($x) { [void]$vecchi.Add($x) } }
        } catch {
            $cod = Codice $_
            if ($cod -eq 403 -and $parte.Count -gt 1 -and -not ((Dettaglio $_) -match 'chiave')) { $cod = 400 }
            if (($cod -eq 400 -or $cod -eq 403 -or $cod -eq 413) -and $parte.Count -gt 1) {
                $meta = [math]::Floor($parte.Count / 2)
                Chiedi @($parte[0..($meta - 1)])
                Chiedi @($parte[$meta..($parte.Count - 1)])
            } elseif ($parte.Count -eq 1) {
                $script:rifiutati++
                Scrivi ('Saltato (rifiutato): ' + $parte[0].p + '  (' + (Dettaglio $_) + ')')
                if ($script:rifiutati -ge 50) { throw 'Troppi file rifiutati: controlla il registro e avvisa chi gestisce il gestionale.' }
            } else { throw }
        }
    }
    for ($i = 0; $i -lt $voci.Count; $i += 500) {
        Chiedi @($voci[$i..([math]::Min($i + 499, $voci.Count - 1))])
    }
    Scrivi ("Da mandare: $($nuovi.Count) file mai letti e $($vecchi.Count) gia' letti in passato.")
    $daMandare = @($nuovi) + @($vecchi)

    # 3. si mandano, uno alla volta
    $inviati = 0; $errori = 0; $difila = 0; $fatti = 0
    foreach ($rel in $daMandare) {
        if (((Get-Date) - $inizio).TotalMinutes -ge $MinutiMax) { break }
        $fatti++
        $f = $tutti[$rel][0]; $m = $tutti[$rel][1]
        try {
            $it = Get-Item -LiteralPath $f -Force
            $soloOnline = ([int64]$it.Attributes -band 0x400000) -ne 0 -or ([int64]$it.Attributes -band 0x1000) -ne 0
            $byte = [IO.File]::ReadAllBytes($f)           # se il file e' solo online, Windows lo scarica adesso
            $h = @{ 'X-Chiave' = $c.chiave; 'X-Percorso' = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($rel)); 'X-Modificato' = "$m" }
            Invoke-RestMethod -Uri ($c.indirizzo + '/copia-pc/file/') -Method Post -Headers $h -Body $byte -ContentType 'application/octet-stream' -UseBasicParsing -TimeoutSec 600 | Out-Null
            if ($soloOnline) { & attrib.exe -P +U "$f" 2>$null | Out-Null }   # torna "solo online": niente spazio occupato
            $inviati++; $difila = 0
        } catch {
            $errori++; $difila++
            $codice = Codice $_
            Scrivi ("Non mandato: $rel  (" + (Dettaglio $_) + ')')
            if ($codice -eq 403) { Scrivi 'Chiave revocata o non valida: rifai il doppio clic sul programma con una chiave nuova.'; break }
            if ($difila -ge 5) { Scrivi 'Troppi errori di fila: riprovo al prossimo giro.'; break }
        }
    }
    $restano = $daMandare.Count - $fatti + 0
    if ($restano -lt 0) { $restano = 0 }
    try { Chiama $c '/copia-pc/fine/' (Json @{ inviati = $inviati; errori = $errori; restano = $restano }) 'application/json; charset=utf-8' | Out-Null } catch {}
    Scrivi ("Giro finito: $($voci.Count) file controllati, $inviati mandati ($($nuovi.Count) nuovi e $($vecchi.Count) vecchi da mandare in totale), $errori non riusciti, $restano al prossimo giro.")
} catch {
    Scrivi ('Errore: ' + (Dettaglio $_))
} finally {
    if ($blocco) { $blocco.Close() }
}
