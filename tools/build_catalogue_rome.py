"""Builds src/jobhunter/assets/rome_fr.json.gz from the ROME 4.0 open data.

The ROME (Répertoire Opérationnel des Métiers et des Emplois) is France Travail's
official list of trades: 1,900+ jobs, 14,000+ job titles, and for each job the
knowledge (savoirs) and core know-how (savoir-faire « coeur de métier ») it asks for.
It lets the first launch recognise any trade, not only the 15 families written by hand
in programs/skills_catalog.py (programs/rome_catalog.py reads it).

Source: France Travail, « ROME 4.0 », open data published under the Etalab Open
Licence 2.0 (https://www.etalab.gouv.fr/licence-ouverte-open-licence/). Download the
« fichiers CSV » archive from francetravail.io or data.gouv.fr, then:

    python tools/build_catalogue_rome.py <archive.zip>            # rewrites the asset
    python tools/build_catalogue_rome.py <archive.zip> --verifier # compares only

The asset keeps the labels as ROME writes them; programs/rome_catalog.py derives the
title forms and the search synonyms from them, so a change of rule needs no rebuild.
Rebuild when France Travail publishes a new version (a few a year).
"""

import argparse
import csv
import gzip
import io
import json
import re
import sys
import zipfile
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SORTIE = RACINE / "src" / "jobhunter" / "assets" / "rome_fr.json.gz"
# The English of the knowledge items, {French label: English}: the ROME is French only.
# Translated once (Claude, 2026-12-07), kept here so a rebuild keeps it; a label a new
# ROME version adds stays without English until translated and added to this file.
TRADUCTIONS = RACINE / "tools" / "rome_en.json.gz"

LICENCE = (
    "ROME 4.0, France Travail — Licence Ouverte / Open Licence 2.0 (Etalab), "
    "https://www.etalab.gouv.fr/licence-ouverte-open-licence/"
)


def _lire(z: zipfile.ZipFile, nom: str) -> list[dict[str, str]]:
    """The rows of unix_<nom>_v<N>_utf8.csv, whatever the version number."""
    candidats = [n for n in z.namelist() if re.fullmatch(rf"unix_{nom}_v\d+_utf8\.csv", n)]
    if len(candidats) != 1:
        raise SystemExit(f"{nom} : {len(candidats)} fichier(s) dans l'archive, 1 attendu")
    with z.open(candidats[0]) as f:
        return list(csv.DictReader(io.TextIOWrapper(f, "utf-8-sig")))


def version(z: zipfile.ZipFile) -> str:
    for n in z.namelist():
        m = re.fullmatch(r"unix_referentiel_code_rome_(v\d+)_utf8\.csv", n)
        if m:
            return m.group(1)
    raise SystemExit("referentiel_code_rome absent : ce n'est pas l'archive CSV du ROME 4.0")


def construire(z: zipfile.ZipFile, en: dict[str, str] | None = None) -> dict:
    en = en or {}
    grands = {
        r["code_grand_domaine"]: r["libelle_grand_domaine"] for r in _lire(z, "grand_domaine")
    }
    domaines = {
        r["code_domaine_professionnel"]: r["libelle_domaine_professionnel"]
        for r in _lire(z, "domaine_professionnel")
    }
    # Savoirs (rubrique 3) and savoir-faire (1); savoir-être (2) say nothing of a trade.
    items = {r["code_ogr"]: (r["libelle"], r["code_rubrique"]) for r in _lire(z, "item")}
    appellations: dict[str, list[str]] = {}
    for r in _lire(z, "referentiel_appellation"):
        # « peu usité »: titles no posting writes any more.
        if r.get("peu_usite") == "O":
            continue
        liste = appellations.setdefault(r["code_rome"], [])
        principale = r["classification"] == "PRINCIPALE"
        liste.insert(0, r["libelle_appellation_long"]) if principale else liste.append(
            r["libelle_appellation_long"]
        )
    savoirs: dict[str, list[str]] = {}
    coeur: dict[str, list[str]] = {}
    for r in _lire(z, "coherence_item"):
        lib, rub = items.get(r["code_ogr"], ("", ""))
        if rub == "3":
            savoirs.setdefault(r["code_rome"], []).append(lib)
        elif rub == "1" and r["coeur_metier"]:
            coeur.setdefault(r["code_rome"], []).append(lib)

    # One table of labels, the jobs point into it: a savoir shared by 300 jobs is
    # written once (712 Ko compressed before, see the commit).
    table: dict[str, int] = {}

    def indices(libelles: list[str]) -> list[int]:
        return [table.setdefault(lib, len(table)) for lib in sorted(set(libelles))]

    metiers = []
    for r in sorted(_lire(z, "referentiel_code_rome"), key=lambda r: r["code_rome"]):
        c = r["code_rome"]
        metiers.append(
            {
                "code": c,
                "libelle": r["libelle_rome"],
                # The professional domain is the code's first three characters (G12).
                "domaine": c[:3],
                "appellations": appellations.get(c, []),
                "savoirs": indices(savoirs.get(c, [])),
                "savoir_faire": indices(coeur.get(c, [])),
            }
        )
    return {
        "version": version(z),
        "licence": LICENCE,
        "grands_domaines": dict(sorted(grands.items())),
        "domaines": dict(sorted(domaines.items())),
        "metiers": metiers,
        # savoirs and savoir_faire are indices into this list.
        "items": list(table),
        # The same items in English, "" when not translated (a diploma: its acronym).
        "items_en": [en.get(lib, "") for lib in table],
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("archive", type=Path, help="l'archive CSV du ROME 4.0 (.zip)")
    p.add_argument("--verifier", action="store_true", help="compare sans écrire")
    a = p.parse_args()
    with zipfile.ZipFile(a.archive) as z:
        en = (
            json.loads(gzip.decompress(TRADUCTIONS.read_bytes()).decode("utf-8"))
            if TRADUCTIONS.exists()
            else {}
        )
        d = construire(z, en)
    traduits = sum(1 for x in d["items_en"] if x)
    print(f"anglais : {traduits} libellés traduits sur {len(d['items'])}")
    print(
        f"ROME {d['version']} : {len(d['metiers'])} métiers, "
        f"{sum(len(m['appellations']) for m in d['metiers'])} appellations, "
        f"{len(d['domaines'])} domaines"
    )
    texte = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    ancien = gzip.decompress(SORTIE.read_bytes()).decode("utf-8") if SORTIE.exists() else ""
    print(f"{SORTIE.name} : {'inchangé' if texte == ancien else 'changé'}")
    if not a.verifier and texte != ancien:
        # mtime=0: the same data gives the same bytes, so git sees no change.
        SORTIE.write_bytes(gzip.compress(texte.encode("utf-8"), compresslevel=9, mtime=0))
        print(f"écrit : {SORTIE} ({SORTIE.stat().st_size // 1024} Ko)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
