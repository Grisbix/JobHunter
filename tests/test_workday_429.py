"""Workday: a 429 is waited once, then ends the tenant's pass (ADR 0004).

Before 2026-12-08 a 429 only ended the current keyword: the next keywords hit
the same tenant at once (~176 refusals per tenant in the yield log). No network.
"""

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


def _postes(mot: str, page: int) -> Rep:
    return Rep(
        200, {"jobPostings": [{"title": f"{mot} {page}", "externalPath": f"/job/{mot}{page}"}]}
    )


@pytest.fixture
def banc(monkeypatch):
    """A fake tenant: `reponses` maps a call number to a forced response."""
    etat: dict[str, Any] = {
        "appels": [],
        "details": 0,
        "attentes": [],
        "forcees": {},
        "detail": None,
    }

    def post(_httpx, url, **kw):
        if url.endswith("/jobs"):
            n = len(etat["appels"])
            etat["appels"].append(kw["json"]["searchText"])
            if n in etat["forcees"]:
                return etat["forcees"][n]
            return _postes(kw["json"]["searchText"], kw["json"]["offset"] // 20)
        etat["details"] += 1
        return etat["detail"] or Rep(200, {"jobPostingInfo": {"jobDescription": "d"}})

    monkeypatch.setattr(W._commun, "_post_borne", post)
    monkeypatch.setattr(W._commun, "_get_borne", lambda *_a, **_k: Rep(404))
    monkeypatch.setattr(W._mots, "mots", lambda *_a: ["a", "b", "c"])
    monkeypatch.setattr(W, "title_ok", lambda _t: True)
    monkeypatch.setattr(W.time, "sleep", lambda s: etat["attentes"].append(s))
    INCIDENTS.pop("workday:t", None)
    yield etat
    INCIDENTS.pop("workday:t", None)


def _lancer() -> list[dict[str, Any]]:
    return W.fetch_workday("t", "wd3", "site", "Groupe")


def test_sans_429_tous_les_mots_sont_cherches(banc):
    out = _lancer()
    assert banc["appels"] == ["a", "a", "b", "b", "c", "c"]
    assert len(out) == 6
    assert INCIDENTS["workday:t"]["HTTP 429"] == 0


def test_un_429_isole_est_attendu_puis_repris(banc):
    banc["forcees"][2] = Rep(429, entetes={"Retry-After": "7"})
    out = _lancer()
    # The refused call is made again after the wait; nothing is lost.
    assert banc["appels"] == ["a", "a", "b", "b", "b", "c", "c"]
    assert 7.0 in banc["attentes"]
    assert len(out) == 6
    assert INCIDENTS["workday:t"]["HTTP 429"] == 1


def test_deux_429_de_suite_arretent_le_tenant(banc):
    banc["forcees"][2] = Rep(429)
    banc["forcees"][3] = Rep(429)
    out = _lancer()
    # No keyword after the second refusal, and no detailed posting either.
    assert banc["appels"] == ["a", "a", "b", "b"]
    assert banc["details"] == 0
    assert W.WORKDAY_ATTENTE_429 in banc["attentes"]
    # What was found before the refusal is kept, title and link only.
    assert [o["titre"] for o in out] == ["a 0", "a 1"]
    assert INCIDENTS["workday:t"]["HTTP 429"] == 2


def test_l_attente_est_bornee(banc):
    banc["forcees"][0] = Rep(429, entetes={"Retry-After": "86400"})
    _lancer()
    assert max(banc["attentes"]) == W.WORKDAY_ATTENTE_MAX


def test_un_429_sur_les_fiches_arrete_les_fiches(banc):
    banc["detail"] = Rep(429)
    out = _lancer()
    # One posting asked, refused: the others are not asked, all offers stay.
    assert banc["details"] == 1
    assert len(out) == 6
    assert all(not o.get("description") for o in out)
    assert INCIDENTS["workday:t"]["HTTP 429"] == 1
