/* Applica subito il tema e il menu ridotto salvati, prima che la pagina venga disegnata (niente lampeggi). */
(function () {
  try {
    var t = localStorage.getItem("tema");
    if (!t) t = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "scuro" : "chiaro";
    document.documentElement.setAttribute("data-theme", t);
    if (localStorage.getItem("menuRidotto") === "1") document.documentElement.setAttribute("data-menu", "rail");
  } catch (e) {}
})();
