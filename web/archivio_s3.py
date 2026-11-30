"""
Archivio documenti su storage S3 (Supabase Storage, compatibile S3).

Volutamente senza librerie esterne (niente boto3, che pesa decine di MB): la firma AWS Signature V4
è implementata qui con la libreria standard di Python.

- Il bucket resta PRIVATO: i file non hanno indirizzi pubblici. Vengono letti dal server e mostrati
  solo agli utenti collegati al gestionale (vedi web.sicurezza.documento).
- Collegamento sempre cifrato (HTTPS con verifica del certificato).

Configurazione nel file .env:
  S3_ENDPOINT=https://<id-progetto>.supabase.co/storage/v1/s3
  S3_REGION=eu-central-1
  S3_BUCKET=gestionale
  S3_ACCESS_KEY_ID=...
  S3_SECRET_ACCESS_KEY=...
"""
import hashlib
import hmac
import mimetypes
import posixpath
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree as ET

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.urls import reverse
from django.utils.deconstruct import deconstructible


class ErroreS3(Exception):
    pass


def _sha256(dati: bytes) -> str:
    return hashlib.sha256(dati).hexdigest()


def _hmac(chiave: bytes, testo: str) -> bytes:
    return hmac.new(chiave, testo.encode("utf-8"), hashlib.sha256).digest()


def _codifica(testo: str, sicuri: str = "-_.~") -> str:
    return quote(testo, safe=sicuri)


class ClientS3:
    """Client S3 minimo (PUT, GET, HEAD, DELETE, elenco) con firma AWS Signature V4, indirizzi "path-style"."""

    def __init__(self, endpoint, regione, chiave, segreto, bucket, timeout=60):
        if not endpoint.lower().startswith("https://") and not getattr(settings, "S3_CONSENTI_HTTP", False):
            raise ErroreS3("L'indirizzo S3 deve iniziare con https://")
        parti = urlsplit(endpoint.rstrip("/"))
        self.schema, self.host, self.base = parti.scheme, parti.netloc, parti.path.rstrip("/")
        self.regione, self.chiave, self.segreto, self.bucket = regione, chiave, segreto, bucket
        self.timeout = timeout
        self._ssl = ssl.create_default_context()

    # ----------------------------------------------------------------- firma
    def _firma(self, metodo, percorso, query, payload_hash, adesso):
        amz_data = adesso.strftime("%Y%m%dT%H%M%SZ")
        giorno = adesso.strftime("%Y%m%d")
        query_canonica = "&".join(f"{_codifica(k)}={_codifica(str(v))}" for k, v in sorted(query.items()))
        intestazioni = f"host:{self.host}\nx-amz-content-sha256:{payload_hash}\nx-amz-date:{amz_data}\n"
        firmate = "host;x-amz-content-sha256;x-amz-date"
        richiesta_canonica = "\n".join([metodo, percorso, query_canonica, intestazioni, firmate, payload_hash])
        ambito = f"{giorno}/{self.regione}/s3/aws4_request"
        da_firmare = "\n".join(["AWS4-HMAC-SHA256", amz_data, ambito, _sha256(richiesta_canonica.encode())])
        k = _hmac(("AWS4" + self.segreto).encode(), giorno)
        k = _hmac(k, self.regione)
        k = _hmac(k, "s3")
        k = _hmac(k, "aws4_request")
        firma = hmac.new(k, da_firmare.encode(), hashlib.sha256).hexdigest()
        return {
            "Authorization": f"AWS4-HMAC-SHA256 Credential={self.chiave}/{ambito}, SignedHeaders={firmate}, Signature={firma}",
            "x-amz-date": amz_data,
            "x-amz-content-sha256": payload_hash,
        }, query_canonica

    def _percorso(self, chiave_oggetto=""):
        p = f"{self.base}/{_codifica(self.bucket)}"
        if chiave_oggetto:
            p += "/" + _codifica(chiave_oggetto, "/-_.~")
        return p

    def richiesta(self, metodo, chiave_oggetto="", query=None, corpo=b"", tipo=None, adesso=None):
        query = query or {}
        percorso = self._percorso(chiave_oggetto)
        payload_hash = _sha256(corpo or b"")
        intestazioni, query_canonica = self._firma(metodo, percorso, query, payload_hash,
                                                   adesso or datetime.now(timezone.utc))
        if tipo:
            intestazioni["Content-Type"] = tipo
        url = f"{self.schema}://{self.host}{percorso}" + (f"?{query_canonica}" if query_canonica else "")
        req = urllib.request.Request(url, data=corpo if metodo in ("PUT", "POST") else None, method=metodo,
                                     headers=intestazioni)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            dati = e.read() if hasattr(e, "read") else b""
            return e.code, dict(e.headers or {}), dati
        except urllib.error.URLError as e:
            raise ErroreS3(f"Storage non raggiungibile: {e.reason}") from e

    @staticmethod
    def _controlla(stato, dati, operazione):
        if stato >= 300:
            messaggio = dati[:300].decode("utf-8", "replace")
            raise ErroreS3(f"{operazione}: errore {stato} {messaggio}")

    # ----------------------------------------------------------------- operazioni
    def carica(self, chiave, dati: bytes, tipo="application/octet-stream"):
        stato, _, risposta = self.richiesta("PUT", chiave, corpo=dati, tipo=tipo)
        self._controlla(stato, risposta, "Caricamento")

    def scarica(self, chiave):
        stato, _, dati = self.richiesta("GET", chiave)
        if stato == 404:
            return None
        self._controlla(stato, dati, "Lettura")
        return dati

    def info(self, chiave):
        stato, intestazioni, dati = self.richiesta("HEAD", chiave)
        if stato in (404, 400) and not dati:
            return None
        if stato == 404:
            return None
        self._controlla(stato, dati, "Controllo")
        return {k.lower(): v for k, v in intestazioni.items()}

    def elimina(self, chiave):
        stato, _, dati = self.richiesta("DELETE", chiave)
        if stato != 404:
            self._controlla(stato, dati, "Eliminazione")

    def elenco(self, prefisso="", massimo=None):
        """Restituisce [(chiave, dimensione, ultima_modifica_iso)]."""
        risultati, token = [], None
        while True:
            query = {"list-type": "2", "prefix": prefisso}
            if token:
                query["continuation-token"] = token
            if massimo:
                query["max-keys"] = str(massimo)
            stato, _, dati = self.richiesta("GET", "", query=query)
            self._controlla(stato, dati, "Elenco")
            radice = ET.fromstring(dati)
            ns = radice.tag.split("}")[0] + "}" if radice.tag.startswith("{") else ""
            for c in radice.findall(f"{ns}Contents"):
                risultati.append((c.findtext(f"{ns}Key"), int(c.findtext(f"{ns}Size") or 0), c.findtext(f"{ns}LastModified")))
            if massimo or radice.findtext(f"{ns}IsTruncated") != "true":
                return risultati
            token = radice.findtext(f"{ns}NextContinuationToken")
            if not token:
                return risultati


def elenco_livello(c, prefisso):
    """Contenuto di una "cartella" (un solo livello): ([sottocartelle], [(chiave, dimensione, data)])."""
    cartelle, file, token = [], [], None
    while True:
        query = {"list-type": "2", "prefix": prefisso, "delimiter": "/"}
        if token:
            query["continuation-token"] = token
        stato, _, dati = c.richiesta("GET", "", query=query)
        c._controlla(stato, dati, "Elenco")
        radice = ET.fromstring(dati)
        ns = radice.tag.split("}")[0] + "}" if radice.tag.startswith("{") else ""
        for p in radice.findall(f"{ns}CommonPrefixes"):
            cartelle.append(p.findtext(f"{ns}Prefix"))
        for x in radice.findall(f"{ns}Contents"):
            file.append((x.findtext(f"{ns}Key"), int(x.findtext(f"{ns}Size") or 0), x.findtext(f"{ns}LastModified")))
        if radice.findtext(f"{ns}IsTruncated") != "true":
            return cartelle, file
        token = radice.findtext(f"{ns}NextContinuationToken")
        if not token:
            return cartelle, file


def s3_configurato():
    return bool(getattr(settings, "S3_ENDPOINT", "") and settings.S3_ACCESS_KEY_ID and settings.S3_SECRET_ACCESS_KEY)


_client = None


def client():
    global _client
    if _client is None:
        if not s3_configurato():
            raise ErroreS3("Storage S3 non configurato: compilare S3_ENDPOINT e le chiavi nel file .env")
        _client = ClientS3(settings.S3_ENDPOINT, settings.S3_REGION, settings.S3_ACCESS_KEY_ID,
                           settings.S3_SECRET_ACCESS_KEY, settings.S3_BUCKET)
    return _client


@deconstructible
class ArchivioS3(Storage):
    """Storage Django: i FileField (fatture, visual, allegati) vengono salvati sul bucket S3."""

    def __init__(self, prefisso=None):
        self.prefisso = (prefisso if prefisso is not None else settings.S3_PREFISSO_DOCUMENTI).strip("/")

    def _chiave(self, nome):
        nome = posixpath.normpath(str(nome).replace("\\", "/")).lstrip("/")
        if nome.startswith("..") or "/../" in nome:
            raise ErroreS3("Nome file non valido")
        return f"{self.prefisso}/{nome}" if self.prefisso else nome

    def _open(self, name, mode="rb"):
        dati = client().scarica(self._chiave(name))
        if dati is None:
            raise FileNotFoundError(name)
        return ContentFile(dati, name=name)

    def _save(self, name, content):
        if hasattr(content, "seek"):
            try:
                content.seek(0)
            except Exception:
                pass
        dati = content.read()
        if isinstance(dati, str):
            dati = dati.encode("utf-8")
        tipo = mimetypes.guess_type(name)[0] or "application/octet-stream"
        client().carica(self._chiave(name), dati, tipo)
        return name.replace("\\", "/")

    def exists(self, name):
        return client().info(self._chiave(name)) is not None

    def delete(self, name):
        if name:
            client().elimina(self._chiave(name))

    def size(self, name):
        info = client().info(self._chiave(name))
        if info is None:
            raise FileNotFoundError(name)
        return int(info.get("content-length", 0))

    def get_modified_time(self, name):
        info = client().info(self._chiave(name))
        if info is None or "last-modified" not in info:
            raise FileNotFoundError(name)
        return parsedate_to_datetime(info["last-modified"])

    def listdir(self, path):
        base = (self._chiave(path).rstrip("/") + "/") if path and path.strip("/.") else (self.prefisso + "/" if self.prefisso else "")
        cartelle, file = set(), []
        for chiave, _, _ in client().elenco(base):
            resto = chiave[len(base):]
            if "/" in resto:
                cartelle.add(resto.split("/", 1)[0])
            elif resto:
                file.append(resto)
        return sorted(cartelle), sorted(file)

    def url(self, name):
        return reverse("documento", kwargs={"path": name})
