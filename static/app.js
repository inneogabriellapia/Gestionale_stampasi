/* StampaSi · comportamento dell'interfaccia (nessuna libreria esterna). */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var html = document.documentElement;
  function salva(k, v) { try { localStorage.setItem(k, v); } catch (e) {} }

  /* ---------- menu: ridotto a icone (desktop) e a scomparsa (telefono) ---------- */
  var app = $("#app"), scrim = $("#scrim");
  var riduci = $("#riduci-menu");
  if (riduci) riduci.addEventListener("click", function () {
    var rail = html.getAttribute("data-menu") === "rail";
    if (rail) html.removeAttribute("data-menu"); else html.setAttribute("data-menu", "rail");
    salva("menuRidotto", rail ? "0" : "1");
  });
  function menuMobile(apri) { app.classList.toggle("menu-aperto", apri); scrim.hidden = !apri; }
  var apri = $("#apri-menu");
  if (apri) apri.addEventListener("click", function () { menuMobile(true); });
  if (scrim) scrim.addEventListener("click", function () { menuMobile(false); });

  /* ---------- tema chiaro / scuro ---------- */
  var tema = $("#cambia-tema");
  function iconaTema() {
    if (!tema) return;
    var scuro = html.getAttribute("data-theme") === "scuro";
    tema.querySelector("use").setAttribute("href", scuro ? "#i-sun" : "#i-moon");
  }
  if (tema) tema.addEventListener("click", function () {
    var nuovo = html.getAttribute("data-theme") === "scuro" ? "chiaro" : "scuro";
    html.setAttribute("data-theme", nuovo); salva("tema", nuovo); iconaTema();
  });
  iconaTema();

  /* ---------- sportello aiuto ---------- */
  var aiuto = $("#pannello-aiuto");
  function mostraAiuto(si) { if (aiuto) aiuto.hidden = !si; }
  var btnAiuto = $("#apri-aiuto");
  if (btnAiuto) btnAiuto.addEventListener("click", function () { mostraAiuto(aiuto.hidden); });
  var chiudiAiuto = $("#chiudi-aiuto");
  if (chiudiAiuto) chiudiAiuto.addEventListener("click", function () { mostraAiuto(false); });

  /* ---------- scorciatoie da tastiera ---------- */
  document.addEventListener("keydown", function (e) {
    var t = e.target.tagName;
    if (e.key === "/" && t !== "INPUT" && t !== "TEXTAREA" && t !== "SELECT") {
      var c = $("#cerca-globale"); if (c) { e.preventDefault(); c.focus(); c.select(); }
    }
    if (e.key === "?" && t !== "INPUT" && t !== "TEXTAREA" && t !== "SELECT") { e.preventDefault(); mostraAiuto(aiuto.hidden); }
    if (e.key === "Escape") {
      mostraAiuto(false);
      $$("details.menu[open]").forEach(function (d) { d.open = false; });
      if (app && app.classList.contains("menu-aperto")) menuMobile(false);
    }
  });
  document.addEventListener("click", function (e) {
    $$("details.menu[open]").forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });

  /* ---------- righe cliccabili nelle tabelle ---------- */
  $$("tr[data-href]").forEach(function (tr) {
    tr.classList.add("riga-link");
    tr.addEventListener("click", function (e) {
      if (e.target.closest("a, button, input, select, label")) return;
      window.location = tr.getAttribute("data-href");
    });
  });

  /* ---------- caricamento documenti ---------- */
  var body = document.body;
  var dialogo = $("#carica");
  var destScelta = body.dataset.destinazione || "auto";
  var nomi = { auto: "riconoscimento automatico", passiva: "come fatture ricevute", attiva: "come fatture emesse",
               commessa: "come ordini dei clienti" };

  function impostaDest(d) {
    destScelta = d;
    $$("#scegli-dest button").forEach(function (b) { b.classList.toggle("on", b.dataset.dest === d); });
  }
  $$("#scegli-dest button").forEach(function (b) { b.addEventListener("click", function () { impostaDest(b.dataset.dest); }); });
  function apriCarica(dest) {
    impostaDest(dest || body.dataset.destinazione || "auto");
    if (dialogo && dialogo.showModal) dialogo.showModal();
  }
  var btnCarica = $("#apri-carica");
  if (btnCarica) btnCarica.addEventListener("click", function () { apriCarica(); });
  $$("[data-apri-carica]").forEach(function (b) { b.addEventListener("click", function () { apriCarica(b.dataset.apriCarica); }); });
  $$("[data-chiudi]").forEach(function (b) { b.addEventListener("click", function () { b.closest("dialog").close(); }); });

  var inputCarica = $("#file-carica");
  if (inputCarica) inputCarica.addEventListener("change", function () {
    carica(inputCarica.files, destScelta); inputCarica.value = ""; if (dialogo) dialogo.close();
  });
  var zona = $("#zona-carica");
  if (zona) {
    zona.addEventListener("dragover", function (e) { e.preventDefault(); zona.classList.add("over"); });
    zona.addEventListener("dragleave", function () { zona.classList.remove("over"); });
  }
  // campi file nelle pagine (es. "Carica ordine del cliente")
  $$("input[data-carica-subito]").forEach(function (inp) {
    inp.addEventListener("change", function () { carica(inp.files, inp.dataset.caricaSubito); inp.value = ""; });
  });

  // pagine con un proprio riquadro per i file (Importa da Excel, catalogo prodotti): il file trascinato va nel
  // riquadro e si invia con il pulsante del modulo, NON al caricamento documenti (che non accetta gli Excel)
  var zoneLocali = $$("label.dropzone").filter(function (z) {
    var i = z.querySelector("input[type=file]"); return i && !i.hasAttribute("data-carica-subito");
  });
  function mostraNome(z, inp) {
    var t = z.querySelector("strong");
    if (t && inp.files.length) { t.dataset.originale = t.dataset.originale || t.textContent; t.textContent = "Scelto: " + inp.files[0].name; }
  }
  zoneLocali.forEach(function (z) {
    var inp = z.querySelector("input[type=file]");
    inp.addEventListener("change", function () { mostraNome(z, inp); });
    z.addEventListener("dragover", function (e) { e.preventDefault(); z.classList.add("over"); });
    z.addEventListener("dragleave", function () { z.classList.remove("over"); });
    z.addEventListener("drop", function (e) {
      e.preventDefault(); e.stopPropagation(); z.classList.remove("over");
      if (!e.dataTransfer || !e.dataTransfer.files.length) return;
      var dt = new DataTransfer(); dt.items.add(e.dataTransfer.files[0]);
      inp.files = dt.files; mostraNome(z, inp);
    });
  });

  // trascina su qualunque punto della pagina
  var velo = $("#rilascia"), contatore = 0;
  function haFile(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types, "Files") >= 0; }
  if (zoneLocali.length) {
    // qui niente caricamento documenti: fuori dai riquadri il file trascinato viene ignorato (il browser non lo apre)
    document.addEventListener("dragover", function (e) { if (haFile(e)) e.preventDefault(); });
    document.addEventListener("drop", function (e) { if (haFile(e)) e.preventDefault(); });
  }
  document.addEventListener("dragenter", function (e) {
    if (!haFile(e) || zoneLocali.length) return;
    contatore++; velo.hidden = false;
    var dz = e.target.closest && e.target.closest("[data-destinazione-zona]");
    var d = dz ? dz.dataset.destinazioneZona : (dialogo && dialogo.open ? destScelta : body.dataset.destinazione);
    $("#rilascia-dest").textContent = nomi[d] || "";
  });
  document.addEventListener("dragleave", function () { if (--contatore <= 0) { contatore = 0; velo.hidden = true; } });
  document.addEventListener("dragover", function (e) { if (haFile(e)) e.preventDefault(); });
  document.addEventListener("drop", function (e) {
    if (!haFile(e) || zoneLocali.length) return;
    e.preventDefault(); contatore = 0; velo.hidden = true;
    if (zona) zona.classList.remove("over");
    var dz = e.target.closest ? e.target.closest("[data-destinazione-zona]") : null;
    var d = dz ? dz.dataset.destinazioneZona : (dialogo && dialogo.open ? destScelta : body.dataset.destinazione);
    if (dialogo && dialogo.open) dialogo.close();
    var voci = e.dataTransfer.items ? Array.prototype.slice.call(e.dataTransfer.items) : [];
    var entrate = voci.map(function (it) { return it.webkitGetAsEntry ? it.webkitGetAsEntry() : null; });
    if (entrate.some(function (x) { return x && x.isDirectory; })) {
      // cartella trascinata: si raccolgono tutti i file, anche nelle sottocartelle
      leggiEntrate(entrate.filter(Boolean)).then(function (tutti) { carica(tutti, d); });
    } else {
      carica(e.dataTransfer.files, d);
    }
  });
  function leggiEntrate(entrate) {
    return Promise.all(entrate.map(function (en) {
      if (en.isFile) return new Promise(function (ok) { en.file(function (f) { ok([f]); }, function () { ok([]); }); });
      if (!en.isDirectory) return Promise.resolve([]);
      var lettore = en.createReader(), tutte = [];
      return new Promise(function (ok) {
        (function prossime() {
          lettore.readEntries(function (lotto) {
            if (!lotto.length) { leggiEntrate(tutte).then(ok); return; }
            tutte = tutte.concat(Array.prototype.slice.call(lotto)); prossime();
          }, function () { leggiEntrate(tutte).then(ok); });
        })();
      });
    })).then(function (liste) { return [].concat.apply([], liste); });
  }
  var inputCartella = $("#cartella-carica");
  if (inputCartella) inputCartella.addEventListener("change", function () {
    carica(inputCartella.files, destScelta); inputCartella.value = ""; if (dialogo) dialogo.close();
  });

  var pannello = $("#esiti-import"), lista = $("#esiti-lista");
  var etichette = { creato: "Registrato", allegato: "Allegato", da_confermare: "Da controllare", duplicato: "Già presente",
                    ignorato: "Non importato", errore: "Errore", attesa: "In corso" };
  function voce(file, testo, stato, url, avvisi) {
    var li = document.createElement("li");
    var riga = document.createElement("div");
    var b = document.createElement("span"); b.className = "badge " + stato; b.textContent = etichette[stato] || stato;
    var f = document.createElement("span"); f.className = "file"; f.textContent = " " + file;
    riga.appendChild(b); riga.appendChild(f); li.appendChild(riga);
    if (testo) {
      var d = document.createElement(url ? "a" : "div"); d.className = "small"; d.textContent = testo;
      if (url) d.href = url;
      li.appendChild(d);
    }
    (avvisi || []).slice(0, 6).forEach(function (a) {
      var m = document.createElement("div"); m.className = "small muted"; m.textContent = "⚠ " + a; li.appendChild(m);
    });
    lista.insertBefore(li, lista.firstChild); return li;
  }
  var ESTENSIONI = /\.(pdf|xml|p7m|zip|jpe?g|png|php)$/i, PER_INVIO = 25;
  // tanti file (es. una cartella intera): si mandano a gruppi, uno dopo l'altro
  function carica(files, destinazione, sostituisci, aggiungi) {
    if (!files || !files.length) return;
    files = Array.prototype.slice.call(files).filter(function (f) { return ESTENSIONI.test(f.name); });
    if (!files.length) { pannello.hidden = false; voce("Nessun file da caricare", "Servono PDF, XML, P7M, ZIP o foto.", "ignorato"); return; }
    if (files.length <= PER_INVIO) return caricaGruppo(files, destinazione, sostituisci, aggiungi);
    var gruppi = [];
    for (var i = 0; i < files.length; i += PER_INVIO) gruppi.push(files.slice(i, i + PER_INVIO));
    pannello.hidden = false;
    var stato = voce("Cartella: " + files.length + " file", "0 di " + files.length + " caricati…", "attesa");
    var fatti = 0;
    gruppi.reduce(function (catena, g) {
      return catena.then(function () {
        return caricaGruppo(g, destinazione, sostituisci, aggiungi).then(function () {
          fatti += g.length; stato.querySelector(".small").textContent = fatti + " di " + files.length + " caricati…";
        });
      });
    }, Promise.resolve()).then(function () {
      stato.querySelector(".badge").className = "badge creato"; stato.querySelector(".badge").textContent = "Finito";
      stato.querySelector(".small").textContent = files.length + " file caricati";
    });
  }
  function caricaGruppo(files, destinazione, sostituisci, aggiungi) {
    if (!files || !files.length) return Promise.resolve();
    files = Array.prototype.slice.call(files);
    var token = $("#csrf-form input[name=csrfmiddlewaretoken]").value;
    var dati = new FormData();
    Array.prototype.forEach.call(files, function (f) { dati.append("file", f); });
    dati.append("destinazione", destinazione || "auto");
    dati.append("crea_commesse", "on");
    if (sostituisci) dati.append("sostituisci", "1");
    if (aggiungi) dati.append("aggiungi", "1");
    pannello.hidden = false;
    var attesa = voce(files.length + (files.length === 1 ? " file" : " file"), "Lettura dei documenti in corso…", "attesa");
    return fetch(body.dataset.importaUrl, {
      method: "POST", body: dati, credentials: "same-origin",
      headers: { "X-CSRFToken": token, "X-Requested-With": "fetch" }
    }).then(function (r) {
      if (r.status === 403) throw new Error("sessione scaduta: rientra nel gestionale");
      if (!r.ok) throw new Error("errore " + r.status);
      return r.json();
    }).then(function (j) {
      attesa.remove();
      var elenco = j.esiti || [];
      elenco.slice().reverse().forEach(function (es, k) {
        var li = voce(es.file, es.descrizione, es.stato, es.url, es.avvisi);
        var indice = elenco.length - 1 - k;
        if (es.stato === "duplicato" && files[indice] && files.length === elenco.length) {
          // documento già presente: si chiede se sostituirlo (la vecchia viene eliminata) o aggiungerlo (restano tutte e due)
          var scelta = document.createElement("div"); scelta.className = "actions"; scelta.style.marginTop = "6px";
          var domanda = document.createElement("div"); domanda.className = "small strong"; domanda.style.width = "100%";
          domanda.textContent = "Questa fattura c'è già. Vuoi sostituirla?";
          var si = document.createElement("button"); si.type = "button"; si.className = "btn btn-primary btn-sm";
          si.textContent = "Sì, sostituisci (elimina la vecchia)";
          var no = document.createElement("button"); no.type = "button"; no.className = "btn btn-secondary btn-sm";
          no.textContent = "No, aggiungi anche questa";
          var annulla = document.createElement("button"); annulla.type = "button"; annulla.className = "btn btn-ghost btn-sm";
          annulla.textContent = "Lascia stare";
          si.addEventListener("click", function () { li.remove(); carica([files[indice]], destinazione, true, false); });
          no.addEventListener("click", function () { li.remove(); carica([files[indice]], destinazione, false, true); });
          annulla.addEventListener("click", function () { scelta.remove(); var n = document.createElement("div");
            n.className = "small muted"; n.textContent = "Nessuna modifica: resta il documento già registrato."; li.appendChild(n); });
          scelta.appendChild(domanda); scelta.appendChild(si); scelta.appendChild(no); scelta.appendChild(annulla); li.appendChild(scelta);
        }
      });
      $("#aggiorna-pagina").hidden = false;
    }).catch(function (err) {
      attesa.remove(); voce("Caricamento non riuscito", err.message, "errore");
    });
  }
  var chiudi = $("#chiudi-esiti");
  if (chiudi) chiudi.addEventListener("click", function () { pannello.hidden = true; lista.innerHTML = ""; });
  var aggiorna = $("#aggiorna-pagina");
  if (aggiorna) aggiorna.addEventListener("click", function () { location.reload(); });

  /* ---------- righe dei documenti: aggiungi riga ---------- */
  $$("[data-aggiungi-riga]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var prefisso = btn.dataset.aggiungiRiga;
      var totale = document.getElementById("id_" + prefisso + "-TOTAL_FORMS");
      var modello = document.getElementById("modello-" + prefisso);
      var corpo = document.getElementById("righe-" + prefisso);
      var n = parseInt(totale.value, 10);
      var tr = modello.content.firstElementChild.cloneNode(true);
      tr.innerHTML = tr.innerHTML.replace(/__prefix__/g, String(n));
      corpo.appendChild(tr); totale.value = String(n + 1);
      var primo = tr.querySelector("input, select"); if (primo) primo.focus();
    });
  });

  /* ---------- conferme prima di azioni irreversibili ---------- */
  $$("form[data-conferma]").forEach(function (f) {
    f.addEventListener("submit", function (e) { if (!window.confirm(f.dataset.conferma)) e.preventDefault(); });
  });

  /* ---------- margini: mostra solo i campi del periodo scelto ---------- */
  $$("form[data-periodi]").forEach(function (f) {
    var scelta = f.querySelector("[name=vista]");
    if (!scelta) return;
    var aggiornaPeriodo = function () {
      $$("[data-se-vista]", f).forEach(function (el) {
        el.hidden = el.dataset.seVista.split(" ").indexOf(scelta.value) < 0;
      });
    };
    scelta.addEventListener("change", aggiornaPeriodo); aggiornaPeriodo();
  });

  /* ---------- invio automatico dei filtri ---------- */
  $$("form[data-auto] select").forEach(function (s) { s.addEventListener("change", function () { s.form.submit(); }); });
  /* caselle e scelte delle impostazioni: si salvano appena cambiate, senza premere "Salva" */
  $$("[data-salva-subito]").forEach(function (c) { c.addEventListener("change", function () { c.form.submit(); }); });

  /* ---------- controlla documento: mostra i campi giusti ---------- */
  var dest = $("#id_destinazione");
  if (dest) {
    var aggiornaCampi = function () {
      var ordine = dest.value === "commessa";
      $$("[data-solo-fattura]").forEach(function (el) { el.hidden = ordine; });
      $$("[data-solo-ordine]").forEach(function (el) { el.hidden = !ordine; });
    };
    dest.addEventListener("change", aggiornaCampi); aggiornaCampi();
  }
  var sceltaAzienda = $("#id_azienda");
  if (sceltaAzienda) {
    var nuova = $("#nuova-azienda");
    var aggiornaAzienda = function () { if (nuova) nuova.hidden = !!sceltaAzienda.value; };
    sceltaAzienda.addEventListener("change", aggiornaAzienda); aggiornaAzienda();
  }

  /* ---------- schede (es. margine per categoria: oggi / settimana / mese / anno) ---------- */
  $$("[data-schede]").forEach(function (seg) {
    seg.addEventListener("click", function (e) {
      var a = e.target.closest("[data-scheda]"); if (!a) return;
      e.preventDefault();
      $$("[data-scheda]", seg).forEach(function (x) { x.classList.toggle("on", x === a); });
      var card = seg.closest(".card") || document;
      $$("[data-pannello]", card).forEach(function (p) { p.hidden = p.getAttribute("data-pannello") !== a.getAttribute("data-scheda"); });
    });
  });

  /* ---------- conferma su un singolo pulsante ---------- */
  $$("button[data-conferma]").forEach(function (b) {
    b.addEventListener("click", function (e) { if (!window.confirm(b.dataset.conferma)) e.preventDefault(); });
  });

  /* ---------- rebate di un fornitore: righe da aggiungere/togliere e Previsione ricalcolata mentre si scrive ---------- */
  var schedaRebate = $("#scheda-rebate");
  if (schedaRebate) {
    var corpo = $("#righe-rebate tbody"), modello = $("#riga-rebate-nuova"), attesa = null, ultima = 0;
    var unita = function (tr) {
      var sel = tr.querySelector("select[name=riga_applicazione]"), u = tr.querySelector("[data-unita]");
      if (sel && u) u.textContent = sel.value === "fisso" ? "€" : "%";
    };
    var ricalcola = function () {
      var n = ++ultima;
      fetch(schedaRebate.dataset.calcolaUrl, { method: "POST", body: new FormData(schedaRebate), credentials: "same-origin",
        headers: { "X-Requested-With": "fetch" } })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (n !== ultima) return;                  // è già partito un calcolo più recente
          var box = $("#previsione-errori");
          if (d.errori && d.errori.length) { box.hidden = false; box.querySelector("span").textContent = d.errori.join(" · "); return; }
          box.hidden = true;
          $$("[data-campo]", schedaRebate).forEach(function (el) { if (d[el.dataset.campo] !== undefined) el.textContent = d[el.dataset.campo]; });
          var fm = schedaRebate.querySelector("[name=fatturato_manuale]"), pm = schedaRebate.querySelector("[name=previsione_manuale]");
          if (fm) fm.placeholder = d.fatturato_calcolato;
          if (pm) pm.placeholder = d.previsione_calcolata;
        })
        .catch(function () {});
    };
    var piuTardi = function () { clearTimeout(attesa); attesa = setTimeout(ricalcola, 350); };
    var aggiungi = function () {
      var tr = modello.content.firstElementChild.cloneNode(true);
      var sopra = corpo.lastElementChild;
      if (sopra) {                                    // stessa applicazione della riga sopra
        var sel = sopra.querySelector("select[name=riga_applicazione]");
        if (sel) tr.querySelector("select[name=riga_applicazione]").value = sel.value;
      }
      corpo.appendChild(tr); unita(tr);
      var primo = tr.querySelector("input"); if (primo) primo.focus();
    };
    schedaRebate.addEventListener("input", function (e) { if (e.target.matches("[data-ricalcola]")) piuTardi(); });
    schedaRebate.addEventListener("change", function (e) {
      if (e.target.matches("select[name=riga_applicazione]")) unita(e.target.closest("tr"));
      if (e.target.matches("[data-ricalcola]")) piuTardi();
    });
    schedaRebate.addEventListener("click", function (e) {
      var togli = e.target.closest("[data-togli-riga]");
      if (togli) { corpo.removeChild(togli.closest("tr")); if (!corpo.children.length) aggiungi(); piuTardi(); }
      if (e.target.closest("[data-aggiungi-riga]")) aggiungi();
    });
  }

  /* ---------- regole trasporti: righe nuove ---------- */
  var tabTrasporti = $("#tabella-trasporti");
  if (tabTrasporti) {
    var modelloT = $("#riga-trasporti-nuova"), corpoT = tabTrasporti.querySelector("tbody");
    $$("[data-aggiungi-trasporto]").forEach(function (b) {
      b.addEventListener("click", function () {
        var tr = modelloT.content.firstElementChild.cloneNode(true);
        corpoT.appendChild(tr);
        tr.querySelector("input").focus();
      });
    });
    tabTrasporti.addEventListener("click", function (e) {
      var t = e.target.closest("[data-togli-nuova]"); if (t) corpoT.removeChild(t.closest("tr"));
    });
  }

  /* ---------- pagine con un lavoro in corso: si aggiornano da sole ---------- */
  var ric = $("[data-ricarica]");
  if (ric) setTimeout(function () { location.reload(); }, (parseInt(ric.getAttribute("data-ricarica"), 10) || 4) * 1000);
})();
