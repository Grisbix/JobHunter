"""Which career sites the browser reads now, and what each one gave last time.

The browser reader (programs.scrape_jobs) took its list from the top at every run and was
stopped after 30 minutes by the application: the first fifteen sites were read four times
a day, the last fifty never (measured on 2026-12-23). The rounds are kept here, in
`_career_sites_read.json` next to the queue:

    {"https://www.kkr.com": {"lu": "2026-12-23T16:20", "offres": 3, "vides": 0,
                             "chemin": "https://www.kkr.com/careers", "refus": ""}}

The site read the longest ago comes first, so a run cut short is taken up by the next one.
A site is left alone when it was read in the last `DELAI_H` hours, for a week once it has
given nothing `VIDES_MAX` times in a row, and for `collecte.attente_refus_jours` after a
refusal. A company whose direct feed brings offers is not read a second time.
"""

import datetime
import json
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from jobhunter.log import avalee

FICHIER = "_career_sites_read.json"
DELAI_H = 20  # under a day, so that a daily run always finds the site due
VIDES_MAX = 3
DELAI_VIDE_J = 7
# A direct feed replaces the browser if it brought offers in the last days.
FLUX_VIVANT_J = 7

# Refused at every collection: their page is never opened (docs/programs.md).
REFUSES = ("glassdoor.", "indeed.", "apec.fr")

# A site whose offers come with its group's feed, or whose feed bears a longer name.
GROUPES = {
    "natixis": "bpce",
    "natixisim": "bpce",
    "banquepopulaire": "bpce",
    "zurich": "zurichinsurance",
}


def _cle_nom(nom: str) -> str:
    """« Groupe BPCE » and « BPCE », « Société Générale » and « societe-generale » are one."""
    n = unicodedata.normalize("NFKD", str(nom).casefold())
    n = "".join(c for c in n if c.isalnum() and not unicodedata.combining(c))
    return n.removeprefix("groupe") or n


def lire(chemin: Path) -> dict[str, dict[str, Any]]:
    """What each site gave last time; {} if the file is absent or unreadable."""
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def noter(
    chemin: Path, url: str, offres: int, trouve: str = "", refus: str = "", limite: bool = False
) -> None:
    """Records a site as read now. `trouve`: the page its offers were on, tried first next time.

    `limite`: the site asked to slow down (429); it is not an empty answer.
    """
    from jobhunter.storage.atomic import ecrire_json

    etat = lire(chemin)
    e = etat.get(url) or {}
    vides = int(e.get("vides") or 0)
    etat[url] = {
        "lu": datetime.datetime.now().isoformat(timespec="minutes"),
        "offres": int(offres),
        "vides": 0 if offres else vides if limite or refus else vides + 1,
        "chemin": trouve or str(e.get("chemin") or ""),
        "refus": refus,
    }
    ecrire_json(chemin, etat)


def commencer(chemin: Path, url: str) -> None:
    """Marks a site as opened now, before it is read.

    A site that hangs until the program is killed never gets its result written: without
    this, it would stay the oldest and block every following run at the same place.
    """
    from jobhunter.storage.atomic import ecrire_json

    etat = lire(chemin)
    e = etat.setdefault(url, {})
    e["lu"] = datetime.datetime.now().isoformat(timespec="minutes")
    ecrire_json(chemin, etat)


def _depuis(quand: Any, maintenant: datetime.datetime) -> datetime.timedelta | None:
    try:
        return maintenant - datetime.datetime.fromisoformat(str(quand))
    except ValueError:
        return None


def attend(e: dict[str, Any], maintenant: datetime.datetime | None = None) -> bool:
    """Is it too early to read this site again?"""
    from jobhunter import collect_policy

    age = _depuis(e.get("lu"), maintenant or datetime.datetime.now())
    if age is None or age < datetime.timedelta(0):  # never read, or a clock that went back
        return False
    if e.get("refus"):
        return age < datetime.timedelta(days=collect_policy.attente_refus_jours())
    if int(e.get("vides") or 0) >= VIDES_MAX:
        return age < datetime.timedelta(days=DELAI_VIDE_J)
    return age < datetime.timedelta(hours=DELAI_H)


def noms_par_flux(maintenant: datetime.datetime | None = None) -> set[str]:
    """The companies whose direct feed brought offers in the last days (names, compared)."""
    from jobhunter import inventory
    from jobhunter.sources import common as _commun
    from jobhunter.sources import feeds

    quand = maintenant or datetime.datetime.now()
    try:
        _commun._load_cfg()
        etat = feeds.lire(_commun.SOURCES_CFG.with_name(feeds.FICHIER))
        suspendus = feeds.suspendus()
        flux = inventory.flux_suivis(_commun.ATS_SLUGS, _commun.WORKDAY_FLUX, _commun.AUTRES_FLUX)
    except Exception:  # noqa: BLE001 — without the feeds, every site is read, as before
        avalee()
        return set()
    noms = set()
    for f in flux:
        ident = feeds.cle(f.outil, f.cle)
        age = _depuis((etat.get(ident) or {}).get("retenues_le"), quand)
        if ident not in suspendus and age and age < datetime.timedelta(days=FLUX_VIVANT_J):
            noms.add(_cle_nom(f.nom))
    return noms


def choisir(
    entrees: Iterable[dict[str, Any]],
    etat: dict[str, dict[str, Any]],
    nom_de: Any,
    par_flux: set[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """(the sites to read, the one read the longest ago first; how many were left, and why)."""
    a_lire, laisses = [], {"flux": 0, "refus": 0, "recents": 0}
    for e in entrees:
        nom = _cle_nom(nom_de(e))
        if any(h in e["domain"].lower() for h in REFUSES):
            laisses["refus"] += 1
        elif nom in par_flux or GROUPES.get(nom) in par_flux:
            laisses["flux"] += 1
        elif attend(etat.get(e["url"]) or {}):
            laisses["recents"] += 1
        else:
            a_lire.append(e)
    a_lire.sort(key=lambda e: str((etat.get(e["url"]) or {}).get("lu") or ""))
    return a_lire, laisses
