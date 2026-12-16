"""Workday: one rhythm for every tenant, a 429 pauses everybody (ADR 0004).

Every *.myworkdayjobs.com host sits behind one Cloudflare front that counts per IP:
read six at a time, 120 of 131 feeds ended in 429 (mid-November to 2026-12-08).
No network: a fake clock records every wait.
"""

import json
import types
from typing import Any

import pytest

from jobhunter.sources import workday as W
from jobhunter.sources.common import INCIDENTS


class Rep:
    def __init__(self, code: int, corps: Any = None, entetes: dict[str, str] | None = None):
        self.status_code = code
        self._corps = corps
        self.headers = entetes or {}

    def json(self) -> Any:
        return self._corps


def _postes(tenant: str, mot: str, page: int, total: int) -> Rep:
    mot = mot or "tout"  # searchText "": the whole catalogue
    return Rep(
        200,
        {
            "jobPostings": [
                {"title": f"{mot} {page}", "externalPath": f"/job/{tenant}{mot}{page}"}
            ],
            "total": total,
        },
    )


@pytest.fixture
def banc(monkeypatch):
    """Fake tenants: `forcees` maps a search number (all tenants) to a forced response."""
    etat: dict[str, Any] = {
        "appels": [],
        "details": 0,
        "attentes": [],
        "forcees": {},
        "detail": None,
        "horloge": 0.0,
        "total": 500,  # catalogue size: above WORKDAY_TOUT_LIRE, searched by keyword
    }

    def dormir(s: float) -> None:
        etat["attentes"].append(s)
        etat["horloge"] += s

    monkeypatch.setattr(
        W, "time", types.SimpleNamespace(monotonic=lambda: etat["horloge"], sleep=dormir)
    )

    def post(_httpx, url, **kw):
        if url.endswith("/jobs"):
            n = len(etat["appels"])
            tenant = url.split("//")[1].split(".")[0]
            etat["appels"].append(kw["json"]["searchText"])
            if n in etat["forcees"]:
                return etat["forcees"][n]
            return _postes(
                tenant, kw["json"]["searchText"], kw["json"]["offset"] // 20, etat["total"]
            )
        return Rep(400)  # postings are asked by GET

    def get(_httpx, _url, **_kw):
        etat["details"] += 1
        return etat["detail"] or Rep(200, {"jobPostingInfo": {"jobDescription": "d"}})

    monkeypatch.setattr(W._commun, "_post_borne", post)
    monkeypatch.setattr(W._commun, "_get_borne", get)
    monkeypatch.setattr(W._mots, "mots", lambda *_a: ["a", "b", "c"])
    monkeypatch.setattr(W, "title_ok", lambda _t: True)
    monkeypatch.setattr(W, "WORKDAY_INTERVALLE", 1.5)  # conftest sets 0 for the others
    W.RYTHME.reinitialiser()
    for t in ("t", "u", "v"):
        INCIDENTS.pop(f"workday:{t}", None)
    yield etat
    W.RYTHME.reinitialiser()
    for t in ("t", "u", "v"):
        INCIDENTS.pop(f"workday:{t}", None)


def _lancer(tenant: str = "t") -> list[dict[str, Any]]:
    return W.fetch_workday(tenant, "wd3", "site", "Groupe")


def test_sans_429_tous_les_mots_sont_cherches(banc):
    out = _lancer()
    # The catalogue's first page, then each keyword; one posting a page: no page 2.
    assert banc["appels"] == ["", "a", "b", "c"]
    assert len(out) == 4
    assert INCIDENTS["workday:t"]["HTTP 429"] == 0


def test_un_petit_catalogue_est_lu_en_entier(banc):
    banc["total"] = 45
    out = _lancer()
    # 3 pages of the whole catalogue, no keyword search.
    assert banc["appels"] == ["", "", ""]
    assert [o["titre"] for o in out] == ["tout 0", "tout 1", "tout 2"]


def test_les_requetes_sont_espacees(banc):
    _lancer()
    # 4 searches + 4 postings: each one waits the shared interval after the first.
    assert banc["attentes"] == [W.WORKDAY_INTERVALLE] * 7


def test_une_page_pleine_fait_lire_la_suivante(banc):
    plein = Rep(
        200, {"jobPostings": [{"title": f"x{i}", "externalPath": f"/job/x{i}"} for i in range(20)]}
    )
    banc["forcees"][1] = plein
    _lancer()
    assert banc["appels"][1:3] == ["a", "a"]


def test_un_429_isole_est_attendu_puis_repris(banc):
    banc["forcees"][2] = Rep(429, entetes={"Retry-After": "7"})
    out = _lancer()
    # The refused call is made again after the wait; nothing is lost.
    assert banc["appels"] == ["", "a", "b", "b", "c"]
    assert 7.0 in banc["attentes"]
    assert len(out) == 4
    assert INCIDENTS["workday:t"]["HTTP 429"] == 1


def test_deux_429_de_suite_arretent_le_tenant(banc):
    banc["forcees"][2] = Rep(429)
    banc["forcees"][3] = Rep(429)
    out = _lancer()
    # No keyword after the second refusal, and no detailed posting either.
    assert banc["appels"] == ["", "a", "b", "b"]
    assert banc["details"] == 0
    assert W.WORKDAY_ATTENTE_429 in banc["attentes"]
    # What was found before the refusal is kept, title and link only.
    assert [o["titre"] for o in out] == ["tout 0", "a 0"]
    assert INCIDENTS["workday:t"]["HTTP 429"] == 2


def test_le_429_d_un_tenant_fait_attendre_le_suivant(banc):
    banc["forcees"][4] = Rep(429)
    banc["forcees"][5] = Rep(429)
    _lancer("t")  # 4 searches + 4 postings, fine
    _lancer("u")  # refused twice: tenant u stops
    attentes = len(banc["attentes"])
    _lancer("v")
    # The next tenant's first request waited the pause of the 2nd refusal.
    assert banc["attentes"][attentes] == W.WORKDAY_ATTENTE_429


def test_trois_429_de_suite_ferment_workday(banc):
    for n in (0, 1, 2):
        banc["forcees"][n] = Rep(429)
    _lancer("t")
    out = _lancer("u")
    # 2 refusals on t, the 3rd on u: no request after that, for any tenant.
    assert banc["appels"] == ["", "", ""]
    assert W.RYTHME.ferme
    assert out == []
    assert W.appel(lambda: Rep(200)) is None


def test_chaque_429_ralentit_le_rythme(banc):
    banc["forcees"][1] = Rep(429)
    _lancer()
    assert W.RYTHME.intervalle == 2 * W.WORKDAY_INTERVALLE
    # The requests after the refusal leave at the doubled interval.
    assert banc["attentes"][-1] == 2 * W.WORKDAY_INTERVALLE


def test_l_attente_est_bornee(banc):
    banc["forcees"][0] = Rep(429, entetes={"Retry-After": "86400"})
    _lancer()
    assert max(banc["attentes"]) == W.WORKDAY_ATTENTE_MAX


def test_un_429_sur_les_fiches_arrete_les_fiches(banc):
    banc["detail"] = Rep(429)
    out = _lancer()
    # One posting asked, refused twice: the others are not asked, all offers stay.
    assert banc["details"] == 2
    assert len(out) == 4
    assert all(not o.get("description") for o in out)
    assert INCIDENTS["workday:t"]["HTTP 429"] == 2


def test_une_offre_deja_dans_la_file_n_est_pas_redetaillee(banc):
    connue = W._norm_url("https://t.wd3.myworkdayjobs.com/site/job/ta0")
    out, complet = W.lire_tenant("t", "wd3", "site", "Groupe", {connue})
    assert banc["details"] == 3
    assert len(out) == 4 and complet


def test_le_budget_arrete_la_passe(banc):
    W.RYTHME.reinitialiser(budget=2)
    out, complet = W.lire_tenant("t", "wd3", "site", "Groupe")
    assert banc["appels"] == ["", "a"]
    assert not complet
    assert len(out) == 2  # title and link only
    assert banc["details"] == 0


def test_la_rotation_reprend_ou_la_passe_s_est_arretee(banc, monkeypatch, tmp_path):
    from jobhunter.sources import feeds as _flux
    from jobhunter.storage import queue as queue_io

    flux = [(t, "wd3", "site", t.upper()) for t in ("t", "u", "v")]
    monkeypatch.setattr(W._commun, "WORKDAY_FLUX", flux)
    monkeypatch.setattr(W._commun, "HERE", tmp_path)
    monkeypatch.setattr(_flux, "suspendus", lambda *_a: set())
    monkeypatch.setattr(_flux, "noter", lambda *_a, **_k: None)
    monkeypatch.setattr(queue_io, "charger", lambda *_a, **_k: [])
    # t: 4 searches + 4 postings = 8 requests; the 9th is u's first.
    monkeypatch.setattr(W, "WORKDAY_BUDGET", 9)

    premiere = W.scan_workday()
    assert {o["entreprise"] for o in premiere} >= {"T"}
    assert json.loads((tmp_path / W.ROTATION).read_text(encoding="utf-8"))["suivant"] == "u"

    W.scan_workday()
    # The second pass starts at u, not at t.
    assert json.loads((tmp_path / W.ROTATION).read_text(encoding="utf-8"))["suivant"] == "v"
    assert not W.RYTHME.ferme and W.RYTHME.budget is None


def test_un_tenant_refuse_n_arrete_pas_la_passe(banc, monkeypatch, tmp_path):
    from jobhunter.sources import feeds as _flux
    from jobhunter.storage import queue as queue_io

    flux = [(t, "wd3", "site", t.upper()) for t in ("t", "u")]
    monkeypatch.setattr(W._commun, "WORKDAY_FLUX", flux)
    monkeypatch.setattr(W._commun, "HERE", tmp_path)
    monkeypatch.setattr(_flux, "suspendus", lambda *_a: set())
    monkeypatch.setattr(_flux, "noter", lambda *_a, **_k: None)
    monkeypatch.setattr(queue_io, "charger", lambda *_a, **_k: [])
    banc["forcees"][1] = Rep(429)
    banc["forcees"][2] = Rep(429)
    out = W.scan_workday()
    # t was cut by two refusals; u was read all the same, and the round is complete.
    assert {o["entreprise"] for o in out} == {"T", "U"}
    assert json.loads((tmp_path / W.ROTATION).read_text(encoding="utf-8"))["suivant"] is None


def test_l_ordre_tourne():
    flux = [("a",), ("b",), ("c",)]
    assert W._ordre(flux, "b") == [("b",), ("c",), ("a",)]
    assert W._ordre(flux, "zz") == flux
    assert W._ordre(flux, None) == flux


# ── a Cloudflare challenge is a refusal, not a rate limit (16/12/2026) ──────────
DEFI = {"cf-mitigated": "challenge", "server": "cloudflare"}


def test_un_defi_ferme_workday_sans_pause(banc):
    banc["forcees"][0] = Rep(429, None, DEFI)
    assert _lancer() == []
    assert W.RYTHME.ferme and W.RYTHME.refuse
    assert banc["appels"] == [""]  # not asked again after the shared pause
    assert banc["attentes"] == [] or max(banc["attentes"]) < W.WORKDAY_ATTENTE_429
    assert INCIDENTS["workday"]["défi anti-bot (cf-mitigated)"] >= 1


def test_un_refus_ne_se_rouvre_pas(banc):
    banc["forcees"][0] = Rep(429, None, DEFI)
    _lancer()
    W.RYTHME.rouvrir()  # what the availability check does after a pause
    assert W.RYTHME.ferme and not W.RYTHME.tour()


def test_un_refus_note_tient_l_attente(banc):
    banc["forcees"][0] = Rep(429, None, DEFI)
    _lancer()
    assert W.refus_recent() == W.datetime.date.today().isoformat()
    # The next process: nothing is asked of Workday.
    W.RYTHME.reinitialiser()
    assert _lancer("u") == [] and banc["appels"] == [""]
    # Once the wait is over (365 days at most), Workday is asked again.
    plus_tard = W.datetime.date.today() + W.datetime.timedelta(days=366)
    assert W.refus_recent(plus_tard) is None


def test_un_429_ordinaire_n_est_pas_un_refus(banc):
    banc["forcees"][0] = Rep(429)
    _lancer()
    assert not W.RYTHME.refuse and W.refus_recent() is None
