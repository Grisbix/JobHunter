"""What the morning collection wants the user to look at, in a form the app can show.

The run used to end on « ok » while no PDF came out for five days, and while the V.I.E
source brought nothing for three weeks (December 2026): both were lines of a log nobody
reads. The pipeline now records them in `_derniere_collecte.json` (collect_state) and
the application words them, in its own language.

An alert is a small dict: `code` (see the constants), `depuis` (ISO date it began) and
what its sentence needs (`source`, `n`).
"""

import datetime
from collections.abc import Iterable
from typing import Any

PDF = "pdf"  # documents left in Word format: n
MUETTE = "muette"  # a source that used to bring offers and stopped: source, n
JAMAIS = "jamais"  # a source that never brought anything: source, n
REFUSEE = "refusee"  # a source refused at each of its last collections: source, n

SERIE = 5  # empty collections in a row before a source is called silent
RECENT_JOURS = 7  # a source not run since then was switched off: nothing to say

NOUVELLE_JOURS = 14  # on the home screen that long, then only in Maintenance

TEXTES = {
    PDF: "{n} document(s) sans PDF : LibreOffice ne convertit plus",
    MUETTE: "{source} n'a plus rien ramené depuis {n} collectes (le {depuis})",
    JAMAIS: "{source} n'a jamais rien ramené en {n} collectes : clé ou réglage à vérifier",
    REFUSEE: "{source} est refusée depuis {n} collectes (le {depuis})",
}


def texte(alerte: dict[str, Any]) -> str:
    """The alert as one French sentence, for the log."""
    modele = TEXTES.get(str(alerte.get("code")), "{code}")
    return modele.format(**{"source": "?", "n": 0, "depuis": "?", **alerte})


def sources(
    lignes: Iterable[dict[str, Any]], aujourd_hui: datetime.date | None = None
) -> list[dict[str, Any]]:
    """The sources that went silent, never worked, or are refused every time.

    Args:
        lignes: the yield log, oldest first (`source_yield.lire_journal`).
        aujourd_hui: the current day (tests).

    Returns:
        One alert per source, most recent first. A rate limit (« limité ») is not one:
        it is waited out, and the pass resumes by itself.
    """
    from jobhunter.sources.source_yield import LIMITE, REFUSE

    jour = aujourd_hui or datetime.date.today()
    limite = (jour - datetime.timedelta(days=RECENT_JOURS)).isoformat()
    vues: dict[str, list[tuple[str, int, str]]] = {}
    for ligne in lignes:
        le = str(ligne.get("le") or "")[:10]
        for nom, m in (ligne.get("sources") or {}).items():
            if not isinstance(m, dict):
                continue
            try:
                ramenees = int(m.get("ramenees") or 0)
            except (TypeError, ValueError):
                continue
            vues.setdefault(nom, []).append((le, ramenees, str(m.get("verdict") or "")))
    sortie: list[dict[str, Any]] = []
    for nom, v in vues.items():
        if v[-1][0] < limite:
            continue
        serie: list[tuple[str, int, str]] = []
        for x in reversed(v):
            if x[1]:
                break
            serie.append(x)
        if len(serie) < SERIE:
            continue
        verdicts = {x[2] for x in serie[:SERIE]}
        if verdicts == {REFUSE}:
            code = REFUSEE
        elif LIMITE in verdicts:
            continue
        else:
            code = JAMAIS if len(serie) == len(v) else MUETTE
        sortie.append({"code": code, "source": nom, "n": len(serie), "depuis": serie[-1][0]})
    return sorted(sortie, key=lambda a: (a["depuis"], a["source"]), reverse=True)


def recentes(alertes: Any, aujourd_hui: datetime.date | None = None) -> list[dict[str, Any]]:
    """The alerts that began lately: the ones for the home screen.

    A source silent for months stays in Maintenance, under « Dernière collecte »; on the
    home screen every day, it would only teach the user to stop reading the line.
    """
    jour = aujourd_hui or datetime.date.today()
    limite = (jour - datetime.timedelta(days=NOUVELLE_JOURS)).isoformat()
    if not isinstance(alertes, list):
        return []
    return [a for a in alertes if isinstance(a, dict) and str(a.get("depuis") or "") >= limite]
