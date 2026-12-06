"""The letter's tone follows `lettre.ton`: a young graduate's path, or experience put to work.

The reference profile has no `ton`: its letters keep the young-graduate wording (the
non-regression bench checks them word for word). An experienced profile no longer
writes "je me suis familiarisé avec" nor "le projet que je construis depuis mes études".
"""

import pytest

from jobhunter.documents import letter

OFFRE = {
    "company": "Société Test",
    "role": "Analyste ESG",
    "offer_text": "Analyste ESG : analyse financière, reporting ESG, SFDR, modélisation.",
    "missions": "",
    "profil": "",
    "domaine": "",
}


@pytest.fixture
def texte_de_la_lettre(monkeypatch, tmp_path):
    textes = []

    def capter(doc, out):
        textes.append("\n".join(p.text for p in doc.paragraphs))

    monkeypatch.setattr(letter._generes, "enregistrer", capter)
    monkeypatch.setattr(letter, "LT_OUT", tmp_path, raising=False)

    def ecrire(langue):
        letter.tailor_letter(dict(OFFRE), nom="essai", langue=langue)
        return textes[-1]

    return ecrire


def test_jeune_diplome_par_defaut(texte_de_la_lettre):
    t = texte_de_la_lettre("fr")
    assert "depuis mes études" in t
    # Both tones now close the skills on what the candidate brings (06/12/2026).
    assert "approfondir" not in t


@pytest.mark.parametrize(
    ("langue", "attendu", "absent"),
    [
        ("fr", "correspond à mon parcours et à la suite", "depuis mes études"),
        ("en", "matches the work I have done so far", "since my studies"),
    ],
)
def test_ton_experimente(monkeypatch, texte_de_la_lettre, langue, attendu, absent):
    monkeypatch.setattr(letter, "_experimente", lambda: True)
    t = texte_de_la_lettre(langue)
    assert attendu in t
    assert absent not in t
    assert "familiaris" not in t and "became familiar" not in t
    # The CV's summary already says "N ans d'expérience": the letter does not repeat it.
    assert "expérience" not in t and "experience" not in t


@pytest.mark.parametrize(
    ("langue", "attendu", "absent"),
    [("fr", "Je me suis familiaris", "Au fil de ce parcours"), ("en", "I have become", "Along")],
)
def test_sans_paragraphe_de_parcours(monkeypatch, texte_de_la_lettre, langue, attendu, absent):
    # An English CV leaves parcours_fr empty: "ce parcours" pointed at nothing.
    monkeypatch.setattr(letter, "socle", lambda cle, lg: "")
    monkeypatch.setattr(letter, "contexte_durable", lambda offre, lg: "")
    t = texte_de_la_lettre(langue)
    assert attendu in t and absent not in t


def test_offre_sans_titre_candidature_spontanee(monkeypatch, tmp_path):
    # break-ui: an offer without a title gave "Candidature au poste de ce poste".
    textes = []
    monkeypatch.setattr(
        letter._generes,
        "enregistrer",
        lambda doc, out: textes.append("\n".join(p.text for p in doc.paragraphs)),
    )
    monkeypatch.setattr(letter, "LT_OUT", tmp_path, raising=False)
    letter.tailor_letter(dict(OFFRE, role=""), nom="essai", langue="fr")
    letter.tailor_letter(dict(OFFRE, role=""), nom="essai", langue="en")
    assert "Objet : Candidature spontanée" in textes[0] and "ce poste de" not in textes[0]
    assert "Subject: Speculative application" in textes[1]
