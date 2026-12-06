"""The installation's settings that are not the profile's: `_interface.json`.

The file lives in the MAIN folder's data (shared by every profile), next to the
interface language and the display settings that `web.api` keeps there. This module
reads and writes the keys the engine needs outside the window too (the daily pipeline
runs without it):

    sauvegarde_externe   folder for the daily off-disk copy (storage.offsite), or absent
    retention_jours      days after which an untouched offer is archived (storage.retention)

A file that exists but cannot be read is never overwritten: it holds the language and
the display settings too.
"""

import json
from pathlib import Path
from typing import Any

from jobhunter.storage import atomic

NOM = "_interface.json"


def fichier() -> Path | None:
    """The main folder's settings file; None without a data folder."""
    from jobhunter import profiles, root

    try:
        p = profiles.principale()
    except RuntimeError:
        return None
    return p / root.nom("Scripts", p) / NOM


def lire() -> dict[str, Any]:
    """The whole file; {} when absent or unreadable."""
    f = fichier()
    try:
        d = json.loads(f.read_text(encoding="utf-8")) if f else {}
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def poser(cle: str, valeur: Any) -> None:
    """Sets `cle` (None removes it), keeping the other keys.

    Raises:
        OSError: no data folder, or the file exists but cannot be read (left as is).
    """
    f = fichier()
    if f is None:
        raise OSError("dossier de données introuvable")
    try:
        tout = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        tout = {}
    except ValueError as e:
        raise OSError(f"{f.name} illisible : rien n'est écrit") from e
    if not isinstance(tout, dict):
        raise OSError(f"{f.name} : contenu inattendu, rien n'est écrit")
    if valeur is None:
        tout.pop(cle, None)
    else:
        tout[cle] = valeur
    f.parent.mkdir(parents=True, exist_ok=True)
    atomic.ecrire_json(f, tout)


def sauvegarde_externe() -> Path | None:
    """The off-disk backup folder, None when not set."""
    v = lire().get("sauvegarde_externe")
    return Path(v) if isinstance(v, str) and v.strip() else None


def retention_jours() -> int | None:
    """Days after which an untouched offer is archived, None when not set (or invalid)."""
    v = lire().get("retention_jours")
    if isinstance(v, bool) or not isinstance(v, int):
        return None
    return v if v >= 30 else None  # below a month, a slow week would lose offers
