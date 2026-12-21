"""Avvia il gestionale in modalità rete: raggiungibile da tutti i computer dell'ufficio.

Uso:  python avvia_server.py [porta]
"""
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

if __name__ == "__main__":
    porta = sys.argv[1] if len(sys.argv) > 1 else "8000"
    import django
    from django.core.management import call_command

    django.setup()
    call_command("collectstatic", interactive=False, verbosity=0)
    call_command("migrate", interactive=False, verbosity=0)
    call_command("indirizzi_rete", porta=porta)
    from django.conf import settings

    from fatture.backup import avvia_in_background
    from web.archivio_s3 import s3_configurato

    if s3_configurato():
        print(f"  Documenti e backup su Supabase Storage, bucket '{settings.S3_BUCKET}'")
    else:
        print(f"  ATTENZIONE: storage S3 non configurato, documenti nella cartella {settings.MEDIA_ROOT}")
    if settings.DEBUG:
        print("  ATTENZIONE: DEBUG è acceso, spegnerlo (DEBUG=0) per l'uso normale.")
    avvia_in_background()
    from web.importa_onedrive import avvia_automatico

    avvia_automatico()
    from prodotti.matching import ricalcola_se_regole_nuove

    if ricalcola_se_regole_nuove():
        print("  Matching: regole aggiornate, ricalcolo di tutti i codici in corso (qualche minuto)")
    from web.vendite_automatiche import avvia_automatico as vendite_automatiche

    if vendite_automatiche():
        print("  Vendite del sito: lette in automatico dall'area admin")
    from web.importa_vendite import chiudi_interrotte

    chiudi_interrotte()
    from web import sito

    if sito.da_aggiornare():
        sito.aggiorna_in_background()       # elenco dei prodotti del sito (per aprire la pagina dal codice)
    from fatture.importers.controlli_avvio import avvia as controlli_fatture

    if controlli_fatture():
        print("  Fatture: controllo fornitori UE, scadenze e pagamenti sui documenti già letti (in sottofondo)")
    from web.cruscotto import prepara_all_avvio

    prepara_all_avvio()                     # il Cruscotto è già pronto alla prima apertura
    print("  OneDrive: aggiornamento automatico gestito dalla pagina \"Leggi da OneDrive\"")
    print("  Lascia aperta questa finestra: chiudendola il gestionale si ferma.\n")
    from waitress import serve

    from config.wsgi import application

    serve(application, host="0.0.0.0", port=int(porta), threads=8)
