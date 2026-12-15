"""tools/third_party.py: the notices shipped with the installer, and the copyleft guard."""

import importlib.util

import pytest
from conftest import RACINE


@pytest.fixture(scope="module")
def outil():
    spec = importlib.util.spec_from_file_location("outil_avis", RACINE / "tools" / "third_party.py")
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def deps(outil):
    return outil.dependances()


def test_chaque_dependance_declaree_est_listee(outil, deps):
    """The direct requirements of pyproject.toml are all in the notices."""
    from packaging.requirements import Requirement

    noms = {outil._nom(d) for d in deps}
    for brut in outil._racines():
        r = Requirement(brut)
        assert r.name.lower().replace("_", "-") in noms


def test_aucune_licence_copyleft_non_voulue(outil, deps):
    """A GPL-family licence entering the installer is a decision, not an accident:
    add it to COPYLEFT_ADMIS with its reason, or keep the package out."""
    inattendues = [
        f"{d.metadata['Name']} ({outil.licence(d)})"
        for d in deps
        if outil.est_copyleft(d) and outil._nom(d) not in outil.COPYLEFT_ADMIS
    ]
    assert not inattendues, inattendues


def test_pymupdf_reste_reconnu_copyleft(outil, deps):
    """The guard really detects the AGPL: otherwise the test above proves nothing."""
    pymupdf = next(d for d in deps if outil._nom(d) == "pymupdf")
    assert outil.est_copyleft(pymupdf)


def test_avis_complets(outil):
    """The file carries the AGPL in full, the source address, and a licence per package."""
    texte = outil.avis()
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in texte
    assert "Version 3, 19 November 2007" in texte
    assert "github.com/Grisbix/JobHunter" in texte
    assert "=== pymupdf " in texte.lower()
    assert "not declared" not in texte


def test_paquet_vide_reconnu(outil):
    """pymupdf4llm / pymupdf_layout 2.x hold only their dist-info: no code, no licence
    needed, not a missing one (CI of 2026-12-15)."""
    from email.message import Message
    from pathlib import PurePosixPath

    class Faux:
        metadata = Message()

        def __init__(self, fichiers):
            self.files = [PurePosixPath(f) for f in fichiers]  # .name, like PackagePath

    assert outil.vide(Faux(["pymupdf4llm-2.2.dist-info/METADATA", "x-2.2.dist-info/RECORD"]))
    assert not outil.vide(Faux(["pymupdf4llm-2.2.dist-info/METADATA", "pymupdf4llm/__init__.py"]))
    assert not outil.vide(Faux([]))
    assert outil.licence(Faux(["pymupdf4llm-2.2.dist-info/METADATA"])) == outil.VIDE


def test_licence_dans_le_manifeste_winget():
    """winget users see what the installer carries, not only the MIT of the code."""
    texte = (RACINE / "tools" / "winget.py").read_text(encoding="utf-8")
    assert "AGPL-3.0" in texte
