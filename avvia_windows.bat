@echo off
REM Primo avvio su Windows: crea l'ambiente, installa, prepara il database e apre il programma.
cd /d %~dp0
if not exist .venv (
  py -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  .venv\Scripts\python manage.py migrate
  .venv\Scripts\python manage.py inizializza
  echo.
  echo Crea ora l'utente amministratore:
  .venv\Scripts\python manage.py createsuperuser
)
.venv\Scripts\pip install -q -r requirements.txt
.venv\Scripts\python manage.py migrate
REM Apre la porta 8000 nel firewall di Windows per gli altri PC della rete (riesce solo se avviato come amministratore)
netsh advfirewall firewall show rule name="Gestionale StampaSi" >nul 2>&1 || netsh advfirewall firewall add rule name="Gestionale StampaSi" dir=in action=allow protocol=TCP localport=8000 profile=private,domain >nul 2>&1
start "" http://127.0.0.1:8000/
.venv\Scripts\python avvia_server.py 8000
