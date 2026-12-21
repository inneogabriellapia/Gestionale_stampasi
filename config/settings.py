"""
Impostazioni del gestionale StampaSi.

I valori sensibili si leggono dalle variabili d'ambiente (vedi file .env.example).
Senza configurazione il programma usa un database SQLite locale: comodo per
provarlo su un solo PC. In produzione impostare DB_ENGINE=postgresql.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file():
    """Carica un eventuale file .env accanto a manage.py (formato CHIAVE=valore)."""
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    lette = set()
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key in lette:
            # vale solo la prima riga: le altre si ignorano, ma lo si dice (es. due DB_ENGINE)
            ENV_DOPPIE.append(key)
            continue
        lette.add(key)
        os.environ.setdefault(key, value.strip().strip('"').strip("'"))


ENV_DOPPIE = []          # chiavi scritte più volte nel .env (mostrate da "manage.py stato_sistema")
_load_env_file()
if ENV_DOPPIE:
    import sys as _sys
    print(f"ATTENZIONE: nel file .env ci sono righe doppie per {', '.join(sorted(set(ENV_DOPPIE)))}: "
          "vale solo la PRIMA. Cancella le altre.", file=_sys.stderr)

# Durante i test automatici non si usa mai l'archivio S3 vero (i test che servono usano un S3 finto)
import sys as _sys
IN_TEST = len(_sys.argv) > 1 and _sys.argv[1] == "test"
# Il Cruscotto tiene pronti i numeri in memoria e li ricalcola in sottofondo (nei test si ricalcola ogni volta)
CRUSCOTTO_IN_MEMORIA = not IN_TEST
if IN_TEST:
    for _k in ("S3_ENDPOINT", "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY"):
        os.environ[_k] = ""

def _chiave_segreta():
    """Usa SECRET_KEY dal .env; altrimenti ne genera una casuale al primo avvio e la conserva in .secret_key."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    percorso = BASE_DIR / ".secret_key"
    if not percorso.exists():
        import secrets

        percorso.write_text(secrets.token_urlsafe(50), encoding="utf-8")
    return percorso.read_text(encoding="utf-8").strip()


SECRET_KEY = _chiave_segreta()
# In rete il programma gira con DEBUG spento (nessun dettaglio tecnico mostrato in caso di errore)
DEBUG = os.environ.get("DEBUG", "0") == "1"


def indirizzi_locali():
    """Indirizzi IP di questo computer nella rete aziendale (servono agli altri PC per collegarsi)."""
    import socket

    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # non invia dati: serve solo a scoprire l'interfaccia di rete
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            ips.add(ip)
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def _nome_computer():
    import socket

    try:
        return socket.gethostname()
    except OSError:
        return ""


# Nomi/indirizzi con cui il programma può essere raggiunto. Oltre a quelli indicati in .env vengono
# aggiunti automaticamente gli IP di rete e il nome di questo computer, così gli altri PC dell'ufficio
# possono collegarsi con http://<IP-del-server>:8000 senza altre configurazioni.
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
if os.environ.get("ACCESSO_DA_RETE", "1") == "1" and "*" not in ALLOWED_HOSTS:
    ALLOWED_HOSTS += [h for h in indirizzi_locali() + [_nome_computer(), _nome_computer().lower() + ".local"]
                      if h and h not in ALLOWED_HOSTS]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

# Accesso consentito solo da questi computer (IP singoli o reti, es. 192.168.1.20, 192.168.1.0/24).
# Vuoto = nessun limite. Gli elenchi si possono gestire anche da Amministrazione → Computer autorizzati.
# Il computer su cui gira il programma (127.0.0.1) è sempre ammesso, per non restare chiusi fuori.
IP_CONSENTITI = [i.strip() for i in os.environ.get("IP_CONSENTITI", "").split(",") if i.strip()]
# Impostare a 1 solo se il programma sta dietro un proxy (nginx) che passa l'IP vero in X-Forwarded-For
DIETRO_PROXY = os.environ.get("DIETRO_PROXY", "0") == "1"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "anagrafiche",
    "prodotti",
    "ordini",
    "fatture",
    "margini",
    "web",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "web.sicurezza.IntestazioniSicurezzaMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "web.middleware.ControlloIPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "web.middleware.contesto_rete",
                "web.contesto.globale",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------- database
# PostgreSQL: DB_ENGINE=postgresql nel file .env. Può essere installato sul server dell'ufficio
# oppure essere il database del progetto Supabase (DB_HOST=db.<id>.supabase.co, DB_SSLMODE=require).
if os.environ.get("DB_ENGINE", "sqlite") == "postgresql":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("DB_NAME", "stampasi"),
            "USER": os.environ.get("DB_USER", "stampasi"),
            "PASSWORD": os.environ.get("DB_PASSWORD", ""),
            "HOST": os.environ.get("DB_HOST", "localhost"),
            "PORT": os.environ.get("DB_PORT", "5432"),
            "CONN_MAX_AGE": 60,
            "CONN_HEALTH_CHECKS": True,
            "OPTIONS": {
                "connect_timeout": 10,
                # "require" se il database è su un altro computer/servizio
                "sslmode": os.environ.get("DB_SSLMODE", "prefer"),
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            # la lettura OneDrive scrive mentre si usano le pagine: WAL permette di leggere durante le scritture
            # e "timeout" fa aspettare il proprio turno invece di dare "database is locked"
            "OPTIONS": {
                "timeout": 30,
                "transaction_mode": "IMMEDIATE",
                "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=30000;",
            },
        }
    }

# ---------------------------------------------------------------- archivio documenti (Supabase Storage S3)
# Documenti (PDF, XML, visual) e backup vengono salvati in un bucket S3 PRIVATO di Supabase.
# Dal pannello Supabase: Storage -> crea un bucket privato (es. "gestionale");
# Project Settings -> Storage -> S3 Connection -> endpoint, regione e "New access key".
S3_ENDPOINT = os.environ.get("S3_ENDPOINT", "").strip()          # https://<id>.supabase.co/storage/v1/s3
S3_REGION = os.environ.get("S3_REGION", "eu-central-1").strip()
S3_BUCKET = os.environ.get("S3_BUCKET", "gestionale").strip()
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "").strip()
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "").strip()
S3_PREFISSO_DOCUMENTI = os.environ.get("S3_PREFISSO_DOCUMENTI", "documenti").strip()
S3_PREFISSO_BACKUP = os.environ.get("S3_PREFISSO_BACKUP", "backup").strip()
# Solo per prove con un server S3 locale (mai in produzione): consente http://
S3_CONSENTI_HTTP = os.environ.get("S3_CONSENTI_HTTP", "0") == "1"

# Se S3 non è configurato (prove su un PC) i documenti restano nella cartella locale "archivio".
CARTELLA_LOCALE = Path(os.environ.get("CARTELLA_LOCALE", BASE_DIR / "archivio"))
MEDIA_ROOT = CARTELLA_LOCALE / "documenti"
STORAGES = {
    "default": {"BACKEND": "web.archivio_s3.ArchivioS3"} if (S3_ENDPOINT and S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY)
    else {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# OneDrive TEMPORANEO: solo per copiare una volta tutte le cartelle del Drive nel bucket (cartella "onedrive/").
# Finita la copia si può togliere la riga ONEDRIVE_DIR dal file .env.
ONEDRIVE_DIR = os.environ.get("ONEDRIVE_DIR", "").strip()
S3_PREFISSO_ONEDRIVE = os.environ.get("S3_PREFISSO_ONEDRIVE", "onedrive").strip()
ONEDRIVE_MAX_MB = int(os.environ.get("ONEDRIVE_MAX_MB", "50"))   # limite per file del piano Supabase
# Archivio OneDrive: "locale" (predefinito) = il gestionale legge direttamente la OneDrive sincronizzata sul PC
# del server, senza copiare niente; "s3" = mostra la copia salvata su Supabase.
ARCHIVIO_ONEDRIVE = os.environ.get("ARCHIVIO_ONEDRIVE", "locale").strip().lower()
# La pagina "Copia da OneDrive" compare nel menu solo con ONEDRIVE_COPIA_S3=1 (il piano gratuito ha 1 GB).
ONEDRIVE_COPIA_S3 = os.environ.get("ONEDRIVE_COPIA_S3", "0").strip() == "1"
# Dopo la prima lettura delle cartelle OneDrive, il gestionale rilegge da solo i file nuovi ogni N minuti (0 = mai).
ONEDRIVE_AUTO_MINUTI = int(os.environ.get("ONEDRIVE_AUTO_MINUTI", "60"))
# Sito StampaSi: cliccando un prodotto si apre la ricerca di quel prodotto sulle pagine del sito.
# {sito} = SITO_URL, {dominio} = dominio del sito, {codice} = codice del prodotto, {nome} = nome del prodotto.
# Predefinito: apre direttamente la prima pagina del sito che corrisponde al nome ("!ducky" di DuckDuckGo). Se il sito ha una sua ricerca, ad esempio
# https://www.stampasi.it/cerca?q=penna, nel file .env: SITO_RICERCA_PRODOTTO={sito}/cerca?q={nome}
SITO_URL = os.environ.get("SITO_URL", "https://www.stampasi.it").strip()
# Vendite del sito lette in automatico dall'esportazione dell'area admin (fatture emesse).
# Esempio: VENDITE_SITO_URL=https://admin.stampasi.it/out.php?action=invoices&number=11707&operand=from&year=2026
# Anno e numero si aggiornano da soli: ogni volta si chiedono le fatture dell'anno in corso dall'ultima già importata.
# Se l'esportazione chiede di entrare: VENDITE_SITO_UTENTE / VENDITE_SITO_PASSWORD (accesso HTTP) oppure
# VENDITE_SITO_COOKIE (il cookie di accesso dell'area admin). Ogni quante ore: VENDITE_SITO_ORE (predefinito 1, 0 = solo a mano).
VENDITE_SITO_URL = os.environ.get("VENDITE_SITO_URL", "https://admin.stampasi.it/out.php?action=invoices&number=1&operand=from&year=2026").strip()
VENDITE_SITO_UTENTE = os.environ.get("VENDITE_SITO_UTENTE", "").strip()
VENDITE_SITO_PASSWORD = os.environ.get("VENDITE_SITO_PASSWORD", "").strip()
VENDITE_SITO_COOKIE = os.environ.get("VENDITE_SITO_COOKIE", "").strip()
VENDITE_SITO_ORE = float(os.environ.get("VENDITE_SITO_ORE", "1") or 0)   # ogni ora, come OneDrive
# {slug} = nome del prodotto come sul sito + codice, es. riviste-fto-chiuso-a5-16-facciate-carta-patinata-opaca-riv001
SITO_RICERCA_PRODOTTO = os.environ.get("SITO_RICERCA_PRODOTTO", "{sito}/{slug}").strip()
# Processori usati per leggere i PDF in parallelo durante la lettura OneDrive (0 = automatico)
ONEDRIVE_PROCESSI = int(os.environ.get("ONEDRIVE_PROCESSI", "0"))

# Backup giornaliero del database (pg_dump), caricato nel bucket sotto "backup/"
BACKUP_AUTOMATICO = os.environ.get("BACKUP_AUTOMATICO", "1") == "1"
BACKUP_DA_TENERE = int(os.environ.get("BACKUP_DA_TENERE", "30"))
# Percorso di pg_dump (se non è nel PATH), es. C:\Program Files\PostgreSQL\17\bin\pg_dump.exe
PG_DUMP = os.environ.get("PG_DUMP", "pg_dump")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "it"
TIME_ZONE = "Europe/Rome"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

# ---------------------------------------------------------------- indirizzo con prefisso (es. http://10.61.61.14/gestionale/)
# URL_PREFISSO=gestionale nel .env quando il gestionale è pubblicato dietro un proxy (nginx) in una sottocartella:
# il proxy toglie "/gestionale" e Django lo rimette in tutti i link, nei file statici e nei cookie.
URL_PREFISSO = os.environ.get("URL_PREFISSO", "").strip().strip("/")
if URL_PREFISSO:
    FORCE_SCRIPT_NAME = "/" + URL_PREFISSO
    SESSION_COOKIE_PATH = FORCE_SCRIPT_NAME + "/"
    CSRF_COOKIE_PATH = FORCE_SCRIPT_NAME + "/"
    # nomi propri: sullo stesso indirizzo possono esserci altri programmi con i loro cookie
    SESSION_COOKIE_NAME = "stampasi_sessionid"
    CSRF_COOKIE_NAME = "stampasi_csrftoken"

STATIC_URL = "static/"      # relativo: Django aggiunge da solo l'eventuale prefisso
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "media/"      # i documenti passano sempre dal gestionale (accesso con utente), mai link pubblici
if URL_PREFISSO:
    # indirizzi completi: anche i processi in sottofondo (che non conoscono la richiesta) generano link giusti
    STATIC_URL = FORCE_SCRIPT_NAME + "/static/"
    MEDIA_URL = FORCE_SCRIPT_NAME + "/media/"

# ---------------------------------------------------------------- caricamento file
MAX_MB_PER_FILE = int(os.environ.get("MAX_MB_PER_FILE", "25"))
DATA_UPLOAD_MAX_NUMBER_FILES = 200
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024        # campi dei moduli (non i file)
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024        # oltre, il file passa da disco temporaneo
FILE_UPLOAD_PERMISSIONS = 0o640
ZIP_MAX_FILE = 500
ZIP_MAX_MB_TOTALI = 300

# ---------------------------------------------------------------- sicurezza
LOGIN_URL = "login"                    # nomi delle pagine, non indirizzi fissi: funzionano anche con URL_PREFISSO
LOGIN_REDIRECT_URL = "web:cruscotto"
LOGOUT_REDIRECT_URL = "login"
# Blocco dopo troppi tentativi di accesso sbagliati
LOGIN_TENTATIVI_MAX = 5
LOGIN_BLOCCO_MINUTI = 15

SESSION_COOKIE_AGE = 8 * 60 * 60                    # dopo 8 ore bisogna rientrare
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_SAVE_EVERY_REQUEST = False
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# Con HTTPS (nginx/certificato) impostare USA_HTTPS=1
if os.environ.get("USA_HTTPS", "0") == "1":
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 180
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("REDIRECT_HTTPS", "1") == "1"

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "stampasi"}}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "stampasi": {"handlers": ["console"], "level": "INFO"},
        "django.security": {"handlers": ["console"], "level": "WARNING"},
        "django.request": {"handlers": ["console"], "level": "ERROR"},   # errori 500 visibili nel terminale
    },
}

VERSIONE_GESTIONALE = "65"     # serve a capire quale aggiornamento è installato (la manda anche la copia dai PC)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Aliquota IVA ordinaria usata per l'integrazione delle fatture estere (reverse charge)
ALIQUOTA_IVA_ORDINARIA = 22
