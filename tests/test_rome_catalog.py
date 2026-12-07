"""The ROME 4.0 catalogue: any trade gets a core family, its titles and its skills.

Before it, a CV outside the 15 hand-written families (animatrice, préparateur de
commandes, maçon) built a profile with no core axis and no skill: every posting scored
the same. The personas below are fictional.
"""

import pytest

from jobhunter.programs import first_launch as fl
from jobhunter.programs import rome_catalog as rome

ANIMATRICE = """Léa MARTIN
Animatrice enfance jeunesse
lea.martin@example.org · 0692 00 00 00 · Saint-Denis, La Réunion
EXPÉRIENCE
2021-2024 Animatrice en accueil de loisirs, mairie de Saint-Paul
Conception et animation d'activités manuelles, sportives et de grands jeux pour les 6-12 ans.
Animation de groupes de 12 enfants, gestion des conflits, accueil des parents.
Organisation d'événements thématiques (carnaval, fête de fin d'année).
FORMATION
2021 BPJEPS animation sociale
2019 BAFA
COMPÉTENCES
Psychologie de l'enfant, jeux éducatifs, premiers secours (PSC1)
"""

PREPARATEUR = """Karim BENALI
Préparateur de commandes
EXPÉRIENCE
2019-2024 Préparateur de commandes, entrepôt Lidl, Lunel
Préparation de commandes au scanner, palettisation et filmage, inventaires tournants.
Gestes et postures de manutention, respect des délais de livraison.
FORMATION
CACES R489 catégories 1, 3 et 5
"""


@pytest.mark.parametrize(
    ("titre", "code"),
    [
        ("Animatrice", "G1203"),
        ("Animateur périscolaire", "G1203"),
        ("Infirmière", "J1506"),
        ("Aide-soignante", "J1501"),
        ("Préparateur de commandes H/F", "N1103"),
        ("Maçon", "F1703"),
        ("Comptable", "M1203"),
        ("Conducteur poids lourd", "N4101"),
    ],
)
def test_metier_d_un_intitule(titre, code):
    assert rome.metier_de(titre) == code


def test_intitule_inconnu():
    assert rome.metier_de("") == ""
    assert rome.metier_de("zzz qqq") == ""


def test_formes_masculin_et_feminin():
    assert rome.formes("Animateur / Animatrice de loisirs pour enfants") == [
        "animateur de loisirs pour enfants",
        "animatrice de loisirs pour enfants",
    ]
    assert rome.formes("Comptable général / Comptable générale") == [
        "comptable général",
        "comptable générale",
    ]
    assert rome.formes("Agent / Agente d'entretien (H/F)") == [
        "agent d'entretien",
        "agente d'entretien",
    ]


def test_synonymes_d_un_savoir():
    assert rome.synonymes("Techniques de palettisation") == [
        "techniques de palettisation",
        "palettisation",
    ]
    # A diploma by its acronym; a short one (CQP) says nothing of the trade.
    assert rome.synonymes("BPJEPS spécialité animateur mention animation sociale") == ["bpjeps"]
    assert rome.synonymes("CQP employé de drive") == []
    # The parts of an « et » list, without their article; a lone word is too vague.
    assert "psychologie de l'enfant" in rome.synonymes("Psychologie de l'enfant et de l'adolescent")
    assert "équipements" not in rome.synonymes("Gestion des fournitures et équipements")


def test_competences_trouvees_dans_le_cv():
    trouvees = rome.competences_du_cv(ANIMATRICE, "G1203")
    assert {
        "BPJEPS",
        "Techniques d'animation de groupes",
        "Connaissance des jeux éducatifs",
    } <= set(trouvees)
    assert all(v["famille"] == "rome:G1203" for v in trouvees.values())


def _profil(cv, metiers):
    comps = fl.competences_du_cv(cv)
    comps.update(fl.competences_libres(cv, comps))
    rep = {
        "identite": fl.identite_du_cv(cv),
        "competences": comps,
        "metiers": metiers,
        "annees": 3,
        "genre": "f",
        "prioritaires": [],
        "secondaires": [],
    }
    return fl.construire(cv, "cv.docx", rep)


def test_profil_d_une_animatrice():
    p = _profil(ANIMATRICE, ["Animatrice enfance jeunesse"])
    coeur = p["scoring"]["axe_coeur"]
    assert coeur == "animatrice jeunesse"
    axe = p["scoring"]["axes"][coeur]["competences"]
    assert len(axe) >= 3 and "Techniques d'animation de groupes" in axe
    # The job's usual titles: a « Animateur périscolaire » posting is hers.
    assert "animatrice d'activités périscolaires" in p["domaines"][0]["mots_titre"]
    assert "animateur d'accueil de loisirs" in p["filtre_titre"]["metier"]
    # The skills the CV lacks only weigh in the ATS %, never in the letter.
    assert "Droit de l'enfant et protection des mineurs" in p["competences_ats"]
    assert "Droit de l'enfant et protection des mineurs" not in p["competences"]


def test_profil_d_un_preparateur_de_commandes():
    p = _profil(PREPARATEUR, ["Préparateur de commandes"])
    coeur = p["scoring"]["axe_coeur"]
    assert coeur == "préparatrice de commandes"
    assert {"Techniques de palettisation", "Gestes et postures de manutention"} <= set(
        p["scoring"]["axes"][coeur]["competences"]
    )


def test_une_famille_ecrite_a_la_main_reste_prioritaire():
    # « analyste financier » is the finance family's: the ROME does not replace it.
    ordre, _ = fl.familles_visees(["Analyste financier"], {})
    assert ordre[0] == "finance"
    assert not any(f.startswith("rome:") for f in ordre)


def test_l_actif_est_charge_et_cite_sa_licence():
    d = rome.donnees()
    assert len(d["metiers"]) > 1500
    assert "Licence Ouverte" in d["licence"]
