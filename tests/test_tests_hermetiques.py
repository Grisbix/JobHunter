"""The suite never runs on a user's data folder unless asked to (06/12/2026).

A run from a shell with JOBHUNTER_RACINE exported wrote a test's pending update into the
real folder and read the real profile's keywords. conftest.py drops the variables unless
the real-data tests are selected with `-m donnees_reelles`.
"""

import os
from pathlib import Path

import pytest
from conftest import VARIABLES_DONNEES, donnees_reelles_demandees


@pytest.mark.parametrize(
    "expr, attendu",
    [
        ("", False),
        ("not donnees_reelles", False),
        ("not  donnees_reelles", False),
        ("not donnees_reelles and not lent", False),
        ("donnees_reelles", True),
        ("donnees_reelles and not lent", True),
    ],
)
def test_seul_le_marqueur_demande_garde_les_variables(expr, attendu):
    assert donnees_reelles_demandees(expr) is attendu


def test_aucune_variable_de_donnees_pendant_la_suite():
    assert not any(os.environ.get(n) for n in VARIABLES_DONNEES)


def test_la_racine_est_celle_du_depot():
    from jobhunter import root

    assert root.racine() == Path(__file__).resolve().parent.parent


def test_version_locale_d_un_paquet_pip(tmp_path, monkeypatch):
    """No VERSION in the data folder (pip install): the package's version, never "0"."""
    from jobhunter.programs import update

    monkeypatch.setattr(update, "RACINE", tmp_path)
    monkeypatch.setattr(update, "version_paquet", lambda: "3.90.0")
    assert update.version_locale() == "3.90.0"
    (tmp_path / "VERSION").write_text("3.91.0\n", encoding="utf-8")
    assert update.version_locale() == "3.91.0"


def test_demarrage_apres_maj_pip_confirme(tmp_path, monkeypatch):
    from jobhunter.programs import update

    monkeypatch.setattr(update, "RACINE", tmp_path)
    monkeypatch.setattr(update, "ATTENDUE", tmp_path / ".maj_attendue.json")
    monkeypatch.setattr(update, "version_paquet", lambda: "3.90.0")
    update.attendre_version("3.90.0", "3.89.0")
    assert update.confirmer_demarrage().startswith("Mise à jour confirmée")
