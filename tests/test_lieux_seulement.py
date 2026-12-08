"""The places chosen are the only ones, not the first ones (3.91).

The user, 2026-12-08: « je veux pas un "d'abord", je veux un seulement ». A nurse who
chose La Réunion does not want Meaux in her list: the merge does not keep it, and
the offers list hides those already in the queue. No place chosen: the whole country.
"""

import json

import pytest

from jobhunter import lazy
from jobhunter import sources as J
from jobhunter.scoring import zones
from jobhunter.sources import common
from jobhunter.storage import atomic as atomique
from jobhunter.web.api import offres


@pytest.fixture
def secteurs():
    def poser(prio=(), sec=()):
        lazy.oublier()
        zones.PAYS_MAISON = "fr"
        zones.SECTEURS_PRIORITAIRES = [zones._secteur(x) for x in prio]
        zones.SECTEURS_SECONDAIRES = [zones._secteur(x) for x in sec]

    yield poser
    for nom in ("PAYS_MAISON", "SECTEURS_PRIORITAIRES", "SECTEURS_SECONDAIRES"):
        vars(zones).pop(nom, None)
    lazy.oublier()


@pytest.fixture
def file_de_fusion(tmp_path, monkeypatch, suivi_temporaire):
    q = tmp_path / "q.json"
    monkeypatch.setattr(J, "QUEUE", q)
    monkeypatch.setattr(common, "QUEUE", q)
    monkeypatch.setattr(J, "REJETS_TRI", tmp_path / "rej.json")
    atomique.ecrire_json(q, [])
    return q


def test_hors_des_lieux_seulement_quand_des_lieux_sont_choisis(secteurs):
    secteurs()
    assert not zones.lieux_choisis()
    assert not zones.hors_des_lieux("Meaux, France")  # nothing chosen: the whole country
    secteurs(prio=["reunion"])
    assert zones.lieux_choisis()
    assert zones.hors_des_lieux("Meaux, France")
    assert not zones.hors_des_lieux("Saint-Denis 97400, France")
    assert not zones.hors_des_lieux("France")  # vague: kept, it may be on the island
    assert not zones.hors_des_lieux("")


def test_la_fusion_ne_garde_que_les_lieux_choisis(secteurs, file_de_fusion):
    secteurs(prio=["reunion"])
    ici = J._mk("Infirmier", "https://example.org/1", "CHU", location="Saint-Pierre 97410, France")
    loin = J._mk("Infirmier", "https://example.org/2", "Hôpital", location="Meaux, France")
    bilan = J.merge_into_queue([ici, loin], dry=False)
    assert [o["entreprise"] for o in json.loads(file_de_fusion.read_text(encoding="utf-8"))] == [
        "CHU"
    ]
    assert bilan["hors_zone"] == 1


def test_sans_lieu_choisi_tout_le_pays_reste(secteurs, file_de_fusion):
    secteurs()
    loin = J._mk("Infirmier", "https://example.org/2", "Hôpital", location="Meaux, France")
    J.merge_into_queue([loin], dry=False)
    assert [o["entreprise"] for o in json.loads(file_de_fusion.read_text(encoding="utf-8"))] == [
        "Hôpital"
    ]


def _offre(entreprise, zone):
    return {
        "entreprise": entreprise,
        "poste": "Infirmier",
        "fit": 7,
        "statut": "Scan 2026-12-08",
        "zone": zone,
        "url": f"https://example.org/{entreprise}",
    }


def test_la_liste_cache_les_offres_d_ailleurs_deja_dans_la_file(secteurs):
    file = [_offre("CHU", "prioritaire"), _offre("Hôpital", "ailleurs")]
    secteurs()
    assert offres(file, {})["total"] == 2
    secteurs(prio=["reunion"])
    assert [l["entreprise"] for l in offres(file, {})["lignes"]] == ["CHU"]
    # Nothing is deleted: all the offers still show under « toutes ».
    assert offres(file, {}, statut="toutes")["total"] == 2
