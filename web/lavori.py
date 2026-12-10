"""Lavori lunghi in sottofondo con percentuale, "Stoppa" (pausa, poi "Riprendi") e "Ferma" (chiude del tutto):
ricalcolo del matching e rilettura dei documenti da controllare. Lo stato vive nel server (finché resta acceso)."""
import logging
import threading
import time

from django.db import close_old_connections

log = logging.getLogger(__name__)


class Lavoro:
    def __init__(self, chiave, titolo, prepara, esegui_uno, concludi=None):
        """prepara() -> (contesto, elementi); esegui_uno(contesto, elemento) -> esito (stringa breve);
        concludi(contesto, conteggi) -> messaggio finale."""
        self.chiave, self.titolo = chiave, titolo
        self._prepara, self._uno, self._concludi = prepara, esegui_uno, concludi
        self._lock = threading.Lock()
        self._pausa = threading.Event()
        self._stop = threading.Event()
        self.stato = "fermo"           # fermo | in_corso | in_pausa | fermato | finito | errore
        self.totale = self.fatti = 0
        self.restanti = []
        self.conteggi = {}
        self.messaggio = ""
        self.aggiornato = 0.0
        self._thread = None

    # ---------------------------------------------------------------- stato per le pagine
    @property
    def percentuale(self):
        return min(100, int(self.fatti * 100 / self.totale)) if self.totale else (100 if self.stato == "finito" else 0)

    @property
    def attivo(self):
        return self.stato == "in_corso"

    @property
    def in_pausa(self):
        return self.stato == "in_pausa"

    # ---------------------------------------------------------------- comandi
    def avvia(self):
        with self._lock:
            if self.stato == "in_corso":
                return False
            self.stato, self.totale, self.fatti, self.restanti, self.conteggi = "in_corso", 0, 0, None, {}
            self.messaggio = "preparazione…"
            self._parti()
        return True

    def riprendi(self):
        with self._lock:
            if self.stato != "in_pausa":
                return False
            self.stato, self.messaggio = "in_corso", "ripresa…"
            self._parti()
        return True

    def stoppa(self):
        if self.stato == "in_corso":
            self._pausa.set()
            self._aspetta()
            return True
        return False

    def ferma(self):
        if self.stato in ("in_corso", "in_pausa"):
            if self.stato == "in_corso":
                self._stop.set()
                self._aspetta()
            self.stato, self.restanti = "fermato", []
            self.messaggio = f"fermato dopo {self.fatti} di {self.totale}"
            return True
        return False

    # ---------------------------------------------------------------- lavoro
    def _aspetta(self, secondi=5):
        fine = time.monotonic() + secondi
        while self._thread is not None and self._thread.is_alive() and time.monotonic() < fine:
            time.sleep(0.05)

    def _parti(self):
        self._pausa.clear()
        self._stop.clear()
        self._thread = threading.Thread(target=self._esegui, name=f"lavoro-{self.chiave}", daemon=True)
        self._thread.start()

    def _esegui(self):
        close_old_connections()
        try:
            contesto, elementi = self._prepara()
            if self.restanti is None:              # partenza (non ripresa): tutti gli elementi
                self.restanti = list(elementi)
                self.totale = len(self.restanti)
            while self.restanti:
                if self._stop.is_set():
                    return
                if self._pausa.is_set():
                    self.stato = "in_pausa"
                    self.messaggio = f"in pausa a {self.fatti} di {self.totale}"
                    return
                elemento = self.restanti.pop(0)
                try:
                    esito = self._uno(contesto, elemento) or "fatti"
                except Exception:
                    log.exception("%s: elemento non riuscito %r", self.titolo, elemento)
                    esito = "errori"
                self.conteggi[esito] = self.conteggi.get(esito, 0) + 1
                self.fatti += 1
                self.messaggio = f"{self.fatti} di {self.totale}"
            self.stato = "finito"
            self.messaggio = (self._concludi(contesto, self.conteggi) if self._concludi else "") or f"finito: {self.fatti}"
        except Exception as exc:
            log.exception("%s interrotto", self.titolo)
            self.stato, self.messaggio = "errore", f"interrotto da un errore ({type(exc).__name__})"
        finally:
            close_old_connections()


# ---------------------------------------------------------------- i lavori del gestionale

def _matching_prepara():
    from prodotti.matching import ricalcolo_prepara
    return ricalcolo_prepara()


def _matching_uno(contesto, pk):
    from prodotti.matching import ricalcolo_uno
    return "cambiati" if ricalcolo_uno(contesto, pk) else "invariati"


def _matching_fine(contesto, conteggi):
    from prodotti.matching import ricalcolo_concludi
    from web.models import Impostazione
    from prodotti.matching import VERSIONE_REGOLE
    ricalcolo_concludi(contesto)
    Impostazione.scrivi("matching_regole", VERSIONE_REGOLE)
    return f"finito: {conteggi.get('cambiati', 0)} codici collegati o aggiornati su {sum(conteggi.values())}"


def _rilettura_prepara():
    from fatture.importers.rilettura import elenco_lavori
    return None, elenco_lavori()


def _rilettura_uno(contesto, lavoro):
    from fatture.importers.rilettura import rileggi_lavoro
    return rileggi_lavoro(lavoro)


def _rilettura_fine(contesto, c):
    testo = (f"finita: {sum(c.values())} documenti riletti · {c.get('risolti', 0)} ora a posto · "
             f"{c.get('ancora', 0)} ancora da controllare" + (f" · {c.get('errori', 0)} non leggibili" if c.get("errori") else ""))
    from fatture.importers.rilettura import _stato
    _stato(testo)
    return testo


LAVORI = {
    "matching": Lavoro("matching", "Ricalcolo del matching", _matching_prepara, _matching_uno, _matching_fine),
    "rilettura": Lavoro("rilettura", "Rilettura dei documenti da controllare", _rilettura_prepara, _rilettura_uno,
                        _rilettura_fine),
}


def _aggiungi_vendite():
    from .vendite_automatiche import LAVORO
    LAVORI[LAVORO.chiave] = LAVORO      # "Aggiorna dal sito" in Fatture emesse: stessi comandi (Stoppa, Ferma…)


_aggiungi_vendite()
