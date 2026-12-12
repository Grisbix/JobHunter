"""collect_policy: robots.txt and the refusal wait, set by the profile.

Defaults keep the historical rules (robots.txt binding, 30 days); a profile can make
robots.txt advisory and shorten the wait. A typo or a silly number never relaxes.
"""

import datetime
import json
import types

import pytest

from jobhunter import collect_policy as cp
from jobhunter import inventory as inv
from jobhunter import network, profile
from jobhunter.programs import add_vie as V
from jobhunter.programs import scrape_jobs as sj


@pytest.fixture
def collecte(monkeypatch):
    """Sets the profile's `collecte` section for one test."""

    def poser(section):
        monkeypatch.setattr(profile, "charger", lambda: {"collecte": section})

    return poser


@pytest.mark.parametrize(
    "section, attendu",
    [
        ({}, False),
        ({"robots_txt": "respecter"}, False),
        ({"robots_txt": "indication"}, True),
        ({"robots_txt": " Indication "}, True),
        ({"robots_txt": "indicatoin"}, False),  # a typo never relaxes
        ({"robots_txt": True}, False),
    ],
)
def test_robots_indicatif(section, attendu):
    assert cp.robots_indicatif(section) is attendu


@pytest.mark.parametrize(
    "valeur, attendu",
    [(None, 30), (7, 7), (7.9, 7), (0, 1), (-5, 1), (10_000, 365), ("7", 30), (True, 30)],
)
def test_attente_refus_jours(valeur, attendu):
    section = {} if valeur is None else {"attente_refus_jours": valeur}
    assert cp.attente_refus_jours(section) == attendu


def test_sans_profil_les_defauts(monkeypatch):
    def absent():
        raise profile.ProfilAbsent("pas de profil")

    monkeypatch.setattr(profile, "charger", absent)
    assert not cp.robots_indicatif()
    assert cp.attente_refus_jours() == 30


def test_section_qui_n_est_pas_un_dict(monkeypatch):
    monkeypatch.setattr(profile, "charger", lambda: {"collecte": ["x"]})
    assert not cp.robots_indicatif()
    assert cp.attente_refus_jours() == 30


def test_robots_indication_autorise_sans_lire_robots(monkeypatch, collecte):
    monkeypatch.setattr(sj, "_ROBOTS_CACHE", {})
    appels = []

    def get_borne(envoi, url, **kw):
        appels.append(url)
        return types.SimpleNamespace(status_code=200, content=b"User-agent: *\nDisallow: /\n")

    monkeypatch.setattr(network, "get_borne", get_borne)
    collecte({"robots_txt": "indication"})
    assert sj.robots_autorise("https://x.com/jobs/1")
    assert appels == []
    collecte({"robots_txt": "respecter"})
    assert not sj.robots_autorise("https://x.com/jobs/1")
    assert appels == ["https://x.com/robots.txt"]


def _journal_refus():
    return [{"le": "2026-10-15T07:00:00", "sources": {"apec": {"verdict": "refusé"}}}]


def test_inventaire_suit_l_attente_du_profil(collecte):
    collecte({"attente_refus_jours": 7})
    (e,) = [
        x
        for x in inv.etat_sources(_journal_refus(), lambda f: True, datetime.date(2026, 10, 19))
        if x.source == "apec"
    ]
    assert e.etat == "refusé — pas avant le 22/10"
    assert e.bloque
    (e,) = [
        x
        for x in inv.etat_sources(_journal_refus(), lambda f: True, datetime.date(2026, 10, 22))
        if x.source == "apec"
    ]
    assert not e.bloque


def test_vie_refus_suit_l_attente_du_profil(tmp_path, monkeypatch, collecte):
    monkeypatch.setattr(V, "HERE", tmp_path)
    (tmp_path / V.REFUS).write_text(json.dumps({"jour": "2026-12-01"}), encoding="utf-8")
    collecte({"attente_refus_jours": 7})
    assert V._refus_recent(datetime.date(2026, 12, 7)) == "2026-12-01"
    assert V._refus_recent(datetime.date(2026, 12, 8)) is None
    collecte({})
    assert V._refus_recent(datetime.date(2026, 12, 8)) == "2026-12-01"
