"""Yield of each collection source: what it brings, and why not more.

Part of jobhunter.sources. An empty collection has opposite causes: nothing new to
take, or a refusal of entry. This module measures each source call during the
collection (duration, offers brought back, incidents that occurred during THAT call); the merge
adds the new and relevant offers. Each source gets a verdict:

refusé          refusal of entry (401, 403, 999, CAPTCHA, anti-bot challenge) and nothing brought back
limité          rate limit (429) met: the source throttled, the pass is partial
partiel         errors (timeout, network), but offers all the same
rien à prendre  no offer and no incident: a calm day
ok              offers, without incident

One line per collection goes into `Scripts/_rendement.jsonl`; `python JobHunter.pyw
rendement` sums it up over the last days.

Decision: docs/adr/0004-429-wait-403-stop.md
"""

import collections
import datetime
import json
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from jobhunter import run_id as _execution
from jobhunter.network import INCIDENTS

REFUSE, LIMITE, PARTIEL, VIDE, OK = "refusé", "limité", "partiel", "rien à prendre", "ok"
_RX_REFUS = re.compile(r"\b(?:401|403|999)\b|captcha|challenge|anti-?bot|bloqu|refus", re.I)
_RX_LIMITE = re.compile(r"\b429\b")

# Measurements of the current collection: {source: {"ramenees", "duree", "incidents"}}.
MESURES: dict[str, dict[str, Any]] = {}

# A SOURCE THAT BRINGS NOTHING STOPS EARLY. Measured on 2026-11-04: eFC read 30 postings
# in 418 s for 1 new offer, WTJ 210 s for none. A source that reads unit by unit (a
# posting, a page) asks `garde().continuer(new)` before the next one; it is told to
# stop after BUDGET seconds (0: no cap) or after VIDES units in a row without a new
# offer (0: never). The reason goes into the summary next to the verdict.
BUDGET = 0.0
VIDES = 3
ARRET_BUDGET, ARRET_VIDE = "budget", "rendement nul"


class Garde:
    """The time and yield cap of the source being measured (see BUDGET, VIDES)."""

    def __init__(self, nom: str = "", debut: float | None = None) -> None:
        """A cap for `nom`, counted from `debut` (now by default)."""
        self.nom = nom
        self.debut = time.monotonic() if debut is None else debut
        self.vides = 0
        self.arret = ""

    def continuer(self, nouvelles: int | None = None) -> bool:
        """May the source read its next unit? `nouvelles`: new offers of the last one."""
        if nouvelles is not None:
            self.vides = 0 if nouvelles else self.vides + 1
        if self.nom and not self.arret:
            if BUDGET and time.monotonic() - self.debut >= BUDGET:
                self.arret = ARRET_BUDGET
            elif VIDES and self.vides >= VIDES:
                self.arret = ARRET_VIDE
        return not self.arret


def cle_offre(entreprise: Any, poste: Any) -> str:
    """The key by which the merge recognises an offer already in the queue."""
    from jobhunter.text import cle

    return cle(str(entreprise or "")) + "|" + cle(str(poste or ""))


_GARDE: Garde | None = None


def garde() -> Garde:
    """The cap of the source `mesurer` is running; outside of it, one that never stops."""
    return _GARDE or Garde()


# PROGRESS LINES, read by the application (app.progress) to show each source's state
# while the collection runs, without a console:
#   »» source linkedin début
#   »» source linkedin fin ok 693 412.0
#   »» bilan 136 nouvelles
# and, before the first source, the sources the run will call with their usual
# duration in seconds (absent when never measured), for a percentage and a time left:
#   »» plan ats:35.2 linkedin:412.0 vie
# Plain text: in a terminal or a log, they read as what they are.
PROGRES = "»» "


def progres(texte: str) -> None:
    """Prints one progress line, at once (the application reads it as it comes)."""
    print(PROGRES + texte, flush=True)  # noqa: T201


def durees_habituelles(lignes: Iterable[dict[str, Any]], n: int = 5) -> dict[str, float]:
    """Median duration (s) of each source over its last `n` measured collections."""
    vues: dict[str, list[float]] = {}
    for ligne in lignes:
        for nom, m in (ligne.get("sources") or {}).items():
            try:
                duree = float(m["duree"])
            except (KeyError, TypeError, ValueError):
                continue
            vues.setdefault(nom, []).append(duree)
    sortie = {}
    for nom, d in vues.items():
        d = sorted(d[-n:])
        sortie[nom] = d[len(d) // 2]
    return sortie


# Spacing of sources that bring nothing to THIS profile (--espacer, daily pipeline).
# The log is per profile folder, so a source dead for one job stays daily for another.
# Decided on the last ESPACE_FENETRE measured runs of the source, never fewer:
#   no pertinent offer at all                 -> once every ESPACE_NUL days;
#   over ESPACE_COUT s of collection per one  -> once every ESPACE_FAIBLE days.
# A spaced source that finds something again goes back to daily by itself: its
# window then holds a pertinent offer. LinkedIn searches "since the last search,
# 7 days at most": three days apart, it still sees every offer, only later.
ESPACE_FENETRE = 14
ESPACE_NUL = 7
ESPACE_FAIBLE = 3
ESPACE_COUT = 1800.0


def espacees(
    lignes: Iterable[dict[str, Any]], aujourd_hui: datetime.date | None = None
) -> dict[str, tuple[int, str]]:
    """The sources to skip today: {name: (days between two runs, reason)}.

    Only runs that carry `pertinentes` count (older log lines lack it: they
    would read as zero). A source not run for `days` days is not skipped.
    """
    jour = aujourd_hui or datetime.date.today()
    vues: dict[str, list[tuple[str, int, float]]] = {}
    for ligne in lignes:
        le = str(ligne.get("le") or "")[:10]
        for nom, m in (ligne.get("sources") or {}).items():
            if not isinstance(m, dict) or "pertinentes" not in m:
                continue
            try:
                vues.setdefault(nom, []).append(
                    (le, int(m["pertinentes"] or 0), float(m.get("duree") or 0))
                )
            except (TypeError, ValueError):
                continue
    sortie: dict[str, tuple[int, str]] = {}
    for nom, v in vues.items():
        if len(v) < ESPACE_FENETRE:
            continue
        fenetre = v[-ESPACE_FENETRE:]
        pert = sum(p for _l, p, _d in fenetre)
        duree = sum(d for _l, _p, d in fenetre)
        if pert == 0:
            jours, raison = ESPACE_NUL, f"aucune offre pertinente sur {len(fenetre)} collectes"
        elif duree / pert > ESPACE_COUT:
            jours = ESPACE_FAIBLE
            raison = f"{pert} offre(s) pertinente(s) pour {duree / 60:.0f} min sur {len(fenetre)} collectes"
        else:
            continue
        try:
            derniere = datetime.date.fromisoformat(fenetre[-1][0])
        except ValueError:
            continue
        if (jour - derniere).days < jours:
            sortie[nom] = (jours, raison)
    return sortie


def plan(noms: Iterable[str], durees: dict[str, float]) -> None:
    """Announces the sources of the run, each with its usual duration when known."""
    morceaux = [f"{n}:{durees[n]:.1f}" if n in durees else n for n in noms]
    progres("plan " + " ".join(morceaux))


def instantane() -> dict[str, dict[str, int]]:
    """Copy of the collection's incidents, to compute their difference after a call."""
    # list() first: another source may add an entry from its thread meanwhile (Workday
    # runs beside the ATS), and iterating a dict that grows raises RuntimeError.
    return {s: {str(c): int(n) for c, n in list(par.items())} for s, par in list(INCIDENTS.items())}


def ecart(
    avant: dict[str, dict[str, int]], garder: Callable[[str], bool] | None = None
) -> dict[str, int]:
    """Incidents survenus depuis `avant`, toutes sources réunies : {« source cause »: n}.

    `garder`: only the incident sources it accepts — for a source measured while
    another one runs beside it (see `mesurer`).
    """
    sortie: dict[str, int] = {}
    for s, par in instantane().items():
        if garder is not None and not garder(s):
            continue
        for c, n in par.items():
            d = n - avant.get(s, {}).get(c, 0)
            if d > 0:
                sortie[f"{s} {c}"] = d
    return sortie


def verdict(ramenees: int, incidents: dict[str, int]) -> str:
    """The verdict of a source for one collection (see the module header).

    Args:
        ramenees: offers returned by the source.
        incidents: {"source cause": count} that occurred during its call.

    Returns:
        REFUSE, LIMITE, PARTIEL, VIDE or OK.
    """
    causes = " ".join(incidents)
    if _RX_REFUS.search(causes) and not ramenees:
        return REFUSE
    if _RX_LIMITE.search(causes):
        return LIMITE
    if incidents:
        return PARTIEL if ramenees else REFUSE if _RX_REFUS.search(causes) else PARTIEL
    return OK if ramenees else VIDE


def mesurer(
    nom: str,
    fn: Callable[..., list[dict[str, Any]]],
    *args: Any,
    _incidents: Callable[[str], bool] | None = None,
    **kw: Any,
) -> list[dict[str, Any]]:
    """Calls a source and records its yield.

    The returned offers are labelled `_passe` = `nom` so that the merge counts the
    new ones per source. `_incidents`: which incident sources are this one's, when
    another source runs at the same time (otherwise every incident of the span).

    An exception from the source propagates as before; the measurement is recorded anyway.
    """
    global _GARDE
    avant = instantane()
    debut = time.monotonic()
    offres: list[dict[str, Any]] = []
    progres(f"source {nom} début")
    _GARDE = g = Garde(nom, debut)
    try:
        offres = fn(*args, **kw) or []
        return offres
    finally:
        _GARDE = None
        for o in offres:
            o["_passe"] = nom
        MESURES[nom] = {
            "ramenees": len(offres),
            "duree": round(time.monotonic() - debut, 1),
            "incidents": ecart(avant, _incidents),
        }
        m = MESURES[nom]
        if g.arret:
            m["arret"] = g.arret
        progres(
            f"source {nom} fin {verdict(m['ramenees'], m['incidents'])} "
            f"{m['ramenees']} {m['duree']}"
        )


def completer(uniques: Iterable[dict[str, Any]], par_source: dict[str, dict[str, int]]) -> None:
    """Adds to the measurements the unique offers (after the scan's dedup) and, from the merge, the new and the relevant ones; sets each source's verdict."""
    n_uniques = collections.Counter(str(o.get("_passe") or "") for o in uniques)
    for nom, m in MESURES.items():
        m["uniques"] = n_uniques.get(nom, 0)
        m["nouvelles"] = par_source.get(nom, {}).get("nouvelles", 0)
        m["pertinentes"] = par_source.get(nom, {}).get("pertinentes", 0)
        m["verdict"] = verdict(int(m["ramenees"]), m["incidents"])


def enregistrer(chemin: Path, quand: datetime.datetime | None = None) -> None:
    """Appends the collection to the yield log (one JSON line)."""
    if not MESURES:
        return
    ligne = {
        "le": (quand or datetime.datetime.now()).isoformat(timespec="seconds"),
        "execution": _execution.courant(),
        "sources": MESURES,
    }
    with open(chemin, "a", encoding="utf-8") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")


def resume() -> list[str]:
    """One line per measured source, for the end of the collection."""
    lignes = []
    for nom, m in sorted(MESURES.items()):
        lignes.append(
            f"  {nom:<14} {m.get('verdict', '?'):<15} {m['ramenees']:>5} ramenées"
            f" · {m.get('nouvelles', 0):>4} nouvelles · {m.get('pertinentes', 0):>3} pertinentes"
            f" · {m['duree']:>6.1f} s" + (f" · arrêt : {m['arret']}" if m.get("arret") else "")
        )
    return lignes


def bilan(lignes: Iterable[dict[str, Any]], depuis: str = "") -> dict[str, dict[str, Any]]:
    """Sums the log per source since the date `depuis` (ISO; "" = everything).

    Returns:
        {source: {collectes, ramenees, nouvelles, pertinentes, duree, verdicts: Counter}}
    """
    total: dict[str, dict[str, Any]] = {}
    for ligne in lignes:
        if str(ligne.get("le", "")) < depuis:
            continue
        for nom, m in (ligne.get("sources") or {}).items():
            t = total.setdefault(
                nom,
                {
                    "collectes": 0,
                    "ramenees": 0,
                    "nouvelles": 0,
                    "pertinentes": 0,
                    "duree": 0.0,
                    "verdicts": collections.Counter(),
                },
            )
            t["collectes"] += 1
            for k in ("ramenees", "nouvelles", "pertinentes"):
                t[k] += int(m.get(k) or 0)
            t["duree"] += float(m.get("duree") or 0)
            t["verdicts"][str(m.get("verdict") or "?")] += 1
    return total


def lire_journal(chemin: Path) -> list[dict[str, Any]]:
    """The collections of the log; unreadable lines are skipped."""
    sortie: list[dict[str, Any]] = []
    try:
        # errors="replace": a line cut mid-character by a crash only spoils
        # ITSELF (it no longer parses and is skipped). Strict decoding raised
        # UnicodeDecodeError for the whole file, and the Access panel never
        # opened (tests/test_app_panels_open.py).
        texte = chemin.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return sortie
    for l in texte.splitlines():
        try:
            d = json.loads(l)
        except ValueError:
            continue
        if isinstance(d, dict):
            sortie.append(d)
    return sortie
