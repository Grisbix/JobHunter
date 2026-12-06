"""3.90: each LinkedIn search asks only for what appeared since its last complete search.

Measured 14/11: 41,009 offers brought for 7,388 kept. Every daily pass asked each
(place, keyword) for the last 7 days, so an offer came back up to seven times, spending
requests and LinkedIn's rate limit on offers already in the queue.
"""

import json

import pytest

from jobhunter.sources import common as C
from jobhunter.sources import linkedin as L

J = L.JOUR


def test_fenetre():
    assert L.fenetre(None, 1_000_000, 7 * J) == 7 * J  # never searched: the whole window
    assert L.fenetre(1_000_000 - 3600, 1_000_000, 7 * J) == J  # an hour ago: a day minimum
    assert L.fenetre(1_000_000 - 2 * J, 1_000_000, 7 * J) == 2 * J + L.MARGE_VISITE
    assert L.fenetre(1_000_000 - 30 * J, 1_000_000, 7 * J) == 7 * J  # capped
    assert L.fenetre(1_000_000 + J, 1_000_000, 7 * J) == 7 * J  # clock moved back: all


@pytest.fixture
def passe(monkeypatch, tmp_path):
    monkeypatch.setattr(C, "MONDE", False)
    monkeypatch.setattr(C, "KEYWORDS", ["esg", "csrd"])
    monkeypatch.setattr(C, "LIEUX_EN_PLUS", [])
    monkeypatch.setattr(L, "_fichier", lambda: tmp_path / L.CURSEUR)
    monkeypatch.setattr(L, "lieux_par_defaut", lambda: {"France": 1})
    horloge = {"t": 1_000_000.0}
    monkeypatch.setattr(L.time, "time", lambda: horloge["t"])
    demandes = []

    def cherche(kw, pages, lieu, secondes=None, **k):
        demandes.append((lieu, kw, secondes))
        return []

    monkeypatch.setattr(L, "linkedin_guest_search", cherche)
    return {"demandes": demandes, "horloge": horloge, "visites": tmp_path / L.VISITES}


def test_la_deuxieme_passe_ne_demande_que_le_nouveau(passe):
    L.scan_linkedin(lieux={"France": 1})
    assert [s for *_, s in passe["demandes"]] == [7 * J, 7 * J]
    passe["demandes"].clear()
    passe["horloge"]["t"] += 2 * J
    L.scan_linkedin(lieux={"France": 1})
    assert [s for *_, s in passe["demandes"]] == [2 * J + L.MARGE_VISITE] * 2


def test_une_recherche_coupee_garde_sa_date(passe, monkeypatch):
    def coupe(kw, pages, lieu, secondes=None, **k):
        passe["demandes"].append((lieu, kw, secondes))
        if kw == "csrd":
            L._LI["stop"] = "429"
        return []

    monkeypatch.setattr(L, "linkedin_guest_search", coupe)
    L.scan_linkedin(lieux={"France": 1})
    visites = json.loads(passe["visites"].read_text(encoding="utf-8"))
    assert set(visites) == {"France|esg"}  # csrd was cut: asked in full next time


def test_days_explicite_vaut_pour_toutes(passe):
    L.scan_linkedin(lieux={"France": 1})
    passe["demandes"].clear()
    L.scan_linkedin(lieux={"France": 1}, days=31)
    assert [s for *_, s in passe["demandes"]] == [31 * J, 31 * J]


def test_un_mot_cle_retire_est_oublie(passe, monkeypatch):
    L.scan_linkedin(lieux={"France": 1})
    monkeypatch.setattr(C, "KEYWORDS", ["esg"])
    L.scan_linkedin(lieux={"France": 1})
    assert set(json.loads(passe["visites"].read_text(encoding="utf-8"))) == {"France|esg"}


def test_un_fichier_de_visites_abime_ne_bloque_rien(passe):
    passe["visites"].write_text("{abîmé", encoding="utf-8")
    L.scan_linkedin(lieux={"France": 1})
    assert [s for *_, s in passe["demandes"]] == [7 * J, 7 * J]


def test_l_url_porte_la_fenetre_en_secondes(monkeypatch, faux_reseau):
    vues = []

    def get(_httpx, url, **k):
        vues.append(url)

        class R:
            status_code = 200
            text = ""

        return R()

    monkeypatch.setattr(C, "_get_borne", get)
    monkeypatch.setattr(L, "_dormir", lambda s: None)
    L._LI["stop"] = None
    L.linkedin_guest_search("esg", pages=1, lieu="France", secondes=129600)
    assert "f_TPR=r129600&" in vues[0]
    L.linkedin_guest_search("esg", pages=1, days=3, lieu="France")
    assert "f_TPR=r259200&" in vues[1]


def test_la_collecte_quotidienne_est_adaptative_par_defaut():
    from jobhunter.sources import cli

    texte = open(cli.__file__, encoding="utf-8").read()
    assert '"--days",\n        type=int,\n        default=None,' in texte
