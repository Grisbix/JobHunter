"""Regenerates the package's company directories.

Source: the jobsync project (github.com/Gsync/jobsync, MIT licence), at a pinned commit
so that a regeneration gives the same file. Each entry is validated (non-empty name,
job board identifier safe for a URL); a doubtful entry is dropped.

Second source: the companies career-ops tracks (github.com/career-ops-hq/career-ops, MIT
licence, `templates/portals.example.yml`), also at a pinned commit, kept when their
careers or API link gives a feed JobHunter reads (inventory.flux_depuis_url):
`career-ops.json`, [name, tool, identifier].

Third source: ats-scrapers (github.com/kalil0321/ats-scrapers, MIT licence,
`ats-companies/<tool>.csv`), at a pinned commit, for the tools JobHunter follows, Workday
included (identifier `tenant.wd3/site`): `ats-scrapers-<tool>.json`, [name, identifier].

Fourth source: the career-ops employer registry (same repository, `employers/`, CC BY 4.0,
`directories/LICENSE-career-ops-employers.txt`), at a pinned commit, for the three tools the
other lists leave out: SuccessFactors, Phenom and Oracle Recruiting, which most large
European groups use. `registry-<tool>.json`, [name, key], the key as `autres_flux` writes it.

    uv run python tools/directories.py            # regenerates src/jobhunter/sources/directories/
    uv run python tools/directories.py --verifier # fails if the files differ
"""

import argparse
import json
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

COMMIT = "2bd2284879d2037883cbd21ee3283cf27138a671"
OUTILS = ("lever", "ashby", "greenhouse")
SOURCE = "https://raw.githubusercontent.com/Gsync/jobsync/{commit}/src/lib/scraper/{outil}/companies.json"
COMMIT_CO = "b5e4c26f21efee31559296495d794c9a9564a714"
SOURCE_CO = "https://raw.githubusercontent.com/career-ops-hq/career-ops/{commit}/templates/portals.example.yml"
COMMIT_AS = "ccbd695fe7f40a10862f74039bc53c7f72d50bd1"
OUTILS_AS = (
    "greenhouse",
    "lever",
    "ashby",
    "recruitee",
    "smartrecruiters",
    "teamtailor",
    "workable",
    "personio",
    "breezy",
    "workday",
)
SOURCE_AS = (
    "https://raw.githubusercontent.com/kalil0321/ats-scrapers/{commit}/ats-companies/{outil}.csv"
)
COMMIT_REG = "1712521498554d4a3ce9e306e8435dc5f3538930"
API_REG = "https://api.github.com/repos/career-ops-hq/career-ops/contents/employers/boards/{ats}?ref={commit}"
# The registry's name of each tool, and JobHunter's.
OUTILS_REG = {"successfactors": "sfrss", "phenom": "phenom", "oraclecloud": "oracle"}
DEST = Path(__file__).resolve().parent.parent / "src" / "jobhunter" / "sources" / "directories"
_RX_JETON = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def nettoyer(brut: object) -> list[list[str]]:
    """Keeps the valid entries, without duplicate identifiers, sorted by name.

    Args:
        brut: the jobsync JSON, a list of {"name", "token"}.

    Returns:
        [[name, identifier], ...]
    """
    if not isinstance(brut, list):
        raise ValueError("annuaire : une liste était attendue")
    vus: set[str] = set()
    sortie = []
    for e in brut:
        if not isinstance(e, dict):
            continue
        nom = " ".join(str(e.get("name") or "").split())
        jeton = str(e.get("token") or "").strip()
        if not nom or len(nom) > 120 or not _RX_JETON.match(jeton) or jeton.lower() in vus:
            continue
        vus.add(jeton.lower())
        sortie.append([nom, jeton])
    return sorted(sortie, key=lambda x: (x[0].casefold(), x[1]))


def depuis_career_ops(portails: object) -> list[list[str]]:
    """The tracked companies whose link gives a feed, [[name, tool, identifier], ...].

    Args:
        portails: career-ops' portals.yml, read as YAML.
    """
    sys.path.insert(0, str(DEST.parents[2]))
    from jobhunter import inventory

    if not isinstance(portails, dict):
        raise ValueError("career-ops : un dictionnaire était attendu")
    vus: set[tuple[str, str]] = set()
    sortie = []
    for e in portails.get("tracked_companies") or []:
        if not isinstance(e, dict):
            continue
        nom = " ".join(str(e.get("name") or "").split())
        trouve = None
        for cle in ("api", "careers_url"):
            trouve = trouve or inventory.flux_depuis_url(str(e.get(cle) or ""))
        if not nom or len(nom) > 120 or not trouve or trouve[0] == "workday":
            continue
        outil, jeton = trouve[0], str(trouve[1])
        if not _RX_JETON.match(jeton) or (outil, jeton.lower()) in vus:
            continue
        vus.add((outil, jeton.lower()))
        sortie.append([nom, outil, jeton])
    return sorted(sortie, key=lambda x: (x[0].casefold(), x[1], x[2]))


def depuis_ats_scrapers(outil: str, csv_texte: str) -> list[list[str]]:
    """The rows of one ats-scrapers CSV whose URL gives a feed of `outil`.

    Args:
        outil: the tool the CSV is for ("greenhouse", "workday"…).
        csv_texte: the CSV, columns name, slug, url.

    Returns:
        [[name, tool, identifier], ...]; a Workday identifier is `tenant.wd3/site`.
    """
    import csv
    import io

    sys.path.insert(0, str(DEST.parents[2]))
    from jobhunter import inventory

    vus: set[str] = set()
    sortie = []
    for e in csv.DictReader(io.StringIO(csv_texte)):
        nom = " ".join(str(e.get("name") or "").split())
        trouve = inventory.flux_depuis_url(str(e.get("url") or ""))
        if not nom or len(nom) > 120 or not trouve or trouve[0] != outil:
            continue
        if outil == "workday":
            tenant, wd, site = trouve[1]
            jeton = f"{tenant}.{wd}/{site}"
            if not re.fullmatch(r"[a-z0-9-]+\.wd\d+/[A-Za-z0-9_-]+", jeton):
                continue
        else:
            jeton = str(trouve[1])
            if not _RX_JETON.match(jeton):
                continue
        if jeton.lower() in vus:
            continue
        vus.add(jeton.lower())
        sortie.append([nom, outil, jeton])
    return sortie


def depuis_registre(ats: str, lignes: str) -> list[list[str]]:
    """The active boards of one registry tool, [[name, key], ...], sorted by name.

    Args:
        ats: the registry's name of the tool ("successfactors", "phenom", "oraclecloud").
        lignes: its .ndjson files, put end to end.

    Returns:
        The key is the site's host, or « host|site » for Oracle.
    """
    forme = re.compile(
        r"[a-z0-9.-]+\.[a-z]{2,}/[A-Za-z0-9_-]+"
        if ats == "oraclecloud"
        else r"[a-z0-9.-]+\.[a-z]{2,}"
    )
    vus: set[str] = set()
    sortie = []
    for ligne in lignes.splitlines():
        if not ligne.strip():
            continue
        e = json.loads(ligne)
        nom = " ".join(str(e.get("name") or "").split())
        cle = str(e.get("board") or "")
        if e.get("retired") or not nom or len(nom) > 120 or not forme.fullmatch(cle):
            continue
        cle = cle.replace("/", "|")
        if cle.lower() in vus:
            continue
        vus.add(cle.lower())
        sortie.append([nom, cle])
    return sorted(sortie, key=lambda x: (x[0].casefold(), x[1]))


def lire_registre(ats: str) -> str:
    """The .ndjson files of one registry tool at the pinned commit, end to end."""
    with urllib.request.urlopen(API_REG.format(ats=ats, commit=COMMIT_REG), timeout=30) as r:  # nosec B310
        fichiers = [
            f["download_url"] for f in json.loads(r.read()) if f["name"].endswith(".ndjson")
        ]

    def lire(url: str) -> str:
        if not url.startswith("https://raw.githubusercontent.com/"):
            raise ValueError(f"registre : adresse inattendue {url}")
        with urllib.request.urlopen(url, timeout=30) as r:  # nosec B310  (https fixe)
            return str(r.read().decode("utf-8"))

    with ThreadPoolExecutor(max_workers=6) as ex:
        return "\n".join(ex.map(lire, fichiers))


def texte(entrees: list[list[str]]) -> str:
    """One entry per line: readable in a diff, compact."""
    lignes = ",\n".join(json.dumps(e, ensure_ascii=False) for e in entrees)
    return "[\n" + lignes + "\n]\n"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--verifier", action="store_true")
    a = ap.parse_args()
    ecarts = 0
    for outil in OUTILS:
        url = SOURCE.format(commit=COMMIT, outil=outil)
        with urllib.request.urlopen(url, timeout=30) as r:  # nosec B310  (https fixe)
            entrees = nettoyer(json.loads(r.read().decode("utf-8")))
        cible = DEST / f"{outil}.json"
        neuf = texte(entrees)
        if a.verifier:
            if not cible.exists() or cible.read_text(encoding="utf-8") != neuf:
                print(f"✗ {cible.name} diffère de jobsync@{COMMIT[:7]}")
                ecarts += 1
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_bytes(neuf.encode("utf-8"))
        print(f"✓ {outil:<11} {len(entrees):>5} entreprises → {cible.name}")
    import yaml

    with urllib.request.urlopen(SOURCE_CO.format(commit=COMMIT_CO), timeout=30) as r:  # nosec B310
        entrees = depuis_career_ops(yaml.safe_load(r.read().decode("utf-8")))
    cible, neuf = DEST / "career-ops.json", texte(entrees)
    if a.verifier:
        if not cible.exists() or cible.read_text(encoding="utf-8") != neuf:
            print(f"✗ {cible.name} diffère de career-ops@{COMMIT_CO[:7]}")
            ecarts += 1
    else:
        cible.write_bytes(neuf.encode("utf-8"))
        print(f"✓ career-ops  {len(entrees):>5} entreprises → {cible.name}")
    for outil in OUTILS_AS:
        with urllib.request.urlopen(  # nosec B310  (https fixe)
            SOURCE_AS.format(commit=COMMIT_AS, outil=outil), timeout=60
        ) as r:
            lignes = depuis_ats_scrapers(outil, r.read().decode("utf-8"))
        # One file per tool, [name, identifier]: each stays under the 1 MB hook limit.
        entrees = sorted(([n, j] for n, _, j in lignes), key=lambda x: (x[0].casefold(), x[1]))
        cible, neuf = DEST / f"ats-scrapers-{outil}.json", texte(entrees)
        if a.verifier:
            if not cible.exists() or cible.read_text(encoding="utf-8") != neuf:
                print(f"✗ {cible.name} diffère de ats-scrapers@{COMMIT_AS[:7]}")
                ecarts += 1
            continue
        cible.write_bytes(neuf.encode("utf-8"))
        print(f"✓ ats-scrapers {outil:<15} {len(entrees):>5} entreprises → {cible.name}")
    for ats, outil in OUTILS_REG.items():
        entrees = depuis_registre(ats, lire_registre(ats))
        cible, neuf = DEST / f"registry-{outil}.json", texte(entrees)
        if a.verifier:
            if not cible.exists() or cible.read_text(encoding="utf-8") != neuf:
                print(f"✗ {cible.name} diffère de career-ops@{COMMIT_REG[:7]}")
                ecarts += 1
            continue
        cible.write_bytes(neuf.encode("utf-8"))
        print(f"✓ registre     {outil:<15} {len(entrees):>5} entreprises → {cible.name}")
    return 1 if ecarts else 0


if __name__ == "__main__":
    sys.exit(main())
