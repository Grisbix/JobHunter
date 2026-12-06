"""A profile that searches overseas (La Réunion): its offers are in its zone, end to end.

Measured on 2026-12-06 for someone searching in La Réunion: « Saint-Denis, La Réunion »
was « ailleurs » whatever the profile said, the zone could not be chosen, a CV from
Saint-Denis proposed no zone, WTJ's « RE » was abroad, France Travail searched all
France only, and a profile searching France only refused « Saint-Denis, Réunion » at
the merge.
"""

from types import SimpleNamespace

import pytest

from jobhunter import lazy
from jobhunter.programs import first_launch as fl
from jobhunter.scoring import zones
from jobhunter.sources import common as C
from jobhunter.sources import francetravail as FT
from jobhunter.sources import linkedin as L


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


REUNION = [
    "Saint-Denis, La Réunion",
    "Saint-Denis, Réunion",  # LinkedIn
    "974 - ST DENIS",  # France Travail
    "Saint-Denis, 974, RE · France",  # WTJ
    "Saint-Paul - 974",  # APEC
    "saint denis 97400",  # HelloWork
    "Le Tampon",
]


@pytest.mark.parametrize("lieu", REUNION)
def test_la_reunion_visee_est_prioritaire(secteurs, lieu):
    secteurs(prio=["reunion"])
    assert zones.zone_lieu(lieu) == zones.PRIORITAIRE


@pytest.mark.parametrize("lieu", REUNION[:-1])
def test_la_reunion_non_visee_reste_ailleurs(secteurs, lieu):
    secteurs(prio=["idf"])
    assert zones.zone_lieu(lieu) == zones.AILLEURS


def test_un_lieu_tape_la_reunion_suffit(secteurs):
    secteurs(prio=[{"libelle": "La Réunion", "lieux": ["La Réunion"]}])
    assert zones.zone_lieu("Saint-Denis, La Réunion") == zones.PRIORITAIRE
    assert zones.zone_lieu("Pointe-à-Pitre, Guadeloupe") == zones.AILLEURS


def test_saint_denis_du_93_n_est_pas_la_reunion(secteurs):
    secteurs(prio=["reunion"])
    for lieu in ("Saint-Denis", "93200 Saint-Denis", "Saint-Denis - 93"):
        assert zones.zone_lieu(lieu) == zones.AILLEURS
    secteurs(prio=["idf"])
    for lieu in ("Saint-Denis", "93200 Saint-Denis", "Saint-Denis - 93"):
        assert zones.zone_lieu(lieu) == zones.PRIORITAIRE
    # Its number decides before its town name: it went to Île-de-France.
    assert zones.zone_lieu("97400 Saint-Denis") == zones.AILLEURS


def test_le_departement_de_france_travail_est_lu(secteurs):
    secteurs(prio=["lyon"])
    assert zones.zone_lieu("69 - BRON") == zones.PRIORITAIRE
    assert zones.zone_lieu("75 - PARIS 08") == zones.AILLEURS
    assert zones.zone_lieu("98000 Monaco") == zones.INTERNATIONAL


def test_departements_outre_mer_du_profil(secteurs):
    secteurs(prio=["reunion", "idf"], sec=["guadeloupe"])
    assert zones.departements_outre_mer() == ["974", "971"]
    secteurs(prio=["idf"])
    assert zones.departements_outre_mer() == []


def test_le_secteur_se_choisit_dans_l_application():
    assert zones.CATALOGUE["reunion"]["libelle"] == "La Réunion"
    assert zones.genre_secteur("reunion") == "region"


@pytest.mark.parametrize(
    ("entete", "ville", "secteur"),
    [
        ("Saint-Denis, La Réunion", "Saint-Denis", "reunion"),
        ("97400 Saint-Denis", "Saint-Denis", "reunion"),
        ("Le Tampon (974)", "Le Tampon", "reunion"),
        ("12 rue des Lilas, 97200 Fort-de-France", "Fort-de-France", "martinique"),
        ("Pointe-à-Pitre, Guadeloupe", "Pointe-à-Pitre", "guadeloupe"),
    ],
)
def test_un_cv_d_outre_mer_propose_son_departement(entete, ville, secteur):
    cv = (
        f"Marie HOARAU\nmarie.hoarau@example.com · 0692 12 34 56\n{entete}\nComptable\n\n"
        "Expérience\nComptable chez Exemple SARL, 2021-2025\nAnimation des réunions d'équipe.\n"
    )
    ident = fl.identite_du_cv(cv)
    assert (ident["ville"], ident["pays"], ident["telephone"]) == (ville, "fr", "0692 12 34 56")
    assert fl.propositions(cv)["prioritaires"] == [secteur]


def test_un_cv_de_saint_denis_93_ne_part_pas_outre_mer():
    cv = "Marie HOARAU\nmarie@example.com\n93200 Saint-Denis\nComptable\nRéunions clients.\n"
    assert fl.outre_mer_du_cv(cv.splitlines()) == ("", "")


def test_la_fusion_france_seule_garde_l_outre_mer(monkeypatch):
    monkeypatch.setattr(C, "MONDE", False)
    assert C.en_france("Saint-Denis, Réunion")
    assert C.en_france("Pointe-à-Pitre, Guadeloupe")
    assert not C.en_france("Georgetown, Guyana")


def test_france_travail_cherche_aussi_dans_le_departement(secteurs, monkeypatch):
    secteurs(prio=["reunion"])
    monkeypatch.setattr(FT, "_ft_token", lambda: "jeton")
    monkeypatch.setattr(C, "KEYWORDS", ["comptable"])
    monkeypatch.setattr(C, "contrats_exclus", lambda: set())
    monkeypatch.setattr(FT._quota, "reserver", lambda _nom: True)
    monkeypatch.setattr(FT.time, "sleep", lambda _s: None)
    demandes = []

    def faux(_httpx, url, **kw):
        demandes.append(kw["params"])
        return SimpleNamespace(status_code=204, json=lambda: {})

    monkeypatch.setattr(C, "_get_borne", faux)
    FT.fetch_france_travail(par_mot=10)
    assert [d.get("departement") for d in demandes] == [None, "974"]


def test_linkedin_cherche_la_reunion_en_premier(secteurs, monkeypatch, tmp_path):
    secteurs(prio=["reunion"])
    monkeypatch.setattr(C, "MONDE", False)
    monkeypatch.setattr(C, "KEYWORDS", ["comptable"])
    monkeypatch.setattr(L, "_fichier", lambda: tmp_path / L.CURSEUR)
    lieux = []
    monkeypatch.setattr(
        L, "linkedin_guest_search", lambda kw, pages, lieu, **k: lieux.append(lieu) or []
    )
    L.scan_linkedin()
    assert lieux[0] == "Réunion" and "France" in lieux


@pytest.mark.parametrize(
    "lieu",
    [
        "Quintana Roo, Benito Juárez, 77500",  # Workday: state first; 77 is not Seine-et-Marne
        "Yucatán, Mérida, 97115",  # nor 971 Guadeloupe
        "Puebla",
        "CDMX",
        "Monterrey, Nuevo León, Mexico",
    ],
)
def test_un_etat_mexicain_est_au_mexique(secteurs, lieu):
    secteurs(prio=["idf", "guadeloupe"])
    assert zones.zone_lieu(lieu) == zones.INTERNATIONAL
    assert zones.pays_lieu(lieu) == "Mexique"


def test_les_lieux_francais_ne_sont_pas_des_etats_mexicains(secteurs):
    secteurs(prio=["idf"])
    for lieu in ("Paris", "77500 Chelles", "Pointe-à-Pitre, Guadeloupe", "Mérida"):
        assert zones._etat_segment(lieu) == ""
    assert zones.zone_lieu("77500 Chelles") == zones.PRIORITAIRE


# --- 3.90: a French place needs a French clue ---


@pytest.mark.parametrize(
    "lieu",
    [
        "Danmark",
        "Auckland",
        "Lombardia",
        "Selangor",
        "Mogadiscio, Somalia",
        "Tel Aviv-Yafo, Tel Aviv District",
        "Braunschweig, Niedersachsen",
        "Home Based",
    ],
)
def test_un_lieu_sans_indice_francais_n_est_plus_en_france(lieu):
    assert zones.zone_france(lieu) in (zones.INCONNU, zones.INTERNATIONAL)
    assert zones.pays_lieu(lieu) != "France"


@pytest.mark.parametrize(
    "lieu",
    [
        "Puteaux",
        "Saint-Herblain",
        "St-Herblain",
        "LA CHAPELLE ST LUC",
        "Lamballe",  # merged into Lamballe-Armor in 2019
        "Annecy Le Vieux",
        "Niort, Nouvelle-Aquitaine",
        "Le Relecq-Kerhuon, Brittany",
        "Néosoft Orléans",
        "Rhône (69)",
        "Nanterre - Respiratory therapy - VA",
        "La Défense",
    ],
)
def test_une_commune_francaise_reste_en_france(lieu):
    assert zones.zone_france(lieu) not in (zones.INCONNU, zones.INTERNATIONAL)
    assert zones.pays_lieu(lieu) == "France"


def test_la_liste_des_lieux_francais_est_dans_le_paquet():
    noms = zones._charger_lieux_fr()
    assert len(noms) > 30_000
    assert {"paris", "courbevoie", "saint herblain", "nouvelle aquitaine"} <= noms
    assert not {"auckland", "danmark", "arlington", "us"} & noms


def test_liste_absente_garde_l_ancien_defaut(monkeypatch):
    monkeypatch.setattr(zones, "_LIEUX_FR", frozenset(), raising=False)
    assert zones.lieu_francais("Danmark") is None
