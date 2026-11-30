"""Controlli fatti una volta sola, all'avvio del server dopo un aggiornamento, sulle fatture già registrate:
fornitori UE (fatture da timbrare) e scadenza/pagamento scritti sui documenti. Girano in sottofondo."""
import logging
import threading

log = logging.getLogger(__name__)


def avvia():
    from web.models import Impostazione

    from . import reverse_charge, scadenze

    da_fare = []
    if Impostazione.leggi("reverse_charge_controllo") != reverse_charge.VERSIONE:
        da_fare.append(reverse_charge.controlla_esistenti)
    if Impostazione.leggi("pagamenti_controllo") != scadenze.VERSIONE:
        da_fare.append(scadenze.controlla_esistenti)
    if not da_fare:
        return False

    def lavora():
        from django.db import close_old_connections
        close_old_connections()
        for funzione in da_fare:
            try:
                funzione()
            except Exception:
                log.exception("Controllo all'avvio non riuscito: %s", funzione.__module__)
        close_old_connections()

    threading.Thread(target=lavora, name="controlli-fatture", daemon=True).start()
    return True
