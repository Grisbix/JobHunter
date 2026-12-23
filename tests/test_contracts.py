"""Deduction of the contract type (job_sources), and its false positives.

Converted from Scripts/test_contracts.py. The "etudiant" sentences are real
sentences from the queue (2026-10-04).
"""

import pytest

from jobhunter.sources import contrat_de_la_description, contrat_du_titre

PAR_TITRE = [
    # acronymes francais
    ("CDI - Analyste DSI H/F - Paris", "CDI"),
    ("Business Analyst Risque de Crédit / CDI / H/F", "CDI"),
    ("Group Environmental Transition Analyst (F/H) CDI", "CDI"),
    ("ANALYSTE RISQUES CDD - 12 mois H/F", "CDD"),
    ("CDD - Analyste Trade Compliance H/F", "CDD"),
    ("Risk Analyst - AI Trainer - Freelance - Remote", "Freelance"),
    ("Consultant en intérim management", "Interim"),
    # libelles anglais
    ("Sustainability Manager - Permanent", "CDI"),
    ("Analyste Fixed Term - 6 mois", "CDD"),
    ("Analyste Fixed Income", ""),  # Fixed Income is NOT a contract
    ("Analyst - Full-time", ""),  # a pattern, not a contract
    # the student comes before everything else
    ("Stage Analyste M&A (puis VIE/CDI)", "Stage"),
    ("Alternance Analyste ESG - CDI à la clé", "Alternance"),
    ("V.I.E - Analyste Finance", "V.I.E"),
    # false positives: no contract must come out
    ("Analyste ESG H/F", ""),
    ("Chargé de mission développement durable", ""),
    ("Chargé de vie associative", ""),
    ("Assurance vie - Gestionnaire", ""),
    ("ANALYSTE CYCLE DE VIE HABILLEMENT", ""),
    ("Analyste Fixed Income", ""),
    # a student job is an internship
    ("Working Student - Supplier Sustainability (f/m/div)", "Stage"),
    ("Werkstudent:in AXA Asset Management", "Stage"),
    # real titles left in the queue, labelled "non precise" (2026-12-23)
    ("Praktikant*in Risk & Controlling mit Schwerpunkt Kreditrisikomanagement", "Stage"),
    ("Praktikant_in Sustainability Management", "Stage"),
    ("Praktikanten Infrastructure Finance (Export Finance) (m/w/d)", "Stage"),
    ("FH-Praktikum ESG, Climate & Technical Assistance Advisory (w/m/d)", "Stage"),
    ("Pflichtpraktikum im Konzerncontrolling", "Stage"),
    ("Hochschulpraktikum Sustainable Finance 100%", "Stage"),
    ("Werkstudierende:r Data Annotation Hospital (m/w/d)", "Stage"),
    ("Studentische_r Mitarbeiter_in ESG", "Stage"),
    ("Student*in für Abschlussarbeit KI in agilen Entwicklungsteams", "Stage"),
    ("Masterarbeit Fachkontext für Sprachmodelle im Controlling", "Stage"),
    ("Climate Metadata Analyst Industrial Placement 2027", "Stage"),
    ("12-Month Work Placement - Flood Risk & Hydrology Engineer", "Stage"),
    ("Placement Student–ESG Regulatory Compliance", "Stage"),
    ("Sustainability Strategy Co-Op", "Stage"),
    ("Student Worker - Credit Ratings Analyst", "Stage"),
    ("Master's thesis: on Distributed and Federated AI", "Stage"),
    ("EDP Professional Internship_GIS Data Integration", "Stage"),
    ("Finance Interns 2027", "Stage"),
    ("Analyste PMO - 2 stages de fin d'études en pré-embauche F/H", "Stage"),
    ("Chargé de mission économie circulaire en stageF/H", "Stage"),
    ("PFE : Chargé qualité et environnement F/H", "Stage"),
    ("Tirocinio curriculare - Reporting ESG e Sostenibilità Aziendale", "Stage"),
    ("Becario(a) de Transformación Digital e IA", "Stage"),
    ("Prácticas Rocket Program Auditoría ESG Barcelona", "Stage"),
    ("Estágio em Value Chain Finance", "Stage"),
    ("Estagiário de Tesouraria e Crédito & Cobrança", "Stage"),
    ("Studentermedhjælper til Danica Risk Management", "Stage"),
    ("Studiejob: Finance & Controlling", "Stage"),
    ("AFRY Future Stars -harjoittelija data-analytiikkaan", "Stage"),
    ("Duales Studium im Bereich Finance", "Alternance"),
    ("Dualer Student (w/m/x) Data Science zum 01.09.2027", "Alternance"),
    ("Ausbildung zum Fachinformatiker Daten- und Prozessanalyse", "Alternance"),
    # close words that are jobs
    ("Early Stage Investment Analyst", ""),
    ("Late-Stage Venture Associate", ""),
    ("Internal Auditor", ""),
    ("International Tax Analyst", ""),
    ("Risk - Full-Time Analyst, Warsaw (Applicable for 2026 Summer interns only)", ""),
    ("CRE - Debt and Equity Placement / Structured Finance Leader", ""),
    ("Consultant (m/w/d) im Bereich Permanent Placement", "CDI"),
    ("Practice Manager, Climate Finance", ""),
    ("Praktikantenbetreuung und Personalreferent (m/w/d)", ""),
    ("Risk Analyst, Co-op Bank", ""),
    ("Student Loans Credit Analyst", ""),
    ("Projektmitarbeit Portfoliomanagementsystem (m/w/d)", ""),
    ("Wissenschaftliche Mitarbeit (m/w/d) ESG", ""),
    ("ESG Controlling Trainee", ""),  # a first job for a graduate
]


@pytest.mark.parametrize(("titre", "attendu"), PAR_TITRE, ids=[t[:40] for t, _ in PAR_TITRE])
def test_contrat_du_titre(titre, attendu):
    assert contrat_du_titre(titre) == attendu


SOCLE = "Rejoignez notre equipe. " * 6

PAR_DESCRIPTION = [
    # libelle structure
    ("Type de contrat : CDI. Poste base a Paris.", "CDI"),
    ("Contrat : Alternance de 24 mois.", "Alternance"),
    # traps already met
    ("Vous avez une experience en alternance ou en poste.", ""),  # experience, not contract
    ("Nous investissons dans des startups early stage.", ""),  # phase d'entreprise
    ("Vous gerez les contrats prestataires et commandes.", ""),  # the clients
    # a job that asks for a student is an internship
    ("Et si c'était vous ? Vous êtes étudiant en Bac +4/5, avec une spécialisation ESG.", "Stage"),
    ("Qui êtes vous ? Étudiant(e) en dernière année d'école d'ingénieur ou Master 2.", "Stage"),
    ("Étudiant en fin d’études ou en année de césure au sein d’une école de commerce.", "Stage"),
    (
        "Vous êtes étudiant de niveau Bac +5 en École de Commerce, d'Ingénieur ou Université.",
        "Stage",
    ),
    ("Requirements: Currently pursuing a Bachelor’s or Master’s degree in Finance.", "Stage"),
    (
        "Final or penultimate year student from a Tier 1 university, business or engineering "
        "school.",
        "Stage",
    ),
    ("Candidates must be enrolled at one of the following universities to be considered.", "Stage"),
    ("Vous êtes étudiant en master, en vue de l'obtention du diplôme d'ingénieur.", "Stage"),
    ("Contrat : CDD. Vous êtes étudiant en master.", "Stage"),  # l'etudiant l'emporte
    # the degree is accepted: it is not an internship
    (
        "We're looking for individuals currently pursuing (or already holding) a relevant "
        "master's degree.",
        "",
    ),
    ("For final year students or recent graduates with a bachelor’s or master’s degree.", ""),
    ("Master's degree (Bac+5) or final-year student in Engineering or Sustainability.", ""),
    ("Bachelor's degree (or currently pursuing a degree) in Political Science.", ""),
    ("Higher education or currently studying in finance or economics.", ""),
    ("Étudiant en dernière année ou jeune diplômé d'une école de commerce.", ""),
    # a past asked for, not a status
    ("Erste Erfahrungen durch Praktika oder Werkstudententätigkeiten im Finanzbereich.", ""),
    ("Relevant experience through internships, working student roles, or research projects.", ""),
    # without a "Contrat :" label: the mention alone, and the enumeration that declares nothing
    # (on 2026-10-19, a rename broke this path without any test seeing it)
    ("Nous proposons un poste en CDI, basé à Paris.", "CDI"),
    ("Mission de V.I.E de 12 mois à Singapour.", "V.I.E"),
    ("Il ouvre la voie à des opportunités en alternance, VIE, CDD et CDI.", ""),
    # hors sujet
    ("Candidates currently pursuing certification may also be considered.", ""),
    ("Nous accompagnons les étudiants et les entreprises dans leur transition.", ""),
]


@pytest.mark.parametrize(
    ("phrase", "attendu"), PAR_DESCRIPTION, ids=[p[:40] for p, _ in PAR_DESCRIPTION]
)
def test_contrat_de_la_description(phrase, attendu):
    assert contrat_de_la_description(SOCLE + phrase) == attendu


def test_description_trop_courte():
    assert contrat_de_la_description("CDI") == ""
