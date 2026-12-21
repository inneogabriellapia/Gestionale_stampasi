from datetime import date

from django import forms

from anagrafiche.models import Cliente, Fornitore
from margini.services import GRANULARITA, MODI_CALCOLO, RAGGRUPPAMENTI
from prodotti.models import Categoria, Prodotto


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kw):
        super().__init__(format="%Y-%m-%d", **kw)


def inizio_anno():
    return date.today().replace(month=1, day=1)


MESI_IT = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
           "novembre", "dicembre"]
VISTE = [("giorno", "Un giorno"), ("settimana", "Una settimana"), ("mese", "Un mese"), ("anno", "Un anno"),
         ("intervallo", "Dal… al…")]
DETTAGLIO_PREDEFINITO = {"giorno": "", "settimana": "giorno", "mese": "giorno", "anno": "mese", "intervallo": "mese"}


class MarginiForm(forms.Form):
    vista = forms.ChoiceField(label="Cosa vuoi vedere", choices=VISTE, required=False, initial="mese")
    giorno = forms.DateField(label="Giorno", widget=DateInput(), required=False)
    settimana = forms.DateField(label="Settimana che contiene il", widget=DateInput(), required=False)
    mese = forms.TypedChoiceField(label="Mese", choices=[(i + 1, m.capitalize()) for i, m in enumerate(MESI_IT)],
                                  coerce=int, required=False)
    anno = forms.IntegerField(label="Anno", min_value=2000, max_value=2100, required=False,
                              widget=forms.NumberInput(attrs={"style": "width:100px"}))
    data_da = forms.DateField(label="Dal", widget=DateInput(), required=False)
    data_a = forms.DateField(label="Al", widget=DateInput(), required=False)
    # "Una riga per" e "Dividi il periodo per" non sono più nella pagina: valgono solo se arrivano nell'indirizzo
    # (es. i link "Dettaglio" del Cruscotto); altrimenti una riga per categoria e il dettaglio adatto al periodo
    gruppo = forms.ChoiceField(choices=RAGGRUPPAMENTI, required=False)
    granularita = forms.ChoiceField(choices=GRANULARITA, required=False)
    prodotto = forms.CharField(label="Solo prodotto", required=False, max_length=60,
                               widget=forms.TextInput(attrs={"placeholder": "codice, es. SHC099"}))
    categoria = forms.ModelChoiceField(label="Solo categoria", queryset=Categoria.objects.all(), required=False,
                                       help_text="Comprende le sottocategorie")
    cliente = forms.CharField(label="Solo cliente", required=False, max_length=200,
                              widget=forms.TextInput(attrs={"placeholder": "P.IVA o nome esatto"}))

    def clean(self):
        from calendar import monthrange
        from datetime import timedelta
        cd = super().clean()
        oggi = date.today()
        vista = cd.get("vista") or ("intervallo" if self.data.get("data_da") else "mese")
        cd["vista"] = vista
        if vista == "giorno":
            d = cd.get("giorno") or oggi
            da = a = d
            etichetta = d.strftime("%d/%m/%Y")
        elif vista == "settimana":
            d = cd.get("settimana") or oggi
            da = d - timedelta(days=d.weekday())
            a = da + timedelta(days=6)
            etichetta = f"Settimana {da.isocalendar()[1]} · dal {da:%d/%m} al {a:%d/%m/%Y}"
        elif vista == "mese":
            anno, mese = cd.get("anno") or oggi.year, cd.get("mese") or oggi.month
            da = date(anno, mese, 1)
            a = date(anno, mese, monthrange(anno, mese)[1])
            etichetta = f"{MESI_IT[mese - 1].capitalize()} {anno}"
        elif vista == "anno":
            anno = cd.get("anno") or oggi.year
            da, a = date(anno, 1, 1), date(anno, 12, 31)
            etichetta = f"Anno {anno}"
        else:
            da, a = cd.get("data_da"), cd.get("data_a")
            if not da or not a:
                raise forms.ValidationError("Indica le date \"Dal\" e \"Al\".")
            if da > a:
                raise forms.ValidationError("La data \"Dal\" viene dopo la data \"Al\".")
            etichetta = f"Dal {da:%d/%m/%Y} al {a:%d/%m/%Y}"
        cd["data_da"], cd["data_a"], cd["etichetta_periodo"] = da, a, etichetta
        if "granularita" not in self.data:
            cd["granularita"] = DETTAGLIO_PREDEFINITO[vista]
        cd["gruppo"] = cd.get("gruppo") or "categoria"
        cd["criterio"] = cd.get("criterio") or "vendite"
        cd["modo"] = cd.get("modo") or "senza_iva"
        return cd

    def clean_prodotto(self):
        v = self.cleaned_data.get("prodotto", "").strip()
        if not v:
            return None
        p = Prodotto.objects.filter(codice__iexact=v).first()
        if p is None:
            raise forms.ValidationError("Prodotto non trovato: scrivi il codice (es. SHC099).")
        return p

    def clean_cliente(self):
        v = self.cleaned_data.get("cliente", "").strip()
        if not v:
            return None
        c = Cliente.objects.filter(partita_iva=v).first() or Cliente.objects.filter(denominazione__iexact=v).first()
        if c is None:
            raise forms.ValidationError("Cliente non trovato: scrivi la partita IVA o il nome esatto.")
        return c
    criterio = forms.ChoiceField(choices=[
        ("vendite", "Solo delle commesse già vendute"),
        ("commessa", "Tutti, nel giorno della vendita"),
        ("documento", "Tutti, nel giorno della fattura del fornitore"),
    ], required=False)
    modo = forms.ChoiceField(label="Quali costi contare", choices=MODI_CALCOLO, required=False, initial="senza_iva")


class ImportaForm(forms.Form):
    crea_commesse = forms.BooleanField(label="Crea automaticamente le commesse mancanti", required=False, initial=True)


class FascicoloForm(forms.Form):
    data_da = forms.DateField(label="Fatture registrate dal", widget=DateInput(), initial=date.today)
    data_a = forms.DateField(label="al", widget=DateInput(), initial=date.today)
    fornitore = forms.ModelChoiceField(label="Fornitore", queryset=Fornitore.objects.all(), required=False,
                                       empty_label="Tutti i fornitori UE")
    criterio_data = forms.ChoiceField(label="In base a", choices=[
        ("data", "Data documento"), ("data_registrazione", "Data di registrazione")], initial="data")


class PagamentoForm(forms.Form):
    importo = forms.DecimalField(label="Importo", max_digits=14, decimal_places=2, localize=True)
    data = forms.DateField(label="Data", widget=DateInput(), initial=date.today)


class ConfermaDocumentoForm(forms.Form):
    """Controllo dei dati letti da un PDF prima della registrazione."""

    destinazione = forms.ChoiceField(label="Che documento è", choices=[
        ("passiva", "Fattura ricevuta (da un fornitore)"),
        ("attiva", "Fattura emessa (a un cliente)"),
        ("commessa", "Ordine del cliente → commessa"),
    ])
    azienda = forms.ChoiceField(label="Azienda", required=False)
    nuova_denominazione = forms.CharField(label="…oppure nuova azienda: ragione sociale", max_length=200, required=False)
    partita_iva = forms.CharField(label="Partita IVA", max_length=30, required=False)
    nazione = forms.CharField(label="Nazione (IT, DE…)", max_length=2, required=False, initial="IT")
    indirizzo = forms.CharField(label="Indirizzo", max_length=200, required=False)
    comune = forms.CharField(label="Comune", max_length=100, required=False)
    email = forms.EmailField(label="Email", required=False)

    tipo_documento = forms.ChoiceField(label="Tipo", choices=[("TD01", "Fattura"), ("TD04", "Nota di credito")],
                                       required=False, initial="TD01")
    numero = forms.CharField(label="Numero documento", max_length=60, required=False)
    numero_ordine = forms.CharField(label="Numero d'ordine del cliente", max_length=100, required=False)
    data = forms.DateField(label="Data", widget=DateInput())
    scadenza = forms.DateField(label="Scadenza / consegna", widget=DateInput(), required=False)
    imponibile = forms.DecimalField(label="Imponibile €", max_digits=14, decimal_places=2, required=False, localize=True)
    aliquota = forms.DecimalField(label="Aliquota IVA %", max_digits=5, decimal_places=2, required=False, localize=True)
    reverse_charge = forms.BooleanField(label="Fornitore estero / inversione contabile", required=False)
    commessa = forms.CharField(label="Commessa (vuoto = nessuna / numero automatico per gli ordini)", max_length=30,
                               required=False)
    descrizione = forms.CharField(label="Descrizione", max_length=300, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["azienda"].choices = [("", "— nuova azienda (compila sotto) —")] + [
            ("Fornitori", [(f"f{f.pk}", f.denominazione) for f in Fornitore.objects.filter(attivo=True)]),
            ("Clienti", [(f"c{c.pk}", c.denominazione) for c in Cliente.objects.filter(attivo=True)]),
        ]

    def azienda_scelta(self, modello):
        valore = self.cleaned_data.get("azienda") or ""
        if not valore:
            return None
        return modello.objects.filter(pk=int(valore[1:])).first()

    def clean(self):
        cd = super().clean()
        dest, azienda = cd.get("destinazione"), cd.get("azienda") or ""
        if azienda:
            atteso = "f" if dest == "passiva" else "c"
            if azienda[0] != atteso:
                self.add_error("azienda", "Per una fattura ricevuta scegli un fornitore; per fatture emesse e ordini un cliente.")
        elif not cd.get("nuova_denominazione"):
            self.add_error("nuova_denominazione", "Scegli un'azienda già registrata oppure inserisci la ragione sociale.")
        if dest in ("passiva", "attiva"):
            if not cd.get("numero"):
                self.add_error("numero", "Indica il numero della fattura.")
            if cd.get("imponibile") is None:
                self.add_error("imponibile", "Indica l'imponibile.")
        return cd
