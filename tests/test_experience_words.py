"""Required experience written in words, in German, in Spanish, or as a ceiling.

Wordings copied from real postings (2026-12-22): 617 offers of a 15,000-offer queue asked
for three years or more in a form the engine read as « nothing asked ».
"""

import pytest

from jobhunter.scoring.fit import experience_years


@pytest.mark.parametrize(
    ("texte", "annees"),
    [
        # numbers in words
        ("Minimum six years of relevant experience in clean energy.", 6),
        ("Bachelor's degree and FOUR (4) years of professional experience.", 4),
        ("One to three years of work experience in banking.", 1),
        ("Five or more years of experience in audit.", 5),
        ("Au moins cinq ans d'expérience en fiscalité.", 5),
        ("Minimum de huit (8) ans d’expérience pertinente en audit.", 8),
        ("Six (6) à huit (8) années d’expérience en entreprise.", 6),
        ("Vous justifiez d'un à trois ans d'expériences dans le conseil.", 1),
        # German
        ("Mindestens 3 Jahre einschlägige Berufserfahrung in Wirtschaftsprüfung.", 3),
        ("Mindestens drei Jahre Erfahrung in der Immobilienverwaltung.", 3),
        ("2-3 JahreBerufserfahrung im Controlling", 2),
        ("Relevante Berufserfahrung (ca. 2-3 Jahre) bei einer Beratung", 2),
        ("Kenntnisse im Bereich der CRR und CSRD (mind. 5 Jahre)", 5),
        ("5+ Jahre Erfahrungen im Bereich der Modellierung", 5),
        ("Zwischen 4 und ca. 15 Jahre einschlägige Berufs-/Beratungserfahrung", 4),
        ("Dreijährige Berufserfahrung im Rechnungswesen", 3),
        ("Mehrjährige Berufserfahrung in der Kreditanalyse", 3),
        ("Mehrjährige bankfachliche Berufserfahrung im Meldewesen", 3),
        # Spanish
        ("Al menos 4 años de experiencia en consultoría", 4),
        ("Entre 3 y 5 años de experiencia profesional", 3),
        # a range written with « between »
        ("Between 2 and 4 years of experience in finance", 2),
        ("Entre 2 et 4 ans d'expérience en audit", 2),
    ],
)
def test_years_required_are_read(texte, annees):
    assert experience_years(texte, "Analyst") == annees


@pytest.mark.parametrize(
    "texte",
    [
        # a ceiling asks for nothing
        "Up to three years of professional experience.",
        "No more than 3 years of experience.",
        "Experience less than 3 years",
        "Jusqu'à 3 ans d'expérience, stages compris.",
        "Investment Analyst mit bis zu drei Jahren Berufserfahrung",
        # years that are not the candidate's experience
        "Seit über 10 Jahren sammeln wir Erfahrung im Energiemarkt.",
        "Die Stelle ist für 3 Jahre befristet. Erfahrung in Excel.",
        "Dreijährige Ausbildung und erste Erfahrung im Vertrieb",
        "Drei Jahre Studium und Erfahrung mit Excel",
        "Ihre Daten werden bis zu 5 Jahre gespeichert. Erfahrung willkommen.",
        # open to a beginner
        "Du bringst erste bis mehrjährige Berufserfahrung mit",
        "Egal ob mit langjähriger Erfahrung oder als Einsteiger",
        "Mehrjährige Berufserfahrung im Bereich KI ist wünschenswert",
    ],
)
def test_what_asks_for_nothing_reads_zero(texte):
    assert experience_years(texte, "Analyst") == 0


def test_german_junior_titles_ask_for_nothing():
    texte = "Mindestens 3 Jahre Berufserfahrung"
    assert experience_years(texte, "Werkstudent Controlling") == 0
    assert experience_years(texte, "Praktikum Sustainability") == 0
