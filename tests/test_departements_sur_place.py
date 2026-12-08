"""Every chosen department is searched on the spot, not only overseas (3.92).

A national page shows 20 offers of tens of thousands: on 2026-12-08, HelloWork's
« infirmier » page had none in the Creuse or the Lozère, their own pages 25 and 16;
EURES read 50 postings for all of Europe, its search on the Limousin region found
47 in the Creuse. No network.
"""

import datetime
import json

import pytest
from conftest import Reponse

from jobhunter import lazy
from jobhunter import sources as J
from jobhunter.scoring import zones as Z
from jobhunter.sources import eures as E
from jobhunter.sources import hellowork as H

BASE = "https://www.hellowork.com"


@pytest.fixture
def secteurs():
    def poser(prio=(), sec=()):
        lazy.oublier()
        Z.PAYS_MAISON = "fr"
        Z.SECTEURS_PRIORITAIRES = [Z._secteur(x) for x in prio]
        Z.SECTEURS_SECONDAIRES = [Z._secteur(x) for x in sec]

    yield poser
    for nom in ("PAYS_MAISON", "SECTEURS_PRIORITAIRES", "SECTEURS_SECONDAIRES"):
        vars(Z).pop(nom, None)
    lazy.oublier()


# ── zones ──────────────────────────────────────────────────────────────────
def test_departements_vises_du_profil(secteurs):
    creuse = {"cle": "dep-23", "libelle": "Creuse", "departements": ["23"]}
    pessac = {"cle": "commune-pessac-33", "libelle": "Pessac (33)", "lieux": ["pessac"]}
    secteurs(prio=[creuse, "corse"], sec=[pessac, "reunion"])
    # Capitals, priority first, the old Corsican « 20 » dropped, a commune by its department.
    assert Z.departements_vises() == ["23", "2A", "2B", "33", "974"]
    secteurs()
    assert Z.departements_vises() == []


# ── HelloWork ──────────────────────────────────────────────────────────────
def test_pages_sur_place(monkeypatch):
    monkeypatch.setattr(Z, "departements_vises", lambda: ["23", "21", "2B", "974"])
    assert H.pages_sur_place("infirmier") == [
        f"{BASE}/fr-fr/emploi/metier_infirmier-departement_creuse-23.html",
        f"{BASE}/fr-fr/emploi/metier_infirmier-departement_cote-d-or-21.html",
        f"{BASE}/fr-fr/emploi/metier_infirmier-ville_bastia-20600.html",
        f"{BASE}/fr-fr/emploi/metier_infirmier-ville_saint-denis-97400.html",
        f"{BASE}/fr-fr/emploi/metier_infirmier-ville_saint-pierre-97410.html",
    ]
    monkeypatch.setattr(Z, "departements_vises", list)
    assert H.pages_sur_place("infirmier") == []


def test_hellowork_lit_les_departements_a_tour_de_role(monkeypatch, tmp_path):
    (tmp_path / H.METIERS_FICHIER).write_text(
        json.dumps({"le": datetime.date.today().isoformat(), "metiers": ["infirmier"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(J, "HERE", tmp_path)
    monkeypatch.setattr(J, "QUEUE", tmp_path / "apply_queue.json")
    monkeypatch.setattr(J, "KEYWORDS", ["infirmier"])
    monkeypatch.setattr(J, "contrats_exclus", lambda: {"Stage"})
    monkeypatch.setattr(H, "HELLOWORK_PAUSE", 0)
    monkeypatch.setattr(H, "HELLOWORK_PAGES_OUTRE_MER", 4)
    monkeypatch.setattr(Z, "departements_vises", lambda: ["33", "23"])
    n = iter(range(100, 10_000))

    def envoi(_client, url, **_kw):
        if url.endswith("metier_infirmier.html"):
            return Reponse("")  # the national page: nothing new
        if "departement_gironde" in url:  # a large department: new cards on every page
            i = next(n)
            return Reponse(f'<a href="/fr-fr/emplois/{i}.html" title="Infirmier H/F - X">')
        if "departement_creuse" in url and "?p=" not in url:
            return Reponse('<a href="/fr-fr/emplois/1.html" title="Infirmier H/F - X">')
        return Reponse("", 404)

    lues: list[str] = []

    def suivre(client, url, **kw):
        lues.append(url)
        return envoi(client, url, **kw)

    monkeypatch.setattr(J, "_get_borne", suivre)
    H.scan_hellowork(limite=0)
    locales = [u.split("departement_")[1] for u in lues if "departement_" in u]
    # Page 1 of each, then the Gironde goes on alone; the Creuse stopped (nothing new).
    assert locales == [
        "gironde-33.html",
        "creuse-23.html",
        "gironde-33.html?p=2",
        "creuse-23.html?p=2",
    ]


# ── EURES ──────────────────────────────────────────────────────────────────
def test_la_table_nuts_couvre_tous_les_departements():
    codes = {str(c).upper() for c, *_ in Z.geo_fr()["departements"]}
    assert set(E._NUTS_DEPARTEMENTS) == codes
    assert len(set(E._NUTS_DEPARTEMENTS.values())) == len(codes)


@pytest.mark.parametrize(
    ("loc", "attendu"),
    [
        ({"FR": ["FRI22"]}, "Creuse, Nouvelle-Aquitaine, France"),
        ({"FR": ["FRJ14"]}, "Lozère, Occitanie, France"),
        ({"FR": ["FRI2"]}, "Nouvelle-Aquitaine, France"),
        ({"FR": ["FRY40"]}, "La Réunion, France"),
    ],
)
def test_lieu_eures_nomme_le_departement(loc, attendu):
    assert E._lieu_eures(loc) == attendu


def test_le_departement_lu_par_eures_est_la_zone(secteurs):
    secteurs(prio=[{"cle": "dep-23", "libelle": "Creuse", "departements": ["23"]}])
    assert Z.zone_lieu(E._lieu_eures({"FR": ["FRI22"]})) == Z.PRIORITAIRE
    assert Z.zone_lieu(E._lieu_eures({"FR": ["FRI12"]})) == Z.AILLEURS


def test_recherches_sur_place(monkeypatch):
    monkeypatch.setattr(Z, "departements_vises", lambda: ["23", "87", "974", "2A", "2B"])
    assert E.recherches_sur_place() == [
        ("fri2", frozenset({"FRI22", "FRI23"})),
        ("fry4", None),
        ("frm0", None),  # both Corsican departments: the whole region
    ]


def test_eures_garde_seulement_le_departement(monkeypatch):
    corps: list[dict] = []

    def post(_client, _url, json=None, **_kw):  # noqa: A002 — httpx's own name
        corps.append(json)
        if not json["locationCodes"]:
            return Reponse({"jvs": []})
        jvs = [
            {"id": "a", "title": "Infirmier H/F", "locationMap": {"FR": ["FRI22"]}},
            {"id": "b", "title": "Infirmier H/F", "locationMap": {"FR": ["FRI21"]}},
        ]
        return Reponse({"jvs": jvs})

    monkeypatch.setattr(J, "_post_borne", post)
    monkeypatch.setattr(
        E, "_eures_offre", lambda j, *_a: {"location": E._lieu_eures(j["locationMap"])}
    )
    monkeypatch.setattr(E, "EURES_DELAI", 0)
    monkeypatch.setattr(Z, "departements_vises", lambda: ["23"])
    offres = E.scan_eures(mots=["infirmier"])
    assert [c["locationCodes"] for c in corps] == [[], ["fri2"]]
    assert [o["location"] for o in offres] == ["Creuse, Nouvelle-Aquitaine, France"]
