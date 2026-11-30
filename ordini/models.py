from decimal import Decimal

from django.db import models
from django.db.models import F, Sum
from django.urls import reverse

STATO_MATCH_CHOICES = [
    ("confermato", "Confermato"),
    ("proposto", "Proposto"),
    ("da_abbinare", "Da abbinare"),
    ("manuale", "Impostato a mano"),
]


class OrdineCliente(models.Model):
    """Ordine del cliente = commessa. Il numero (es. 216136) è quello che usiamo anche con i fornitori."""

    STATO_CHOICES = [
        ("preventivo", "Preventivo"),
        ("visual", "Visual / bozza in approvazione"),
        ("confermato", "Confermato"),
        ("produzione", "In produzione"),
        ("spedito", "Spedito"),
        ("fatturato", "Fatturato"),
        ("chiuso", "Chiuso"),
        ("annullato", "Annullato"),
    ]
    numero = models.CharField("numero commessa", max_length=30, unique=True)
    cliente = models.ForeignKey("anagrafiche.Cliente", null=True, blank=True, on_delete=models.PROTECT, related_name="ordini")
    data = models.DateField()
    riferimento_cliente = models.CharField("riferimento ordine del cliente", max_length=100, blank=True)
    descrizione = models.CharField(max_length=300, blank=True)
    stato = models.CharField(max_length=20, choices=STATO_CHOICES, default="confermato")
    ordine_origine = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="ristampe", help_text="Per le ristampe / ripetizioni d'ordine")
    data_consegna_prevista = models.DateField(null=True, blank=True)
    indirizzo_consegna = models.TextField(blank=True)
    note = models.TextField(blank=True)
    creato_il = models.DateTimeField(auto_now_add=True)
    da_verificare = models.BooleanField("da controllare", default=False, db_index=True,
                                        help_text="Registrato in automatico con dati incompleti: va controllato")
    motivo_verifica = models.CharField("cosa controllare", max_length=300, blank=True)

    class Meta:
        verbose_name = "ordine cliente / commessa"
        verbose_name_plural = "ordini clienti / commesse"
        ordering = ["-data", "-numero"]

    def __str__(self):
        return f"{self.numero} – {self.cliente or 'cliente da definire'}"

    def get_absolute_url(self):
        return reverse("web:commessa", args=[self.pk])

    @property
    def totale(self):
        return self.righe.aggregate(t=Sum("importo"))["t"] or Decimal("0")


class RigaOrdineCliente(models.Model):
    ordine = models.ForeignKey(OrdineCliente, on_delete=models.CASCADE, related_name="righe")
    prodotto = models.ForeignKey("prodotti.Prodotto", null=True, blank=True, on_delete=models.PROTECT)
    descrizione = models.CharField(max_length=300)
    quantita = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    prezzo_unitario = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    sconto_percentuale = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    aliquota_iva = models.DecimalField(max_digits=5, decimal_places=2, default=22)
    importo = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)

    class Meta:
        verbose_name = "riga ordine cliente"
        verbose_name_plural = "righe ordine cliente"

    def save(self, *args, **kwargs):
        lordo = self.quantita * self.prezzo_unitario
        self.importo = (lordo * (Decimal("1") - self.sconto_percentuale / Decimal("100"))).quantize(Decimal("0.01"))
        if not self.descrizione and self.prodotto_id:
            self.descrizione = self.prodotto.descrizione
        super().save(*args, **kwargs)

    def __str__(self):
        return self.descrizione


class OrdineFornitore(models.Model):
    STATO_CHOICES = [
        ("bozza", "Da inviare"),
        ("inviato", "Inviato"),
        ("confermato", "Confermato dal fornitore"),
        ("ricevuto", "Merce ricevuta"),
        ("fatturato", "Fatturato"),
        ("annullato", "Annullato"),
    ]
    fornitore = models.ForeignKey("anagrafiche.Fornitore", on_delete=models.PROTECT, related_name="ordini")
    commessa = models.ForeignKey(OrdineCliente, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="ordini_fornitore", verbose_name="commessa")
    numero_fornitore = models.CharField("numero conferma del fornitore", max_length=80, blank=True)
    data = models.DateField()
    stato = models.CharField(max_length=20, choices=STATO_CHOICES, default="confermato")
    documento = models.FileField(upload_to="ordini_fornitore/%Y/%m/", blank=True, max_length=500)
    hash_documento = models.CharField(max_length=64, blank=True, db_index=True)
    note = models.TextField(blank=True)
    creato_il = models.DateTimeField(auto_now_add=True)
    da_verificare = models.BooleanField("da controllare", default=False, db_index=True,
                                        help_text="Registrato in automatico con dati incompleti: va controllato")
    motivo_verifica = models.CharField("cosa controllare", max_length=300, blank=True)

    class Meta:
        verbose_name = "ordine a fornitore"
        verbose_name_plural = "ordini a fornitori"
        ordering = ["-data", "-pk"]

    def __str__(self):
        return f"{self.fornitore} {self.numero_fornitore or self.pk} ({self.commessa.numero if self.commessa else 's/commessa'})"

    @property
    def totale(self):
        return self.righe.aggregate(t=Sum("importo"))["t"] or Decimal("0")


class RigaOrdineFornitore(models.Model):
    ordine = models.ForeignKey(OrdineFornitore, on_delete=models.CASCADE, related_name="righe")
    codice_articolo = models.CharField("codice fornitore", max_length=80, blank=True)
    descrizione = models.CharField(max_length=300)
    quantita = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    prezzo_unitario = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    importo = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    prodotto = models.ForeignKey("prodotti.Prodotto", null=True, blank=True, on_delete=models.SET_NULL)
    categoria = models.ForeignKey("prodotti.Categoria", null=True, blank=True, on_delete=models.SET_NULL)
    stato_match = models.CharField(max_length=20, choices=STATO_MATCH_CHOICES, default="da_abbinare")
    accessoria = models.BooleanField(default=False)

    class Meta:
        verbose_name = "riga ordine fornitore"
        verbose_name_plural = "righe ordine fornitore"

    def __str__(self):
        return self.descrizione


class AllegatoCommessa(models.Model):
    """Visual, foto campione, bozze e altri file legati a una commessa."""

    TIPO_CHOICES = [
        ("ordine", "Ordine del cliente"),
        ("visual", "Visual / bozza grafica"),
        ("foto_campione", "Foto campione"),
        ("preventivo", "Preventivo / quotazione"),
        ("altro", "Altro"),
    ]
    commessa = models.ForeignKey(OrdineCliente, on_delete=models.CASCADE, related_name="allegati")
    fornitore = models.ForeignKey("anagrafiche.Fornitore", null=True, blank=True, on_delete=models.SET_NULL)
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, default="altro")
    file = models.FileField(upload_to="allegati/%Y/%m/", max_length=500)
    nome_originale = models.CharField(max_length=255, blank=True)
    hash_file = models.CharField(max_length=64, blank=True, db_index=True)
    data = models.DateField(null=True, blank=True)
    approvato = models.BooleanField(default=False)
    caricato_il = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "allegato commessa"
        verbose_name_plural = "allegati commessa"
        ordering = ["-data", "-pk"]

    def __str__(self):
        return self.nome_originale or self.file.name

    @property
    def is_immagine(self):
        return self.nome_originale.lower().endswith((".jpg", ".jpeg", ".png")) or getattr(self, "_immagine", False)
