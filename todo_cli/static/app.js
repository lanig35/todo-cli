// Interface web todo-cli : aucun script en ligne (CSP). Thème clair/sombre selon le système, confirmations.
(function () {
  var sombre = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  function theme() { document.documentElement.setAttribute("data-bs-theme", sombre && sombre.matches ? "dark" : "light"); }
  theme();
  if (sombre && sombre.addEventListener) sombre.addEventListener("change", theme);
  document.addEventListener("change", function (e) {
    if (e.target.hasAttribute("data-autosubmit")) e.target.form.submit();
  });
  document.addEventListener("submit", function (e) {
    var message = e.target.getAttribute("data-confirm");
    if (message && !window.confirm(message)) e.preventDefault();
  });
  // Page de liste : un flux d'événements (SSE) signale qu'une autre interface a modifié les tâches ; on propose d'actualiser, sans recharger de force.
  var live = document.getElementById("live");
  if (live && window.EventSource) {
    var source = new EventSource(live.getAttribute("data-events"));
    var compte = 0;
    source.addEventListener("change", function () {
      compte += 1;
      var n = document.getElementById("live-count");
      if (n) n.textContent = compte + (compte > 1 ? " modifications" : " modification");
      live.classList.remove("d-none");
    });
    window.addEventListener("pagehide", function () { source.close(); });
  }
})();
