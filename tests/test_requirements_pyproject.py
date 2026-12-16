"""requirements.txt and pyproject.toml name the same versions.

The Windows installer, install.bat, install.sh and the CI install from
requirements.txt; pip installs the package from pyproject.toml. 3.96 capped PyMuPDF
at <2 in pyproject.toml only: the installers kept taking 2.2 and its ~100 MB of
onnxruntime and numpy (found 2026-12-16).
"""

import re
import tomllib
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]


def _versions(lignes):
    out = {}
    for ligne in lignes:
        ligne = ligne.split("#")[0].strip()
        if m := re.match(r"([A-Za-z0-9_.\-]+)\s*(.*)", ligne):
            out[m.group(1).lower()] = m.group(2).replace(" ", "")
    return out


def test_memes_versions():
    req = _versions((RACINE / "requirements.txt").read_text(encoding="utf-8").splitlines())
    pyp = tomllib.loads((RACINE / "pyproject.toml").read_text(encoding="utf-8"))
    deps = _versions(pyp["project"]["dependencies"])
    communs = req.keys() & deps.keys()
    assert "pymupdf" in communs
    assert {n: req[n] for n in communs} == {n: deps[n] for n in communs}
