"""One offer, one document: every program hands the builders the same facts."""

import ast
from pathlib import Path

import pytest

from jobhunter.documents.letter import salutation
from jobhunter.documents.offer import offre_document

SRC = Path(__file__).resolve().parent.parent / "src" / "jobhunter"
OFFRE = {
    "entreprise": "Acme",
    "poste": "ESG Analyst",
    "description": "We are hiring.",
    "localisation": "New York, NY, United States",
    "missions": "m" * 500,
    "domaine": "esg",
}


def test_le_lieu_suit_et_la_formule_reste_americaine():
    d = offre_document(OFFRE)
    assert d["lieu"] == OFFRE["localisation"]
    assert salutation(d, "en")[0] == "Dear Hiring Manager,"


def test_une_ligne_incomplete_ne_casse_rien():
    d = offre_document({"entreprise": None, "poste": "P", "missions": None, "description": None})
    assert d["company"] == "" and d["missions"] == "" and d["offer_text"] == "P "


def test_les_missions_ne_viennent_jamais_de_l_annonce_brute():
    assert offre_document({"description": "Chez Acme, leader mondial"})["missions"] == ""
    assert len(offre_document(OFFRE)["missions"]) == 400


@pytest.mark.parametrize("f", sorted(SRC.rglob("*.py")), ids=lambda f: f.stem)
def test_personne_ne_refait_l_offre_a_la_main(f):
    """A second hand-made dict is how the place got lost: only offer.py builds it."""
    if f.name == "offer.py":
        return
    for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "dict":
            assert "offer_text" not in {k.arg for k in n.keywords}, f"{f.name}:{n.lineno}"
