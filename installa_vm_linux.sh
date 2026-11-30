#!/usr/bin/env bash
# =====================================================================
#  Installazione del gestionale StampaSi su una macchina virtuale LINUX (Ubuntu 22.04 / 24.04)
#
#  Uso (nella cartella con manage.py):
#      bash installa_vm_linux.sh                         -> database nuovo e vuoto
#      bash installa_vm_linux.sh dati_per_vm.json.gz     -> con i dati esportati dal PC (esporta_per_vm)
#
#  Funziona anche SENZA sudo: in quel caso usa il database SQLite (va bene per un ufficio) e avvia il
#  gestionale con l'utente attuale. Con sudo installa PostgreSQL, il servizio di sistema e il firewall.
#  Si può rilanciare: non cancella nulla e non duplica i dati.
# =====================================================================
set -euo pipefail
cd "$(dirname "$0")"
DATI="${1:-}"
PORTA="${PORTA:-8000}"
VERDE='\033[1;32m'; GIALLO='\033[1;33m'; ROSSO='\033[1;31m'; CIANO='\033[1;36m'; NORMALE='\033[0m'
passo()  { echo -e "\n${CIANO}=== $*${NORMALE}"; }
ok()     { echo -e "${VERDE}$*${NORMALE}"; }
avviso() { echo -e "${GIALLO}$*${NORMALE}"; }
errore() { echo -e "\n${ROSSO}ERRORE: $*${NORMALE}"; exit 1; }

[ -f manage.py ] || errore "lancia lo script dentro la cartella del gestionale (quella con manage.py)."
[ -z "$DATI" ] || [ -f "$DATI" ] || errore "file dei dati non trovato: $DATI"

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
NOME=$(hostname)
SUDO=0
if sudo -n true 2>/dev/null; then SUDO=1; fi

# ---------------------------------------------------------------- 1. Python
passo "1/6 Python"
command -v python3 >/dev/null || errore "python3 non c'è: chiedi all'IT di installare python3."
python3 --version
if [ $SUDO = 1 ]; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq python3-venv python3-pip postgresql postgresql-contrib >/dev/null
  ok "python3-venv e PostgreSQL installati"
fi

# ---------------------------------------------------------------- 2. ambiente
passo "2/6 Ambiente Python (.venv)"
if [ ! -x .venv/bin/python ]; then
  if ! python3 -m venv .venv 2>/dev/null; then
    rm -rf .venv
    avviso "python3-venv non installato: uso virtualenv scaricato da internet (non serve sudo)"
    python3 -c "import urllib.request; urllib.request.urlretrieve('https://bootstrap.pypa.io/virtualenv.pyz', '/tmp/virtualenv.pyz')"
    python3 /tmp/virtualenv.pyz -q .venv
  fi
fi
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt
ok "componenti installati"

# ---------------------------------------------------------------- 3. file .env
passo "3/6 Impostazioni (.env)"
scrivi_env() {   # chiave valore: aggiunge o sostituisce la riga, senza toccare il resto
  local k="$1" v="$2"
  touch .env; chmod 600 .env
  if grep -qE "^\s*#?\s*$k\s*=" .env; then
    python3 - "$k" "$v" <<'PY'
import re, sys
k, v = sys.argv[1], sys.argv[2]
righe = open(".env", encoding="utf-8").read().splitlines()
fatto = False
for i, r in enumerate(righe):
    if not fatto and re.match(r"^\s*#?\s*" + re.escape(k) + r"\s*=", r):
        righe[i] = f"{k}={v}"; fatto = True
open(".env", "w", encoding="utf-8").write("\n".join(righe) + "\n")
PY
  else
    echo "$k=$v" >> .env
  fi
}
leggi_env() { grep -E "^\s*$1\s*=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true; }

if [ ! -f .env ] || [ -z "$(leggi_env SECRET_KEY)" ]; then
  scrivi_env SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
fi
scrivi_env DEBUG 0
scrivi_env ACCESSO_DA_RETE 1
scrivi_env ALLOWED_HOSTS "localhost,127.0.0.1,$IP,$NOME"
[ -n "$(leggi_env BACKUP_AUTOMATICO)" ] || scrivi_env BACKUP_AUTOMATICO 1

# ---------------------------------------------------------------- 4. database
passo "4/6 Database"
if [ $SUDO = 1 ] && command -v psql >/dev/null; then
  if [ "$(leggi_env DB_ENGINE)" != "postgresql" ]; then
    PW=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
    sudo -u postgres psql -qtc "SELECT 1 FROM pg_roles WHERE rolname='stampasi'" | grep -q 1 \
      && sudo -u postgres psql -qc "ALTER ROLE stampasi WITH LOGIN PASSWORD '$PW'" \
      || sudo -u postgres psql -qc "CREATE ROLE stampasi WITH LOGIN PASSWORD '$PW'"
    sudo -u postgres psql -qtc "SELECT 1 FROM pg_database WHERE datname='stampasi'" | grep -q 1 \
      || sudo -u postgres psql -qc "CREATE DATABASE stampasi OWNER stampasi ENCODING 'UTF8' TEMPLATE template0"
    scrivi_env DB_ENGINE postgresql; scrivi_env DB_NAME stampasi; scrivi_env DB_USER stampasi
    scrivi_env DB_PASSWORD "$PW"; scrivi_env DB_HOST localhost; scrivi_env DB_PORT 5432
    ok "PostgreSQL pronto (utente stampasi, password casuale salvata solo nel file .env)"
  else
    ok "PostgreSQL già impostato nel file .env"
  fi
else
  [ -n "$(leggi_env DB_ENGINE)" ] || scrivi_env DB_ENGINE sqlite
  avviso "Senza sudo: database SQLite (file db.sqlite3). Quando l'IT installa PostgreSQL basta rilanciare lo script."
fi
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py collectstatic --noinput -v 0 || true

# ---------------------------------------------------------------- 5. dati
passo "5/6 Dati"
VUOTO=$(.venv/bin/python manage.py shell -c "from fatture.models import Fattura; from django.contrib.auth.models import User; print(int(not Fattura.objects.exists() and not User.objects.exists()))" 2>/dev/null | tail -1)
if [ -n "$DATI" ]; then
  if [ "$VUOTO" = "1" ]; then
    echo "Carico i dati dal PC (qualche minuto)…"
    .venv/bin/python manage.py flush --noinput
    .venv/bin/python manage.py loaddata "$DATI"
    ok "dati caricati"
  else
    avviso "Il database contiene già dei dati: NON carico $DATI (per non creare doppioni)."
  fi
elif [ "$VUOTO" = "1" ]; then
  .venv/bin/python manage.py inizializza || true
  echo "Crea l'utente amministratore:"
  .venv/bin/python manage.py createsuperuser
fi

# ---------------------------------------------------------------- 6. avvio automatico
passo "6/6 Avvio automatico"
CARTELLA=$(pwd)
if [ $SUDO = 1 ]; then
  sudo tee /etc/systemd/system/gestionale-stampasi.service >/dev/null <<EOF
[Unit]
Description=Gestionale StampaSi
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$CARTELLA
ExecStart=$CARTELLA/.venv/bin/python avvia_server.py $PORTA
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
  sudo systemctl daemon-reload
  sudo systemctl enable --now gestionale-stampasi
  sudo systemctl restart gestionale-stampasi
  if command -v ufw >/dev/null && sudo ufw status | grep -q "Status: active"; then
    for rete in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do sudo ufw allow from "$rete" to any port "$PORTA" proto tcp >/dev/null; done
    ok "firewall: porta $PORTA aperta solo alle reti interne"
  fi
  ok "servizio di sistema attivo: parte da solo all'accensione della VM"
else
  mkdir -p "$HOME/.config/systemd/user"
  cat > "$HOME/.config/systemd/user/gestionale-stampasi.service" <<EOF
[Unit]
Description=Gestionale StampaSi

[Service]
WorkingDirectory=$CARTELLA
ExecStart=$CARTELLA/.venv/bin/python avvia_server.py $PORTA
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF
  if systemctl --user daemon-reload 2>/dev/null && systemctl --user enable --now gestionale-stampasi 2>/dev/null; then
    systemctl --user restart gestionale-stampasi
    ok "gestionale avviato come servizio dell'utente $USER"
    if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
      avviso "ATTENZIONE: senza 'linger' il gestionale si ferma quando chiudi la sessione e non riparte da solo."
      avviso "Chiedi all'IT di eseguire una volta:  sudo loginctl enable-linger $USER"
    fi
  else
    avviso "systemd utente non disponibile: avvio in sottofondo con nohup"
    pkill -f "avvia_server.py $PORTA" 2>/dev/null || true
    nohup .venv/bin/python avvia_server.py "$PORTA" > gestionale.log 2>&1 &
    ( crontab -l 2>/dev/null | grep -v "avvia_server.py"; echo "@reboot cd $CARTELLA && .venv/bin/python avvia_server.py $PORTA > gestionale.log 2>&1" ) | crontab - 2>/dev/null \
      && ok "riavvio automatico all'accensione impostato (crontab)" \
      || avviso "crontab non disponibile: dopo un riavvio della VM rilancia questo script"
  fi
fi

sleep 4
if python3 -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$PORTA/accedi/', timeout=10)" 2>/dev/null; then
  ok "\nIl gestionale risponde."
else
  avviso "\nIl gestionale non risponde ancora: aspetta un minuto. Se continua, guarda gli errori con:"
  avviso "   journalctl -u gestionale-stampasi -n 50   (oppure: tail -50 gestionale.log)"
fi
PREFISSO=$(leggi_env URL_PREFISSO | tr -d '/')
if [ -n "$PREFISSO" ]; then
  echo -e "\nApri dal browser dei computer dell'ufficio:  ${VERDE}http://$IP/$PREFISSO/${NORMALE}   (tramite il proxy nginx)"
else
  echo -e "\nApri dal browser dei computer dell'ufficio:  ${VERDE}http://$IP:$PORTA${NORMALE}"
fi
echo "La porta $PORTA deve essere raggiungibile SOLO dalla rete interna/VPN (mai da internet)."
