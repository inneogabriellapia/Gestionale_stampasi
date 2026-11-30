#!/usr/bin/env bash
# Primo avvio su Mac/Linux: crea l'ambiente, installa, prepara il database e avvia il programma.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
  .venv/bin/python manage.py migrate
  .venv/bin/python manage.py inizializza
  echo "Crea ora l'utente amministratore:"
  .venv/bin/python manage.py createsuperuser
fi
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python avvia_server.py 8000
