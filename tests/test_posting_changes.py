"""What an employer changed in a posting after the application (jobhunter.posting_changes)."""

import pytest

from jobhunter import posting_changes as pc

CORPS = (
    "We are looking for a sustainability analyst to join our reporting team in Paris. "
    "You will collect the data of our sites, prepare the annual report and work with the "
    "finance department on the indicators our investors ask for. You know spreadsheets well "
    "and you write clearly. The team has six people and meets every week. "
)


def test_un_texte_inchange_ne_dit_rien():
    t = CORPS + "Salary: €45,000 - €50,000 per year. Hybrid work."
    assert pc.comparer(t, t) == []
    assert pc.comparer(t, t + " Apply before Friday.") == []


@pytest.mark.parametrize(
    ("avant", "apres", "attendu"),
    [
        (
            "Salary: €45,000 - €50,000 per year.",
            "",
            {"quoi": "salaire", "avant": "45 000 – 50 000", "apres": ""},
        ),
        (
            "This job is fully remote.",
            "Hybrid work, three days on site.",
            {"quoi": "teletravail", "avant": "complet", "apres": "partiel"},
        ),
        (
            "Mission du 2027-02-01 au 2028-01-31.",
            "Mission du 2027-05-01 au 2028-04-30.",
            {
                "quoi": "dates",
                "avant": "2027-02-01 → 2028-01-31",
                "apres": "2027-05-01 → 2028-04-30",
            },
        ),
        (
            "At least 2 years of experience required.",
            "At least 5 years of experience required.",
            {"quoi": "experience", "avant": "2", "apres": "5"},
        ),
    ],
)
def test_un_fait_change(avant, apres, attendu):
    assert pc.comparer(CORPS + avant, CORPS + apres) == [attendu]


def test_salaire_a_cinq_pour_cent_pres():
    """A V.I.E allowance follows a scale revised every quarter: not an edit."""
    a = CORPS + "Monthly compensation: 2,450 € per month."
    assert pc.comparer(a, CORPS + "Monthly compensation: 2,480 € per month.") == []
    assert pc.comparer(a, CORPS + "Monthly compensation: 1,900 € per month.")


def test_montants():
    assert pc.montants("Salaire : 45 000 € à 50 000 € brut par an") == [45000, 50000]
    assert pc.montants("Salary £35k") == [35000]
    assert pc.montants("Rémunération : 1.950,50 € par mois") == [1950.5]
    # a turnover, a fund, a voucher: not a pay
    assert pc.montants("We manage €3 billion of assets") == []
    assert pc.montants("Un budget de 20 000 € pour les projets internes de la direction") == []
    assert pc.montants("Salaire motivant et ticket restaurant de 11 €") == []


def test_teletravail():
    assert pc.teletravail("Pas de télétravail sur ce poste") == "sur site"
    assert pc.teletravail("100% remote") == "complet"
    assert pc.teletravail("Télétravail : 2 jours") == "partiel"
    assert pc.teletravail("Poste basé à Lyon") == ""


def test_rien_conclu_d_une_autre_page():
    assert pc.comparer(CORPS + "Salary: €45,000 per year", "Please enable JavaScript.") == []
    francais = (
        "Nous recherchons une personne pour rejoindre notre équipe à Paris. Vous serez en "
        "charge du suivi des indicateurs et de la rédaction des rapports avec les équipes de "
        "la direction financière, dans le respect des délais et des règles de la maison."
    )
    # the site answered with its French version
    assert pc.comparer(CORPS * 2 + "Salary: €45,000 per year", francais * 3) == []


def test_reecrit_et_comparable():
    autre = (
        "The company is hiring a lawyer for the international contracts desk. This person "
        "negotiates with suppliers, drafts clauses, follows disputes and trains colleagues on "
        "compliance. A law degree is expected as well as fluent spoken Italian or similar."
    )
    assert {"quoi": "texte", "avant": "", "apres": ""} in pc.comparer(CORPS, autre)
    assert not pc.comparable(CORPS, autre)
    assert pc.comparable(CORPS, CORPS + "Apply now.")
    assert pc.ressemblance("", CORPS) == 0
