"""Letters: no sentence saying what is missing, no fact said twice, the right date.

Measured on 3,371 real letters (06/12/2026): "des acquis que je serais heureux
d'approfondir" / "foundations I would be glad to deepen" in every one, "heureux"
twice in every French one, "valorisation par DCF" in both paragraphs of one in five,
English dates never refreshed, and the format pass erasing the "retouched by hand" mark.
"""

from datetime import date
from types import SimpleNamespace

import pytest
from docx import Document

from jobhunter.documents import generated, letter, proofreading, rendering
from jobhunter.programs import refresh_letters, sync_docs

OFFRE = {
    "company": "Société Test",
    "role": "Analyste ESG",
    "offer_text": "Analyste ESG : analyse financière, reporting ESG, SFDR, modélisation.",
    "missions": "",
    "profil": "",
    "domaine": "",
}
JOUR = date(2026, 12, 6)


@pytest.fixture
def lettre(monkeypatch, tmp_path):
    textes = []
    monkeypatch.setattr(
        letter._generes,
        "enregistrer",
        lambda doc, out: textes.append("\n".join(p.text for p in doc.paragraphs)),
    )
    monkeypatch.setattr(letter, "LT_OUT", tmp_path, raising=False)

    def ecrire(langue):
        letter.tailor_letter(dict(OFFRE), nom="essai", langue=langue)
        return textes[-1]

    return ecrire


@pytest.mark.parametrize("langue", ["fr", "en"])
def test_aucune_phrase_sur_ce_qui_manque(lettre, langue):
    t = lettre(langue)
    assert "approfondir" not in t and "deepen" not in t
    assert "dévalorisation" not in {r.regle for r in proofreading.relire(t)}


def test_heureux_une_seule_fois(lettre):
    t = proofreading.corps(lettre("fr"))
    assert t.count("heureux") + t.count("heureuse") <= 1


def test_competence_deja_dite_dans_le_parcours_est_retiree(monkeypatch):
    monkeypatch.setattr(
        letter,
        "SKILL_PROSE_FR",
        {
            "DCF": "la valorisation par DCF",
            "AF": "l'analyse financière",
            "AS": "l'analyse sectorielle",
        },
        raising=False,
    )
    parcours = "J'ai construit des modèles de valorisation par DCF."
    prose = letter.competences_en_prose(["DCF", "AF", "AS"], "fr", 4, deja=parcours)
    assert "DCF" not in prose
    assert "l'analyse financière" in prose
    # Without a background, nothing is removed.
    assert "DCF" in letter.competences_en_prose(["DCF", "AF"], "fr", 4)


@pytest.mark.parametrize(
    ("item", "texte", "attendu"),
    [
        ("la valorisation par DCF", "des modèles de valorisation par DCF, puis", True),
        ("l'analyse ESG", "un mémoire sur 3 000 fonds ESG", False),  # shared acronym only
        ("l'audit", "auditeur financier", False),  # whole words
        ("", "texte", False),
    ],
)
def test_deja_dit(item, texte, attendu):
    assert letter._deja_dit(item, texte) is attendu


def test_relecture_attrape_la_phrase_et_le_double_heureux():
    corps_ancien = (
        "Madame, Monsieur,\n"
        "Au fil de ce parcours, je me suis familiarisé avec l'analyse financière. Ce sont des "
        "acquis que je serais heureux d'approfondir au sein de vos équipes.\n"
        "Je serais heureux d'échanger avec vous sur ce poste."
    )
    regles = {r.regle for r in proofreading.relire(corps_ancien)}
    assert "dévalorisation" in regles
    assert any("heureux" in d for d in proofreading.defauts(corps_ancien))
    en = "Dear Sir or Madam,\nThese are foundations I would be glad to deepen within your teams."
    assert "dévalorisation" in {r.regle for r in proofreading.relire(en)}


def _doc(*lignes):
    d = Document()
    for l in lignes:
        d.add_paragraph(l)
    return d


@pytest.mark.parametrize(
    ("ancienne", "neuve"),
    [
        ("Le 12 septembre 2026", "Le 6 décembre 2026"),
        ("17 November 2026", "6 December 2026"),
        ("November 17, 2026", "December 6, 2026"),
    ],
)
def test_date_rafraichie_en_francais_et_en_anglais(ancienne, neuve):
    d = _doc("Gabriel Test", "g@test.fr", "", ancienne, "Objet : Candidature", "Madame, Monsieur,")
    assert refresh_letters._dater(d, JOUR) is True
    assert neuve in [p.text for p in d.paragraphs]
    assert refresh_letters._dater(d, JOUR) is False  # idempotent


def test_date_du_jour_calculee_a_l_appel():
    assert refresh_letters.date_du_jour("fr", jour=JOUR) == "Le 6 décembre 2026"
    assert refresh_letters.date_du_jour("en", True, JOUR) == "December 6, 2026"


def test_une_lettre_retouchee_reste_retouchee(tmp_path):
    f = tmp_path / "Lettre.docx"
    _doc("Le 12 septembre 2026", "Objet : Candidature", "Madame, Monsieur,").save(str(f))
    generated.noter(f)
    _doc(
        "Le 12 septembre 2026", "Objet : Candidature", "Madame, Monsieur,", "Ajout à la main."
    ).save(str(f))
    assert generated.retouche(f)
    assert refresh_letters.fix_doc(f) is True
    # The date changed, and the user's work is still protected from regeneration.
    assert generated.retouche(f)


def test_une_lettre_generee_reste_generee(tmp_path):
    f = tmp_path / "Lettre.docx"
    _doc("Le 12 septembre 2026", "Objet : Candidature", "Madame, Monsieur,").save(str(f))
    generated.noter(f)
    assert refresh_letters.fix_doc(f) is True
    assert not generated.retouche(f)


def test_dater_une_lettre_refait_son_pdf(tmp_path, monkeypatch):
    f = tmp_path / "Lettre.docx"
    _doc("17 November 2026", "Subject: Application", "Dear Sir or Madam,").save(str(f))
    faits = []
    monkeypatch.setattr(rendering, "to_pdf", lambda p: faits.append(p))
    assert refresh_letters.dater(f.with_suffix(".pdf")) is True
    assert faits == [f]
    assert refresh_letters.dater(f) is False  # already today's: no second PDF
    assert len(faits) == 1


def test_pdf_par_lots(tmp_path, monkeypatch):
    fichiers = [tmp_path / f"L{i}.docx" for i in range(5)]
    appels = []

    def run(cmd, **kw):
        appels.append(cmd)
        for x in cmd:
            if x.endswith(".docx"):
                (tmp_path / (x.rsplit("\\", 1)[-1].rsplit("/", 1)[-1][:-5] + ".pdf")).write_bytes(
                    b"%"
                )
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(rendering, "soffice", lambda: "soffice")
    monkeypatch.setattr(rendering.subprocess, "run", run)
    assert rendering.to_pdf_lot(fichiers, lot=2) == 5
    assert len(appels) == 3  # 2 + 2 + 1, not 5


def test_pdf_par_lots_sans_libreoffice(monkeypatch, tmp_path):
    monkeypatch.setattr(rendering, "soffice", lambda: None)
    assert rendering.to_pdf_lot([tmp_path / "a.docx"]) == 0


def test_sync_docs_convertit_par_lots(tmp_path, monkeypatch):
    for n in ("a", "b", "c"):
        (tmp_path / f"{n}.docx").write_bytes(b"x")
    lots = []
    monkeypatch.setattr(sync_docs, "DIRS", [tmp_path])
    monkeypatch.setattr(sync_docs, "SOFFICE", "soffice")
    monkeypatch.setattr(sync_docs._rendu, "to_pdf_lot", lambda fs, d: lots.append(list(fs)) or 0)
    sync_docs.pass_pairs_freshness()
    assert len(lots) == 1 and len(lots[0]) == 3
