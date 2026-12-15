"""The third-party notices shipped with the built application.

    uv run python tools/third_party.py            # writes dist/THIRD-PARTY-NOTICES.txt
    uv run python tools/third_party.py --liste    # one line per package, no file

Why. The installer and the MSIX carry Python and every library JobHunter needs. Their
licences ask that their notices travel with them, and one of them, PyMuPDF, is under the
GNU AGPL-3.0: JobHunter's own code stays MIT (a licence compatible with the AGPL), but
the installed application, as a whole, is distributed under the AGPL's terms — its
complete source is public on GitHub. `build.py` writes this file into dist/JobHunter,
which both installers take whole.

`COPYLEFT_ADMIS` lists the copyleft packages accepted on purpose; a new one fails
`tests/test_third_party.py`, so that no GPL-family licence arrives unnoticed.
"""

import argparse
import importlib.metadata as md
import re
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement

RACINE = Path(__file__).resolve().parent.parent
SORTIE = RACINE / "dist" / "THIRD-PARTY-NOTICES.txt"
DEPOT = "https://github.com/Grisbix/JobHunter"

# Copyleft packages bundled on purpose, with the reason. Lower-case names.
COPYLEFT_ADMIS = {
    "pymupdf": "PDF reading, preview and writing; AGPL-3.0, source of JobHunter public",
}
# Full texts a package does not ship itself: PyMuPDF's COPYING is one line naming the
# licence, while the AGPL asks that every copy come with its full text.
TEXTES_COMPLETS = {"pymupdf": RACINE / "tools" / "licenses" / "AGPL-3.0.txt"}
_COPYLEFT = re.compile(r"\b(A?GPL|LGPL|GNU (AFFERO |LESSER )?GENERAL PUBLIC)", re.I)
_FICHIER_LICENCE = re.compile(r"(licen[cs]e|copying|notice|authors)", re.I)


def _nom(d: md.Distribution) -> str:
    return re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower()


def _racines() -> list[str]:
    """The run-time requirements declared in pyproject.toml (the CI installs them, not
    the jobhunter package itself, so its metadata is not there to read)."""
    projet = tomllib.loads((RACINE / "pyproject.toml").read_text(encoding="utf-8"))
    return list(projet["project"]["dependencies"])


def dependances(exigences: list[str] | None = None) -> list[md.Distribution]:
    """The installed distributions the application needs at run time, recursively, with
    the markers of this platform (the build runs on Windows, like the application)."""
    vus: dict[str, md.Distribution] = {}
    a_voir = [Requirement(e) for e in (_racines() if exigences is None else exigences)]
    while a_voir:
        r = a_voir.pop()
        if r.marker and not r.marker.evaluate({"extra": ""}):
            continue
        try:
            d = md.distribution(r.name)
        except md.PackageNotFoundError:
            raise SystemExit(
                f"{r.name} n'est pas installé : impossible d'écrire ses avis"
            ) from None
        cle = _nom(d)
        if cle in vus:
            continue
        vus[cle] = d
        a_voir += [Requirement(b) for b in d.requires or []]
    return sorted(vus.values(), key=_nom)


def licence(d: md.Distribution) -> str:
    """The licence a distribution declares: expression, else classifier, else field."""
    m = d.metadata
    if m.get("License-Expression"):
        return str(m["License-Expression"])
    classes = [
        c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License ::")
    ]
    if classes:
        return " / ".join(classes)
    champ = (m.get("License") or "").strip().splitlines()
    if champ:
        return champ[0][:120]
    # Nothing declared (clr_loader): the title line of its licence file, e.g. "MIT License".
    for _nom_fichier, texte in textes(d):
        tete = texte.strip().splitlines()[0].strip() if texte.strip() else ""
        if tete and len(tete) < 60:
            return tete
    if vide(d):
        return VIDE
    return "not declared"


VIDE = "empty package, no code"


def vide(d: md.Distribution) -> bool:
    """A distribution that ships only its metadata: PyMuPDF 2.x requires pymupdf4llm and
    pymupdf_layout 2.x, empty placeholders against a pip upgrade bug (their code moved into
    pymupdf). Nothing of them is bundled, so there is no licence to carry."""
    fichiers = [str(f).replace("\\", "/") for f in d.files or []]
    return bool(fichiers) and all(".dist-info/" in f for f in fichiers)


def est_copyleft(d: md.Distribution) -> bool:
    m = d.metadata
    texte = " ".join([licence(d), m.get("License") or "", *(m.get_all("Classifier") or [])])
    return bool(_COPYLEFT.search(texte))


def textes(d: md.Distribution) -> list[tuple[str, str]]:
    """The licence files shipped in the distribution's metadata folder."""
    out = []
    for f in d.files or []:
        chemin = str(f)
        if ".dist-info/" in chemin.replace("\\", "/") and _FICHIER_LICENCE.search(f.name):
            try:
                out.append((f.name, f.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError):
                continue
    return out


def _python() -> tuple[str, str]:
    """Python itself, which PyInstaller bundles (python3xx.dll and its standard library)."""
    v = ".".join(map(str, sys.version_info[:3]))
    for chemin in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
        if chemin.is_file():
            return v, chemin.read_text(encoding="utf-8", errors="replace")
    return (
        v,
        "Python Software Foundation License Version 2 — https://docs.python.org/3/license.html",
    )


def avis() -> str:
    deps = dependances()
    lignes = [
        "JobHunter — third-party notices",
        "=" * 31,
        "",
        f"JobHunter's own code is under the MIT licence ({DEPOT}/blob/main/LICENSE).",
        "This application also contains the software listed below, under their own licences.",
        "",
        "PyMuPDF is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0).",
        "The installed application is therefore distributed, as a whole, under the AGPL-3.0:",
        f"its complete corresponding source code is at {DEPOT} (each release has its tag).",
        "",
        "Also bundled: the PyInstaller bootloader (GPL-2.0 with its bootloader exception,",
        "which allows distributing it with any program), and the Playwright driver, whose",
        "own notices are in its folder (playwright/driver/package/ThirdPartyNotices.txt).",
        "Node.js, downloaded on first use, ships its LICENSE in the same archive.",
        "",
        "Summary",
        "-------",
    ]
    py_v, py_texte = _python()
    lignes.append(f"Python {py_v} — PSF-2.0")
    lignes += [f"{d.metadata['Name']} {d.version} — {licence(d)}" for d in deps]
    lignes += [
        "",
        "Licence texts",
        "-------------",
        "",
        f"=== Python {py_v} ===",
        py_texte.strip(),
        "",
    ]
    for d in deps:
        corps = textes(d)
        complet = TEXTES_COMPLETS.get(_nom(d))
        if complet:
            corps.append((complet.name, complet.read_text(encoding="utf-8")))
        lignes.append(f"=== {d.metadata['Name']} {d.version} — {licence(d)} ===")
        if not corps and vide(d):
            lignes.append("(metadata only: no code of this package is bundled)")
        elif not corps:
            lignes.append("(no licence file in the package; see its project page)")
        for nom, texte in corps:
            lignes += [f"--- {nom} ---", texte.strip()]
        lignes.append("")
    return "\n".join(lignes) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--liste", action="store_true", help="the summary only, no file")
    ap.add_argument("--sortie", type=Path, default=SORTIE)
    a = ap.parse_args()
    if a.liste:
        for d in dependances():
            marque = "  COPYLEFT" if est_copyleft(d) else ""
            print(f"{d.metadata['Name']} {d.version} — {licence(d)}{marque}")
        return 0
    a.sortie.parent.mkdir(parents=True, exist_ok=True)
    a.sortie.write_text(avis(), encoding="utf-8", newline="\n")
    print(f"Avis de licences écrits : {a.sortie}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
