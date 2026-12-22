"""3.90: a 403 from the V.I.E detail API stops the step and is not retried for 30 days.

From 01/12/2026 every detail request got HTTP 403 while the search kept working; each
morning the step asked again for every incomplete V.I.E and the pipeline blamed « clé
ou réseau ». A refusal is never worked around (AGENTS.md).
"""

import datetime
import json
import types
import urllib.error

import pytest

from jobhunter.programs import add_vie as V
from jobhunter.storage import queue as queue_io


def _offre(i):
    return {
        "entreprise": f"E{i}",
        "poste": "Analyste V.I.E",
        "contrat": "V.I.E",
        "url": f"https://mon-vie-via.businessfrance.fr/offres/{246000 + i}",
    }


@pytest.fixture
def lot(file_temporaire, tmp_path, monkeypatch):
    with queue_io.transaction() as q:
        q.extend(_offre(i) for i in range(5))
    monkeypatch.setattr(V, "HERE", tmp_path)
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr("jobhunter.sources.vie.ids_ouverts", lambda: None)
    appels = []

    def refuse(id_):
        appels.append(id_)
        raise urllib.error.HTTPError("u", 403, "Forbidden", None, None)

    monkeypatch.setattr(V, "fiche", refuse)
    return types.SimpleNamespace(appels=appels, refus=tmp_path / V.REFUS)


def _args(**k):
    return types.SimpleNamespace(**{"limite": 0, "pause": 0, "dry": False, **k})


def test_arret_au_premier_403_et_date_notee(lot):
    assert V.completer(_args()) == V.REFUSE
    assert len(lot.appels) == 1
    assert json.loads(lot.refus.read_text(encoding="utf-8"))["http"] == 403


def test_pas_de_nouvel_essai_pendant_30_jours(lot):
    V.completer(_args())
    lot.appels.clear()
    assert V.completer(_args()) == 0
    assert lot.appels == []


def test_apres_30_jours_on_redemande(lot):
    vieux = (datetime.date.today() - datetime.timedelta(days=31)).isoformat()
    lot.refus.write_text(json.dumps({"jour": vieux}), encoding="utf-8")
    assert V.completer(_args()) == V.REFUSE
    assert len(lot.appels) == 1


def test_un_essai_a_blanc_ne_note_rien(lot):
    assert V.completer(_args(dry=True)) == V.REFUSE
    assert not lot.refus.exists()


def test_fichier_abime_ne_bloque_pas(lot):
    lot.refus.write_text("{abîmé", encoding="utf-8")
    assert V._refus_recent() is None


def test_la_fiche_va_sur_l_hote_de_la_config(monkeypatch):
    """The detail route follows the search route's host (moved in December 2026)."""
    import io
    import json

    vus = []

    def ouvrir(req, timeout=0):
        vus.append((req.full_url, req.get_header("X-api-key")))
        return io.BytesIO(json.dumps({"id": 7}).encode())

    from jobhunter.sources import vie

    monkeypatch.setattr(vie, "_vie_conf", lambda: ("k", "https://api.exemple.fr/api/Offers/search"))
    monkeypatch.setattr(V.urllib.request, "urlopen", ouvrir)
    assert V.fiche(7) == {"id": 7}
    assert vus == [("https://api.exemple.fr/api/Offers/details/7", "k")]
