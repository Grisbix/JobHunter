"""The search for seasonal work: its switch, its two sources, the season and the housing read.

The wordings are those of real postings (EURES, Alps and Riviera, 2026-12-22).
"""

import json
from types import SimpleNamespace

import pytest

from jobhunter import profile, root
from jobhunter.scoring import season
from jobhunter.scoring import zones as Z
from jobhunter.sources import common, eures, francetravail, seasonal
from jobhunter.web.api import Api


@pytest.fixture
def cherche(monkeypatch):
    """Sets the keywords and the profile's switch (None = unsaid)."""

    def poser(mots, reglage=None):
        monkeypatch.setattr(common, "KEYWORDS", mots)
        lire = profile.get
        monkeypatch.setattr(
            seasonal._P,
            "get",
            lambda c, d=None: reglage if c == "collecte.saisonnier" else lire(c, d),
        )

    return poser


# ── The switch and the words ──────────────────────────────────────────────────
def test_un_mot_cle_de_saison_allume_la_recherche(cherche):
    cherche(["serveur saisonnier"])
    assert seasonal.actif()
    cherche(["analyste esg", "comparaison de modèles"])
    assert not seasonal.actif()


def test_le_reglage_du_profil_l_emporte(cherche):
    cherche(["serveur saisonnier"], False)
    assert not seasonal.actif()
    cherche(["serveur"], True)
    assert seasonal.actif()


def test_le_metier_seul_est_cherche(cherche):
    cherche(
        ["Serveur saisonnier", "serveur", "serveur saisonnier junior", "Seasonal ski instructor"]
    )
    assert seasonal.mots() == ["serveur", "ski instructor"]
    cherche(["saisonnier"])
    assert seasonal.mots() == [""]


def test_regler_ecrit_le_bonus_sans_ecraser_celui_de_l_utilisateur():
    p = seasonal.regler({"collecte": {"mots_cles": ["serveur"]}}, True)
    assert p["collecte"] == {"mots_cles": ["serveur"], "saisonnier": True}
    assert p["classement"]["bonus_contrat"] == {"Saisonnier": seasonal.BONUS}
    assert seasonal.regler(p, False) == {
        "collecte": {"mots_cles": ["serveur"], "saisonnier": False}
    }
    mien = {"classement": {"bonus_contrat": {"Saisonnier": 4, "V.I.E": 3}, "malus_republiee": 1}}
    for oui in (True, False):
        assert seasonal.regler(mien, oui)["classement"] == mien["classement"]


# ── EURES ─────────────────────────────────────────────────────────────────────
def _annonce(i, titre, code="seasonal"):
    return {
        "id": str(i),
        "title": titre,
        "positionOfferingCode": code,
        "locationMap": {"FR": ["FRK27"]},
        "employer": {"name": "Hôtel"},
        "description": "Service en salle.",
    }


@pytest.fixture
def eures_factice(monkeypatch):
    demandes = []

    def poster(_c, _u, json, **_k):
        demandes.append(json)
        jvs = [_annonce(1, "Serveur (H/F)"), _annonce(2, "Comptable")]
        return SimpleNamespace(status_code=200, json=lambda: {"jvs": jvs})

    monkeypatch.setattr(common, "_post_borne", poster)
    monkeypatch.setattr(eures, "EURES_DELAI", 0)
    monkeypatch.setattr(eures, "title_ok", lambda _t: True)
    monkeypatch.setattr(eures, "recherches_sur_place", lambda: [])
    monkeypatch.setattr(common, "contrats_exclus", lambda: set())
    return demandes


def test_eures_filtre_les_contrats_saisonniers(cherche, eures_factice):
    cherche(["serveur saisonnier"])
    offres = eures.scan_eures()
    assert [d["positionOfferingCodes"] for d in eures_factice] == [["seasonal"]]
    assert eures_factice[0]["keywords"][0]["keyword"] == "serveur"
    assert [(o["titre"], o["contrat"]) for o in offres] == [("Serveur (H/F)", "Saisonnier")]


def test_eures_ajoute_la_saison_aux_autres_mots(cherche, eures_factice):
    cherche(["serveur"], True)
    eures.scan_eures()
    assert [d["positionOfferingCodes"] for d in eures_factice] == [[], ["seasonal"]]


def test_eures_sans_saison_ne_change_pas(cherche, eures_factice):
    cherche(["serveur"])
    eures.scan_eures()
    assert [d["positionOfferingCodes"] for d in eures_factice] == [[]]


def test_eures_tout_metier(cherche, eures_factice):
    cherche(["saisonnier"])
    assert len(eures.scan_eures()) == 2
    assert eures_factice[0]["keywords"] == []


def test_eures_respecte_les_contrats_exclus(cherche, eures_factice, monkeypatch):
    monkeypatch.setattr(common, "contrats_exclus", lambda: {"Saisonnier"})
    cherche(["serveur"])
    assert eures.scan_eures() == []


# ── France Travail ────────────────────────────────────────────────────────────
@pytest.fixture
def ft_factice(monkeypatch):
    demandes = []

    def lire(_c, _u, params, **_k):
        demandes.append(params)
        o = {"id": "1", "intitule": "Serveur", "typeContrat": "SAI"}
        return SimpleNamespace(status_code=206, json=lambda: {"resultats": [o]}, headers={})

    monkeypatch.setattr(francetravail, "_ft_token", lambda: "x")
    monkeypatch.setattr(francetravail, "title_ok", lambda _t: True)
    monkeypatch.setattr(francetravail.time, "sleep", lambda _s: None)
    monkeypatch.setattr(francetravail._quota, "reserver", lambda _n: True)
    monkeypatch.setattr(common, "_get_borne", lire)
    monkeypatch.setattr(common, "contrats_exclus", lambda: set())
    monkeypatch.setattr(Z, "departements_outre_mer", lambda: [])
    monkeypatch.setattr(Z, "departements_vises", lambda: ["73", "74"])
    return demandes


def test_france_travail_filtre_le_contrat_par_departement(cherche, ft_factice):
    cherche(["serveur saisonnier"])
    offres = francetravail.fetch_france_travail()
    assert [(d["motsCles"], d.get("departement"), d["typeContrat"]) for d in ft_factice] == [
        ("serveur", None, "SAI"),
        ("serveur", "73", "SAI"),
        ("serveur", "74", "SAI"),
    ]
    assert [o["contrat"] for o in offres] == ["Saisonnier"]


def test_france_travail_sans_saison_ne_change_pas(cherche, ft_factice):
    cherche(["serveur"])
    francetravail.fetch_france_travail()
    assert ft_factice == [{"motsCles": "serveur", "range": "0-49"}]


# ── The season and the housing ────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("***Saison Hiver 2026-2027*** Poste logé Alpine Restaurants", "fourni"),
        ("SAISON HIVER 2026/2027*** - Poste logéIntersport Le Cheval Blanc", "fourni"),
        ("Poste nourri et logé en colocation", "fourni"),
        ("Logement mis à disposition en chambre partagée", "fourni"),
        ("Excellentes conditions de logement, repas sur place", "fourni"),
        ("Possibilité de logement pendant la saison", "possible"),
        ("Possibilité d'être logé dans un petit appartement", "possible"),
        ("Poste non logé - possibilité de poursuivre", "non"),
        ("Et surtout tu EVOLUERAS.POSTE NON LOGECDD saisonnier", "non"),
        ("Le poste n'est pas logé.", "non"),
        ("Staff accommodation provided", "fourni"),
        ("Entretien des logements et de l'espace bien-être", ""),
        ("Une aide au logement.", ""),
    ],
)
def test_logement(texte, attendu):
    o = {"contrat": "Saisonnier", "poste": "Serveur", "description": texte}
    assert season.lire(o)["logement"] == attendu


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("Durée du contrat : Décembre 2026 à Avril 2027Durée hebdomadaire : 43H00", ("2026-12", "2027-04")),
        ("de décembre à fin mars 2027 en qualité de", ("2026-12", "2027-03")),
        ("du 8 décembre 2026 au 6 avril 2027", ("2026-12", "2027-04")),
        ("du 10.12.2026 à fin mars 2027", ("2026-12", "2027-03")),
        ("du 15/02/27 au 24/09/2027", ("2027-02", "2027-09")),
        ("de novembre 26 à avril 2027", ("2026-11", "2027-04")),
        ("contrat saisonnier de décembre à avril. 2 jours de repos", ("12", "04")),
        ("CDD saisonnier de fin mars à début novembre 35h", ("03", "11")),
        ("à partir du 20 mars 2027", ("2027-03", "")),
        ("à pourvoir jusque fin avril, non logé", ("", "04")),
        ("du 4 mars au 6 mars", ("", "")),
        ("né en septembre 2018, le groupe", ("", "")),
        ("20 couverts en mars", ("", "")),
    ],
)  # fmt: skip
def test_periode(texte, attendu):
    lu = season.lire({"contrat": "Saisonnier", "poste": "Serveur", "description": texte})
    assert (lu["debut"], lu["fin"]) == attendu


def test_saison_nommee():
    assert season.saison("***Saison Hiver 2026/2027***") == "hiver 2026-2027"
    assert season.saison("CDD Saison Hiver 26/27") == "hiver 2026-2027"
    assert season.saison("pour la saison estivale") == "été"
    assert season.saison("hors saison") == ""


def test_un_autre_contrat_n_est_pas_lu():
    o = {"contrat": "CDI", "poste": "Serveur", "description": "Poste logé, de mai à août"}
    assert not any(season.lire(o).values())


# ── The application ───────────────────────────────────────────────────────────
@pytest.fixture
def api(tmp_path, monkeypatch):
    f = tmp_path / "profile.json"
    f.write_text(json.dumps({"collecte": {"mots_cles": ["serveur"]}}), encoding="utf-8")
    monkeypatch.setattr(profile, "FICHIER", f)
    monkeypatch.setattr(profile, "recharger", lambda *a: None)
    monkeypatch.setattr(profile, "charger", lambda: json.loads(f.read_text(encoding="utf-8")))
    monkeypatch.setattr(root, "scripts", lambda: tmp_path)
    a = Api()
    o = {
        "entreprise": "Hôtel",
        "poste": "Serveur",
        "fit": 9,
        "statut": "Scan",
        "url": "https://x.fr",
    }
    a._file = lambda: [{**o, "contrat": "Saisonnier"}, {**o, "poste": "Chef", "contrat": "CDI"}]
    a._suivi = lambda: {}
    a._description = lambda _i: "Poste logé, de décembre 2026 à avril 2027"
    return a, f


def test_l_application_montre_saison_et_logement(api):
    lignes = {o["poste"]: o for o in api[0].offres({"statut": "toutes"})["lignes"]}
    assert lignes["Serveur"]["saison"] == {
        "logement": "fourni", "debut": "2026-12", "fin": "2027-04", "saison": "",
    }  # fmt: skip
    assert "saison" not in lignes["Chef"]


def test_l_interrupteur_ecrit_le_profil(api):
    a, f = api
    assert a.enregistrer_saisonnier(True)["ok"]
    p = json.loads(f.read_text(encoding="utf-8"))
    assert p["collecte"]["saisonnier"] and p["classement"]["bonus_contrat"]["Saisonnier"] == 2
