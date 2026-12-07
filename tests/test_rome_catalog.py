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


def test_competences_en_anglais():
    c = rome.competences("G1203")
    assert c["Communication avec les enfants et les adolescents"]["en"]
    jeux = c["Connaissance des jeux éducatifs"]
    assert jeux["en"].lower().startswith("knowledge of")
    assert "educational games" in jeux["synonymes"]
    # A diploma keeps its acronym in both languages.
    assert c["BPJEPS"]["en"] == "BPJEPS"
    # Every knowledge item that is not a diploma has an English label.
    d = rome.donnees()
    utilises = {i for m in d["metiers"] for i in m["savoirs"]}
    manquants = [d["items"][i] for i in utilises if not d["items_en"][i]]
    assert all(rome._diplome(x) for x in manquants)


def test_un_cv_anglais_trouve_ses_competences():
    trouvees = rome.competences_du_cv("Designed educational games for teenagers.", "G1203")
    assert "Connaissance des jeux éducatifs" in trouvees


def test_recherche_par_morceau_de_mot():
    codes = [c for c, _ in rome.chercher("aide soign")]
    assert "J1501" in codes[:3]
    assert rome.chercher("a") == []
    assert all(lib for _, lib in rome.chercher("anim"))


def test_metier_reconnu_pour_le_formulaire():
    m = fl.metier_reconnu("Animatrice, Animatrice périscolaire")
    assert m["code"] == "G1203" and m["libelle"] and m["famille"] == ""
    # A hand-written family keeps the priority: the form says which.
    assert fl.metier_reconnu("Analyste financier")["famille"] == "Finance"
    # Nothing recognised: all empty, the form asks to choose.
    assert fl.metier_reconnu("zzz qqq") == {"code": "", "libelle": "", "famille": ""}
    # The job chosen in the list wins over the titles; an unknown code does not.
    assert fl.metier_reconnu("Animatrice", "J1501")["code"] == "J1501"
    assert fl.metier_reconnu("Animatrice", "Z9999")["code"] == "G1203"


def test_metier_choisi_passe_jusqu_au_profil():
    from jobhunter import welcome

    args = welcome.arguments_profil("cv.pdf", {"metiers": "Animatrice", "rome": "G1203"})
    assert args[args.index("--rome") + 1] == "G1203"
    assert "--rome" not in welcome.arguments_profil("cv.pdf", {"metiers": "Animatrice"})
    # A title no ROME job names: the chosen one gives the core family and its skills.
    comps = fl.competences_du_cv(ANIMATRICE)
    rep = {
        "identite": fl.identite_du_cv(ANIMATRICE),
        "competences": comps,
        "metiers": ["Fée des goûters"],
        "annees": 3,
        "genre": "f",
        "prioritaires": [],
        "secondaires": [],
        "rome": "G1203",
    }
    p = fl.construire(ANIMATRICE, "cv.docx", rep)
    assert p["scoring"]["axe_coeur"] == "animatrice jeunesse"
    assert "BPJEPS" in p["competences"]
