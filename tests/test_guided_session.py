"""A whole guided session (apply_runner.main) on local pages: a real Chromium, a small
local web server in place of the ATS, the commands of the user on stdin.

Written BEFORE the 561-line main was split (3.103): these tests fix what the session does
for each offer. Nothing here is mocked between the queue and the page, apart from the
LinkedIn branch (no account) and the search for a company's site (network).
"""

import contextlib
import functools
import io
import json
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import Page

from jobhunter import navigation
from jobhunter.navigation import browser, confirmation
from jobhunter.programs import apply_runner as ar
from jobhunter.programs import queue_tools
from jobhunter.storage import queue as queue_io

FORMULAIRE = """<html><body><h1>Postuler</h1>
<form onsubmit="event.preventDefault(); fetch('/envoi', {method: 'POST'})">
  <label>Prénom<input name=firstname></label><label>Nom<input name=lastname></label>
  <label>Email<input type=email name=email></label>
  <label>CV<input type=file name=cv></label>
  <button type=submit>Envoyer ma candidature</button>
</form></body></html>"""

# Two screens under ONE address, as Workday does it.
ASSISTANT = """<html><body><h1>Apply</h1><form onsubmit="event.preventDefault()">
<div id=z><label>First name<input name=firstname></label>
<label>Email<input type=email name=email></label>
<button type=button onclick="ecran2()">Next</button></div></form>
<script>function ecran2(){ z.innerHTML = '<label>City<input name=city></label>'
 + '<label>Phone<input name=phone></label><button type=button onclick="ecran3()">Next</button>'; }
function ecran3(){ z.innerHTML = '<label>LinkedIn<input name=linkedin></label>'
 + '<label>Last name<input name=lastname></label>'
 + '<button type=submit onclick="fetch(\\'/envoi\\', {method: \\'POST\\'})">Submit application</button>'; }
</script></body></html>"""

CAPTCHA = """<html><body><h1>Vérification</h1><p>Je ne suis pas un robot</p>
<iframe src="/recaptcha/api2/anchor" title="reCAPTCHA" width=300 height=80></iframe>
<div class="g-recaptcha" style="width:300px;height:80px"></div></body></html>"""


class Site(BaseHTTPRequestHandler):
    pages: dict = {}
    vus: list = []
    envois: list = []

    def do_GET(self):
        chemin = self.path.split("?")[0]
        if chemin != "/favicon.ico":
            self.vus.append(chemin)
        corps = self.pages.get(chemin, "<html><body>vide</body></html>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_POST(self):
        self.envois.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def site():
    Site.pages = {"/form": FORMULAIRE, "/assistant": ASSISTANT, "/captcha": CAPTCHA}
    Site.vus, Site.envois = [], []
    s = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()
    s.server_close()


class Seance:
    """Runs main() and keeps what it left: events, output, marks, last page state."""

    def __init__(self, tmp, monkeypatch, navigateur, capsys):
        self.tmp, self.mp, self.nav, self.capsys = tmp, monkeypatch, navigateur, capsys
        self.offres, self.champs = [], {}
        self.ferme = 0

    def offre(self, nom, url, **champs):
        o = {
            "entreprise": nom,
            "poste": "Analyste ESG",
            "url": url,
            "priorite": "prio",
            "canal": "auto",
            "skills_match": 5,
            **champs,
        }
        self.offres.append(o)
        return o

    def lancer(self, *args, commandes=()):
        ctx = self.nav.new_context()
        fermer = ctx.close

        def close(*a, **k):
            for pg in ctx.pages:
                with contextlib.suppress(Exception):
                    self.champs = pg.evaluate(
                        "Object.fromEntries([...document.querySelectorAll('input')]"
                        ".map(e => [e.name, e.type === 'file' ? e.files.length : e.value]))"
                    )
            self.ferme += 1
            fermer()

        ctx.close = close
        attendre = Page.wait_for_timeout
        self.mp.setattr(Page, "wait_for_timeout", lambda pg, ms: attendre(pg, min(ms, 60)))
        self.mp.setattr(browser, "contexte_persistant", lambda chromium, **k: ctx)
        self.mp.setattr(queue_io, "charger", lambda **k: [dict(o) for o in self.offres])
        self.mp.setattr(ar.sys, "stdin", io.StringIO("".join(c + "\n" for c in commandes)))
        self.capsys.readouterr()
        ar.main(list(args))
        self.sortie = self.capsys.readouterr().out
        self.ev = [json.loads(x[4:]) for x in self.sortie.splitlines() if x.startswith("@JH ")]
        return self

    def types(self):
        return [e["type"] for e in self.ev]

    def un(self, type_):
        return [e for e in self.ev if e["type"] == type_]

    def marques(self):
        f = self.tmp / "apply_runner_done.json"
        if not f.exists():
            return {}
        return {k.split("|")[0]: v for k, v in json.loads(f.read_text(encoding="utf-8")).items()}

    def selection(self, *noms):
        f = self.tmp / "sel.json"
        f.write_text(
            json.dumps([{"entreprise": n, "poste": "Analyste ESG"} for n in noms]),
            encoding="utf-8",
        )
        return "--selection", str(f)


@pytest.fixture
def seance(tmp_path, monkeypatch, navigateur, suivi_temporaire, capsys):
    monkeypatch.setattr(ar._racine, "scripts", lambda: tmp_path)
    monkeypatch.setattr(ar, "PW_USER_DIR", tmp_path / "chrome")
    monkeypatch.setattr(ar, "_chemin_preuve", lambda d: tmp_path / "p.png")
    monkeypatch.setattr(ar, "time", types.SimpleNamespace(sleep=lambda s: None))
    monkeypatch.setattr(
        confirmation,
        "observer_confirmation",
        functools.partial(confirmation.observer_confirmation, attente=0.3, pas=0.1),
    )

    @contextlib.contextmanager
    def faux_playwright():
        yield types.SimpleNamespace(chromium=None)

    import playwright.sync_api

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", faux_playwright)

    def interdit(*a, **k):
        raise AssertionError("no network in this test")

    monkeypatch.setattr(navigation, "homepage_fallback", interdit)
    monkeypatch.setattr(queue_tools, "writeback", interdit)
    s = Seance(tmp_path, monkeypatch, navigateur, capsys)
    s.suivi = suivi_temporaire
    return s


# ── which offers, in which order ──────────────────────────────────────────────
def test_canal_auto_garde_les_prioritaires_du_canal_par_score(seance, site):
    seance.offre("Bas", site + "/form", skills_match=2)
    seance.offre("Haut", site + "/form", skills_match=9)
    seance.offre("Autre canal", site + "/form", canal="manuel")
    seance.offre("Pas prioritaire", site + "/form", priorite="")
    seance.offre("Sans lien", "")
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "saute", "quitter"])
    assert [e["entreprise"] for e in seance.un("offre")] == ["Haut", "Bas"]
    assert seance.types()[-1] == "fin" and seance.ferme == 1


def test_selection_ignore_canal_et_priorite(seance, site):
    seance.offre("Cochée", site + "/form", canal="manuel", priorite="")
    seance.offre("Pas cochée", site + "/form")
    seance.lancer(*seance.selection("Cochée"), "--pilote", commandes=["saute", "quitter"])
    assert [e["entreprise"] for e in seance.un("offre")] == ["Cochée"]


def test_canal_linkedin_choisit_par_adresse(seance, site, monkeypatch):
    seance.offre("LI", "https://www.linkedin.com/jobs/view/1", canal="manuel", priorite="")
    seance.offre("ATS", site + "/form")
    monkeypatch.setattr(navigation, "robust_goto", lambda *a, **k: {"ok": True, "note": "ok"})
    monkeypatch.setattr(navigation, "linkedin_easy_apply", lambda *a, **k: {"kind": "closed"})
    seance.lancer("--canal", "linkedin", "--pilote", commandes=["quitter"])
    assert [e["entreprise"] for e in seance.un("offre")] == ["LI"]
    assert seance.marques() == {"LI": "LinkedIn closed"}


def test_selection_illisible(seance, tmp_path):
    seance.lancer("--selection", str(tmp_path / "absent.json"), "--pilote")
    assert "lecture --selection KO" in seance.sortie and seance.ev == []


def test_deja_envoyee_n_est_pas_rouverte(seance, site, tmp_path):
    seance.offre("Faite", site + "/form")
    seance.offre("Reste", site + "/form")
    (tmp_path / "apply_runner_done.json").write_text(
        json.dumps({"Faite|Analyste ESG": "ENVOYÉ"}), encoding="utf-8"
    )
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert [e["entreprise"] for e in seance.un("offre")] == ["Reste"]


# ── one offer, from the page to the tracker ───────────────────────────────────
def test_remplit_attend_et_declare_sans_jamais_envoyer(seance, site, tmp_path):
    cv = tmp_path / "CV_x.pdf"
    cv.write_bytes(b"%PDF-1.4")
    seance.offre("Acme", site + "/form", cv=str(cv))
    seance.lancer("--canal", "auto", "--pilote", commandes=["envoye", "quitter"])
    assert seance.types() == ["offre", "dossier", "pret", "attente", "resultat", "fin"]
    pret = seance.un("pret")[0]
    assert pret["bouton"] == "Envoyer ma candidature"
    assert pret["couverture"] == 75  # three text fields out of four, the file apart
    assert "CV_x.pdf" in pret["documents"]
    assert seance.champs["firstname"] == ar.PROFILE["prenom"]
    assert seance.champs["email"] == ar.PROFILE["email"] and seance.champs["cv"] == 1
    # nobody clicked: the site got nothing, and the tracker says so
    assert Site.envois == []
    assert seance.un("resultat")[0]["etat"] == "incertain"
    assert json.loads(seance.suivi.read_text(encoding="utf-8"))["Acme|Analyste ESG"]["s"] == (
        "postulé"
    )
    assert seance.marques() == {"Acme": "ENVOYÉ"}


def test_sauter_n_ecrit_rien_au_suivi(seance, site):
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert seance.marques() == {"Acme": "SAUTÉ"} and not seance.suivi.exists()


def test_quitter_ferme_chrome_et_ne_marque_rien(seance, site):
    seance.offre("Acme", site + "/form")
    seance.offre("Suivante", site + "/form", skills_match=1)
    seance.lancer("--canal", "auto", "--pilote", commandes=["quitter"])
    assert seance.ferme == 1 and seance.marques() == {}
    assert len(seance.un("offre")) == 1 and "fin" not in seance.types()


def test_rouvrir_recharge_l_adresse(seance, site):
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", "--pilote", commandes=["rouvrir", "saute", "quitter"])
    assert Site.vus.count("/form") == 2 and len(seance.un("attente")) == 2


def test_commande_inconnue_n_avance_pas(seance, site):
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", "--pilote", commandes=["bidule", "saute", "quitter"])
    assert len(seance.un("attente")) == 2 and seance.marques() == {"Acme": "SAUTÉ"}


def test_page_a_captcha_signalee_jamais_contournee(seance, site):
    seance.offre("Acme", site + "/captcha")
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert seance.un("bloque")[0]["raison"] == "captcha"


def test_no_input_laisse_a_verifier(seance, site):
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", "--pilote", "--no-input", commandes=["quitter"])
    assert seance.marques() == {"Acme": "À VÉRIFIER"} and "attente" not in seance.types()


def test_une_offre_en_panne_n_arrete_pas_la_suite(seance, site, monkeypatch):
    seance.offre("Panne", site + "/form", skills_match=9)
    seance.offre("Suite", site + "/form")
    vrai = ar.highlight_submit
    appels = []

    def une_fois(page):
        appels.append(1)
        if len(appels) == 1:
            raise RuntimeError("page fermée")
        return vrai(page)

    monkeypatch.setattr(ar, "highlight_submit", une_fois)
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert seance.marques() == {"Panne": "ERREUR SKIP", "Suite": "SAUTÉ"}


# ── dead address: the company's own site ──────────────────────────────────────
def test_adresse_morte_note_l_echec(seance, monkeypatch):
    ecrits = []
    monkeypatch.setattr(navigation, "robust_goto", lambda *a, **k: {"ok": False, "note": "dns"})
    monkeypatch.setattr(navigation, "homepage_fallback", lambda *a, **k: {"ok": False, "note": "x"})
    monkeypatch.setattr(queue_tools, "writeback", lambda *a, **k: ecrits.append((a, k)))
    seance.offre("Acme", "http://mort.invalid/1")
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert ecrits[0] == (("http://mort.invalid/1",), {"link_status": "MORT"})


def test_adresse_morte_retrouvee_sur_le_site(seance, site, monkeypatch):
    ecrits = []

    def retrouve(page, comp, role):
        page.goto(site + "/form")
        return {"ok": True, "homepage": site, "careers": site, "kind": "form"}

    monkeypatch.setattr(navigation, "robust_goto", lambda *a, **k: {"ok": False, "note": "dns"})
    monkeypatch.setattr(navigation, "homepage_fallback", retrouve)
    monkeypatch.setattr(queue_tools, "writeback", lambda *a, **k: ecrits.append(a))
    seance.offre("Acme", "http://mort.invalid/1")
    seance.lancer("--canal", "auto", "--pilote", commandes=["saute", "quitter"])
    assert ecrits == [("http://mort.invalid/1", site, "HOMEPAGE_FALLBACK")]
    assert seance.un("pret")[0]["bouton"] == "Envoyer ma candidature"


# ── LinkedIn ──────────────────────────────────────────────────────────────────
@pytest.fixture
def linkedin(seance, monkeypatch):
    monkeypatch.setattr(navigation, "robust_goto", lambda *a, **k: {"ok": True, "note": "ok"})
    seance.offre("LI", "https://www.linkedin.com/jobs/view/1", canal="manuel", priorite="")
    reponses = []

    def reponse(*a, **k):
        return reponses.pop(0) if len(reponses) > 1 else reponses[0]

    monkeypatch.setattr(navigation, "linkedin_easy_apply", reponse)
    seance.reponses = reponses
    return seance


def test_linkedin_pret_attend_la_decision(linkedin):
    linkedin.reponses.append({"kind": "ready_to_submit", "submit_label": "Envoyer la candidature"})
    linkedin.lancer("--canal", "linkedin", "--pilote", commandes=["envoye", "quitter"])
    assert linkedin.un("pret")[0]["bouton"] == "Envoyer la candidature"
    assert linkedin.types()[-2:] == ["resultat", "fin"]
    assert linkedin.marques() == {"LI": "ENVOYÉ"}


def test_linkedin_au_clavier_laisse_a_verifier(linkedin):
    linkedin.reponses.append({"kind": "ready_to_submit", "submit_label": "Envoyer"})
    linkedin.lancer("--canal", "linkedin", commandes=[""])
    assert linkedin.marques() == {"LI": "À VÉRIFIER LinkedIn"} and linkedin.ev == []


def test_linkedin_externe_suit_le_chemin_commun(linkedin):
    linkedin.reponses.append({"kind": "external"})
    linkedin.lancer("--canal", "linkedin", "--pilote", commandes=["saute", "quitter"])
    assert "pret" in linkedin.types() and linkedin.marques() == {"LI": "SAUTÉ"}


# ── at the keyboard ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("options", "touche", "marque"),
    [(["--auto"], "", "ENVOYÉ"), (["--auto"], "k", "SAUTÉ"), ([], "s", "ENVOYÉ")],
)
def test_clavier(seance, site, options, touche, marque):
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", *options, commandes=[touche, ""])
    assert seance.marques() == {"Acme": marque} and Site.envois == []


def test_assistant_s_arrete_avant_l_envoi(seance, site):
    seance.offre("Acme", site + "/assistant")
    seance.lancer("--canal", "auto", "--pilote", "--wizard", commandes=["saute", "quitter"])
    # Three screens at ONE address, all filled; the send button is found, never clicked.
    assert "3 écran(s), stop=final_submit" in seance.sortie
    assert seance.un("pret")[0]["bouton"] == "Submit application"
    assert seance.champs["linkedin"] == ar.PROFILE["linkedin"] and Site.envois == []


# ── what the split repaired (3.103) ───────────────────────────────────────────
def test_offre_sautee_revient_si_on_la_recoche(seance, site, tmp_path):
    seance.offre("Acme", site + "/form")
    (tmp_path / "apply_runner_done.json").write_text(
        json.dumps({"Acme|Analyste ESG": "SAUTÉ"}), encoding="utf-8"
    )
    seance.lancer("--canal", "auto", "--pilote", commandes=["quitter"])
    assert seance.un("offre") == []
    seance.lancer(*seance.selection("Acme"), "--pilote", commandes=["saute", "quitter"])
    assert len(seance.un("offre")) == 1


def test_offre_deja_postulee_hors_du_canal(seance, site):
    seance.offre("Acme", site + "/form")
    seance.suivi.write_text(json.dumps({"Acme|Analyste ESG": {"s": "postulé"}}), encoding="utf-8")
    seance.lancer("--canal", "auto", "--pilote", commandes=["quitter"])
    assert seance.un("offre") == []


def test_start_reprend_au_numero_affiche(seance, site):
    for i, nom in enumerate(("A", "B", "C")):
        seance.offre(nom, site + "/form", skills_match=9 - i)
    seance.lancer("--canal", "auto", "--pilote", "--start", "3", commandes=["saute", "quitter"])
    assert [(e["i"], e["total"], e["entreprise"]) for e in seance.un("offre")] == [(3, 3, "C")]


def test_captcha_resolu_puis_re_remplir(seance, site):
    """Blocked: « form ready » is not announced. Solved, « Re-remplir » fills the form."""
    seance.offre("Acme", site + "/captcha")
    vrai = ar._Pilote.commande

    def commande(self, invite):
        Site.pages["/captcha"] = FORMULAIRE  # the user solved it in Chrome
        return vrai(self, invite)

    seance.mp.setattr(ar._Pilote, "commande", commande)
    seance.lancer(
        "--canal", "auto", "--pilote", commandes=["rouvrir", "reremplir", "saute", "quitter"]
    )
    t = seance.types()
    assert t[:3] == ["offre", "dossier", "bloque"] and t.count("pret") == 1
    assert seance.un("pret")[0]["couverture"] == 75


def test_re_remplir_garde_les_regles_du_remplissage(seance, site):
    """It went through a second, older filler: the phone landed in the social security
    number, the user's own name in the manager's."""
    Site.pages["/form"] = FORMULAIRE.replace(
        "<button",
        "<label>Numéro de sécurité sociale<input name=nir></label>"
        "<label>Nom du manager<input name=mgr></label><button",
    )
    seance.offre("Acme", site + "/form")
    seance.lancer("--canal", "auto", "--pilote", commandes=["reremplir", "quitter"])
    assert seance.champs["nir"] == "" and seance.champs["mgr"] == ""
    assert len(seance.un("pret")) == 2


def test_linkedin_attend_la_connexion_puis_recommence(linkedin):
    """It left for the next offer at once: nobody had the time to log in."""
    linkedin.reponses += [
        {"kind": "need_login"},
        {"kind": "ready_to_submit", "submit_label": "Envoyer la candidature"},
    ]
    linkedin.lancer("--canal", "linkedin", "--pilote", commandes=["reremplir", "saute", "quitter"])
    assert linkedin.types() == [
        "offre", "dossier", "bloque", "attente", "pret", "attente", "resultat", "fin"
    ]  # fmt: skip


def test_linkedin_inacheve_laisse_finir_a_la_main(linkedin):
    linkedin.reponses.append({"kind": "stuck", "note": "ni Suivant ni Envoyer"})
    linkedin.lancer("--canal", "linkedin", "--pilote", commandes=["envoye", "quitter"])
    assert "à finir à la main" in linkedin.un("bloque")[0]["raison"]
    assert linkedin.marques() == {"LI": "ENVOYÉ"}
