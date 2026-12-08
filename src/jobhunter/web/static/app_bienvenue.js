// --- The welcome (3.78): a folder without a profile, before the application ---------
// jobhunter.web.onboarding answers. A previous folder's data to take back, or the CV
// (chosen, or dropped: pywebview gives the dropped file's path to Python, which calls
// cvDepose), then the form prefilled from it; once the profile is written the window
// restarts on it. Until 3.77 these were customtkinter windows before this one.
let enBienvenue = false;

async function bienvenue(b) {
  enBienvenue = true;
  document.body.classList.add("sans-profil");
  await appel("textes").then(chargerCatalogue).catch(() => { /* French */ });
  if (b.message) toast(b.message.replace(/^!/, ""), b.message.startsWith("!"));
  if (b.cv) formulaireProfil(b.cv);
  else if (b.reprise && b.reprise.length) ecranReprise(b);
  else ecranCv();
  affiche();
}

function carteBienvenue(...enfants) {
  $("vue").replaceChildren(h("div", { class: "bienvenue" }, h("div", { class: "verre panneau" }, ...enfants)));
}

const plusTard = () => appel("plus_tard");

function ecranReprise(b) {
  const msg = h("p", { class: "erreur-texte", role: "alert" });
  const reprendre = async (dossier) => {
    msg.textContent = "Copie en cours…";
    const r = await appel("reprendre", dossier);
    if (r && r.ok === false) msg.textContent = r.erreur;
  };
  carteBienvenue(
    h("h1", { class: "grand-titre" }, "Bon retour"),
    h("p", { class: "sous" }, "Ce dossier est vide, mais un autre JobHunter a déjà ton profil. Reprends ses données (profil, CV, offres, candidatures) : elles sont copiées ici, l'ancien dossier ne change pas."),
    h("div", { class: "reprises" }, b.reprise.map((r) => h("div", { class: "reprise" },
      h("div", { class: "coupe" }, h("div", { translate: "no" }, r.dossier), h("div", { class: "sous" }, `profil du ${r.date}`)),
      bouton("Reprendre", "", () => reprendre(r.dossier), "plein")))),
    msg,
    h("div", { class: "boutons" },
      bouton("Autre dossier…", "", async () => {
        const c = await appel("choisir_ancien_dossier");
        if (c && c.erreur) msg.textContent = c.erreur;
        else if (c && c.dossier) reprendre(c.dossier);
      }),
      bouton("Nouveau profil", "", () => ecranCv())));
}

function ecranCv(erreur = "") {
  const msg = h("p", { class: "erreur-texte", role: "alert" }, erreur);
  const choisir = async () => {
    const c = await appel("choisir_cv");
    if (c && c.erreur) msg.textContent = c.erreur;
    else if (c && c.cv) formulaireProfil(c.cv);
  };
  const zone = h("div", { class: "depot-cv", tabindex: 0, role: "button", onclick: choisir,
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choisir(); } } },
  h("strong", {}, "Dépose ton CV ici"), h("span", {}, "PDF ou Word"));
  for (const t of ["dragenter", "dragover"]) zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("survol"); });
  for (const t of ["dragleave", "drop"]) zone.addEventListener(t, () => zone.classList.remove("survol"));
  carteBienvenue(
    h("h1", { class: "grand-titre" }, "Bienvenue"),
    h("p", { class: "sous" }, "Aucun profil pour l'instant. Donne ton CV, en PDF (ou en Word) : JobHunter le lit puis te pose quelques questions."),
    zone, msg,
    h("div", { class: "boutons" }, bouton("Choisir mon CV…", "", choisir, "plein"), bouton("Plus tard", "", plusTard)));
}

// Called by Python (web/__main__.py) with the path of a file dropped on the window.
function cvDepose(chemin) {
  if (!enBienvenue) return;
  if (/\.(pdf|docx)$/i.test(chemin || "")) formulaireProfil(chemin);
  else ecranCv("Ce n'est pas un CV PDF ou Word : dépose-en un autre.");
}

// Where to work (3.91): one list, from the largest to the smallest place: the country,
// its regions, their departments, then towns. What the CV says (« Mobilité : … », else
// its town) comes ticked; the user unticks what is wrong and adds what is missing with
// the search field. Nothing ticked under the country = the whole country.
function choixLieux(l) {
  const L = l.lieux || {};
  const cle = (x) => JSON.stringify(x.entree ?? x.libelle).toLowerCase();
  const prio = [...(L.prioritaires || [])];
  const connus = [...prio];  // every place shown once stays, ticked or not
  const paysVus = (L.pays || []).map((p) => ({ libelle: p, entree: null, genre: "pays" }));
  const paysCoches = new Set(paysVus.map(cle));
  let monde = !!L.monde;
  const ouvertes = new Set();
  const coche = (v) => prio.some((y) => cle(y) === cle(v));
  const etranger = (v) => v.genre === "pays" || (v.pays_nom && !v.region);
  const basculer = (v, oui) => {
    if (etranger(v) && v.genre === "pays") {
      if (oui) paysCoches.add(cle(v)); else paysCoches.delete(cle(v));
    } else {
      const i = prio.findIndex((y) => cle(y) === cle(v));
      if (oui && i < 0) prio.push(v);
      if (!oui && i >= 0) prio.splice(i, 1);
    }
    dessiner();
  };
  const connaitre = (v) => {
    const liste = v.genre === "pays" ? paysVus : connus;
    if (!liste.some((y) => cle(y) === cle(v))) liste.push(v);
    if (v.region) ouvertes.add(v.region);
    if (v.departement) ouvertes.add(v.departement);
    basculer(v, true);
  };
  const ligne = (v, lib, { inclus = false, sous = null } = {}) => h("label", { class: "case-colonne" },
    h("input", {
      type: "checkbox", checked: inclus || (v.genre === "pays" ? paysCoches.has(cle(v)) : coche(v)),
      disabled: inclus, onchange: (ev) => basculer(v, ev.target.checked),
    }), lib, sous ? h("span", { class: "genre-lieu" }, sous) : null);
  const bascule = (id, n, ouverte) => h("button", {
    class: "lien", "aria-expanded": String(ouverte),
    onclick: () => {
      if (ouverte) { ouvertes.delete(id); ouvertes.add(`ferme:${id}`); } else { ouvertes.add(id); ouvertes.delete(`ferme:${id}`); }
      dessiner();
    },
  }, ouverte ? "Replier" : `${n} départements`);

  // Search: any region, department, town or country; the choice is ticked in its place.
  const suggestions = h("div", { class: "suggestions" });
  let minuteur;
  const champ = h("input", {
    placeholder: "Ajouter un lieu : région, département, ville, pays…",
    oninput: (e) => {
      clearTimeout(minuteur);
      const q = e.target.value;
      minuteur = setTimeout(async () => {
        const r = q.trim().length < 2 ? [] : (await appel("lieux", q)) || [];
        suggestions.replaceChildren(...r.map((s) => h("button", {
          onclick: () => { connaitre(s); champ.value = ""; suggestions.replaceChildren(); champ.focus(); },
        }, s.libelle, GENRES_LIEU[s.genre] ? h("span", { class: "genre-lieu" }, GENRES_LIEU[s.genre]) : null)));
      }, 200);
    },
    onkeydown: (e) => {
      if (e.key === "Enter") { e.preventDefault(); suggestions.querySelector("button")?.click(); }
      if (e.key === "Escape") suggestions.replaceChildren();
    },
  });

  const arbre = h("div", { class: "arbre-lieux" });
  const resume = h("p", { class: "sous" });
  const region = (r) => {
    const vr = { entree: r.entree, libelle: r.libelle, genre: "region", region: r.id, departement: "" };
    const choisie = coche(vr);
    const dedans = connus.filter((v) => v.region === r.id && v.genre !== "region");
    // Opened by what is chosen in it, or by hand; closed by hand wins.
    const ouverte = ouvertes.has(r.id) || (dedans.some(coche) && !ouvertes.has(`ferme:${r.id}`));
    const deps = r.departements.map((d) => {
      const vd = { entree: d.entree, libelle: d.libelle, genre: "departement", region: r.id, departement: d.id };
      const villes = connus.filter((v) => v.departement === d.id && v.genre !== "departement");
      return h("div", { class: "dep-lieu" }, ligne(vd, d.libelle, { inclus: choisie }),
        villes.length ? h("div", { class: "villes-lieu" },
          villes.map((v) => ligne(v, v.libelle, { inclus: choisie || coche(vd), sous: GENRES_LIEU[v.genre] }))) : null);
    });
    const plusieurs = r.departements.length > 1;
    return h("div", { class: "region-lieu" },
      h("div", { class: "ligne-region" }, ligne(vr, r.libelle), plusieurs ? bascule(r.id, r.departements.length, ouverte) : null),
      ouverte && plusieurs ? h("div", { class: "deps-lieu" }, deps) : null);
  };
  const dessiner = () => {
    const france = l.france || [];
    const metropole = france.filter((r) => !r.outre_mer);
    const outreMer = france.filter((r) => r.outre_mer);
    const ici = france.length
      ? connus.filter((v) => !v.region && !etranger(v))  // « Montagne », a place typed
      : connus.filter((v) => !etranger(v));
    const ailleurs = [...paysVus, ...connus.filter((v) => etranger(v))];
    const rien = !prio.some((v) => !etranger(v));
    // Places ticked: only those (the user, 2026-12-08: « je veux un seulement »).
    resume.textContent = rien ? `Rien de coché : offres de tout le pays (${l.pays}).`
      : "Seulement ces lieux : les offres d'ailleurs ne sont pas gardées.";
    arbre.replaceChildren(...[
      h("div", { class: "pays-lieu" }, l.pays),
      metropole.length ? h("div", { class: "regions" }, metropole.map(region)) : null,
      outreMer.length ? sousTitre("Outre-mer", "12px 0 4px") : null,
      outreMer.length ? h("div", { class: "regions" }, outreMer.map(region)) : null,
      ici.length ? h("div", { class: "regions autres-lieux" }, ici.map((v) => ligne(v, v.libelle, { sous: GENRES_LIEU[v.genre] }))) : null,
      resume,
      h("div", { class: "pays-lieu" }, `Hors de ${l.pays}`),
      h("div", { class: "regions autres-lieux" },
        ailleurs.map((v) => ligne(v, v.libelle, { sous: v.genre === "pays" ? null : GENRES_LIEU[v.genre] })),
        h("label", { class: "case-colonne" },
          h("input", { type: "checkbox", checked: monde, onchange: (e) => { monde = e.target.checked; dessiner(); } }),
          "Partout dans le monde")),
    ].filter(Boolean));  // replaceChildren(null) would write « null »
  };
  dessiner();
  const lu = L.source === "mobilite" && L.ligne ? `Coché d'après ton CV : « ${L.ligne} ».`
    : L.source === "ville" && L.ville ? `Coché d'après ta ville : ${L.ville}.` : "";
  return {
    elements: [
      sousTitre("Où veux-tu travailler ?"),
      lu ? h("p", { class: "sous" }, lu) : null,
      h("p", { class: "sous" }, "Garde seulement les lieux où tu veux travailler, ajoute ce qui manque."),
      h("div", { class: "lieux-boite" }, h("div", { class: "puces-edit lieux" }, champ), suggestions),
      arbre,
    ],
    zones: () => ({
      prioritaires: prio.map((v) => v.entree),
      secondaires: (L.secondaires || []).map((v) => v.entree),
    }),
    etranger: () => {
      const noms = [
        ...paysVus.filter((v) => paysCoches.has(cle(v))).map((v) => v.libelle),
        ...prio.filter((v) => etranger(v) && v.pays_nom).map((v) => v.pays_nom),
      ];
      return { etranger: monde || noms.length > 0, pays_etrangers: monde ? "monde" : [...new Set(noms)].join(", ") };
    },
  };
}

async function formulaireProfil(cv) {
  carteBienvenue(h("h1", { class: "grand-titre" }, "Lecture du CV…"));
  const l = await appel("lire_cv", cv);
  if (!l || !l.ok) return ecranCv((l && l.erreur) || "");
  const p = l.propositions;
  const rep = { ...p, etranger: false, pays_etrangers: "" };
  const msg = h("p", { class: "erreur-texte", role: "alert" });
  const champ = (cle, lib, type = "text") => h("label", { class: "champ-form" }, h("span", {}, lib),
    h("input", { type, value: rep[cle] ?? "", oninput: (e) => { rep[cle] = e.target.value; } }));
  const lieux = choixLieux(l);
  const coche = (cle, lib) => h("label", { class: "case-colonne" },
    h("input", { type: "checkbox", checked: !!rep[cle], onchange: (e) => { rep[cle] = e.target.checked; } }), lib);
  // The trade the titles name (ROME 4.0), to confirm or change: without one, a job
  // outside the hand-written families had a profile with no skill of its trade.
  rep.rome = (l.metier && l.metier.code) || "";
  let choisi = false;  // picked in the list: no longer follows the titles
  const metier = h("div", { class: "metier-reconnu" });
  const resultats = h("div", { class: "resultats-metier" });
  const recherche = h("input", { placeholder: "Cherche ton métier…", hidden: true, oninput: async (e) => {
    const r = await appel("chercher_metiers", e.target.value);
    resultats.replaceChildren(...(r && r.length ? r.map((m) => bouton(m.libelle, "", () => {
      rep.rome = m.code; choisi = true;
      recherche.hidden = true; recherche.value = ""; resultats.replaceChildren();
      dessinerMetier({ code: m.code, libelle: m.libelle });
    })) : [h("span", { class: "sous" }, "Aucun métier trouvé.")]));
  } });
  const dessinerMetier = (m) => metier.replaceChildren(
    m.libelle
      ? h("span", { class: "sous" }, "Métier reconnu :", " ", h("strong", { translate: "no" }, m.libelle))
      : h("span", { class: "erreur-texte" }, "Métier pas reconnu : choisis-le, sinon ton profil n'aura pas les compétences de ton métier."),
    bouton("Changer", "", () => { recherche.hidden = false; recherche.focus(); }));
  dessinerMetier(l.metier || {});
  const champMetiers = h("label", { class: "champ-form" }, h("span", {}, "Métiers visés"),
    h("input", { value: rep.metiers ?? "", oninput: (e) => { rep.metiers = e.target.value; },
      onchange: async () => {
        if (choisi) return;
        const m = await appel("metier_reconnu", rep.metiers);
        if (m) { rep.rome = m.code || ""; dessinerMetier(m); }
      } }));
  const genre = h("div", {});
  const dessinerGenre = () => genre.replaceChildren(segment([["m", "« diplômé »"], ["f", "« diplômée »"]], rep.genre,
    (v) => { rep.genre = v; dessinerGenre(); }));
  dessinerGenre();
  const parcours = h("textarea", { class: "champ-texte", rows: 5, oninput: (e) => { rep.parcours = e.target.value; } });
  parcours.value = rep.parcours || "";
  const source = h("span", { class: "sous" }, "Tiré de ton CV. Tu as déjà une lettre que tu aimes ? Reprends-en le paragraphe.");
  const word = l.pdf ? [
    h("div", { class: "boutons" }, coche("word", "Adapter mon CV à chaque offre"),
      bouton("Voir la version Word", "", async () => {
        const r = await appel("apercu_word", cv);
        if (r && r.ok === false) msg.textContent = r.erreur;
      })),
    h("p", { class: "sous" }, "Un PDF ne se modifie pas : il partirait identique pour chaque offre. JobHunter en refait une version Word, plus sobre, où les compétences demandées passent en premier. Ton PDF reste à côté ; décoche pour l'envoyer tel quel."),
  ] : [];
  const boutons = h("div", { class: "boutons" },
    bouton("Créer mon profil", "", async () => {
      msg.textContent = "";
      boutons.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      const attente = h("p", { class: "sous" }, "Création du profil…");
      boutons.after(attente);
      const r = await appel("creer_mon_profil", cv, { ...rep, ...lieux.etranger(), zones: lieux.zones() });
      if (!r || r.ok === false) {
        attente.remove();
        boutons.querySelectorAll("button").forEach((b) => { b.disabled = false; });
        msg.textContent = (r && r.erreur) || "Le profil n'a pas été créé.";
      }
    }, "plein"),
    bouton("Choisir un autre CV…", "", () => ecranCv()),
    bouton("Plus tard", "", plusTard));
  carteBienvenue(
    h("h1", { class: "grand-titre" }, "Ton profil"),
    h("p", { class: "sous", translate: "no" }, l.nom),
    l.peu ? h("p", { class: "erreur-texte" }, l.peu) : null,
    h("p", { class: "sous" }, "Vérifie et complète : rien n'est écrit tant que tu n'as pas validé."),
    h("div", { class: "formulaire" },
      champ("prenom", "Prénom"), champ("nom", "Nom"), champ("email", "Email"), champ("telephone", "Téléphone"),
      champ("ville", "Ville"), champMetiers, champ("annees", "Années d'expérience", "number"),
      h("div", { class: "champ-form" }, h("span", {}, "Accords"), genre)),
    h("p", { class: "sous" }, "Métiers séparés par des virgules ; années d'expérience stages compris ; les accords sont ceux de tes lettres."),
    metier, recherche, resultats,
    ...lieux.elements,
    // Banks and asset managers: offered to a finance profile only.
    p.entreprises ? coche("entreprises", "Suivre les ~90 entreprises de finance / ESG proposées") : null,
    sousTitre("Ton CV et tes lettres"), ...word,
    h("p", { class: "sous" }, "Le paragraphe de parcours de tes lettres"), parcours,
    h("div", { class: "boutons" }, bouton("Reprendre celui de ma lettre…", "", async () => {
      const r = await appel("parcours_de_ma_lettre");
      if (!r || r.annule) return;
      if (r.erreur) { source.textContent = r.erreur; return; }
      parcours.value = r.parcours; rep.parcours = r.parcours;
      source.textContent = `Repris de ${r.source}. Relis-le.`;
    }), source),
    msg, boutons);
}

// Native window: no Windows frame, our own title bar over a see-through background.
function natif() {
  document.body.classList.add("natif");
  appel("reglages").then(appliquerReglages).catch(() => { /* defaults from style.css */ });
  // Remote Desktop: no blur, no motion (style.css, body.leger).
  appel("session").then((s) => {
    document.body.classList.toggle("leger", !!(s && s.distance));
    // `jobhunter sandbox` (3.85): always say that this window is not the real one.
    if (s && s.bac_a_sable) $("barre").prepend(h("span", { class: "bac-a-sable", title: "Données fictives, web coupé : rien de réel n'est lu ni modifié." }, "Bac à sable"));
  }).catch(() => {});
  suivreTache();  // a task started before a reload keeps being followed
  for (const b of document.querySelectorAll(".feux button")) {
    b.addEventListener("click", () => window.pywebview.api.fenetre(b.dataset.action).then(iconePlein));
  }
  $("barre").addEventListener("dblclick", (e) => {
    if (!e.target.closest("button")) window.pywebview.api.fenetre("agrandir").then(iconePlein);
  });
  window.pywebview.api.fenetre("etat").then(iconePlein);
  window.pywebview.api.bienvenue().then((b) => {
    if (b && !b.profil) return bienvenue(b);  // no profile yet: the welcome (3.78)
    if (b && b.message) toast(b.message.replace(/^!/, ""), b.message.startsWith("!"));
    demarrer();
    annonceMaj();
  }).catch(() => { demarrer(); annonceMaj(); });  // never a blank window
  window.pywebview.api.demarrage().then((m) => { if (m) toast(m, m.startsWith("!")); });
  suivreFond();
}

// Full screen: the button shows two windows (« back to a window »), as Windows does;
// in a window, one square (the user, 2026-11-02).
function iconePlein(plein) {
  const b = document.querySelector('.feux [data-action="agrandir"]');
  if (!b || typeof plein !== "boolean") return;
  b.innerHTML = plein
    ? '<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="4" width="6" height="6" rx="1.2"/><path d="M4 4V3.2C4 2.5 4.5 2 5.2 2H8.8C9.5 2 10 2.5 10 3.2V6.8C10 7.5 9.5 8 8.8 8H8"/></svg>'
    : '<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" rx="1.5"/></svg>';
  b.title = plein ? "Revenir à une fenêtre" : "Plein écran";
  b.setAttribute("aria-label", b.title);
}

// The background work (web.background): its news as toasts, the screen redrawn when
// it changed the data (descriptions, synced documents, new offers).
let versionFond = null;  // null until the first poll: no redraw at start
let vuFond = null;  // the last message seen; null until the first poll (no old news)
async function suivreFond() {
  const e = await window.pywebview.api.fond_etat().catch(() => null);
  if (e) {
    const m = e.messages[e.messages.length - 1];
    const cle = m ? m.heure + m.texte : "";
    // Only a failure is worth a toast: the progress is in the activity panel.
    if (vuFond !== null && cle && cle !== vuFond && m.texte.startsWith("!")) toast(m.texte, true);
    vuFond = cle;
    if (versionFond !== null && e.version !== versionFond) redessinerDonnees();
    versionFond = e.version;
    etatFond = e;
    dessinerActivite();
  }
  // Every 2 s while something runs in the background (its progress bar), else 20 s.
  setTimeout(suivreFond, e && e.activite ? 2000 : 20000);
}

if (window.pywebview) natif();
else window.addEventListener("pywebviewready", natif);
// Outside pywebview the event never comes: start on the demo after a short wait.
setTimeout(() => { if (!window.pywebview && !courant) demarrer(); }, 300);
