"""The place picker of the first launch (3.91): country → region → department → commune.

Before it, the form ticked Île-de-France by default and offered a flat list of
sectors chosen for one user. Now: any French region, department or commune, searched
or browsed, and nothing chosen means the whole country.
"""

import json

import pytest

from jobhunter import lazy, welcome
from jobhunter import search_settings as R
from jobhunter.programs import first_launch as fl
from jobhunter.scoring import zones
from jobhunter.web import onboarding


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


# --- the data: INSEE's tree, shipped in the package ---------------------------------


def test_arbre_de_la_france():
    arbre = R.arbre_france()
    assert len(arbre) == 18  # 13 mainland regions + 5 overseas
    assert [r["outre_mer"] for r in arbre] == [False] * 13 + [True] * 5
    na = next(r for r in arbre if r["entree"] == "nouvelle-aquitaine")
    gironde = next(d for d in na["departements"] if d["libelle"] == "Gironde (33)")
    assert gironde["entree"]["departements"] == ["33"]
    corse = next(r for r in arbre if r["entree"] == "corse")
    assert [d["entree"]["departements"] for d in corse["departements"]] == [["2a"], ["2b"]]


def test_departement_de_commune():
    assert zones.departement_de_commune("Mérignac, Nouvelle-Aquitaine, France") == "33"
    assert zones.departement_de_commune("St-Herblain") == "44"
    assert zones.departement_de_commune("Ajaccio") == "2a"
    # Several large communes of that name: no guess.
    assert zones.departement_de_commune("Saint-Denis") is None
    assert zones.departement_de_commune("Nulle part") is None


def test_un_departement_choisi_classe_ses_communes(secteurs):
    secteurs([R.lieu_departement("33", "Gironde")], [R.lieu_departement("86", "Vienne")])
    assert zones.zone_lieu("Mérignac") == zones.PRIORITAIRE  # no number, no name
    assert zones.zone_lieu("Bordeaux (33)") == zones.PRIORITAIRE
    assert zones.zone_lieu("Poitiers") == zones.SECONDAIRE
    assert zones.zone_lieu("Lyon") == zones.AILLEURS
    # « Vienne » is a department name, not a word of the sector: Vienne (38) is not in it.
    assert zones.zone_lieu("Vienne, Isère") == zones.AILLEURS


def test_une_commune_choisie_seule(secteurs):
    secteurs([R.lieu_commune("Mérignac", "33")])
    assert zones.zone_lieu("Mérignac, Gironde") == zones.PRIORITAIRE
    assert zones.zone_lieu("Bordeaux") == zones.AILLEURS


# --- the entries -------------------------------------------------------------------


def test_entrees_de_lieu():
    dep = R.lieu_departement("2A", "Corse-du-Sud")
    assert dep == {
        "cle": "dep-2a",
        "libelle": "Corse-du-Sud (2A)",
        "lieux": [],
        "departements": ["2a"],
    }
    assert R.genre_lieu(dep) == "departement"
    commune = R.lieu_commune("Mérignac", "33")
    assert commune["cle"] == "commune-merignac-33" and commune["libelle"] == "Mérignac (33)"
    assert R.genre_lieu(commune) == "commune"
    # From the page: a catalogue key, or a place checked field by field.
    assert R.entree_lieu("IDF") == "idf"
    assert R.entree_lieu(
        {"cle": "dep-33", "libelle": "Gironde (33)", "departements": ["33", "x"]}
    ) == {
        "cle": "dep-33",
        "libelle": "Gironde (33)",
        "lieux": [],
        "departements": ["33"],
    }
    assert R.entree_lieu(42) is None and R.entree_lieu({"libelle": ""}) is None


def test_recherche_par_numero_et_par_nom():
    assert R.chercher_lieux("33") == [(R.lieu_departement("33", "Gironde"), "Gironde (33)")]
    assert R.chercher_lieux("gironde")[0][1] == "Gironde (33)"
    # Paris is a department and a commune: one line, after Île-de-France.
    paris = [lib for _e, lib in R.chercher_lieux("paris")]
    assert paris[:2] == ["Île-de-France (comprend Paris)", "Paris (75)"]
    assert paris.count("Paris (75)") == 1
    # The catalogue names La Réunion: no free « Réunion ».
    assert "Réunion (ville ou pays)" not in [lib for _e, lib in R.chercher_lieux("réunion")]


# --- from the form to the profile ---------------------------------------------------


def test_zones_du_formulaire():
    gironde = R.lieu_departement("33", "Gironde")
    texte = json.dumps(
        {"prioritaires": [gironde, "idf", gironde, "Genève"], "secondaires": ["IDF", "bretagne"]}
    )
    prio, sec = fl.zones_du_formulaire(texte, "fr")
    assert prio[:2] == [gironde, "idf"] and len(prio) == 3
    assert R.libelle_lieu(prio[2]) == "Genève"
    assert sec == ["bretagne"]  # idf already priority
    assert fl.zones_du_formulaire('{"prioritaires": []}') == ([], [])
    with pytest.raises(SystemExit):
        fl.zones_du_formulaire("[]")
    with pytest.raises(SystemExit):
        fl.zones_du_formulaire("pas du json")


def test_arguments_du_formulaire():
    gironde = R.lieu_departement("33", "Gironde")
    args = welcome.arguments_profil(
        "cv.pdf", {"zones": {"prioritaires": [gironde], "secondaires": []}}
    )
    i = args.index("--zones-json")
    assert json.loads(args[i + 1]) == {"prioritaires": [gironde], "secondaires": []}
    assert "--prioritaires" not in args
    # Without the picker (a script of before 3.91): the old arguments.
    ancien = welcome.arguments_profil("cv.pdf", {"prioritaires": ["idf"], "villes": "Lyon"})
    assert ancien[ancien.index("--prioritaires") + 1] == "idf,Lyon"


def test_lieux_proposes_depuis_le_cv():
    vide = onboarding.lieux_proposes({"pays": "fr"})
    # Never Île-de-France by default.
    assert (vide["prioritaires"], vide["source"]) == ([], "")
    poitiers = onboarding.lieux_proposes({"pays": "fr", "ville": "Poitiers"})["prioritaires"]
    assert [(v["libelle"], v["genre"]) for v in poitiers] == [("Vienne (86)", "departement")]
    bordeaux = onboarding.lieux_proposes({"pays": "fr", "prioritaires": ["Mérignac"]})[
        "prioritaires"
    ]
    assert bordeaux[0]["entree"] == "bordeaux"
    columbus = onboarding.lieux_proposes({"pays": "us", "ville": "Columbus"})
    assert columbus["prioritaires"] == []


# --- what the CV says: « Mobilité : … » ---------------------------------------------


@pytest.mark.parametrize(
    ("ligne", "lieux", "pays", "monde"),
    [
        (
            "Mobilité : Île-de-France, Lyon et Bordeaux",
            ["Île-de-France", "Lyon", "Bordeaux"],
            [],
            False,
        ),
        (
            "Mobilité géographique : Gironde (33) / Landes",
            ["Gironde (33)", "Landes (40)"],
            [],
            False,
        ),
        ("Zone de recherche : Nantes - Rennes", ["Nantes", "Rennes"], [], False),
        ("Mobilité : Région Bretagne", ["Bretagne"], [], False),
        ("Mobilité: Mérignac ou Pessac", ["Mérignac (33)", "Pessac (33)"], [], False),
        ("MOBILITÉ\nToute la France, Suisse", [], ["Suisse"], False),
        ("Open to relocation: Switzerland, Germany", [], ["Switzerland", "Germany"], False),
        ("Mobilité : internationale", [], [], True),
        ("Mobilité nationale (permis B)", [], [], False),
    ],
)
def test_mobilite_lue_sur_le_cv(ligne, lieux, pays, monde):
    z = fl.zones_du_cv(f"Ada Martin\n{ligne}\nExpérience")
    assert [R.libelle_lieu(e) for e in z["lieux"]] == lieux
    assert (z["pays"], z["monde"]) == (pays, monde)
    assert z["ligne"].startswith(ligne.split("\n")[0])


def test_sans_ligne_de_mobilite_rien_n_est_lu():
    for texte in ("Permis B, véhiculé", "Mobilité professionnelle et agilité", "Lyon, le 3 mars"):
        assert fl.zones_du_cv(f"Ada Martin\n{texte}") == {
            "lieux": [],
            "pays": [],
            "monde": False,
            "ligne": "",
        }


def test_la_mobilite_du_cv_passe_avant_la_ville():
    mob = fl.zones_du_cv("Mobilité : Gironde, Suisse")
    d = onboarding.lieux_proposes({"pays": "fr", "ville": "Poitiers", "mobilite": mob})
    assert [(v["libelle"], v["region"], v["departement"]) for v in d["prioritaires"]] == [
        ("Gironde (33)", "nouvelle-aquitaine", "33")
    ]
    assert (d["pays"], d["source"]) == (["Suisse"], "mobilite")
    assert d["ligne"] == "Mobilité : Gironde, Suisse"


def test_lieu_exact():
    assert R.lieu_exact("Île-de-France") == "idf" and R.lieu_exact("Lyon") == "lyon"
    assert R.lieu_exact("33") == R.lieu_exact("Gironde (33)") == R.lieu_departement("33", "Gironde")
    assert R.lieu_exact("Mérignac (16)") == R.lieu_commune("Mérignac", "16")
    assert R.lieu_exact("Saint-Denis") is None  # several, none dominant
    assert R.lieu_exact("Suisse", communes=False) is None and R.code_pays("Suisse") == "ch"
    assert R.code_pays("France") == ""


def test_position_dans_l_arbre():
    assert R.position_lieu("idf") == {"region": "idf", "departement": ""}
    assert R.position_lieu("bordeaux") == {"region": "nouvelle-aquitaine", "departement": "33"}
    assert R.position_lieu(R.lieu_commune("Brest", "29")) == {
        "region": "bretagne",
        "departement": "29",
    }
    assert R.position_lieu("montagne") == {"region": "", "departement": ""}
    ids = {r["id"] for r in R.arbre_france()}
    assert {"idf", "bretagne", "reunion"} <= ids


def test_recherche_d_un_pays_ou_d_une_ville_a_l_etranger():
    suisse = R.chercher_lieux("Suisse")
    assert suisse[0][1] == "Suisse (pays)" and R.genre_lieu(suisse[0][0]) == "pays"
    assert "Suisse (57)" in [lib for _e, lib in suisse]  # the commune of Moselle, after
    assert R.chercher_lieux("Montréal")[0][1] == "Montréal (Canada)"
    londres = R.vue_lieu(*R.chercher_lieux("London")[0])
    assert (londres["pays_nom"], londres["region"]) == ("Royaume-Uni", "")
    assert R.vue_lieu("bordeaux")["pays_nom"] == ""
