// Interface web todo-cli : aucun script en ligne (CSP). Chargé dans <head> pour poser le thème avant l'affichage ;
// tout ce qui touche à la page attend DOMContentLoaded.
//
// - Thème clair/sombre : imposé par [web] theme (data-theme sur <html>), sinon celui du système.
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
// - Raccourcis clavier (comme la TUI) : j/k ligne suivante/précédente, Espace coche, et les touches posées dans les
//   gabarits (data-raccourci) : un bouton ou un lien est activé, un champ reçoit le focus. Pour d, s, v… c'est celui de la
//   ligne courante d'abord. Jamais pendant une saisie ni avec Ctrl, Alt ou ⌘ ; « ? » ouvre l'aide, où on peut les couper
//   (WCAG 2.1.4, choix gardé dans le navigateur).
// - Aperçu de la saisie rapide (4.45.0) : sous un champ marqué data-apercu, ce que todo comprendra (date, priorité, tags,
//   récurrence), demandé au serveur (data-apercu-url, fragment HTML) un court instant après la dernière frappe.
// - Texte enrichi (4.87.0) : dans un .editeur, la barre (Gras, Italique, Code, Lien, listes) et l'onglet Aperçu (rendu
//   demandé au serveur, POST /text/preview). Dans tout champ data-md : Ctrl+B, Ctrl+I, Ctrl+E (code), Ctrl+K (lien) ;
//   Ctrl+Entrée envoie le formulaire. L'insertion passe par execCommand("insertText") quand il existe, pour que
//   Ctrl+Z la défasse.
(function () {
  "use strict";
  var sombre = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
  // [web] theme : light ou dark imposent le thème ; auto (ou rien) suit le système, y compris quand il change
  function theme() {
    var choix = document.documentElement.getAttribute("data-theme");
    var sombreActif = choix === "dark" || (choix !== "light" && !!(sombre && sombre.matches));
    document.documentElement.setAttribute("data-bs-theme", sombreActif ? "dark" : "light");
  }
  theme();
  if (sombre && sombre.addEventListener) sombre.addEventListener("change", theme);
  document.documentElement.classList.add("js");          // montre ce qui n'a de sens qu'avec le script (barre d'édition)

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
  // portée d'un « tout cocher » : son groupe (<tbody> de l'agenda) s'il est dans un groupe, sinon tout le tableau
  function portee(tout) { return tout.closest("tbody") || tout.closest("table"); }

  function majLot() {
    var barre = document.getElementById("lot");
    if (!barre) return;
    var n = cases().filter(function (c) { return c.checked; }).length;
    barre.classList.toggle("d-none", n === 0);
    var compte = document.getElementById("lot-compte");
    if (compte) compte.textContent = n + (n > 1 ? " tâches cochées :" : " tâche cochée :");
    Array.prototype.forEach.call(document.querySelectorAll("[data-lot-tout]"), function (tout) {
      var dans = cases(portee(tout)), cochees = dans.filter(function (c) { return c.checked; }).length;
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
      cases(portee(e.target)).forEach(function (c) { c.checked = e.target.checked; });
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

  // ---------------------------------------------------------------- raccourcis clavier
  var CLE_RACCOURCIS = "todo.raccourcis";
  function raccourcisActifs() {
    try { return window.localStorage.getItem(CLE_RACCOURCIS) !== "non"; } catch (e) { return true; }
  }
  function memoriserRaccourcis(actifs) {
    try { window.localStorage.setItem(CLE_RACCOURCIS, actifs ? "oui" : "non"); } catch (e) { /* stockage indisponible */ }
  }

  function enSaisie(el) {
    return el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) && el.type !== "checkbox" && el.type !== "radio";
  }
  function visible(el) { return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length); }
  function lignesTaches() {
    return Array.prototype.filter.call(document.querySelectorAll("main tbody tr, main .carte"), function (l) {
      return l.querySelector("a[href]") && visible(l);
    });
  }
  function ligneCourante() {
    var el = document.activeElement;
    return el && el.closest ? el.closest("main tbody tr, main .carte") : null;
  }

  function aller(sens) {
    var lignes = lignesTaches();
    if (!lignes.length) return;
    var i = lignes.indexOf(ligneCourante());
    var j = i < 0 ? (sens > 0 ? 0 : lignes.length - 1) : Math.max(0, Math.min(lignes.length - 1, i + sens));
    var lien = lignes[j].querySelector("a[href]");
    lien.focus();
    lignes[j].scrollIntoView({ block: "nearest" });
  }

  function cible(touche) {
    var ligne = ligneCourante();
    var candidats = Array.prototype.filter.call(document.querySelectorAll('[data-raccourci="' + touche + '"]'), function (el) {
      var sa = el.closest("main tbody tr, main .carte");
      return (!sa || sa === ligne) && visible(el);
    });
    // dans une ligne : celui de la ligne courante ; sinon le premier hors des lignes
    return candidats.filter(function (el) { return ligne && ligne.contains(el); })[0]
      || candidats.filter(function (el) { return !el.closest("main tbody tr, main .carte"); })[0] || null;
  }

  function activer(el) {
    if (enSaisie(el)) {
      el.focus();
      if (el.select && el.type !== "search") el.select();
      return;
    }
    el.click();
    var puis = el.getAttribute("data-raccourci-puis");
    if (puis) window.setTimeout(function () { var champ = document.querySelector(puis); if (champ) champ.focus(); }, 350);
  }

  function aide() {
    var d = document.getElementById("aide-clavier");
    if (!d || !d.showModal || d.open) return;
    var interrupteur = document.getElementById("raccourcis-actifs");
    if (interrupteur) interrupteur.checked = raccourcisActifs();
    d.showModal();
  }

  document.addEventListener("keydown", function (e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    var el = document.activeElement;
    if (e.key === "Escape" && enSaisie(el)) { el.blur(); return; }
    if (enSaisie(el) || document.querySelector("dialog[open]") || !raccourcisActifs()) return;
    var touche = e.key;
    if (touche === "?") { e.preventDefault(); aide(); return; }
    if (touche === "j" || touche === "k") { e.preventDefault(); aller(touche === "j" ? 1 : -1); return; }
    if (touche === " ") {
      var ligne = ligneCourante(), c = ligne && ligne.querySelector("input.lot-case");
      if (c) { e.preventDefault(); c.click(); }
      return;
    }
    if (touche.length !== 1) return;
    var t = cible(touche);
    if (t) { e.preventDefault(); activer(t); }
  });

  document.addEventListener("click", function (e) {
    if (e.target.closest && e.target.closest("#ouvrir-aide-clavier")) aide();
  });
  document.addEventListener("change", function (e) {
    if (e.target.id === "raccourcis-actifs") { memoriserRaccourcis(e.target.checked); preparerRaccourcis(); }
  });

  function preparerRaccourcis() {
    var actifs = raccourcisActifs();
    var bouton = document.getElementById("ouvrir-aide-clavier");
    if (bouton) bouton.hidden = false;
    // aria-keyshortcuts : les lecteurs d'écran annoncent la touche (retiré si les raccourcis sont coupés)
    Array.prototype.forEach.call(document.querySelectorAll("[data-raccourci]"), function (el) {
      if (actifs) el.setAttribute("aria-keyshortcuts", el.getAttribute("data-raccourci")); else el.removeAttribute("aria-keyshortcuts");
    });
  }

  function preparer() {
    preparerRaccourcis();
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

  // ---------------------------------------------------------------- texte enrichi (4.87.0)
  var MARQUES = { gras: "**", italique: "*", code: "`" };

  function remplacerSelection(champ, debut, fin, texte, selDebut, selFin) {
    champ.focus();
    champ.setSelectionRange(debut, fin);
    var fait = false;
    try { fait = document.execCommand && document.execCommand("insertText", false, texte); } catch (e) { fait = false; }
    if (!fait || champ.value.substring(debut, debut + texte.length) !== texte) {
      champ.setRangeText(texte, debut, fin, "end");
      champ.dispatchEvent(new Event("input", { bubbles: true }));
    }
    champ.setSelectionRange(debut + selDebut, debut + selFin);
  }

  function entourer(champ, marque) {
    var d = champ.selectionStart, f = champ.selectionEnd, v = champ.value, sel = v.substring(d, f);
    var n = marque.length;
    // déjà entouré (sélection avec ou sans les marques) : on les enlève
    if (sel.length >= 2 * n && sel.slice(0, n) === marque && sel.slice(-n) === marque &&
        !(marque === "*" && sel.slice(0, 2) === "**" && sel.slice(-2) === "**")) {
      remplacerSelection(champ, d, f, sel.slice(n, -n), 0, sel.length - 2 * n);
      return;
    }
    if (d >= n && v.substring(d - n, d) === marque && v.substring(f, f + n) === marque &&
        !(marque === "*" && (v.charAt(d - 2) === "*" || v.charAt(f + 1) === "*"))) {
      remplacerSelection(champ, d - n, f + n, sel, 0, sel.length);
      return;
    }
    // espaces autour de la sélection laissés dehors (« **mot **» ne serait pas du gras)
    var avant = sel.match(/^\s*/)[0], apres = sel.match(/\s*$/)[0], coeur = sel.trim();
    remplacerSelection(champ, d, f, avant + marque + coeur + marque + apres,
                       avant.length + n, avant.length + n + coeur.length);
  }

  function lien(champ) {
    var d = champ.selectionStart, f = champ.selectionEnd, sel = champ.value.substring(d, f).trim();
    if (/^(https?:\/\/|www\.|mailto:)\S+$/i.test(sel)) {          // une adresse sélectionnée : on demande le texte
      remplacerSelection(champ, d, f, "[texte](" + sel + ")", 1, 6);
    } else {
      var texte = sel || "texte";
      remplacerSelection(champ, d, f, "[" + texte + "](https://)", texte.length + 3, texte.length + 11);
    }
  }

  function liste(champ, numerotee) {
    if (champ.tagName !== "TEXTAREA") return;
    var v = champ.value, d = v.lastIndexOf("\n", champ.selectionStart - 1) + 1;
    var f = v.indexOf("\n", Math.max(champ.selectionEnd - (champ.selectionEnd > champ.selectionStart ? 1 : 0), d));
    if (f < 0) f = v.length;
    var lignes = v.substring(d, f).split("\n");
    var motif = numerotee ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/;
    var toutes = lignes.every(function (l) { return !l.trim() || motif.test(l); });
    var n = 0;
    var nouveau = lignes.map(function (l) {
      if (!l.trim()) return l;
      if (toutes) return l.replace(motif, "");
      n += 1;
      return (numerotee ? n + ". " : "- ") + l.replace(/^\s*([-*+]|\d+[.)])\s+/, "");
    }).join("\n");
    remplacerSelection(champ, d, f, nouveau, nouveau.length, nouveau.length);
  }

  function formater(champ, format) {
    if (MARQUES[format]) entourer(champ, MARQUES[format]);
    else if (format === "lien") lien(champ);
    else if (format === "puces" || format === "numeros") liste(champ, format === "numeros");
  }

  function apercuTexte(editeur, montrer) {
    var champ = editeur.querySelector("textarea"), rendu = editeur.querySelector(".editeur-apercu");
    if (!champ || !rendu) return;
    editeur.querySelectorAll("[data-onglet]").forEach(function (b) {
      var actif = (b.getAttribute("data-onglet") === "apercu") === montrer;
      b.classList.toggle("active", actif);
      b.setAttribute("aria-pressed", actif ? "true" : "false");
    });
    editeur.querySelectorAll("[data-format]").forEach(function (b) { b.disabled = montrer; });
    champ.hidden = montrer;
    rendu.hidden = !montrer;
    if (!montrer) { champ.focus(); return; }
    rendu.textContent = "…";
    var donnees = new FormData();
    var jeton = champ.form && champ.form.querySelector("[name=csrf]");
    donnees.append("csrf", jeton ? jeton.value : "");
    donnees.append("texte", champ.value);
    window.fetch(editeur.getAttribute("data-apercu-texte"), { method: "POST", body: donnees, credentials: "same-origin",
                                                             headers: { "X-Requested-With": "fetch" } })
      .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
      .then(function (html) { rendu.innerHTML = html; })
      .catch(function () { rendu.textContent = "Aperçu indisponible (serveur injoignable ?)."; });
  }

  document.addEventListener("click", function (e) {
    var bouton = e.target.closest && e.target.closest(".editeur [data-format], .editeur [data-onglet]");
    if (!bouton) return;
    var editeur = bouton.closest(".editeur"), champ = editeur.querySelector("textarea");
    if (bouton.hasAttribute("data-onglet")) apercuTexte(editeur, bouton.getAttribute("data-onglet") === "apercu");
    else if (champ && !champ.hidden) formater(champ, bouton.getAttribute("data-format"));
  });

  document.addEventListener("keydown", function (e) {
    var champ = e.target;
    if (!champ.matches || !champ.matches("[data-md]") || !(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.key === "Enter") {
      e.preventDefault();
      if (champ.form) { if (champ.form.requestSubmit) champ.form.requestSubmit(); else champ.form.submit(); }
      return;
    }
    var format = { b: "gras", i: "italique", e: "code", k: "lien" }[e.key.toLowerCase()];
    if (!format || e.shiftKey) return;
    e.preventDefault();
    formater(champ, format);
  });

  // un formulaire envoyé pendant l'aperçu : on revient à l'écriture (sinon la zone, masquée, ne dirait rien si vide)
  document.addEventListener("submit", function (e) {
    e.target.querySelectorAll && e.target.querySelectorAll(".editeur").forEach(function (ed) {
      var champ = ed.querySelector("textarea");
      if (champ && champ.hidden) apercuTexte(ed, false);
    });
  }, true);

  // ---------------------------------------------------------------- aperçu de la saisie rapide
  // champs remplis à part dans le formulaire « Nouvelle tâche » : leur marqueur reste dans le titre (comme add --due…)
  var EXPLICITES = { date_echeance: "due", priorite: "prio", tags: "tags", recurrence: "repeat" };
  var minuterieApercu = null, requeteApercu = null;

  function majApercu(champ) {
    var cible = document.getElementById(champ.getAttribute("data-apercu"));
    var url = champ.getAttribute("data-apercu-url");
    if (!cible || !url || !window.fetch || !window.URLSearchParams) return;
    var texte = champ.value;
    if (!texte.trim()) { cible.innerHTML = ""; return; }
    var params = new URLSearchParams({ texte: texte, mode: champ.getAttribute("data-apercu-mode") || "tache" });
    var form = champ.form;
    if (form) {
      var litteral = form.querySelector("[name=litteral]"), rapide = form.querySelector("[name=saisie_rapide]");
      if (litteral && litteral.checked) params.set("litteral", "1");
      if (rapide && rapide.checked) params.set("rapide", "1");
      var garder = Object.keys(EXPLICITES).filter(function (nom) {
        var c = form.querySelector("[name=" + nom + "]");
        return c && c.value.trim();
      }).map(function (nom) { return EXPLICITES[nom]; });
      if (garder.length) params.set("garder", garder.join(","));
    }
    if (requeteApercu) requeteApercu.abort();
    requeteApercu = window.AbortController ? new AbortController() : null;
    window.fetch(url + "?" + params.toString(), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" },
                                                   signal: requeteApercu ? requeteApercu.signal : undefined })
      .then(function (r) { return r.ok ? r.text() : ""; })
      .then(function (html) { if (champ.value === texte) cible.innerHTML = html; })
      .catch(function () { /* requête remplacée par une plus récente, ou serveur injoignable : l'aperçu attend */ });
  }

  function planifierApercu(evenement) {
    var el = evenement.target;
    if (!el || !el.matches) return;
    var champ = el.matches("[data-apercu]") ? el : (el.form && el.form.querySelector("[data-apercu]"));
    if (!champ) return;
    window.clearTimeout(minuterieApercu);
    minuterieApercu = window.setTimeout(function () { majApercu(champ); }, 300);
  }
  document.addEventListener("input", planifierApercu);
  document.addEventListener("change", planifierApercu);

  // retour arrière après une action qui a changé d'adresse : la page affichée n'est pas celle de l'historique
  window.addEventListener("popstate", function () { window.location.reload(); });
  window.addEventListener("pagehide", function () { if (source) source.close(); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", preparer); else preparer();
})();
