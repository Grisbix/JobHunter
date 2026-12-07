"""Builds the French geography of src/jobhunter/assets: lieux_fr.txt.gz and geo_fr.json.gz.

lieux_fr.txt.gz: the names that make a place French (zones.lieu_francais).
geo_fr.json.gz: regions, departments and communes with their department and population,
for the place picker (search_settings.chercher_lieux) and the department of a commune
named without its number (zones._departement).

Source: the State's Géo API (geo.api.gouv.fr, INSEE's official geographic code,
Etalab open licence): every commune, department and region, plus the former regions
the communes merged since 2015,
and the English names job sites write. One key per line, as zones._cle_lieu makes it.

    python tools/lieux_fr.py            # downloads and rewrites both files
    python tools/lieux_fr.py --verifier # says how many names and whether they changed

Rebuild when INSEE merges communes (a few dozen a year): a name that disappears only
loses its French clue, the department number still gives it.
"""

import argparse
import gzip
import json
import sys
import urllib.request
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))

from jobhunter.scoring import zones  # noqa: E402

API = "https://geo.api.gouv.fr"
SORTIE = RACINE / "src" / "jobhunter" / "assets" / zones.LIEUX_FR
SORTIE_GEO = RACINE / "src" / "jobhunter" / "assets" / zones.GEO_FR

# Regions before 2016 and the English names, still written by job sites.
EN_PLUS = (
    "Alsace", "Aquitaine", "Auvergne", "Basse-Normandie", "Haute-Normandie", "Bourgogne",
    "Champagne-Ardenne", "Franche-Comté", "Languedoc", "Languedoc-Roussillon", "Limousin",
    "Lorraine", "Midi-Pyrénées", "Nord-Pas-de-Calais", "Picardie", "Poitou-Charentes",
    "Rhône-Alpes", "Provence", "Côte d'Azur", "PACA", "Brittany", "Normandy", "Burgundy",
    "Corsica", "Occitania", "Greater Paris", "Paris Region", "Paris Area",
    "Paris Metropolitan Area", "La Défense", "Sophia Antipolis", "Marne-la-Vallée",
    "Roissy", "Paris-Saclay", "Plateau de Saclay",
)  # fmt: skip


def _noms(chemin: str) -> list[str]:
    with urllib.request.urlopen(f"{API}/{chemin}?fields=nom&format=json", timeout=60) as r:
        return [x["nom"] for x in json.load(r)]


def cles() -> list[str]:
    noms = (
        _noms("communes")
        # the communes merged since 2015 (« Lamballe », « Annecy-le-Vieux »): still written
        + _noms("communes_associees_deleguees")
        + _noms("departements")
        + _noms("regions")
        + list(EN_PLUS)
    )
    return sorted({k for n in noms if len(k := zones._cle_lieu(n)) >= 3})


def _api(chemin: str) -> list[dict]:
    with urllib.request.urlopen(f"{API}/{chemin}", timeout=60) as r:
        return list(json.load(r))


def geo() -> dict[str, list[list[object]]]:
    """{"regions": [[code, nom]], "departements": [[code, nom, region]],
    "communes": [[nom, departement, population]]}, sorted: same data, same bytes."""
    regions = _api("regions?fields=nom,code")
    deps = _api("departements?fields=nom,code,codeRegion")
    communes = _api("communes?fields=nom,codeDepartement,population&format=json")
    return {
        "regions": sorted([r["code"], r["nom"]] for r in regions),
        "departements": sorted([d["code"], d["nom"], d["codeRegion"]] for d in deps),
        "communes": sorted(
            [c["nom"], c["codeDepartement"], int(c.get("population") or 0)]
            for c in communes
            if c.get("codeDepartement")
        ),
    }


def _ecrire(sortie: Path, texte: str, verifier: bool) -> None:
    ancien = gzip.decompress(sortie.read_bytes()).decode("utf-8") if sortie.exists() else ""
    print(f"{sortie.name} : {'inchangé' if texte == ancien else 'changé'}")
    if not verifier and texte != ancien:
        # mtime=0: the same data gives the same bytes, so git sees no change.
        sortie.write_bytes(gzip.compress(texte.encode("utf-8"), compresslevel=9, mtime=0))
        print(f"écrit : {sortie}")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--verifier", action="store_true", help="compare sans écrire")
    a = p.parse_args()
    neuves = cles()
    print(f"{len(neuves)} noms")
    _ecrire(SORTIE, "\n".join(neuves) + "\n", a.verifier)
    g = geo()
    print(
        f"{len(g['regions'])} régions, {len(g['departements'])} départements, "
        f"{len(g['communes'])} communes"
    )
    _ecrire(SORTIE_GEO, json.dumps(g, ensure_ascii=False, separators=(",", ":")), a.verifier)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
