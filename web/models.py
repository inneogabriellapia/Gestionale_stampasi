import ipaddress

from django.core.exceptions import ValidationError
from django.db import models


class ComputerAutorizzato(models.Model):
    """Computer (o intera rete) da cui è permesso usare il gestionale.

    Se non c'è nessuna riga attiva (e IP_CONSENTITI in .env è vuoto) l'accesso è libero:
    serve solo utente e password.
    """

    nome = models.CharField(max_length=100, help_text="Es. PC amministrazione, Portatile Gabriella")
    indirizzo = models.CharField("indirizzo IP o rete", max_length=50,
                                 help_text="IP singolo (192.168.1.25) oppure rete intera (192.168.1.0/24)")
    attivo = models.BooleanField(default=True)
    note = models.CharField(max_length=200, blank=True)
    ultimo_accesso = models.DateTimeField(null=True, blank=True, editable=False)
    ultimo_ip = models.GenericIPAddressField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "computer autorizzato"
        verbose_name_plural = "computer autorizzati"
        ordering = ["nome"]

    def __str__(self):
        return f"{self.nome} ({self.indirizzo})"

    def clean(self):
        try:
            self.rete()
        except ValueError:
            raise ValidationError({"indirizzo": "Indirizzo non valido. Esempi: 192.168.1.25 oppure 192.168.1.0/24"})

    def rete(self):
        return ipaddress.ip_network(self.indirizzo.strip(), strict=False)


class AccessoRete(models.Model):
    """Registro degli accessi da computer diversi (uno per IP), utile per sapere chi si collega."""

    ip = models.GenericIPAddressField(unique=True)
    utente = models.CharField(max_length=150, blank=True)
    primo_accesso = models.DateTimeField(auto_now_add=True)
    ultimo_accesso = models.DateTimeField(auto_now=True)
    bloccato = models.BooleanField(default=False, help_text="Ultimo tentativo respinto perché il computer non è autorizzato")

    class Meta:
        verbose_name = "accesso dalla rete"
        verbose_name_plural = "accessi dalla rete"
        ordering = ["-ultimo_accesso"]

    def __str__(self):
        return self.ip


class RegistroOperazioni(models.Model):
    """Chi ha fatto cosa: accessi, importazioni, creazioni, modifiche, cancellazioni."""

    quando = models.DateTimeField(auto_now_add=True, db_index=True)
    utente = models.CharField(max_length=150, blank=True)
    azione = models.CharField(max_length=30)
    oggetto = models.CharField(max_length=200, blank=True)
    dettaglio = models.CharField(max_length=500, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = "operazione"
        verbose_name_plural = "registro operazioni"
        ordering = ["-quando"]

    def __str__(self):
        return f"{self.quando:%d/%m/%Y %H:%M} {self.utente} {self.azione} {self.oggetto}"


class CopiaOneDrive(models.Model):
    """Una copia (anche ripresa più volte) delle cartelle di OneDrive nel bucket S3."""

    STATI = [("in_corso", "In corso"), ("completata", "Completata"), ("fermata", "Fermata"),
             ("richiesta_stop", "In arresto"), ("errore", "Errore")]
    cartella = models.CharField(max_length=500)
    utente = models.CharField(max_length=150, blank=True)
    stato = models.CharField(max_length=20, choices=STATI, default="in_corso")
    avviata_il = models.DateTimeField(auto_now_add=True)
    aggiornata_il = models.DateTimeField(auto_now=True)
    finita_il = models.DateTimeField(null=True, blank=True)
    file_totali = models.PositiveIntegerField(default=0)
    byte_totali = models.BigIntegerField(default=0)
    file_copiati = models.PositiveIntegerField(default=0)
    file_saltati = models.PositiveIntegerField(default=0)
    file_errori = models.PositiveIntegerField(default=0)
    byte_copiati = models.BigIntegerField(default=0)
    ultimo_file = models.CharField(max_length=500, blank=True)
    errori = models.TextField(blank=True)

    class Meta:
        verbose_name = "copia da OneDrive"
        verbose_name_plural = "copie da OneDrive"
        ordering = ["-avviata_il"]

    @property
    def percentuale(self):
        if not self.file_totali:
            return 0
        return int((self.file_copiati + self.file_saltati + self.file_errori) * 100 / self.file_totali)

    @property
    def bloccata(self):
        from datetime import timedelta
        from django.utils import timezone
        return self.stato == "in_corso" and self.aggiornata_il < timezone.now() - timedelta(minutes=10)


class ImportazioneOneDrive(models.Model):
    """Una lettura delle cartelle OneDrive: registra fatture, ordini e fornitori trovati nei documenti."""

    STATI = [("in_corso", "In corso"), ("completata", "Completata"), ("fermata", "Fermata"),
             ("in_pausa", "In pausa"), ("richiesta_stop", "In arresto"), ("errore", "Errore")]
    utente = models.CharField(max_length=150, blank=True)
    automatica = models.BooleanField(default=False)
    cartelle = models.JSONField(default=list, help_text="Cartelle principali lette")
    stato = models.CharField(max_length=20, choices=STATI, default="in_corso")
    avviata_il = models.DateTimeField(auto_now_add=True)
    aggiornata_il = models.DateTimeField(auto_now=True)
    finita_il = models.DateTimeField(null=True, blank=True)
    file_totali = models.PositiveIntegerField(default=0)
    file_letti = models.PositiveIntegerField(default=0)
    gia_letti = models.PositiveIntegerField(default=0)
    creati = models.PositiveIntegerField(default=0)
    duplicati = models.PositiveIntegerField(default=0)
    da_controllare = models.PositiveIntegerField(default=0)
    ignorati = models.PositiveIntegerField(default=0)
    errori = models.PositiveIntegerField(default=0)
    fornitori_nuovi = models.PositiveIntegerField(default=0)
    ultimo_file = models.CharField(max_length=500, blank=True)
    messaggi = models.TextField(blank=True)

    class Meta:
        verbose_name = "importazione da OneDrive"
        verbose_name_plural = "importazioni da OneDrive"
        ordering = ["-avviata_il"]

    @property
    def percentuale(self):
        if not self.file_totali:
            return 0
        return min(100, int((self.file_letti + self.gia_letti) * 100 / self.file_totali))

    @property
    def attiva(self):
        return self.stato in ("in_corso", "richiesta_stop")


class FileOneDrive(models.Model):
    """Ogni file di OneDrive già letto: alla lettura successiva si salta se non è cambiato."""

    percorso = models.CharField(max_length=900, unique=True)
    dimensione = models.BigIntegerField(default=0)
    modificato = models.FloatField(default=0)
    esito = models.CharField(max_length=20, blank=True, db_index=True)
    descrizione = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=200, blank=True)
    letto_il = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "file OneDrive letto"
        verbose_name_plural = "file OneDrive letti"
        ordering = ["percorso"]

    def __str__(self):
        return self.percorso


class ImportazioneVendite(models.Model):
    """Importazione delle fatture e note di credito esportate dal negozio online."""

    STATI = [("in_corso", "In corso"), ("completata", "Completata"), ("errore", "Errore")]
    nome_file = models.CharField(max_length=255)
    anni = models.CharField("anni importati", max_length=60, blank=True)
    utente = models.CharField(max_length=150, blank=True)
    stato = models.CharField(max_length=20, choices=STATI, default="in_corso")
    avviata_il = models.DateTimeField(auto_now_add=True)
    aggiornata_il = models.DateTimeField(auto_now=True)
    finita_il = models.DateTimeField(null=True, blank=True)
    documenti_letti = models.PositiveIntegerField(default=0)
    fatture = models.PositiveIntegerField(default=0)
    note_credito = models.PositiveIntegerField(default=0)
    gia_presenti = models.PositiveIntegerField(default=0)
    altri_anni = models.PositiveIntegerField(default=0)
    clienti_nuovi = models.PositiveIntegerField(default=0)
    prodotti_nuovi = models.PositiveIntegerField(default=0)
    commesse_nuove = models.PositiveIntegerField(default=0)
    imponibile = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    messaggi = models.TextField(blank=True)

    class Meta:
        verbose_name = "importazione vendite"
        verbose_name_plural = "importazioni vendite"
        ordering = ["-avviata_il"]


class PCCopia(models.Model):
    """PC dell'ufficio che copia sul server i file nuovi della sua OneDrive (Leggi da OneDrive → Copia dai PC)."""

    nome = models.CharField(max_length=100)
    chiave_hash = models.CharField(max_length=64, unique=True)
    creato_il = models.DateTimeField(auto_now_add=True)
    ultimo_contatto = models.DateTimeField(null=True, blank=True)
    ultimo_ip = models.CharField(max_length=45, blank=True)
    file_ricevuti = models.PositiveIntegerField(default=0)
    ultimo_esito = models.CharField(max_length=300, blank=True)
    attivo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "PC che copia OneDrive"
        verbose_name_plural = "PC che copiano OneDrive"
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Impostazione(models.Model):
    """Impostazioni modificabili dalle pagine del gestionale (chiave → valore)."""

    chiave = models.CharField(max_length=60, unique=True)
    valore = models.CharField(max_length=500, blank=True)

    class Meta:
        verbose_name = "impostazione"
        verbose_name_plural = "impostazioni"

    def __str__(self):
        return f"{self.chiave} = {self.valore}"

    @classmethod
    def leggi(cls, chiave, predefinito=""):
        v = cls.objects.filter(chiave=chiave).values_list("valore", flat=True).first()
        return predefinito if v is None else v

    @classmethod
    def scrivi(cls, chiave, valore):
        cls.objects.update_or_create(chiave=chiave, defaults={"valore": str(valore)[:500]})


class Avviso(models.Model):
    """Messaggio che resta in cima a tutte le pagine finché qualcuno non lo chiude con la X."""

    tipo = models.CharField(max_length=40, db_index=True)
    testo = models.CharField(max_length=1000)
    link = models.CharField(max_length=200, blank=True)
    quanti = models.PositiveIntegerField(default=0)
    elenco = models.JSONField(default=list, blank=True)
    creato_il = models.DateTimeField(auto_now_add=True)
    aggiornato_il = models.DateTimeField(auto_now=True)
    chiuso = models.BooleanField(default=False, db_index=True)
    chiuso_da = models.CharField(max_length=150, blank=True)

    class Meta:
        verbose_name = "avviso"
        verbose_name_plural = "avvisi"
        ordering = ["-aggiornato_il"]

    def __str__(self):
        return self.testo

    @property
    def url(self):
        """Il link con l'eventuale prefisso (URL_PREFISSO): i link salvati da processi in sottofondo o da
        versioni precedenti non lo contengono."""
        from django.urls import get_script_prefix

        link = self.link or ""
        prefisso = get_script_prefix()
        if link.startswith("/") and not link.startswith("//") and prefisso != "/" and not link.startswith(prefisso):
            return prefisso + link.lstrip("/")
        return link


def segnala_fornitore_nuovo(fornitore):
    """Aggiunge il fornitore all'avviso "fornitori nuovi" ancora aperto (o ne apre uno)."""
    from django.urls import reverse
    avviso = Avviso.objects.filter(tipo="fornitori_nuovi", chiuso=False).first()
    if avviso is None:
        avviso = Avviso(tipo="fornitori_nuovi", link=reverse("web:scheda_elenco", args=["fornitori"]) + "?nuovi=1")
    nomi = [n for n in avviso.elenco if n != fornitore.denominazione] + [fornitore.denominazione]
    avviso.elenco = nomi[-200:]
    avviso.quanti = len(nomi)
    elenco = ", ".join(nomi[:8]) + (f" e altri {len(nomi) - 8}" if len(nomi) > 8 else "")
    avviso.testo = (f"Ho aggiunto {len(nomi)} fornitor{'e nuovo' if len(nomi) == 1 else 'i nuovi'}: {elenco}. "
                    "Controlla nome e partita IVA.")[:1000]
    avviso.save()
    return avviso
