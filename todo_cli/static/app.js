// Interface web todo-cli : aucun script en ligne (CSP). Chargé dans <head> pour poser le thème avant l'affichage ;
// tout ce qui touche à la page attend DOMContentLoaded.
//
// - Thème clair/sombre selon le système.
// - Formulaires : envoi automatique (data-autosubmit), confirmation (data-confirm).
// - Actions sans rechargement : un formulaire POST est envoyé par fetch, puis la barre de menu, le contenu et les
//   messages sont remplacés par ceux de la page renvoyée (même code côté serveur que sans script). Le défilement est
//   gardé, et le focus revient sur la ligne où l'on était. En cas de souci, envoi classique du formulaire.
// - Messages en bas de l'écran : disparaissent seuls (data-duree, en secondes ; 0 = jamais), pas tant que la souris ou
//   le focus clavier est dessus.
// - Flux d'événements (SSE) : signale qu'une autre interface a modifié les tâches ; on propose d'actualiser.
// - Actions groupées : la barre (form#lot) n'apparaît qu'une fois une tâche cochée et dit combien ; « tout cocher » par
//   tableau ; Maj+clic coche une plage ; Entrée dans un champ de la barre déclenche son bouton (data-entree) ; un
//   bouton peut porter sa propre confirmation (data-confirm).
(function () {
  "use strict";
  var sombre = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  function theme() { document.documentElement.setAttribute("data-bs-theme", sombre && sombre.matches ? "dark" : "light"); }
  theme();
  if (sombre && sombre.addEventListener) sombre.addEventListener("change", theme);

  var LIGNES = "tbody tr, .carte, .list-group-item";
  var source = null;

  document.addEventListener("change", function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute("data-autosubmit")) {
      if (e.target.form.requestSubmit) e.target.form.requestSubmit(); else e.target.form.submit();
    }
  });

  // ---------------------------------------------------------------- messages
  function programmer(message) {
    var duree = parseInt(message.getAttribute("data-duree") || "0", 10);
    if (!duree || message.hasAttribute("data-programme")) return;
    message.setAttribute("data-programme", "");
    var reste = duree * 1000, depart = Date.now(), minuteur = null;
    function lancer() { depart = Date.now(); minuteur = window.setTimeout(fermer, reste); }
    function suspendre() { if (minuteur) { window.clearTimeout(minuteur); minuteur = null; reste -= Date.now() - depart; } }
    function fermer() {
      if (message.matches(":hover") || message.contains(document.activeElement)) { reste = 2000; lancer(); return; }
      message.classList.remove("show");
      window.setTimeout(function () { if (message.parentNode) message.parentNode.removeChild(message); }, 200);
    }
    message.addEventListener("mouseenter", suspendre);
    message.addEventListener("mouseleave", function () { if (!minuteur) lancer(); });
    message.addEventListener("focusin", suspendre);
    message.addEventListener("focusout", function () { if (!minuteur && !message.contains(document.activeElement)) lancer(); });
    lancer();
  }

  // ---------------------------------------------------------------- flux d'événements
  function ecouter() {
    if (source) { source.close(); source = null; }
    var live = document.getElementById("live");
    if (!live || !window.EventSource) return;
    source = new EventSource(live.getAttribute("data-events"));
    var compte = 0;
    source.addEventListener("change", function () {
      compte += 1;
      var n = document.getElementById("live-count");
      if (n) n.textContent = compte + (compte > 1 ? " modifications" : " modification");
      live.classList.remove("d-none");
    });
  }

  // ---------------------------------------------------------------- actions groupées
  var derniereCase = null;
  function cases(racine) { return Array.prototype.slice.call((racine || document).querySelectorAll("input.lot-case")); }

  function majLot() {
    var barre = document.getElementById("lot");
    if (!barre) return;
    var n = cases().filter(function (c) { return c.checked; }).length;
    barre.classList.toggle("d-none", n === 0);
    var compte = document.getElementById("lot-compte");
    if (compte) compte.textContent = n + (n > 1 ? " tâches cochées :" : " tâche cochée :");
    Array.prototype.forEach.call(document.querySelectorAll("[data-lot-tout]"), function (tout) {
      var dans = cases(tout.closest("table")), cochees = dans.filter(function (c) { return c.checked; }).length;
      tout.checked = dans.length > 0 && cochees === dans.length;
      tout.indeterminate = cochees > 0 && cochees < dans.length;
    });
  }

  document.addEventListener("click", function (e) {
    var c = e.target;
    if (!c.classList || !c.classList.contains("lot-case")) return;
    if (e.shiftKey && derniereCase && derniereCase !== c && document.contains(derniereCase)) {
      var toutes = cases(), a = toutes.indexOf(derniereCase), b = toutes.indexOf(c);
      toutes.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(function (x) { x.checked = c.checked; });
    }
    derniereCase = c;
    majLot();
  });

  document.addEventListener("change", function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute("data-lot-tout")) {
      cases(e.target.closest("table")).forEach(function (c) { c.checked = e.target.checked; });
    }
    if (e.target.classList && (e.target.classList.contains("lot-case") || e.target.hasAttribute("data-lot-tout"))) majLot();
  });

  document.addEventListener("keydown", function (e) {
    var champ = e.target;
    if (e.key !== "Enter" || !champ.getAttribute || !champ.getAttribute("data-entree") || !champ.form) return;
    e.preventDefault();
    var bouton = champ.form.querySelector('button[name="action"][value="' + champ.getAttribute("data-entree") + '"]');
    if (bouton && champ.form.requestSubmit) champ.form.requestSubmit(bouton); else if (bouton) bouton.click();
  });

  function preparer() {
    Array.prototype.forEach.call(document.querySelectorAll("#messages .message"), programmer);
    Array.prototype.forEach.call(document.querySelectorAll("[data-lot-tout]"), function (t) { t.hidden = false; });
    derniereCase = null;
    majLot();
    ecouter();
  }

  // ---------------------------------------------------------------- actions sans rechargement
  function sansAncre(url) { return url.split("#")[0]; }

  // repli : envoi ordinaire, avec le bouton cliqué (sans lui, le serveur ne saurait pas quelle action faire)
  function envoiClassique(form, bouton) {
    form.setAttribute("data-classique", "");
    if (bouton && form.requestSubmit) form.requestSubmit(bouton);
    else HTMLFormElement.prototype.submit.call(form);
  }

  // attributs lus par getAttribute : un champ nommé « action » ou « method » masquerait form.action / form.method
  function adresse(form) { return new URL(form.getAttribute("action") || window.location.href, window.location.href); }

  function focaliser(element) {
    if (!element) return;
    if (!element.matches("a[href], button, input, select, textarea, [tabindex]")) element.setAttribute("tabindex", "-1");
    element.focus({ preventScroll: true });
  }

  function remplacer(url, texte, contexte) {
    var doc = new DOMParser().parseFromString(texte, "text/html");
    var nouveauMain = doc.querySelector("main");
    if (!nouveauMain) return false;
    var memePage = sansAncre(url) === sansAncre(window.location.href);
    var y = window.scrollY;
    document.title = doc.title;
    [["nav.navbar", "nav.navbar"], ["main", "main"]].forEach(function (paire) {
      var ancien = document.querySelector(paire[0]), nouveau = doc.querySelector(paire[1]);
      if (ancien && nouveau) ancien.replaceWith(document.importNode(nouveau, true));
    });
    // la zone des messages reste la même (aria-live) : seul son contenu change, pour être bien annoncé
    var zone = document.getElementById("messages"), messages = doc.getElementById("messages");
    if (zone && messages) zone.innerHTML = messages.innerHTML;
    if (memePage) {
      window.scrollTo(0, y);
    } else {
      window.history.pushState({ todo: true }, "", url);
      window.scrollTo(0, 0);
    }
    preparer();
    // focus : le bouton du nouveau message après « Annuler » ; sinon la ligne au même rang (ou la précédente, si la
    // tâche a quitté la liste) ; sinon le titre de la page
    if (contexte.depuisMessage) {
      focaliser(document.querySelector("#messages .btn-annuler") || document.querySelector("main h1"));
    } else if (memePage && contexte.rang >= 0) {
      var lignes = document.querySelectorAll(LIGNES);
      var ligne = lignes[Math.min(contexte.rang, lignes.length - 1)];
      focaliser(ligne ? ligne.querySelector("a[href], button") : document.querySelector("main h1"));
    } else {
      focaliser(document.querySelector("main h1"));
    }
    return true;
  }

  document.addEventListener("submit", function (e) {
    var form = e.target;
    var message = (e.submitter && e.submitter.getAttribute("data-confirm")) || form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) { e.preventDefault(); return; }
    if (e.defaultPrevented || !window.fetch || !window.DOMParser || form.hasAttribute("data-classique")) return;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post" || form.getAttribute("target")) return;
    if (form.querySelector("input[type=file]")) return;
    var action = adresse(form);
    if (action.origin !== window.location.origin || /^\/(login|logout)$/.test(action.pathname)) return;

    e.preventDefault();
    var donnees = new FormData(form);
    if (e.submitter && e.submitter.name) donnees.append(e.submitter.name, e.submitter.value);
    // les cases rattachées par l'attribut `form` sont déjà dans FormData(form) ; rien à ajouter
    var ligne = form.closest(LIGNES);
    var contexte = {
      rang: ligne ? Array.prototype.indexOf.call(document.querySelectorAll(LIGNES), ligne) : -1,
      depuisMessage: !!form.closest("#messages") || form.id === "lot"
    };
    var boutons = form.querySelectorAll("button, input[type=submit]");
    Array.prototype.forEach.call(boutons, function (b) { b.disabled = true; });
    form.setAttribute("aria-busy", "true");
    if (source) { source.close(); source = null; }       // notre propre modification ne doit pas allumer « Actualiser »

    var bouton = e.submitter || null;
    window.fetch(action.href, { method: "POST", body: donnees, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        if (!r.ok) throw new Error(String(r.status));
        return r.text().then(function (texte) { return { url: r.url, texte: texte }; });
      })
      .then(function (reponse) {
        if (!remplacer(reponse.url, reponse.texte, contexte)) throw new Error("page");
      })
      .catch(function () {
        Array.prototype.forEach.call(boutons, function (b) { b.disabled = false; });
        form.removeAttribute("aria-busy");
        envoiClassique(form, bouton);
      });
  });

  // retour arrière après une action qui a changé d'adresse : la page affichée n'est pas celle de l'historique
  window.addEventListener("popstate", function () { window.location.reload(); });
  window.addEventListener("pagehide", function () { if (source) source.close(); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", preparer); else preparer();
})();
