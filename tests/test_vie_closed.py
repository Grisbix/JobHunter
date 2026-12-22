"""V.I.E no longer listed by Business France are marked closed, and only on a whole list."""

import types

import pytest

from jobhunter.programs import add_vie as V
from jobhunter.sources import vie
from jobhunter.storage import queue as queue_io


class _Rep:
    def __init__(self, d, code=200):
        self.status_code, self._d = code, d

    def json(self):
        return self._d


@pytest.fixture
def api(monkeypatch):
    """Serves `ids` by pages of 100; `total` and `code` can lie."""
    s = types.SimpleNamespace(ids=[], total=None, code=200)

    def post(_h, _u, json, **_k):
        page = [{"id": i} for i in s.ids[json["skip"] : json["skip"] + json["limit"]]]
        return _Rep({"count": len(s.ids) if s.total is None else s.total, "result": page}, s.code)

    monkeypatch.setattr(vie, "_vie_conf", lambda: ("k", "https://x/search"))
    monkeypatch.setattr(vie._commun, "_post_borne", post)
    monkeypatch.setattr(vie.time, "sleep", lambda _s: None)
    return s


def _offre(i, **k):
    url = f"https://mon-vie-via.businessfrance.fr/offres/{i}"
    return {"entreprise": f"E{i}", "poste": "Analyste", "contrat": "V.I.E", "url": url, **k}


def test_toutes_les_pages_sont_lues(api):
    api.ids = list(range(1000, 1250))
    assert vie.ids_ouverts() == {str(i) for i in api.ids}


@pytest.mark.parametrize("cas", [{"total": 300}, {"code": 503}, {"ids": []}])
def test_liste_incomplete_ne_prouve_rien(api, cas):
    api.ids = list(range(1000, 1250))
    for k, v in cas.items():
        setattr(api, k, v)
    assert vie.ids_ouverts() is None


def test_fermees_et_rouvertes(api, file_temporaire):
    api.ids = [2001, 2003]
    with queue_io.transaction() as q:
        q.extend(
            [
                _offre(2001, link_status="OK"),
                _offre(2002, link_status="OK"),
                _offre(2003, link_status="EXPIREE"),
                {**_offre(2004), "url": "https://autre.fr/offres/2004"},
            ]
        )
    assert V.marquer_fermees(dry=True) == (1, 1)
    assert [o.get("link_status") for o in queue_io.charger()] == ["OK", "OK", "EXPIREE", None]
    assert V.marquer_fermees() == (1, 1)
    assert [o.get("link_status") for o in queue_io.charger()] == ["OK", "EXPIREE", "OK", None]


def test_liste_non_lue_ne_ferme_rien(api, file_temporaire):
    api.code = 403
    with queue_io.transaction() as q:
        q.append(_offre(2002, link_status="OK"))
    assert V.marquer_fermees() is None
    assert queue_io.charger()[0]["link_status"] == "OK"
