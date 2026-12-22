"""The search for seasonal work: its switch, and the words it searches with.

« serveur saisonnier » typed as a keyword misses most of the season: a site searches the
words, and most seasonal postings say « Serveur (H/F) », the season being in a field of
its own. EURES (which carries France Travail's postings) and France Travail both filter
on that field. Measured on EURES, « serveur » in Rhône-Alpes, 2026-12-22: 1 seasonal
posting in the first 50 without the filter, 45 out of 45 with it.

On when the profile says so (`collecte.saisonnier`, the switch of the Sources screen);
left unsaid, on as soon as one keyword names the season.
"""

import re
from typing import Any

from jobhunter import profile as _P
from jobhunter.sources import common as _commun

CONTRAT = "Saisonnier"
BONUS = 2.0  # set in the profile's ranking by the switch, where the user can change it
N_MOTS = 5

_RX_SAISON = re.compile(
    r"\b(?:saisonni[eè]re?s?|saison(?:\s+d['’]?\s*(?:hiver|[ée]t[ée]))?|seasonal"
    r"|saison(?:arbeit|job)|temporada)\b",
    re.I,
)
_RX_JUNIOR = re.compile(r"\bjunior\b", re.I)


def est_saisonnier(mot: str) -> bool:
    """Does this keyword name the season?"""
    return bool(_RX_SAISON.search(mot))


def actif() -> bool:
    """Is the seasonal search on for this profile?"""
    v = _P.get("collecte.saisonnier", None)
    if isinstance(v, bool):
        return v
    return any(est_saisonnier(str(m)) for m in _commun.KEYWORDS or [])


def metier(mot: str) -> str:
    """The keyword without the season: « serveur saisonnier junior » -> « serveur ».

    « junior » goes too: seasonal titles do not write it, and the search returned nothing.
    """
    return " ".join(_RX_JUNIOR.sub(" ", _RX_SAISON.sub(" ", mot)).split())


def mots(n: int = N_MOTS) -> list[str]:
    """The jobs to search among the seasonal postings, once each.

    A profile whose only keyword is « saisonnier » wants any job: [""].
    """
    tous = list(dict.fromkeys(metier(str(m)).lower() for m in _commun.KEYWORDS or []))
    return [m for m in tous if m][:n] or tous[:1]


def regler(profil: dict[str, Any], oui: bool) -> dict[str, Any]:
    """The profile with the search on or off, and the bonus that goes with it.

    The bonus is written, not implied: it shows in the Ranking card and the user's own
    value is never replaced, nor removed when the search is switched off.
    """
    p = dict(profil)
    p["collecte"] = {**(p.get("collecte") or {}), "saisonnier": oui}
    classement = dict(p.get("classement") or {})
    bonus = dict(classement.get("bonus_contrat") or {})
    if oui:
        bonus.setdefault(CONTRAT, BONUS)
    elif bonus.get(CONTRAT) == BONUS:
        del bonus[CONTRAT]
    if bonus:
        classement["bonus_contrat"] = bonus
    else:
        classement.pop("bonus_contrat", None)
    p["classement"] = classement
    if not classement:
        del p["classement"]
    return p
