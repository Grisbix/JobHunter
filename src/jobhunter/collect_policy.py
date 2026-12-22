"""How strictly the collection treats robots.txt and refusals: two profile settings.

The defaults are the engine's historical rules, so a profile that says nothing keeps
them: robots.txt is binding, and a source that refused (HTTP 403/999, CAPTCHA page)
is not asked again for 30 days (ADR 0004).

A profile can relax both, in its `collecte` section:

    "collecte": {
        "robots_txt": "indication",     # "respecter" (default) or "indication"
        "attente_refus_jours": 7        # 1 to 365, default 30
    }

"indication" makes robots.txt advisory: the guessed career paths and the probe of
careers pages are read even where robots.txt disallows them. It changes nothing
else. A refusal still stops the source at once (no loop, no change of identity,
no proxy), and every anti-bot page is still a stop. The shorter wait only brings
the next single attempt closer.

Read at each call, not at import: the app changes the profile while it runs.
"""

from __future__ import annotations

from typing import Any

from jobhunter.log import avalee

ROBOTS_RESPECTER = "respecter"
ROBOTS_INDICATION = "indication"
ATTENTE_REFUS_DEFAUT = 30
_ATTENTE_MIN, _ATTENTE_MAX = 1, 365


def _section() -> dict[str, Any]:
    """The profile's `collecte` section, or {} when there is no readable profile."""
    try:
        from jobhunter import profile

        section = profile.charger().get("collecte") or {}
    except Exception:  # noqa: BLE001 — no profile, unreadable profile: the defaults
        avalee()
        return {}
    return section if isinstance(section, dict) else {}


def robots_indicatif(section: dict[str, Any] | None = None) -> bool:
    """True when the profile makes robots.txt advisory (`collecte.robots_txt`).

    Any value other than "indication" — missing, misspelt, another type — keeps
    robots.txt binding: a typo must never relax a rule.
    """
    s = _section() if section is None else section
    valeur = s.get("robots_txt")
    return isinstance(valeur, str) and valeur.strip().lower() == ROBOTS_INDICATION


def attente_refus_jours(section: dict[str, Any] | None = None) -> int:
    """Days before a refused source is tried again (`collecte.attente_refus_jours`).

    A missing or unusable value gives 30; a number is clamped to 1..365, so a zero
    or a negative can never turn a refusal into a daily retry.
    """
    s = _section() if section is None else section
    valeur = s.get("attente_refus_jours")
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return ATTENTE_REFUS_DEFAUT
    return max(_ATTENTE_MIN, min(_ATTENTE_MAX, int(valeur)))
