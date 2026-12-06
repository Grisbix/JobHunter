"""Archiving the offers nobody touched for a long time: the queue stops growing forever.

The queue kept every offer ever collected (23,000 and more in a real folder, 2026-12-06):
the availability check only removes the offers it can prove closed. With
`retention_jours` set (app_settings; the user chose 90 days), an offer is archived
when ALL of this holds:

- its source has not served it again for that long (`vu_le`, else its collection date);
- nothing was done with it: no CV, no letter, no action, its status still the
  collection's (« Scan … » or empty);
- it is not in `applications.json` (an offer applied to is never moved: AGENTS.md);
- it is an offer, not a saved search (`url_type` RECHERCHE).

Archived means moved, not deleted: the offers, with their posting's text, go to
`data/_archives/offres_<YYYY-MM>.json.gz` (one file per month of archiving), written
BEFORE the queue is rewritten. If the archive cannot be written, the queue is not
touched.
"""

import datetime
import gzip
import json
import os
from pathlib import Path
from typing import Any

from jobhunter.storage import applications as suivi_io
from jobhunter.storage import queue as queue_io
from jobhunter.types import Offre

DOSSIER = "_archives"


def _date(o: Offre) -> str:
    """The last day the offer was seen: `vu_le`, else its collection date (ISO)."""
    vues = [str(o.get(k) or "")[:10] for k in ("vu_le", "process")]
    statut = str(o.get("statut") or "")
    if statut.startswith("Scan "):
        vues.append(statut[5:15])
    return max((v for v in vues if len(v) == 10 and v[4] == "-"), default="")


def intacte(o: Offre) -> bool:
    """Nothing was done with the offer: no document, no action, the collection's status."""
    statut = str(o.get("statut") or "")
    return (
        not o.get("cv")
        and not o.get("lettre")
        and not str(o.get("action") or "").strip()
        and (not statut or statut.startswith("Scan"))
        and o.get("url_type") != "RECHERCHE"
    )


def a_archiver(o: Offre, suivi: dict[str, Any], seuil: str) -> bool:
    """`o` is older than `seuil` (ISO date), untouched and not applied to."""
    if queue_io.oid(o) in suivi or not intacte(o):
        return False
    vue = _date(o)
    return bool(vue) and vue < seuil


def _ajouter(archive: Path, offres: list[Offre]) -> None:
    """Appends `offres` to the gzip JSON list `archive`, atomically."""
    deja: list[Offre] = []
    if archive.exists():
        with gzip.open(archive, "rt", encoding="utf-8") as f:
            deja = json.load(f)
        if not isinstance(deja, list):
            raise ValueError(f"{archive.name} : contenu inattendu")
    tmp = archive.with_name(archive.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(deja + offres, f, ensure_ascii=False)
    os.replace(tmp, archive)


def archiver(jours: int, aujourd_hui: str | None = None, dossier: Path | None = None) -> int:
    """Moves the offers untouched for `jours` days to the month's archive.

    Args:
        jours: the retention, in days (30 at least).
        aujourd_hui: ISO date of today (tests); the system's by default.
        dossier: the archive folder; `<data>/_archives` by default.

    Returns:
        The number of offers archived.

    Raises:
        ValueError: `jours` below 30, or an existing archive is not a list.
        OSError: the archive cannot be read or written — the queue is then left as it was.
        SuiviIllisible: applications.json cannot be read — nothing is archived blind.
    """
    if jours < 30:
        raise ValueError("rétention de 30 jours au moins")
    from jobhunter import root

    jour = datetime.date.fromisoformat(aujourd_hui) if aujourd_hui else datetime.date.today()
    seuil = (jour - datetime.timedelta(days=jours)).isoformat()
    suivi = suivi_io.charger(strict=True)  # unreadable: stop, never archive blind
    dossier = dossier or root.scripts() / DOSSIER
    with queue_io.transaction(descriptions=True) as q:
        partants = [o for o in q if a_archiver(o, suivi, seuil)]
        if not partants:
            return 0
        dossier.mkdir(parents=True, exist_ok=True)
        # The archive first: an exception here cancels the transaction.
        _ajouter(dossier / f"offres_{jour:%Y-%m}.json.gz", partants)
        ids = {id(o) for o in partants}
        q[:] = [o for o in q if id(o) not in ids]
    return len(partants)
