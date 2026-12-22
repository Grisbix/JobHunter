"""The program never clicks a send button (navigation.send_guard, ADR 0005).

On 22/12/2026 a session run on a multi-screen form sent it: the search for a « careers »
link had clicked « Submit application », the only button of the last screen.
"""

import re
from pathlib import Path

import pytest

import jobhunter.navigation as w
from jobhunter.navigation import send_guard as g

NAVIGATION = Path(g.__file__).parent
CHAMPS = "<input name=firstname><input name=phone type=tel>"
ENVOIE = "window.__envois = (window.__envois || 0) + 1; return false"


@pytest.mark.parametrize(
    "html",
    [
        "<button id=b>Envoyer ma candidature</button>",
        "<button id=b>Submit application</button>",
        "<a id=b href='#'>Soumettre mon dossier</a>",
        "<button id=b>Send</button>",
        "<button id=b>Bewerbung absenden</button>",
        "<button id=b>Enviar candidatura</button>",
        "<input id=b type=submit value='Confirmer et envoyer'>",
        "<button id=b>Finaliser ma candidature</button>",
        f"<form>{CHAMPS}<button id=b>Postuler</button></form>",
        f"<form>{CHAMPS}<button id=b>OK</button></form>",
        "<form><input type=file><button id=b type=submit>Apply</button></form>",
        "<form><input type=email><input type=password><button id=b>Créer un compte</button></form>",
        f"<div>{CHAMPS}<div role=button id=b>Apply now</div></div>",
        f"<form>{CHAMPS}<button><span id=b>Valider</span></button></form>",
    ],
)
def test_bouton_d_envoi_refuse(page, html):
    page.set_content(html)
    page.evaluate("f => document.addEventListener('click', new Function(f), true)", ENVOIE)
    assert g.refus(page, "#b")
    assert g.cliquer(page, "#b") is False
    assert g.cliquer(page, "#b", par_script=True) is False
    assert w.human_click(page, "#b") is False
    assert page.evaluate("window.__envois || 0") == 0


@pytest.mark.parametrize(
    "html",
    [
        "<a id=b href='/apply'>Postuler</a>",
        "<button id=b>Apply now</button>",
        "<button id=b>Je postule</button>",
        f"<form>{CHAMPS}<button id=b>Suivant</button></form>",
        f"<form>{CHAMPS}<button id=b>Enregistrer et continuer</button></form>",
        f"<form>{CHAMPS}<button id=b>Save and continue</button></form>",
        f"<form>{CHAMPS}<button type=button id=b>Ajouter une formation</button></form>",
        "<form><input type=email><button id=b>Continuer</button></form>",
        "<form><input type=search name=q><button id=b>Rechercher</button></form>",
        "<button id=b>Carrières</button>",
        "<a id=b href='/jobs/1'>Analyste ESG</a>",
    ],
)
def test_bouton_de_navigation_permis(page, html):
    page.set_content(html)
    assert g.refus(page, "#b") == ""


def test_element_disparu_refuse(page):
    page.set_content("<p>vide</p>")
    page.set_default_timeout(300)
    assert g.refus(page, "#absent") and g.cliquer(page, "#absent") is False


def test_entree_permise_dans_une_recherche_seulement(page):
    page.set_content(
        f"<form id=r><input id=q type=search></form><form id=c>{CHAMPS}<input id=v name=city></form>"
        "<script>for (const f of document.forms) f.onsubmit = () => {"
        " window.__f = (window.__f || '') + f.id; return false; }</script>"
    )
    assert g.valider_au_clavier(page, "#q") is True
    assert g.valider_au_clavier(page, "#v") is False
    assert page.evaluate("window.__f") == "r"


ECRANS = {
    "seul un bouton d'envoi": "<h1>Dernière étape</h1><button>Submit application</button>",
    "un champ et l'envoi": "<form><label>LinkedIn<input name=linkedin></label>"
    "<button>Envoyer ma candidature</button></form>",
    "bouton court": f"<form>{CHAMPS}<button>OK</button></form>",
    "sans formulaire": f"<div>{CHAMPS}<button>Postuler</button></div>",
}


@pytest.mark.parametrize("ecran", list(ECRANS), ids=lambda e: e.replace(" ", "-"))
@pytest.mark.parametrize(
    "action",
    [
        lambda p: w.goto_careers(p),
        lambda p: w.find_offer(p, "Analyste ESG", max_tries=1),
        lambda p: w.search_careers(p, "Analyste ESG"),
        lambda p: w.click_for_task(p, "apply"),
        lambda p: w.click_for_task(p, "register"),
        lambda p: w.switch_to_register(p),
        lambda p: w.login_flow(p, "g@x.fr", ""),
        lambda p: w.run_wizard(p, max_screens=2),
        lambda p: w.smart_step(p, "apply", max_tries=3),
    ],
    ids="careers offer search apply register switch login wizard smart".split(),
)
def test_aucune_fonction_n_envoie(page, monkeypatch, ecran, action):
    """Each function that clicks, on each last screen: nothing leaves."""
    from jobhunter.navigation import careers

    monkeypatch.setattr(careers, "fetch_sitemap_careers", lambda *a, **k: [])
    monkeypatch.setattr(careers, "vision_pick", lambda *a, **k: {"clicked": False})
    monkeypatch.setattr(type(page), "wait_for_timeout", lambda self, ms: None)
    page.set_content(ECRANS[ecran])
    page.evaluate(
        """() => { window.__envois = 0;
          document.addEventListener('submit', e => { e.preventDefault(); window.__envois++; }, true);
          for (const b of document.querySelectorAll('button'))
            b.addEventListener('click', () => window.__envois++); }"""
    )
    action(page)
    assert page.evaluate("window.__envois") == 0


def test_tous_les_clics_passent_par_le_garde():
    """No direct click or Enter elsewhere in the navigation, except these, read one by one.

    A page script may only close a cookie banner, a chat, a pop-up, or tick a consent box.
    """
    permis = {
        "page.py": 4,  # cookies (three buttons), pop-up closed
        "forms.py": 2,  # consent box, « Continue » of its dialog
        "strategies.py": 2,  # a cookie banner
        "browser.py": 1,  # focus of the field to fill
    }
    rx = re.compile(r"\.click\(|\.press\(|MouseEvent\(|\.dblclick\(|\.tap\(")
    for f in NAVIGATION.glob("*.py"):
        if f.name == "send_guard.py":
            continue
        trouves = rx.findall(f.read_text(encoding="utf-8"))
        assert len(trouves) == permis.get(f.name, 0), f"{f.name}: {trouves}"
    lanceur = Path(__import__("jobhunter.programs.apply_runner", fromlist=["x"]).__file__)
    assert not rx.search(lanceur.read_text(encoding="utf-8"))
