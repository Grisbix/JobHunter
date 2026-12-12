"""jobhunter.documents.cv_auto — Automatic CV touch-ups, without an LLM, from a fact bank.

Formerly Scripts/cv_auto.py.

WHY. An offer's CV came out of the template as is, apart from the title. A Helexia
posting (solar, Spain) received "Espagnol (débutant)" and no mention of investments
in renewables — although the user has done some. The tailor-made version written by
hand (CV/Sur_mesure) solves the case, but costs an hour and tokens per offer; the
pipeline prepares thirty a day.

THE PRINCIPLE. `CV/Faits.json` lists facts VALIDATED by the user, each with its
triggers (patterns searched in the posting) and its touch-ups (same operations as
CV/Sur_mesure). This module picks the facts the posting calls for and returns the
touch-ups. It writes NOTHING that is not in the bank: no invention possible, and the
same CV from one day to the next.

THE PAGE. Adding a line often overflows. `allegements` lists the template's lines
that can be removed, in order; `cv_une_page` removes them one by one as long as
the PDF is longer than one page. If that is not enough, it then drops the facts one by
one, the LEAST important first, before falling back to the generic CV.

PRIORITY. `priorite`: the higher, the more important. A more important fact is kept
longer when the page overflows, and, when several facts add a line after the SAME
anchor, its line comes first (right under the anchor).

Run:
  python JobHunter.pyw cv-auto --essai "posting text"     # facts kept for this text
  python JobHunter.pyw cv-auto --liste                    # the bank and its state
"""

import json
import os
import re
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from jobhunter import log as _journal
from jobhunter import root as _racine

_log = _journal.journal(__name__)


def _chemin() -> Path:
    from jobhunter import paths as chemins

    return chemins.ROOT / "CV" / _racine.nom("Faits.json")


# The meaning of `priorite` the bank is written in. 1 (no marker): before 12/12/2026,
# the only visible effect was the order under a shared anchor, and the LOWEST number
# came first. 2: the higher, the more important (kept longer, first under the anchor).
SENS_PRIORITE = 2


def migrer_priorites(b: dict[str, Any]) -> bool:
    """Rewrites an old bank's priorities in the current meaning. True if `b` changed.

    Mirroring the numbers (lowest <-> highest) gives exactly the same CV as before:
    the same lines, in the same order under each anchor (ties keep their order).
    Nothing to ask the user. A bank already marked is left as it is; an empty one is
    only marked, so the facts added later are read in the current meaning.
    """
    if not isinstance(b, dict) or b.get("sens_priorite") == SENS_PRIORITE:
        return False
    faits = [f for f in b.get("faits") or [] if isinstance(f, dict) and "priorite" in f]
    try:
        prios = [int(f["priorite"]) for f in faits]
    except (TypeError, ValueError):
        return False  # a hand-made bank we do not understand: leave it alone
    if prios:
        bas, haut = min(prios), max(prios)
        for f, p in zip(faits, prios, strict=True):
            f["priorite"] = bas + haut - p
    b["sens_priorite"] = SENS_PRIORITE
    return True


def _reecrire(path: Path, brut: str, b: dict[str, Any]) -> None:
    """Writes the migrated bank in place, in its own style, after one backup.

    Keeps the file's line endings and indentation (the user edits it by hand); the
    original stays as `<name>.bak_priorite`. Atomic: a crash leaves the old file.
    """
    sauve = path.with_name(path.name + ".bak_priorite")
    if not sauve.exists():
        sauve.write_bytes(brut.encode("utf-8"))
    lignes = brut.splitlines()
    retrait = 2
    if len(lignes) > 1:
        n = len(lignes[1]) - len(lignes[1].lstrip(" "))
        retrait = n if n > 0 else 2
    texte = json.dumps(b, ensure_ascii=False, indent=retrait) + "\n"
    if "\r\n" in brut:
        texte = texte.replace("\n", "\r\n")
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(texte.encode("utf-8"))
    os.replace(tmp, path)


@lru_cache(maxsize=1)
def banque() -> dict[str, Any]:
    """The bank, read once per process.

    {} if missing or unreadable: without a bank, the CV comes out of the template as
    before — never a blocking error. A bank written in the old meaning of
    `priorite` is migrated here, once, and written back (see `migrer_priorites`).
    """
    chemin = _chemin()
    try:
        brut = chemin.read_bytes().decode("utf-8")  # bytes: read_text hides CRLF
        b: dict[str, Any] = json.loads(brut)
    except (OSError, ValueError) as e:
        _log.info(f"  ! CV/Faits.json illisible ({type(e).__name__}) — CV sans faits automatiques")
        return {}
    if migrer_priorites(b):
        try:
            _reecrire(chemin, brut, b)
            _log.info(f"  CV/Faits.json : priorités converties au nouveau sens ({chemin.name})")
        except OSError as e:  # the CV is right anyway: the migration runs in memory
            _log.info(f"  ! CV/Faits.json non réécrit ({type(e).__name__}) — migré en mémoire")
    return b


def empreinte() -> str:
    """A fingerprint of what the bank puts in a CV: changes when a CV would change.

    Only the valid facts and the lightenings count; a `_lisez_moi` edit does not.
    """
    import hashlib

    b = banque()
    utile = {
        "faits": [f for f in b.get("faits") or [] if isinstance(f, dict) and f.get("valide")],
        "allegements": b.get("allegements") or {},
        "sens": b.get("sens_priorite"),
    }
    brut = json.dumps(utile, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()


def _motif(declencheur: str) -> str:
    r"""A trigger as written in JSON: "\bsolaire" there is a BACKSPACE then "solaire".

    The example bank itself carried two of them, so the fact never triggered, with no
    error. In a trigger, the backspace can only be a word boundary meant as \b.
    """
    return declencheur.replace("\x08", r"\b")


def faits_retenus(texte: str | None, b: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The valid facts one of whose triggers appears in `texte`, by priority."""
    b = banque() if b is None else b
    t = texte or ""
    out = []
    for f in b.get("faits", []):
        if not f.get("valide"):
            continue
        if any(re.search(_motif(d), t, re.I) for d in f.get("declencheurs", [])):
            out.append(f)
    out.sort(key=lambda f: -int(f.get("priorite", 0)))
    return out


def retouches(
    texte: str | None,
    langue: str = "fr",
    allege: int = 0,
    b: dict[str, Any] | None = None,
    retire: int = 0,
) -> dict[str, Any]:
    """Touch-ups in the CV/Sur_mesure format for a posting.

    `allege`: number of `allegements` lines to remove (0 = none).
    `retire`: number of facts to leave out, the least important first (0 = none).
    Only the facts that have touch-ups in `langue` count.
    """
    b = banque() if b is None else b
    r: dict[str, list[Any]] = {"remplace": [], "ajoute_apres": [], "supprime": [], "faits": []}
    utiles = [f for f in faits_retenus(texte, b) if f.get(langue)]  # most important first
    if retire > 0:
        utiles = utiles[: max(0, len(utiles) - retire)]
    for f in utiles:
        for op in f[langue]:
            if op.get("op") == "remplace":
                r["remplace"].append([op["ancre"], op["texte"]])
            elif op.get("op") == "ajoute_apres":
                r["ajoute_apres"].append([op["ancre"], op["texte"]])
        r["faits"].append(f["id"])
    # Each `ajoute_apres` goes RIGHT UNDER its anchor, so the last one applied ends
    # first: apply the least important first, and the most important line comes
    # out right under the anchor (two facts on one anchor came out upside down).
    r["ajoute_apres"].reverse()
    r["supprime"] = list((b.get("allegements") or {}).get(langue, []))[: max(0, allege)]
    return r


def nb_faits(texte: str | None, langue: str = "fr", b: dict[str, Any] | None = None) -> int:
    """Number of facts the posting calls for that have touch-ups in `langue`."""
    return len(retouches(texte, langue, b=b)["faits"])


def nb_allegements(langue: str = "fr", b: dict[str, Any] | None = None) -> int:
    """Number of lines that `cv_une_page` can remove to fit on one page.

    Args:
        langue: "fr" or "en".
        b: the fact bank; None = the one in CV/Faits.json.

    Returns:
        The number of available lightenings.
    """
    b = banque() if b is None else b
    return len((b.get("allegements") or {}).get(langue, []))


def main(argv: Sequence[str] | None = None) -> int:
    """Command line: lists the fact bank or tries a posting."""
    import argparse

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper
    ap = argparse.ArgumentParser()
    ap.add_argument("--essai", default="", help="texte d'annonce a tester")
    ap.add_argument("--langue", default="fr")
    ap.add_argument("--liste", action="store_true")
    a = ap.parse_args(argv)
    b = banque()
    if a.liste or not a.essai:
        if not b.get("faits"):
            print("Aucun fait dans CV/Facts.json : le CV part tel que le modele.")  # noqa: T201
        for f in b.get("faits", []):
            etat = "valide " if f.get("valide") else "A VALIDER"
            print(  # noqa: T201
                f"  [{etat}] {f['id']:28} prio {f.get('priorite', 0):>2} · "
                f"{len(f.get('declencheurs', []))} declencheurs"
            )
        return 0
    r = retouches(a.essai, a.langue)
    print("faits retenus :", r["faits"] or "aucun")  # noqa: T201
    for x in r["ajoute_apres"]:
        print("  + ", x[1])  # noqa: T201
    for x in r["remplace"]:
        print("  ~ ", x[1])  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
