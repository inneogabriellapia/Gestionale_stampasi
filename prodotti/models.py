import re

from django.core.exceptions import ValidationError
from django.db import models


class Categoria(models.Model):
    nome = models.CharField(max_length=120, unique=True)
    padre = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="sottocategorie", verbose_name="categoria padre")
    descrizione = models.TextField(blank=True)

    class Meta:
        verbose_name = "categoria"
        verbose_name_plural = "categorie"
        ordering = ["nome"]

    def __str__(self):
        # percorso "Padre › Figlia"; si ferma se trova un giro (una categoria messa sotto una sua sottocategoria)
        nomi, visti, c = [], set(), self
        while c is not None and c.pk not in visti and len(nomi) < 10:
            visti.add(c.pk)
            nomi.append(c.nome)
            c = c.padre if c.padre_id else None
        return " › ".join(reversed(nomi))

    def clean(self):
        # una categoria non può stare sotto se stessa né sotto una sua sottocategoria
        if self.padre_id and self.pk and self.padre_id in self.discendenti_ids():
            raise ValidationError({"padre": "Non puoi mettere una categoria sotto se stessa o sotto una sua sottocategoria."})

    def discendenti_ids(self):
        """Id di questa categoria e di tutte le sottocategorie (per i margini di categoria)."""
        ids, frontiera = [self.pk], [self.pk]
        while frontiera:
            figli = list(Categoria.objects.filter(padre_id__in=frontiera).values_list("pk", flat=True))
            figli = [f for f in figli if f not in ids]
            ids += figli
            frontiera = figli
        return ids


def pulisci_codice(codice):
    """'COD. SHC099' -> 'SHC099' ; ' cod shc099 ' -> 'SHC099'"""
    c = re.sub(r"^\s*(cod(ice)?|art(icolo)?)\b[\s.:#]*", "", str(codice or ""), flags=re.I)
    return re.sub(r"\s+", "", c).upper()


class Prodotto(models.Model):
    TIPO_CHOICES = [
        ("merce", "Merce / articolo"),
        ("lavorazione", "Lavorazione (stampa, personalizzazione)"),
        ("avviamento", "Avviamento / impianto"),
        ("trasporto", "Trasporto"),
        ("servizio", "Altro servizio"),
    ]
    codice = models.CharField("codice aziendale", max_length=60, unique=True,
                              help_text="Il vostro codice, es. SHC099 (il prefisso 'COD.' viene tolto da solo)")
    descrizione = models.CharField("nome prodotto", max_length=300,
                                   help_text="Nome completo, es. Borsa shopping cotone naturale 130 g/m2 - 38X42 cm")
    parole_chiave = models.CharField(
        "altri nomi / parole chiave", max_length=300, blank=True,
        help_text="Come lo chiamano i fornitori, separati da virgola (es. cotton bag, tote bag). Aiuta il matching automatico")
    categoria = models.ForeignKey(Categoria, null=True, blank=True, on_delete=models.PROTECT, related_name="prodotti")
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, default="merce")
    pagina_sito = models.URLField("pagina sul sito StampaSi", max_length=400, blank=True,
                                  help_text="Indirizzo della pagina del prodotto (es. https://www.stampasi.it/...). "
                                            "Se è vuoto, il clic sul prodotto cerca la pagina sul sito da solo.")
    unita_misura = models.CharField("unità di misura", max_length=10, default="pz")
    prezzo_vendita = models.DecimalField("prezzo di vendita listino", max_digits=12, decimal_places=4, default=0)
    costo_standard = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    aliquota_iva = models.DecimalField("aliquota IVA %", max_digits=5, decimal_places=2, default=22)
    gestito_a_magazzino = models.BooleanField(default=False)
    attivo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "prodotto"
        verbose_name_plural = "prodotti"
        ordering = ["codice"]

    def __str__(self):
        return f"{self.descrizione} · COD. {self.codice}"

    @property
    def url_sito(self):
        """Link che apre la pagina del prodotto sul sito StampaSi, trovata dal CODICE (vedi web/sito.py)."""
        from urllib.parse import quote
        from django.urls import reverse
        if self.pagina_sito:
            return self.pagina_sito
        if self.tipo != "merce" or not self.codice or self.codice == "SENZA-CODICE":
            return ""
        return reverse("web:apri_sito") + "?codice=" + quote(self.codice)

    def url_sito_da_nome(self):
        """Indirizzo costruito come fa il sito: nome del prodotto + codice (se il codice non è nell'elenco)."""
        import re as _re
        from django.conf import settings
        from django.utils.text import slugify
        nome = _re.sub(r"\s*[·\-–]\s*COD\..*$", "", self.descrizione or "")[:120]
        slug = "-".join(x for x in (slugify(nome), slugify(self.codice)) if x)
        return f"{settings.SITO_URL.rstrip('/')}/{slug}"

    def delete(self, *args, **kwargs):
        risultato = super().delete(*args, **kwargs)
        from .matching import invalida_cache
        invalida_cache()
        return risultato

    def save(self, *args, **kwargs):
        self.codice = pulisci_codice(self.codice)
        super().save(*args, **kwargs)
        from .matching import invalida_cache
        invalida_cache()      # il catalogo per il matching va rifatto


class CodiceFornitore(models.Model):
    """Tabella di raccordo: codice usato dal fornitore → nostro prodotto o nostra categoria."""

    STATO_CHOICES = [
        ("confermato", "Confermato"),
        ("proposto", "Proposto (da verificare)"),
        ("da_abbinare", "Da abbinare"),
    ]
    fornitore = models.ForeignKey("anagrafiche.Fornitore", on_delete=models.CASCADE, related_name="codici")
    codice_fornitore = models.CharField(max_length=80)
    descrizione_fornitore = models.CharField(max_length=300, blank=True)
    prodotto = models.ForeignKey(Prodotto, null=True, blank=True, on_delete=models.SET_NULL, related_name="codici_fornitore")
    categoria = models.ForeignKey(Categoria, null=True, blank=True, on_delete=models.SET_NULL, related_name="codici_fornitore",
                                  help_text="Usala quando il codice va ricondotto a una categoria e non a un singolo prodotto")
    stato = models.CharField(max_length=20, choices=STATO_CHOICES, default="da_abbinare")
    punteggio = models.PositiveSmallIntegerField(default=0, help_text="Affidabilità dell'abbinamento automatico (0-100)")
    metodo = models.CharField(max_length=200, blank=True)
    ultimo_prezzo = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    aggiornato_il = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "codice fornitore"
        verbose_name_plural = "codici fornitore (matching)"
        unique_together = [("fornitore", "codice_fornitore")]
        ordering = ["fornitore", "codice_fornitore"]

    def __str__(self):
        dest = self.prodotto or self.categoria or "—"
        return f"{self.fornitore} {self.codice_fornitore} → {dest}"

    def categoria_effettiva(self):
        if self.prodotto_id and self.prodotto.categoria_id:
            return self.prodotto.categoria
        return self.categoria


class RegolaMatching(models.Model):
    """Regola a espressione regolare: utile per famiglie di codici (P-SETUP, P1, P2, 0001TR, 'Lanyard'...)."""

    CAMPO_CHOICES = [("codice", "Codice fornitore"), ("descrizione", "Descrizione")]
    fornitore = models.ForeignKey("anagrafiche.Fornitore", null=True, blank=True, on_delete=models.CASCADE,
                                  help_text="Vuoto = vale per tutti i fornitori")
    campo = models.CharField(max_length=20, choices=CAMPO_CHOICES, default="codice")
    espressione = models.CharField("espressione regolare", max_length=200,
                                   help_text=r"Esempi: ^P-SETUP$  ·  ^P\d+$  ·  (?i)lanyard")
    prodotto = models.ForeignKey(Prodotto, null=True, blank=True, on_delete=models.CASCADE)
    categoria = models.ForeignKey(Categoria, null=True, blank=True, on_delete=models.CASCADE)
    priorita = models.PositiveSmallIntegerField("priorità", default=100, help_text="Numero più basso = valutata prima")
    attiva = models.BooleanField(default=True)

    class Meta:
        verbose_name = "regola di matching"
        verbose_name_plural = "regole di matching"
        ordering = ["priorita", "pk"]

    def __str__(self):
        return f"{self.get_campo_display()} ~ {self.espressione} → {self.prodotto or self.categoria}"

    def clean(self):
        try:
            re.compile(self.espressione)
        except re.error as exc:
            raise ValidationError({"espressione": f"Espressione non valida: {exc}"})
        if not self.prodotto_id and not self.categoria_id:
            raise ValidationError("Indica un prodotto o una categoria di destinazione.")

    def corrisponde(self, codice, descrizione):
        testo = codice if self.campo == "codice" else descrizione
        try:
            return bool(re.search(self.espressione, testo or ""))
        except re.error:
            return False
