"""ATS boards: the title is judged before the description is cleaned.

A Greenhouse board ships every posting with its HTML. Cleaning all of it for
offers title_ok then threw away was most of the work. The raw count given to
feeds.brut must still be the whole board: "page vide" and "rien pour ton
profil" are told apart by it. No network.
"""

import pytest
from conftest import Reponse

from jobhunter.sources import ats as A


@pytest.fixture
def board(monkeypatch):
    nettoyes: list[str] = []
    bruts: list[int] = []
    jobs = [
        {"title": "Analyste ESG", "absolute_url": "https://x/1", "content": "<p>garder</p>"},
        {"title": "Chef de cuisine", "absolute_url": "https://x/2", "content": "<p>jeter</p>"},
        {"title": "Cariste", "absolute_url": "https://x/3", "content": "<p>jeter</p>"},
    ]
    monkeypatch.setattr(A._commun, "_get_borne", lambda *_a, **_k: Reponse({"jobs": jobs}))
    monkeypatch.setattr(A, "title_ok", lambda t: "ESG" in t)

    def strip(h: str) -> str:
        nettoyes.append(h)
        return h

    monkeypatch.setattr(A, "_strip_html", strip)
    monkeypatch.setattr(A._feeds, "brut", lambda _k, _s, n: bruts.append(n))
    return nettoyes, bruts


def test_seul_le_titre_retenu_est_nettoye(board):
    nettoyes, bruts = board
    out = A.fetch_ats("greenhouse", "acme")
    assert [o["titre"] for o in out] == ["Analyste ESG"]
    assert nettoyes == ["<p>garder</p>"]
    # The whole board is still counted as raw.
    assert bruts == [3]
