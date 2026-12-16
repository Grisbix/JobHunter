"""The web window in a real headless Chromium, with the Python API MOCKED.

index.html and app.js load as they ship; `window.pywebview.api` is a stand-in that
answers from a table and records every call. What it checks is the JavaScript side
the Python tests cannot see: the welcome screens (3.78, ADR 0018) drawn from what
`bienvenue()` answers, the buttons calling the right API, and never a blank window.
"""

import json
from pathlib import Path

import pytest

INDEX = Path(__file__).resolve().parents[1] / "src" / "jobhunter" / "web" / "static" / "index.html"

# Every API method answers from `reponses` (null when absent); a value
# {"rejette": "..."} makes the call fail. Each call is kept in window.__appels.
_FAUX_PYWEBVIEW = """
window.__appels = [];
const reponses = %s;
window.pywebview = { api: new Proxy({}, { get: (_o, nom) => (...args) => {
  window.__appels.push([nom, ...args]);
  const r = reponses[nom];
  if (r && r.rejette) return Promise.reject(new Error(r.rejette));
  return Promise.resolve(r === undefined ? null : r);
} }) };
"""


@pytest.fixture
def fenetre(page):
    def ouvrir(**reponses):
        page.add_init_script(_FAUX_PYWEBVIEW % json.dumps(reponses))
        page.goto(INDEX.as_uri())
        return page

    return ouvrir


def appels(page, nom):
    return [a[1:] for a in page.evaluate("window.__appels") if a[0] == nom]


def test_sans_profil_accueil_et_plus_tard(fenetre):
    p = fenetre(bienvenue={"profil": False})
    p.get_by_text("Dépose ton CV ici").wait_for()
    assert p.evaluate("document.body.classList.contains('sans-profil')")
    p.get_by_role("button", name="Plus tard").click()
    p.wait_for_function("window.__appels.some((a) => a[0] === 'plus_tard')")


def test_reprise_d_un_ancien_dossier(fenetre):
    p = fenetre(
        bienvenue={"profil": False, "reprise": [{"dossier": "D:/Ancien", "date": "01/11/2026"}]},
        reprendre={"ok": False, "erreur": "Copie impossible"},
    )
    p.get_by_text("Bon retour").wait_for()
    p.get_by_role("button", name="Reprendre").click()
    p.get_by_text("Copie impossible").wait_for()
    assert appels(p, "reprendre") == [["D:/Ancien"]]


def test_nouveau_profil_depuis_la_reprise(fenetre):
    p = fenetre(bienvenue={"profil": False, "reprise": [{"dossier": "D:/A", "date": "x"}]})
    p.get_by_role("button", name="Nouveau profil").click()
    p.get_by_text("Dépose ton CV ici").wait_for()


def test_cv_depose_refuse_autre_chose_qu_un_cv(fenetre):
    p = fenetre(bienvenue={"profil": False}, lire_cv={"ok": False, "erreur": "CV illisible"})
    p.get_by_text("Dépose ton CV ici").wait_for()
    p.evaluate("cvDepose('C:/notes.txt')")
    p.get_by_text("Ce n'est pas un CV PDF ou Word").wait_for()
    assert appels(p, "lire_cv") == []
    p.evaluate("cvDepose('C:/cv.pdf')")
    p.get_by_text("CV illisible").wait_for()  # back to the CV screen, with the reason
    assert appels(p, "lire_cv") == [["C:/cv.pdf"]]


def test_avec_profil_l_application_demarre(fenetre):
    p = fenetre(bienvenue={"profil": True})
    p.wait_for_function("window.__appels.some((a) => a[0] === 'annonce_maj')")
    assert not p.evaluate("document.body.classList.contains('sans-profil')")
    assert appels(p, "plus_tard") == []


def test_bienvenue_en_echec_jamais_de_fenetre_vide(fenetre):
    p = fenetre(bienvenue={"rejette": "API absente"})
    p.wait_for_function("window.__appels.some((a) => a[0] === 'annonce_maj')")
    assert p.locator("#vue").inner_text().strip()


def test_tri_du_jour_au_clavier(fenetre):
    """3.80: X sets the shown offer aside, → keeps it; a key in a dialog does nothing."""
    offre = {"id": "A|P", "poste": "Analyste ESG", "entreprise": "A", "fit": 9, "contrat": "CDI"}
    p = fenetre(
        bienvenue={"profil": True},
        a_trier={"total": 1, "ids": ["A|P"]},
        offre=offre,
        marquer={"ok": True},
    )
    p.wait_for_function("window.__appels.some((a) => a[0] === 'annonce_maj')")
    p.evaluate("aller('tri')")
    p.get_by_text("Analyste ESG").wait_for()
    p.keyboard.press("x")
    p.wait_for_function("window.__appels.some((a) => a[0] === 'marquer')")
    assert appels(p, "marquer") == [["A|P", "pas intéressé"]]
    avant = len(appels(p, "a_trier"))
    p.get_by_text("Analyste ESG").wait_for()  # redrawn
    p.keyboard.press("ArrowRight")
    p.wait_for_function(f"window.__appels.filter((a) => a[0] === 'a_trier').length > {avant}")
    assert len(appels(p, "marquer")) == 1


def test_la_fenetre_ouverte_revoit_les_mises_a_jour_toutes_les_6_heures(page, fenetre):
    """Audit of 2026-11-06: checked only at start, a window left open saw no release."""
    page.clock.install()
    p = fenetre(bienvenue={"profil": True})
    p.wait_for_function("window.__appels.some((a) => a[0] === 'annonce_maj')")
    assert len(appels(p, "annonce_maj")) == 1
    p.clock.run_for(5 * 3600 * 1000)
    assert len(appels(p, "annonce_maj")) == 1
    p.clock.run_for(3600 * 1000 + 1000)
    p.wait_for_function("window.__appels.filter((a) => a[0] === 'annonce_maj').length === 2")
    p.clock.run_for(6 * 3600 * 1000)
    p.wait_for_function("window.__appels.filter((a) => a[0] === 'annonce_maj').length === 3")


def test_metier_reconnu_puis_change(fenetre, tmp_path):
    lu = {
        "ok": True,
        "cv": "C:/cv.pdf",
        "nom": "cv.pdf",
        "peu": "",
        "pdf": False,
        "a_completer": "A COMPLETER",
        "propositions": {
            "prenom": "Léa",
            "metiers": "Fée des goûters",
            "genre": "f",
            "prioritaires": [],
            "entreprises": False,
            "annees": 2,
        },
        "pays": "France",
        "lieux": {"prioritaires": [], "secondaires": [], "pays": [], "monde": False},
        "france": [],
        "metier": {"code": "", "libelle": "", "famille": ""},
    }
    p = fenetre(
        bienvenue={"profil": False},
        lire_cv=lu,
        chercher_metiers=[{"code": "G1203", "libelle": "Animateur / Animatrice jeunesse"}],
        creer_mon_profil={"ok": False, "erreur": "arrêt du test"},
    )
    p.get_by_text("Dépose ton CV ici").wait_for()
    p.evaluate("cvDepose('C:/cv.pdf')")
    # Nothing recognised: said loudly; the finance companies are not offered.
    p.get_by_text("Métier pas reconnu").wait_for()
    assert p.get_by_text("entreprises de finance").count() == 0
    p.get_by_role("button", name="Changer").click()
    p.get_by_placeholder("Cherche ton métier…").fill("anim")
    p.get_by_role("button", name="Animateur / Animatrice jeunesse").click()
    p.get_by_text("Métier reconnu :").wait_for()
    p.screenshot(path=str(tmp_path / "metier.png"), full_page=True)
    p.get_by_role("button", name="Créer mon profil").click()
    p.get_by_text("arrêt du test").wait_for()
    assert appels(p, "creer_mon_profil")[0][1]["rome"] == "G1203"


def test_choix_des_lieux_du_premier_lancement(fenetre):
    """3.91: what the CV says comes ticked in one list, country to town; untick, add."""
    gironde = {"cle": "dep-33", "libelle": "Gironde (33)", "lieux": [], "departements": ["33"]}
    landes = {"cle": "dep-40", "libelle": "Landes (40)", "lieux": [], "departements": ["40"]}
    pessac = {"cle": "commune-pessac-33", "libelle": "Pessac (33)", "lieux": ["pessac"]}
    londres = {"cle": "london", "libelle": "London", "lieux": ["London"]}
    na = "nouvelle-aquitaine"

    def vue(e, genre, dep="", pays_nom=""):
        return {
            "entree": e,
            "libelle": e["libelle"],
            "genre": genre,
            "region": na if dep else "",
            "departement": dep,
            "pays_nom": pays_nom,
        }

    p = fenetre(
        bienvenue={"profil": False},
        lire_cv={
            "ok": True,
            "cv": "C:/cv.pdf",
            "nom": "cv.pdf",
            "pays": "France",
            "propositions": {"prenom": "Ada", "metiers": "Analyste", "genre": "f"},
            "lieux": {
                "prioritaires": [vue(gironde, "departement", "33"), vue(pessac, "commune", "33")],
                "secondaires": [],
                "pays": ["Suisse"],
                "monde": False,
                "source": "mobilite",
                "ligne": "Mobilité : Gironde, Pessac, Suisse",
                "ville": "Bordeaux",
            },
            "france": [
                {
                    "id": na,
                    "entree": na,
                    "libelle": "Nouvelle-Aquitaine",
                    "outre_mer": False,
                    "departements": [
                        {"id": "33", "entree": gironde, "libelle": "Gironde (33)"},
                        {"id": "40", "entree": landes, "libelle": "Landes (40)"},
                    ],
                },
                {
                    "id": "reunion",
                    "entree": "reunion",
                    "libelle": "La Réunion",
                    "outre_mer": True,
                    "departements": [
                        {"id": "974", "entree": {"cle": "dep-974"}, "libelle": "La Réunion (974)"}
                    ],
                },
            ],
        },
        lieux=[vue(londres, "libre", pays_nom="Royaume-Uni")],
        creer_mon_profil={"ok": True},
    )
    p.get_by_text("Dépose ton CV ici").wait_for()
    p.evaluate("cvDepose('C:/cv.pdf')")
    p.get_by_text("Coché d'après ton CV").wait_for()
    # Ticked from the CV, its region opened to show them.
    case = lambda nom: p.get_by_role("checkbox", name=nom, exact=True)  # noqa: E731
    assert case("Gironde (33)").is_checked() and case("Suisse").is_checked()
    assert case("Pessac (33) commune seule").is_checked()
    assert not case("Nouvelle-Aquitaine").is_checked()
    case("Gironde (33)").uncheck()
    case("Landes (40)").check()
    case("Suisse").uncheck()
    p.get_by_placeholder("Ajouter un lieu").fill("london")
    p.get_by_role("button", name="London").click()
    assert case("London").is_checked()
    p.get_by_role("button", name="Créer mon profil").click()
    p.wait_for_function("window.__appels.some((a) => a[0] === 'creer_mon_profil')")
    ((cv, rep),) = appels(p, "creer_mon_profil")
    assert cv == "C:/cv.pdf"
    assert rep["zones"] == {"prioritaires": [pessac, landes, londres], "secondaires": []}
    assert (rep["etranger"], rep["pays_etrangers"]) == (True, "Royaume-Uni")


def test_menu_replie_s_ouvre_au_survol(fenetre):
    """Folded by hand, the menu opens over the screen under the mouse, folds back after."""
    p = fenetre(bienvenue={"profil": True})
    p.wait_for_function("window.__appels.some((a) => a[0] === 'annonce_maj')")
    p.get_by_role("button", name="Replier le menu").click()
    p.mouse.move(900, 400)  # off the menu
    p.wait_for_function("!document.body.classList.contains('menu-survol')")
    colonne = p.evaluate("getComputedStyle(document.querySelector('.fenetre')).gridTemplateColumns")
    p.hover("#menu .groupe >> nth=0")
    p.wait_for_function("document.body.classList.contains('menu-survol')")
    p.get_by_role("button", name="Garder le menu ouvert").wait_for()
    assert p.evaluate("document.querySelector('#menu').getBoundingClientRect().width") > 200
    # Over the screen: the column did not move.
    assert (
        p.evaluate("getComputedStyle(document.querySelector('.fenetre')).gridTemplateColumns")
        == colonne
    )
    p.mouse.move(900, 400)
    p.wait_for_function("!document.body.classList.contains('menu-survol')")
    assert p.evaluate("document.body.classList.contains('menu-replie')")  # still folded
    assert appels(p, "regler") == [] or all(a[0]["menu"] == "etroit" for a in appels(p, "regler"))


# --- daily triage: the reject buttons, with the mouse ----------------------------------
# Only the X key was tested (the user, 2026-12-16: « écarter une offre qui ne convient
# pas dans le tri du jour ne fonctionne pas »).

_OFFRE_TRI = {"id": "A|P", "poste": "Analyste ESG", "entreprise": "A", "fit": 9, "contrat": "CDI"}


def _tri(fenetre, **reponses):
    p = fenetre(
        bienvenue={"profil": True},
        a_trier={"total": 1, "ids": ["A|P"]},
        offre=_OFFRE_TRI,
        **reponses,
    )
    p.wait_for_function("typeof aller === 'function'")
    p.evaluate("aller('tri')")
    p.get_by_text("Analyste ESG").first.wait_for()
    return p


def test_tri_pas_interesse_a_la_souris(fenetre):
    p = _tri(fenetre, marquer={"ok": True, "n": 1})
    p.get_by_role("button", name="Pas intéressé").click()
    p.wait_for_function("window.__appels.some((a) => a[0] === 'marquer')")
    assert appels(p, "marquer") == [["A|P", "pas intéressé"]]


def test_tri_retirer_avec_un_motif_a_la_souris(fenetre):
    p = _tri(
        fenetre,
        motifs=["Hors domaine", "Trop junior"],
        ecarter={"ok": True, "retirees": 1, "exclusions": 1, "gardees": 0},
    )
    p.locator("summary", has_text="Plus…").click()
    p.get_by_text("Retirer de la file, avec un motif…").click()
    p.get_by_role("button", name="Hors domaine").click()
    p.get_by_role("button", name="Écarter", exact=True).click()
    p.wait_for_function("window.__appels.some((a) => a[0] === 'ecarter')")
    assert appels(p, "ecarter") == [[["A|P"], "Hors domaine"]]
