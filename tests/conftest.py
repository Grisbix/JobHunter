"""Common base of the pytest tests.

The example profile is set here, before the first import of the engine (pytest loads
conftest.py before the test files): `jobhunter.profile` reads the
PROFIL_JOBHUNTER variable when it loads. The tests never read profil/profil.json.
"""

import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parent.parent
SCRIPTS = RACINE / "Scripts"
SRC = RACINE / "src"
EXEMPLE = RACINE / "profile" / "example_finance_esg.json"

os.environ["PROFIL_JOBHUNTER"] = str(EXEMPLE)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
if str(SRC) not in sys.path:  # without installation (pip install -e .), the package is there
    sys.path.insert(0, str(SRC))

# The interface defaults to the system's language (3.46), read by some modules when they
# load. The tests read French texts: pinned here, or an English CI machine reads English.
# A test of that default sets locales.systeme itself.
import jobhunter.locales  # noqa: E402

jobhunter.locales.systeme = lambda: "fr"

# The variables that point the engine at a user's data folder. A test run started from
# a shell that exported them (the real-data bench of docs/tests.md, or a terminal left
# that way) ran the whole suite on that user's files: on 06/12/2026 one run wrote a
# test's « update to 1.3.0 expected » into the real folder, and eight tests read the
# real profile's seventeen keywords instead of their own. Only the tests marked
# `donnees_reelles`, run on purpose with `-m donnees_reelles`, may see them.
VARIABLES_DONNEES = ("JOBHUNTER_RACINE", "JOBHUNTER_PRINCIPALE")


def donnees_reelles_demandees(markexpr: str) -> bool:
    """True when the -m expression selects the real-data tests (and not their negation)."""
    m = " ".join((markexpr or "").split())
    return "donnees_reelles" in m and "not donnees_reelles" not in m


def pytest_configure(config):
    # Runs after this file loads and before any test module imports the engine, whose
    # modules fix their paths at import.
    if not donnees_reelles_demandees(config.getoption("markexpr", "")):
        for nom in VARIABLES_DONNEES:
            os.environ.pop(nom, None)


class Reponse:
    """Minimal HTTP response, matching what the engine reads."""

    def __init__(self, corps="", statut=200, entetes=None):
        import json

        self.text = corps if isinstance(corps, str) else json.dumps(corps)
        self.status_code = statut
        self.headers = entetes or {}

    def json(self):
        import json

        return json.loads(self.text)


class FauxReseau:
    """Replaces job_sources._get_borne / _post_borne.

    `routes`: {URL pattern: Reponse | body} — first pattern contained in the URL.
    `sequence(...)`: responses returned in order, the last one then forever.
    All the URLs requested are kept in `appels`.
    """

    def __init__(self):
        self.appels = []
        self._routes = {}
        self._suite = None

    def routes(self, table, statut=200):
        self._routes = {
            m: c if isinstance(c, Reponse) else Reponse(c, statut) for m, c in table.items()
        }
        self._suite = None
        return self

    def sequence(self, *reponses):
        self._suite = list(reponses)
        return self

    def __call__(self, _client, url, **_kw):
        self.appels.append(url)
        if self._suite is not None:
            return self._suite.pop(0) if len(self._suite) > 1 else self._suite[0]
        for motif, rep in self._routes.items():
            if motif in url:
                return rep
        return Reponse("", 404)


@pytest.fixture(autouse=True)
def _visites_linkedin_isolees(monkeypatch, tmp_path):
    """LinkedIn's per-search dates (3.90) go to the test's folder, never the checkout's."""
    from jobhunter.sources import linkedin

    monkeypatch.setattr(linkedin, "_racine_fichier", lambda nom: tmp_path / nom)


@pytest.fixture
def faux_reseau(monkeypatch):
    """No real network call: job_sources goes through the double."""
    from jobhunter import sources as job_sources

    f = FauxReseau()
    monkeypatch.setattr(job_sources, "_get_borne", f)
    monkeypatch.setattr(job_sources, "_post_borne", f)
    job_sources.INCIDENTS.clear()
    yield f
    job_sources.INCIDENTS.clear()


class Horloge:
    """Simulated time: `dormir` advances the clock instead of waiting."""

    def __init__(self):
        self.t = 0.0
        self.pauses = []

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.pauses.append(s)
        self.t += s


@pytest.fixture
def horloge(monkeypatch):
    from jobhunter import sources as job_sources

    h = Horloge()
    monkeypatch.setattr(job_sources, "_horloge", h)
    monkeypatch.setattr(job_sources, "_dormir", h.dormir)
    return h


@pytest.fixture
def file_temporaire(tmp_path, monkeypatch):
    """Throwaway apply_queue.json (and descriptions.json): queue_io writes there."""
    from jobhunter.storage import queue as queue_io

    chemin = tmp_path / "apply_queue.json"
    monkeypatch.setattr(queue_io, "CHEMIN", chemin)
    monkeypatch.setattr(queue_io, "DESCRIPTIONS", tmp_path / "descriptions.json")
    return chemin


@pytest.fixture
def suivi_temporaire(tmp_path, monkeypatch):
    """suivi.json jetable."""
    from jobhunter.storage import applications as suivi_io

    chemin = tmp_path / "suivi.json"
    monkeypatch.setattr(suivi_io, "CHEMIN", chemin)
    return chemin


@pytest.fixture(scope="module")
def navigateur():
    """One Chromium (headless) per test module.

    Not per session: a running sync Playwright keeps its event loop, and a later test
    that starts its own Playwright (test_login_access) then fails with "using
    Playwright Sync API inside the asyncio loop" — hidden while that file came first
    in alphabetical order.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture
def page(navigateur):
    """A new page per test: no state passes from one test to another."""
    pg = navigateur.new_page()
    yield pg
    pg.close()


@pytest.fixture(autouse=True)
def _compteur_api_jetable(tmp_path_factory, monkeypatch):
    """The shared API call counter (sources.quota) in a throwaway folder, for every test.

    Otherwise each collection test counts its fake calls in the repository's data folder,
    and after a few runs the daily ceiling stops the sources the next tests expect.
    """
    from jobhunter.sources import quota

    d = tmp_path_factory.mktemp("cles")
    monkeypatch.setattr(quota, "_fichier", lambda: d / quota.FICHIER)


@pytest.fixture(autouse=True)
def _rythme_workday_neuf(monkeypatch, tmp_path_factory):
    """Workday's shared rhythm (3.92): fresh for every test, no interval between requests.

    Its state is process-wide: a test that closed it (three 429s) would leave every
    later Workday call returning None. test_workday_429 sets the interval back itself.
    """
    from jobhunter.sources import workday

    monkeypatch.setattr(workday, "WORKDAY_INTERVALLE", 0)
    # Never the real data's refusal file: a refusal noted there would close Workday.
    refus = tmp_path_factory.mktemp("workday") / workday.REFUS
    monkeypatch.setattr(workday, "_refus_chemin", lambda: refus)
    workday.RYTHME.reinitialiser()
    yield
    workday.RYTHME.reinitialiser()


@pytest.fixture(autouse=True)
def _curseur_linkedin_jetable(tmp_path_factory, monkeypatch):
    """LinkedIn's cursor (3.79) in a throwaway folder: a test never resumes another's."""
    from jobhunter.sources import linkedin

    d = tmp_path_factory.mktemp("li")
    monkeypatch.setattr(linkedin, "_fichier", lambda: d / linkedin.CURSEUR)


@pytest.fixture(autouse=True)
def _sans_principale_residuelle():
    """No main folder left in the environment by a test that ran `profiles.appliquer()`.

    appliquer() writes JOBHUNTER_PRINCIPALE into os.environ directly (it must, before
    any module builds its paths). Left there, it pointed the next tests' language choice
    (kept in the main folder since 3.19) at the repository's own data folder: the
    following tests ran in Spanish.
    """
    avant = os.environ.get("JOBHUNTER_PRINCIPALE")
    yield
    if avant is None:
        os.environ.pop("JOBHUNTER_PRINCIPALE", None)
    else:
        os.environ["JOBHUNTER_PRINCIPALE"] = avant
