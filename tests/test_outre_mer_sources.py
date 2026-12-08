"""Overseas departments: EURES and HelloWork search inside them (2026-12-08).

Four test profiles in La Réunion (nurse, care assistant, site manager, shop
assistant) got about 100 offers each from a real collection, none in La
Réunion: every source searched France as a whole. EURES has 255 nursing offers
there, HelloWork serves them on its Saint-Denis 97400 page. No network.
"""

import datetime
import json

import pytest
from conftest import Reponse

from jobhunter import sources as J
from jobhunter.scoring import zones as Z
from jobhunter.sources import eures as E
from jobhunter.sources import hellowork as H

BASE = "https://www.hellowork.com"


# ── EURES ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("loc", "attendu"),
    [
        ({"FR": ["FRY40"]}, "La Réunion, France"),
        ({"FR": ["FRY10"]}, "Guadeloupe, France"),
        ({"FR": ["FRH03"]}, "Bretagne, France"),
        ({"FR": ["FR101"]}, "Île-de-France, France"),
        ({"FR": []}, "France"),
        ({"AT": ["AT312"]}, "Austria"),
        ({}, ""),
    ],
)
def test_lieu_eures_lit_la_region_francaise(loc, attendu):
    assert E._lieu_eures(loc) == attendu


def test_la_reunion_lue_par_eures_est_la_zone_prioritaire(monkeypatch):
    monkeypatch.setattr(Z, "SECTEURS_PRIORITAIRES", [Z._secteur("reunion")], raising=False)
    assert Z.zone_lieu(E._lieu_eures({"FR": ["FRY40"]})) == Z.PRIORITAIRE


def _eures(monkeypatch, deps):
    corps: list[dict] = []

    def post(_client, _url, json=None, **_kw):  # noqa: A002 — httpx's own name
        corps.append(json)
        return Reponse({"jvs": []})

    monkeypatch.setattr(J, "_post_borne", post)
    monkeypatch.setattr(E, "EURES_DELAI", 0)
    monkeypatch.setattr(Z, "departements_outre_mer", lambda: deps)
    E.scan_eures(mots=["infirmier", "soins"])
    return [(c["keywords"][0]["keyword"], c["locationCodes"]) for c in corps]


def test_eures_cherche_aussi_dans_le_departement_d_outre_mer(monkeypatch):
    assert _eures(monkeypatch, ["974"]) == [
        ("infirmier", []),
        ("soins", []),
        ("infirmier", ["fry4"]),
        ("soins", ["fry4"]),
    ]


def test_eures_sans_outre_mer_ne_change_rien(monkeypatch):
    assert _eures(monkeypatch, []) == [("infirmier", []), ("soins", [])]


# ── HelloWork ──────────────────────────────────────────────────────────────
def _carte(ident, titre):
    return (
        f'<a data-turbo="false" href="/fr-fr/emplois/{ident}.html" '
        f'title="{titre}" class="no-underline" data-cy="offerTitle">'
    )


def _offre(ville):
    jp = {
        "@type": "JobPosting",
        "title": "Analyste ISR H/F",
        "description": "<p>" + "Analyse ESG des émetteurs. " * 8 + "</p>",
        "datePosted": "2026-12-08T03:30:09Z",
        "hiringOrganization": {"@type": "Organization", "name": "Acme"},
        "jobLocation": {"address": {"addressLocality": ville, "addressCountry": "FR"}},
    }
    return f'<script type="application/ld&#x2B;json">\n {json.dumps(jp)}\n</script>'


def test_pages_outre_mer_du_profil(monkeypatch):
    monkeypatch.setattr(Z, "departements_outre_mer", lambda: ["974"])
    assert H.pages_outre_mer("infirmier") == [
        f"{BASE}/fr-fr/emploi/metier_infirmier-ville_saint-denis-97400.html",
        f"{BASE}/fr-fr/emploi/metier_infirmier-ville_saint-pierre-97410.html",
    ]
    monkeypatch.setattr(Z, "departements_outre_mer", list)
    assert H.pages_outre_mer("infirmier") == []


def test_hellowork_lit_l_outre_mer_d_abord(monkeypatch, tmp_path):
    (tmp_path / H.METIERS_FICHIER).write_text(
        json.dumps({"le": datetime.date.today().isoformat(), "metiers": ["analyste-isr"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(J, "HERE", tmp_path)
    monkeypatch.setattr(J, "QUEUE", tmp_path / "apply_queue.json")
    monkeypatch.setattr(J, "KEYWORDS", ["analyste isr"])
    monkeypatch.setattr(J, "contrats_exclus", lambda: {"Stage", "Alternance"})
    monkeypatch.setattr(H, "HELLOWORK_PAUSE", 0)
    monkeypatch.setattr(Z, "departements_outre_mer", lambda: ["974"])
    routes = {
        # The job's page: a mainland offer, and a link to a mainland city.
        "emploi/metier_analyste-isr.html": Reponse(
            _carte(1, "Analyste ISR H/F - Paris")
            + '<a href="/fr-fr/emploi/metier_analyste-isr-ville_paris-75000.html">P</a>'
        ),
        "ville_saint-denis-97400": Reponse(_carte(2, "Analyste ISR H/F - Réunion")),
        "ville_paris": Reponse(""),
        "emplois/1.": Reponse(_offre("Paris")),
        "emplois/2.": Reponse(_offre("Saint-Denis 97400")),
    }
    appels: list[str] = []

    def envoi(_client, url, **_kw):
        appels.append(url)
        return next((r for m, r in routes.items() if m in url), Reponse("", 404))

    monkeypatch.setattr(J, "_get_borne", envoi)
    offres = H.scan_hellowork(limite=1)
    listes = [u for u in appels if "/emploi/" in u]
    assert listes[1] == f"{BASE}/fr-fr/emploi/metier_analyste-isr-ville_saint-denis-97400.html"
    # One posting read this pass: the overseas one, though found second.
    assert [o["location"] for o in offres] == ["Saint-Denis 97400 FR"]


def test_le_code_postal_departage_les_villes_homonymes():
    from jobhunter.sources.efc import _efc_lieu

    jp = {
        "jobLocation": {
            "address": {
                "addressLocality": "Saint-Pierre",
                "postalCode": "97410",
                "addressRegion": "Outre Mer",
                "addressCountry": "FR",
            }
        }
    }
    assert _efc_lieu(jp) == "Saint-Pierre 97410 Outre Mer FR"


def test_a_fit_egal_la_zone_prioritaire_est_equipee_d_abord():
    from jobhunter.programs import generate_docs as G

    offres = [
        {"poste": "Meaux", "fit": 10, "fit_fin": 10.4, "zone": "ailleurs"},
        {"poste": "Réunion", "fit": 10, "fit_fin": 10.0, "zone": "prioritaire"},
        {"poste": "Réunion fit 9", "fit": 9, "fit_fin": 9.9, "zone": "prioritaire"},
        {"poste": "France", "fit": 10, "fit_fin": 10.0, "zone": "inconnu"},
    ]
    assert [o["poste"] for o in sorted(offres, key=G.ordre)] == [
        "Réunion",
        "France",
        "Meaux",
        "Réunion fit 9",
    ]
