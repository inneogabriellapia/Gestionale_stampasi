from django.core.exceptions import ValidationError
from django.db import models


class Azienda(models.Model):
    """Dati della propria azienda (una sola riga). Servono per le fatture e l'XML SdI."""

    ragione_sociale = models.CharField(max_length=200, default="StampaSi S.r.l.")
    partita_iva = models.CharField("partita IVA", max_length=20, default="09734470967")
    codice_fiscale = models.CharField(max_length=20, default="09734470967")
    indirizzo = models.CharField(max_length=200, default="Piazza IV Novembre 4")
    cap = models.CharField("CAP", max_length=10, default="20124")
    comune = models.CharField(max_length=100, default="Milano")
    provincia = models.CharField(max_length=2, default="MI")
    nazione = models.CharField(max_length=2, default="IT")
    regime_fiscale = models.CharField(max_length=4, default="RF01", help_text="RF01 = ordinario")
    iban = models.CharField("IBAN", max_length=34, blank=True)
    pec = models.EmailField("PEC", blank=True)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    codice_destinatario = models.CharField(
        "proprio codice destinatario SdI", max_length=7, default="0000000",
        help_text="Usato come destinatario delle integrazioni TD17/TD18/TD19")
    rea_ufficio = models.CharField("REA ufficio (sigla prov.)", max_length=2, blank=True)
    rea_numero = models.CharField("REA numero", max_length=20, blank=True)

    class Meta:
        verbose_name = "azienda"
        verbose_name_plural = "azienda"

    def __str__(self):
        return self.ragione_sociale

    def save(self, *args, **kwargs):
        if not self.pk and Azienda.objects.exists():
            raise ValidationError("I dati azienda esistono già: modifica la scheda esistente.")
        super().save(*args, **kwargs)

    @classmethod
    def corrente(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create()


class Controparte(models.Model):
    """Campi comuni a clienti e fornitori."""

    denominazione = models.CharField(max_length=200)
    partita_iva = models.CharField("partita IVA", max_length=30, blank=True,
                                   help_text="Senza prefisso paese (es. 12084230 per HU12084230)")
    codice_fiscale = models.CharField(max_length=20, blank=True)
    nazione = models.CharField(max_length=2, default="IT", help_text="Codice ISO a 2 lettere (IT, HU, PL...)")
    indirizzo = models.CharField(max_length=200, blank=True)
    cap = models.CharField("CAP", max_length=10, blank=True)
    comune = models.CharField(max_length=100, blank=True)
    provincia = models.CharField(max_length=2, blank=True)
    email = models.EmailField(blank=True)
    telefono = models.CharField(max_length=30, blank=True)
    giorni_pagamento = models.PositiveIntegerField("termini di pagamento (giorni)", default=30)
    note = models.TextField(blank=True)
    attivo = models.BooleanField(default=True)

    class Meta:
        abstract = True
        ordering = ["denominazione"]

    def __str__(self):
        return self.denominazione

    @property
    def is_estero(self):
        return (self.nazione or "IT").upper() != "IT"

    @property
    def is_ue(self):
        return self.is_estero and self.nazione.upper() in PAESI_UE


PAESI_UE = {
    "AT", "BE", "BG", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
    "IE", "IT", "LT", "LU", "LV", "MT", "NL", "PL", "PT", "RO", "SE", "SI", "SK",
}


class Cliente(Controparte):
    codice_destinatario = models.CharField("codice destinatario SdI", max_length=7, default="0000000")
    codice_sito = models.CharField("codice cliente sul sito", max_length=20, blank=True, db_index=True,
                                   help_text="IdCliente del negozio online: serve a riconoscerlo nelle importazioni")
    pec = models.EmailField("PEC", blank=True)
    alias_riconoscimento = models.CharField(
        max_length=300, blank=True,
        help_text="Parole che identificano il cliente nei PDF, separate da virgola (oltre a nome e P.IVA)")

    def alias_list(self):
        out = [a.strip().lower() for a in self.alias_riconoscimento.split(",") if a.strip()]
        out.append(self.denominazione.lower())
        return out

    class Meta(Controparte.Meta):
        verbose_name = "cliente"
        verbose_name_plural = "clienti"


class Fornitore(Controparte):
    PARSER_CHOICES = [
        ("", "Nessuno (inserimento manuale / XML)"),
        ("anda", "ANDA Present (PDF)"),
        ("amgs", "AMGS Group (PDF)"),
    ]
    alias_riconoscimento = models.CharField(
        max_length=300, blank=True,
        help_text="Parole che identificano il fornitore nei documenti, separate da virgola (es. 'Anda Present, ANDA')",
    )
    parser_pdf = models.CharField("lettore PDF", max_length=20, choices=PARSER_CHOICES, blank=True)
    nostro_codice_cliente = models.CharField("nostro codice cliente presso il fornitore", max_length=50, blank=True)
    # Posizione del timbro di integrazione IVA sulla prima pagina (in mm dall'angolo in basso a sinistra)
    tipo_integrazione = models.CharField(
        "tipo documento integrazione", max_length=4, default="TD18",
        choices=[("TD17", "TD17 servizi dall'estero"), ("TD18", "TD18 beni intra-UE"), ("TD19", "TD19 beni art.17 c.2")])
    timbro_x_mm = models.PositiveIntegerField("timbro: posizione X (mm)", default=110)
    timbro_y_mm = models.PositiveIntegerField("timbro: posizione Y (mm)", default=75)
    # Regole di trasporto (pagina "Regole trasporti", anche dal file Excel "Trasporti Acquisti")
    trasporto_costo = models.CharField("costo trasporto 1", max_length=100, blank=True,
                                       help_text="Es. 9,00 € fino a 2 kg")
    trasporto_costo_2 = models.CharField("costo trasporto 2", max_length=100, blank=True,
                                         help_text="Seconda fascia: oltre un peso, spedizione espressa, più colli...")
    porto_franco = models.DecimalField("porto franco da (€)", max_digits=12, decimal_places=2, null=True, blank=True,
                                       help_text="Ordine minimo per non pagare il trasporto. Vuoto = nessun porto franco")
    sconti_concordati = models.CharField("sconti concordati", max_length=200, blank=True)
    condizioni_note = models.TextField("note trasporti", blank=True)
    condizioni_trattativa = models.TextField("note Leo (trattativa / da rinegoziare)", blank=True)

    class Meta(Controparte.Meta):
        verbose_name = "fornitore"
        verbose_name_plural = "fornitori"

    @property
    def ha_condizioni(self):
        return any([self.trasporto_costo, self.trasporto_costo_2, self.porto_franco is not None,
                    self.sconti_concordati, self.condizioni_note, self.condizioni_trattativa])

    def alias_list(self):
        out = [a.strip().lower() for a in self.alias_riconoscimento.split(",") if a.strip()]
        out.append(self.denominazione.lower())
        return out


class AccordoRebate(models.Model):
    """Rebate (premio) di un fornitore: le soglie di fatturato, il premio di ognuna e come si applica.
    Il fatturato è quello dell'anno in corso; se un accordo somma più fornitori (es. Mid Ocean + Italian
    Distribution) il loro fatturato si somma."""
    nome = models.CharField("fornitore", max_length=150, unique=True, help_text="Es. PF Concept")
    fornitori = models.ManyToManyField(Fornitore, blank=True, related_name="accordi_rebate",
                                       help_text="Il fatturato di tutti questi fornitori si somma")
    nomi_nel_file = models.CharField("fornitori come scritti nel file", max_length=200, blank=True)
    # valori scritti a mano nella "Previsione" (vuoto = calcolato dal gestionale); valgono solo per anno_manuale
    fatturato_manuale = models.DecimalField("fatturato YTD scritto a mano", max_digits=14, decimal_places=2,
                                            null=True, blank=True)
    previsione_manuale = models.DecimalField("previsione al 31/12 scritta a mano", max_digits=14, decimal_places=2,
                                             null=True, blank=True)
    anno_manuale = models.PositiveIntegerField(null=True, blank=True)
    # quando sono stati scritti: le fatture registrate dopo si sommano al valore scritto a mano
    fatturato_manuale_il = models.DateTimeField(null=True, blank=True)
    previsione_manuale_il = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)
    attivo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nome"]
        verbose_name = "rebate"
        verbose_name_plural = "rebate"

    def __str__(self):
        return self.nome

    def get_absolute_url(self):
        from django.urls import reverse
        return reverse("web:rebate_fornitore", args=[self.pk])


class ScaglioneRebate(models.Model):
    """Una riga della tabella: soglia di fatturato (da – a), premio e applicazione."""
    APPLICAZIONI = [
        ("totale", "Sul totale"),
        ("scaglioni", "Per scaglioni"),
        ("crescita", "Sulla crescita"),
        ("fisso", "Premio fisso"),
    ]
    accordo = models.ForeignKey(AccordoRebate, on_delete=models.CASCADE, related_name="scaglioni")
    ordine = models.PositiveIntegerField(default=0)
    soglia = models.DecimalField("da (€)", max_digits=14, decimal_places=2, default=0)
    soglia_fino = models.DecimalField("a (€)", max_digits=14, decimal_places=2, null=True, blank=True)
    percentuale = models.DecimalField("premio %", max_digits=6, decimal_places=3, null=True, blank=True)
    importo_fisso = models.DecimalField("premio fisso (€)", max_digits=12, decimal_places=2, null=True, blank=True)
    applicazione = models.CharField(max_length=10, choices=APPLICAZIONI, default="totale")

    class Meta:
        ordering = ["accordo", "ordine", "soglia"]
        verbose_name = "soglia"
        verbose_name_plural = "soglie"

    def __str__(self):
        return f"da {self.soglia:,.0f} €: {self.descrizione_premio}"

    @property
    def descrizione_premio(self):
        if self.applicazione == "fisso" and self.importo_fisso is not None:
            return f"{self.importo_fisso:,.0f} €".replace(",", ".")
        if self.percentuale is not None:
            return f"{self.percentuale.normalize():f}%".replace(".", ",")
        if self.importo_fisso is not None:
            return f"{self.importo_fisso:,.0f} €".replace(",", ".")
        return ""
