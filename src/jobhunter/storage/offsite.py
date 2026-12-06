"""The daily off-disk copy of what cannot be found again: the applications and the profile.

`data/_backups/` keeps seven days, on the same disk as the data: a failed disk, a
stolen laptop or a mistaken deletion of the folder takes the copies with it. An
application sent cannot be collected again (the user chose, 2026-12-06, a OneDrive
folder). Each pipeline run copies, gzip-compressed:

    applications.json   the tracked applications (the least replaceable file)
    profile.json        the profile, settings included
    Facts.json          the CV's fact bank, when there is one

into `<folder>/<data folder name>/<YYYY-MM-DD>/`, the first copy of the day winning,
thirty days kept. The API keys are never copied: they are encrypted for this computer
(api_keys) and would be useless elsewhere.
"""

import re
import shutil
from pathlib import Path

from jobhunter.storage import backups

GARDER = 30
SOUS_DOSSIER = "JobHunter_sauvegarde"


def dossier_conseille() -> Path | None:
    """`<OneDrive>/JobHunter_sauvegarde` when a OneDrive folder exists, else None."""
    import os

    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        v = os.environ.get(var)
        if v and Path(v).is_dir():
            return Path(v) / SOUS_DOSSIER
    return None


def sources(racine: Path) -> list[Path]:
    """The files copied, those that exist, for the data folder `racine`."""
    from jobhunter import root

    donnees = racine / root.nom("Scripts", racine)
    profil = racine / root.nom("profil", racine) / root.nom("profil.json", racine)
    faits = racine / "CV" / root.nom("Faits.json", racine)
    candidats = [donnees / root.nom("suivi.json", racine), profil, faits]
    return [f for f in candidats if f.is_file()]


def copier(dest: Path, racine: Path, jour: str, garder: int = GARDER) -> Path:
    """Copies `racine`'s irreplaceable files into `dest/<racine name>/<jour>/`.

    A file already copied that day is not replaced (the morning's state wins, as in
    the local backups). Older days beyond `garder` are removed — only the dated folders
    this module made, never anything else in `dest`.

    Returns:
        The day's folder.

    Raises:
        OSError: `dest` cannot be written (missing drive, OneDrive stopped…).
    """
    base = dest / racine.name
    cible = base / jour
    cible.mkdir(parents=True, exist_ok=True)
    for f in sources(racine):
        if not backups.fichier(cible, f.name):
            backups.ecrire(f, cible)
    jours = sorted(
        p for p in base.iterdir() if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)
    )
    for vieux in jours[:-garder]:
        shutil.rmtree(vieux, ignore_errors=True)
    return cible
