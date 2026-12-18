from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse

from ordini.models import STATO_MATCH_CHOICES

CENT = Decimal("0.01")


def arrotonda(valore):
    return Decimal(valore).quantize(CENT, rounding=ROUND_HALF_UP)


class Numeratore(models.Model):
    """Contatore progressivo per registro e anno ("incremento" della numerazione)."""

    REGISTRI = [
        ("VEN", "Fatture emesse"),
        ("ACQ", "Fatture ricevute (protocollo registro acquisti)"),
        ("INT", "Integrazioni reverse charge (registro vendite)"),
    ]
    registro = models.CharField(max_length=3, choices=REGISTRI)
    sezionale = models.CharField(max_length=10, blank=True, default="")
    anno = models.PositiveIntegerField()
    ultimo = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "numeratore"
        verbose_name_plural = "numeratori"
        unique_together = [("registro", "sezionale", "anno")]

    def __str__(self):
        sez = f"/{self.sezionale}" if self.sezionale else ""
        return f"{self.get_registro_display()}{sez} {self.anno}: ultimo {self.ultimo}"

    @classmethod
    def prossimo(cls, registro, anno, sezionale=""):
        """Restituisce il numero successivo in modo sicuro anche con più utenti contemporanei."""
        with transaction.atomic():
            num, _ = cls.objects.select_for_update().get_or_create(
                registro=registro, sezionale=sezionale, anno=anno)
            num.ultimo += 1
            num.save(update_fields=["ultimo"])
            return num.ultimo


class Fattura(models.Model):
    DIREZIONE_CHOICES = [("attiva", "Emessa (vendita)"), ("passiva", "Ricevuta (acquisto)")]
    TIPO_DOC_CHOICES = [
        ("TD01", "TD01 Fattura"),
        ("TD04", "TD04 Nota di credito"),
        ("TD05", "TD05 Nota di debito"),
        ("TD24", "TD24 Fattura differita"),
    ]
    STATO_PAGAMENTO_CHOICES = [
        ("da_pagare", "Da saldare"),
        ("parziale", "Saldata in parte"),
        ("pagata", "Saldata"),
    ]
    FONTE_CHOICES = [
        ("manuale", "Inserimento manuale"),
        ("pdf_anda", "PDF ANDA"),
        ("pdf_amgs", "PDF AMGS"),
        ("xml", "XML FatturaPA"),
        ("pdf", "PDF (lettura automatica)"),
        ("sito", "Negozio online (esportazione XML)"),
    ]

    direzione = models.CharField(max_length=10, choices=DIREZIONE_CHOICES)
    tipo_documento = models.CharField(max_length=4, choices=TIPO_DOC_CHOICES, default="TD01")
    cliente = models.ForeignKey("anagrafiche.Cliente", null=True, blank=True, on_delete=models.PROTECT, related_name="fatture")
    fornitore = models.ForeignKey("anagrafiche.Fornitore", null=True, blank=True, on_delete=models.PROTECT, related_name="fatture")

    # Numerazione: per le emesse numero progressivo nostro; per le ricevute numero del fornitore + nostro protocollo
    anno = models.PositiveIntegerField(editable=False)
    sezionale = models.CharField(max_length=10, blank=True, default="")
    numero_progressivo = models.PositiveIntegerField(null=True, blank=True, editable=False)
    numero = models.CharField("numero documento", max_length=60, blank=True)
    data = models.DateField("data documento")
    data_registrazione = models.DateField(null=True, blank=True)
    protocollo = models.PositiveIntegerField("protocollo registro acquisti", null=True, blank=True)
    protocollo_integrazione = models.PositiveIntegerField("protocollo integrazione (registro vendite)", null=True, blank=True)
    fattura_collegata = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                          related_name="note_collegate", help_text="Per le note di credito")

    commessa = models.ForeignKey("ordini.OrdineCliente", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="fatture", help_text="Commessa principale (le righe possono averne altre)")
    riferimento_esterno = models.CharField("riferimenti esterni", max_length=200, blank=True,
                                           help_text="Numeri d'ordine/commessa letti dal documento")
    valuta = models.CharField(max_length=3, default="EUR")

    imponibile = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    imposta = models.DecimalField("IVA", max_digits=14, decimal_places=2, default=0)
    totale = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    reverse_charge = models.BooleanField("inversione contabile / acquisto UE", default=False)
    aliquota_integrazione = models.DecimalField(max_digits=5, decimal_places=2, default=settings.ALIQUOTA_IVA_ORDINARIA)
    iva_integrazione = models.DecimalField("IVA da integrazione", max_digits=14, decimal_places=2, default=0)

    data_scadenza = models.DateField(null=True, blank=True)
    modalita_pagamento = models.CharField(max_length=4, default="MP05", help_text="MP05 bonifico, MP08 carta, MP01 contanti")
    stato_pagamento = models.CharField(max_length=10, choices=STATO_PAGAMENTO_CHOICES, default="da_pagare")
    importo_pagato = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    data_pagamento = models.DateField(null=True, blank=True)

    documento = models.FileField("file originale", upload_to="fatture/%Y/%m/", blank=True, max_length=500)
    da_verificare = models.BooleanField("da controllare", default=False, db_index=True,
                                        help_text="Registrato in automatico con dati incompleti: va controllato")
    motivo_verifica = models.CharField("cosa controllare", max_length=300, blank=True)
    documento_timbrato = models.FileField("PDF con timbro", upload_to="fatture_timbrate/%Y/%m/", blank=True)
    hash_documento = models.CharField(max_length=64, blank=True, db_index=True)
    fonte = models.CharField(max_length=10, choices=FONTE_CHOICES, default="manuale")
    xml_esportato = models.BooleanField(default=False)
    note = models.TextField(blank=True)
    dati_estratti = models.JSONField(default=dict, blank=True, help_text="Dati letti dal documento (tracking, spedizione...)")
    creato_il = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "fattura"
        verbose_name_plural = "fatture"
        ordering = ["-data", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["direzione", "sezionale", "anno", "numero_progressivo"],
                                    condition=models.Q(direzione="attiva"), name="numerazione_attive_unica"),
            models.UniqueConstraint(fields=["fornitore", "numero", "anno"],
                                    condition=models.Q(direzione="passiva"), name="fattura_fornitore_unica"),
        ]

    def __str__(self):
        controparte = self.cliente if self.direzione == "attiva" else self.fornitore
        return f"{self.get_tipo_documento_display().split(' ', 1)[1]} {self.numero} del {self.data:%d/%m/%Y} – {controparte}"

    def get_absolute_url(self):
        return reverse("web:fattura", args=[self.pk])

    @property
    def segno(self):
        """Le note di credito riducono ricavi/costi."""
        return Decimal("-1") if self.tipo_documento == "TD04" else Decimal("1")

    @property
    def controparte(self):
        return self.cliente if self.direzione == "attiva" else self.fornitore

    @property
    def totale_con_integrazione(self):
        return self.totale + self.iva_integrazione

    @property
    def etichetta_pagamento(self):
        """(classe del badge, testo). Per le fatture ricevute senza nessun pagamento registrato non si dice
        "da saldare" (non sappiamo se sono state pagate): "pagamento non registrato", senza allarme."""
        if self.stato_pagamento == "pagata":
            return ("pagata", "Saldata")
        if self.stato_pagamento == "parziale":
            return ("parziale", "Saldata in parte")
        if self.direzione == "passiva":
            return ("plain", "Pagamento non registrato")
        return ("da_pagare", "Da incassare")

    def sconti(self):
        """Sconti applicati dal documento (solo informazione: margini e controlli usano sempre l'imponibile).
        -> (elenco di {"descrizione", "percentuale", "importo"}, totale)"""
        import re as _re
        parole = _re.compile(r"(?i)\b(sconto|sconti|discount|rabatt|abbuono|riduzione|promo)")
        elenco = []
        for r in self.righe.all():
            lordo = (r.quantita or 0) * (r.prezzo_unitario or 0)
            imp = r.imponibile or 0
            nome = (r.descrizione or r.codice_articolo or "riga")[:90]
            if r.codice_articolo == "RETTIFICA":
                if imp <= Decimal("-0.05"):
                    elenco.append({"descrizione": "Differenza in meno tra righe e imponibile (sconto o arrotondamento)",
                                   "percentuale": None, "importo": -imp})
            elif imp < 0 or (parole.search(r.descrizione or "") and lordo <= 0 <= -imp):
                elenco.append({"descrizione": nome, "percentuale": None, "importo": abs(imp)})
            elif r.sconto_percentuale and r.sconto_percentuale > 0 and lordo > 0:
                elenco.append({"descrizione": nome, "percentuale": r.sconto_percentuale,
                               "importo": (lordo - imp).quantize(Decimal("0.01"))})
            elif lordo > 0 and imp > 0 and lordo - imp >= Decimal("0.05") and (lordo - imp) / lordo >= Decimal("0.005"):
                elenco.append({"descrizione": nome, "percentuale": ((lordo - imp) * 100 / lordo).quantize(Decimal("0.1")),
                               "importo": (lordo - imp).quantize(Decimal("0.01"))})
        totale = sum((x["importo"] for x in elenco), Decimal("0")).quantize(Decimal("0.01"))
        return elenco, totale

    RE_TRASPORTO = r"(?i)trasport|spedizion|freight|shipping|carriage|delivery|dostawa|kurier|corriere|\bportes?\b|" \
                   r"\b(?:fedex|ups|dhl|tnt|gls|brt|sda)\b"

    def riepilogo(self):
        """Riepilogo economico: merce senza IVA e senza trasporto, trasporto, IVA, totale.
        Il trasporto sono le righe la cui descrizione (o codice) parla di trasporto/spedizione."""
        import re as _re
        parole = _re.compile(self.RE_TRASPORTO)
        trasporto = sum((r.imponibile or Decimal("0") for r in self.righe.all()
                         if parole.search(f"{r.descrizione} {r.codice_articolo}")), Decimal("0"))
        trasporto = Decimal(trasporto).quantize(Decimal("0.01"))
        imponibile = self.imponibile or Decimal("0")
        return {"merce": imponibile - trasporto, "trasporto": trasporto, "imponibile": imponibile,
                "iva": self.imposta or Decimal("0"), "totale": self.totale or Decimal("0")}

    @property
    def residuo(self):
        return self.totale - self.importo_pagato

    def clean(self):
        if self.direzione == "attiva" and not self.cliente_id:
            raise ValidationError({"cliente": "Per una fattura emessa indica il cliente."})
        if self.direzione == "passiva" and not self.fornitore_id:
            raise ValidationError({"fornitore": "Per una fattura ricevuta indica il fornitore."})

    def save(self, *args, **kwargs):
        self.anno = self.data.year
        if self.direzione == "attiva" and self.numero_progressivo is None:
            self.numero_progressivo = Numeratore.prossimo("VEN", self.anno, self.sezionale)
        elif self.direzione == "attiva" and self._state.adding:
            # numero imposto (es. fattura importata da XML): il contatore non deve restare indietro
            num, _ = Numeratore.objects.get_or_create(registro="VEN", sezionale=self.sezionale, anno=self.anno)
            if num.ultimo < self.numero_progressivo:
                num.ultimo = self.numero_progressivo
                num.save(update_fields=["ultimo"])
        if self.direzione == "attiva" and self.numero_progressivo and not self.numero:
            sez = f"/{self.sezionale}" if self.sezionale else ""
            self.numero = f"{self.numero_progressivo}{sez}/{self.anno}"
        if self.direzione == "passiva":
            if self.data_registrazione is None:
                from django.utils import timezone
                self.data_registrazione = timezone.localdate()
            if self.protocollo is None:
                self.protocollo = Numeratore.prossimo("ACQ", self.data_registrazione.year)
            if self.reverse_charge and self.protocollo_integrazione is None:
                self.protocollo_integrazione = Numeratore.prossimo("INT", self.data_registrazione.year)
        if self.data_scadenza is None and self.controparte is not None:
            self.data_scadenza = self.data + timedelta(days=self.controparte.giorni_pagamento)
        if self.importo_pagato >= self.totale and self.totale > 0:
            self.stato_pagamento = "pagata"
        elif self.importo_pagato > 0:
            self.stato_pagamento = "parziale"
        super().save(*args, **kwargs)

    def ricalcola_totali(self, salva=True):
        imponibile = Decimal("0")
        imposta = Decimal("0")
        for r in self.righe.all():
            imponibile += r.imponibile
            if not self.reverse_charge:
                imposta += r.imponibile * r.aliquota_iva / Decimal("100")
        self.imponibile = arrotonda(imponibile)
        self.imposta = arrotonda(imposta)
        self.totale = self.imponibile + self.imposta
        self.iva_integrazione = arrotonda(self.imponibile * self.aliquota_integrazione / 100) if self.reverse_charge else Decimal("0")
        if salva:
            Fattura.objects.filter(pk=self.pk).update(
                imponibile=self.imponibile, imposta=self.imposta, totale=self.totale, iva_integrazione=self.iva_integrazione)
        return self


class RigaFattura(models.Model):
    fattura = models.ForeignKey(Fattura, on_delete=models.CASCADE, related_name="righe")
    numero_riga = models.PositiveIntegerField(default=1)
    codice_articolo = models.CharField("codice (del fornitore o nostro)", max_length=80, blank=True)
    descrizione = models.CharField(max_length=500)
    quantita = models.DecimalField(max_digits=14, decimal_places=3, default=1)
    unita_misura = models.CharField(max_length=10, blank=True)
    prezzo_unitario = models.DecimalField(max_digits=14, decimal_places=6, default=0)
    sconto_percentuale = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    imponibile = models.DecimalField(max_digits=16, decimal_places=4, default=0,
                                     help_text="Lasciare 0 per calcolarlo da quantità × prezzo − sconto")
    aliquota_iva = models.DecimalField(max_digits=5, decimal_places=2, default=22)
    natura = models.CharField(max_length=5, blank=True, help_text="Obbligatoria se IVA 0 (es. N3.2, N2.1, N6.9)")

    prodotto = models.ForeignKey("prodotti.Prodotto", null=True, blank=True, on_delete=models.SET_NULL, related_name="righe_fattura")
    categoria = models.ForeignKey("prodotti.Categoria", null=True, blank=True, on_delete=models.SET_NULL, related_name="righe_fattura")
    stato_match = models.CharField(max_length=20, choices=STATO_MATCH_CHOICES, default="da_abbinare")
    commessa = models.ForeignKey("ordini.OrdineCliente", null=True, blank=True, on_delete=models.SET_NULL, related_name="righe_fattura")
    accessoria = models.BooleanField(
        "costo/ricavo accessorio", default=False,
        help_text="Avviamento, stampa, trasporto...: nel margine per prodotto viene ripartito sugli articoli della stessa commessa")

    class Meta:
        verbose_name = "riga fattura"
        verbose_name_plural = "righe fattura"
        ordering = ["fattura", "numero_riga"]

    def __str__(self):
        return f"{self.codice_articolo} {self.descrizione}".strip()

    def save(self, *args, **kwargs):
        if not self.imponibile and self.quantita and self.prezzo_unitario:
            lordo = self.quantita * self.prezzo_unitario
            self.imponibile = (lordo * (1 - self.sconto_percentuale / Decimal("100"))).quantize(Decimal("0.0001"))
        if self.prodotto_id and not self.categoria_id:
            self.categoria_id = self.prodotto.categoria_id
        super().save(*args, **kwargs)


class DocumentoDaConfermare(models.Model):
    """PDF trascinato che il programma non ha potuto registrare da solo (azienda sconosciuta o dati incompleti).
    Resta in attesa finché un utente controlla i dati proposti e conferma."""

    DESTINAZIONI = [
        ("passiva", "Fattura ricevuta"),
        ("attiva", "Fattura emessa"),
        ("commessa", "Ordine del cliente / commessa"),
    ]
    STATI = [("aperto", "Da controllare"), ("confermato", "Registrato"), ("scartato", "Scartato")]
    file = models.FileField(upload_to="da_confermare/%Y/%m/", max_length=500)
    nome_originale = models.CharField(max_length=255)
    hash_file = models.CharField(max_length=64, db_index=True)
    destinazione = models.CharField(max_length=10, choices=DESTINAZIONI, default="passiva")
    dati = models.JSONField(default=dict, blank=True, help_text="Dati letti automaticamente dal documento")
    stato = models.CharField(max_length=12, choices=STATI, default="aperto", db_index=True)
    motivo = models.CharField(max_length=300, blank=True)
    creato_il = models.DateTimeField(auto_now_add=True)
    creato_da = models.CharField(max_length=150, blank=True)
    risultato_url = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = "documento da confermare"
        verbose_name_plural = "documenti da confermare"
        ordering = ["-creato_il"]

    def __str__(self):
        return self.nome_originale

    def get_absolute_url(self):
        return reverse("web:conferma_documento", args=[self.pk])
