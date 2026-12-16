#!/usr/bin/env python3
"""jobhunter.storage.applications — The only access path to `suivi.json` (formerly Scripts/suivi_io.py).

WHY THIS FILE EXISTS. `suivi.json` keeps the APPLICATIONS: what
the user applied to, when, and where it stands. It is the least
reconstructible data of the project — a lost offer, the scan finds it again tomorrow;
a lost application never comes back.

Yet it was the only important file written WITHOUT a lock, by two
programs at once: the app (`_jwrite(SUIVI, self.suivi)`) and `follow_ups.py`.
And the app did not write a change — it rewrote its whole in-memory dictionary,
loaded at the last refresh. Hence this loss, reproduced:

    disk at start    : 3 applications
    app in memory    : 3 applications
    relances.py wrote: 2 follow-ups recorded
    the app writes   : 1 new application
    → follow-ups lost: 2

One "postulé" click on an offer erased two follow-ups on others, without a
word. `apply_queue.json` had had `queue_io` for exactly that for a long time;
`suivi.json`, nothing.

HOW TO USE. Never write the file directly. Go through `modifier`:

    import suivi_io
    def poser(s):
        s["Amundi|Analyste ESG"] = {"s": "postulé", "d": "2026-09-17"}
    suivi_io.modifier(poser)

`modifier` takes the lock, REREADS the disk inside, applies the function
on this fresh state, then writes. What another program wrote in the meantime is
therefore kept. An exception in the function cancels the write.

`charger()` for read-only access.

Decision: docs/adr/0002-three-files-three-contracts.md
"""

import datetime
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from jobhunter import root as racine
from jobhunter.storage import atomic as atomique
from jobhunter.storage import data_format as _format
from jobhunter.storage import lock as verrou
from jobhunter.types import Candidature, Chemin, Preuve, Suivi

CHEMIN = racine.dans(racine.scripts(), "suivi.json")

# Days without an answer before an application is due a follow-up: the first draft is
# the J+7 template. One threshold for the app, `jobhunter relances` and the weekly
# metrics: the app said 7 days, the two programs 10 (2026-11-11).
JOURS_RELANCE = 7


class VerrouIndisponible(RuntimeError):
    """Another program is modifying the tracker and did not release it in time."""


def charger(chemin: Chemin | None = None, strict: bool = False) -> Suivi:
    """The tracker, read only.

    Args:
        chemin: the file; None = `Scripts/suivi.json` of the data folder.
        strict: raise SuiviIllisible instead of returning {} when the file exists
            but cannot be read. Every deletion guard reads strictly: an unreadable
            tracker read as « no application » let a purge remove the very offers
            applied to (audit 2026-10-29).

    Returns:
        The applications by offer identity; empty dict if the file is missing
        (or unreadable, when not strict).
    """
    try:
        return _lire(Path(chemin or CHEMIN))
    except SuiviIllisible:
        if strict:
            raise
        return {}


class SuiviIllisible(RuntimeError):
    """The tracker file exists but cannot be read: we refuse to write over it."""


def hors_suivi(oids: set[str], chemin: Chemin | None = None) -> tuple[set[str], int]:
    """The offers that may leave the queue, and how many are kept for their application.

    An applied offer keeps its posting in the queue (AGENTS.md invariant): removing it by
    hand cut the application from its text and its documents (audit 2026-10-29). Every
    window that removes offers by hand asks here — the Tk app did not (audit 2026-11-03).

    Raises:
        SuiviIllisible: the tracker cannot be read; nothing leaves blind.
    """
    suivies = {oid for oid, c in charger(chemin, strict=True).items() if retient(c)}
    return oids - suivies, len(oids & suivies)


# A rejection is a decision about an offer, not an application: « pas intéressé » then
# « Retirer de la file » was refused as if the offer had been applied to (the user,
# 2026-12-16). An entry that was ever applied to, or sent, keeps holding its offer.
REJETS = frozenset({"pas intéressé", "mauvaise"})
_ENVOYEE = frozenset({"postulé", "relancé", "entretien", "refus"})


def retient(c: Candidature) -> bool:
    """True when this tracker entry keeps its offer in the queue (a real application)."""
    if c.get("s") not in REJETS or c.get("envoi") or c.get("preuve"):
        return True
    return any(len(e) > 1 and e[1] in _ENVOYEE for e in c.get("h") or [])


def _lire(p: Path) -> Suivi:
    """The tracker; {} if the file does not exist; SuiviIllisible if it exists but cannot be read.

    A write NEVER starts from a failed read. `charger` returned {} for a
    missing file as for a truncated JSON; the transaction then wrote that {}
    plus the new application, and all the others disappeared (audit of
    19/10/2026). The tracker is the least reconstructible data of the project.
    """
    try:
        brut = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise SuiviIllisible(
            f"{p.name} inaccessible ({type(e).__name__}) : rien n'est écrit"
        ) from e
    try:
        d = json.loads(brut)
    except ValueError as e:
        raise SuiviIllisible(
            f"{p.name} illisible (JSON invalide) : rien n'est écrit. Restaurer la dernière "
            "version (git, ou Scripts/_sauvegardes/) avant de continuer."
        ) from e
    if not isinstance(d, dict):
        raise SuiviIllisible(f"{p.name} : un objet JSON était attendu ; rien n'est écrit.")
    return d


def historiser(avant: Mapping[str, tuple[Any, Any]], suivi: Suivi) -> None:
    """Appends each status change to the entry's history `h`: [[date, status], ...].

    The entry itself keeps only the LAST status ("s", "d"): "postulé" on 3/10 became
    "refus" on 21/10 and the date of sending was gone, so no response delay, no
    response rate could be computed. Done here, in the transaction, every writer —
    the app, follow_ups, mail_statuses, the apply runner — records its change without
    knowing it. The first change of an entry older than the history also keeps the
    status it had. Ctrl+Z, which puts an entry back as it was, takes its old `h` with it.
    """
    jour = datetime.date.today().isoformat()
    for oid, rec in suivi.items():
        if not isinstance(rec, dict):
            continue
        s = rec.get("s")
        ancien_s, ancien_d = avant.get(oid, (None, None))
        if not s or s == ancien_s:
            continue
        h = rec.get("h")
        # A new list: the caller's entry may share its `h` with the copy Ctrl+Z keeps.
        h = [list(x) for x in h] if isinstance(h, list) else []
        if not h and ancien_s:
            h = [[str(ancien_d or jour), str(ancien_s)]]
        if h and h[-1][1] == s:
            continue  # Ctrl+Z put back an entry whose history already ends there
        d = rec.get("d")
        # The writer's date when it set one (an email's date), today otherwise.
        h.append([d if isinstance(d, str) and d and d != ancien_d else jour, str(s)])
        rec["h"] = h


@contextmanager
def transaction(chemin: Chemin | None = None, attente: float = 30) -> Iterator[Suivi]:
    """Lock + fresh reread + atomic write on leaving the block.

    Short `attente`: the callers are interactive (a click in the app) or
    brief (`follow_ups.py`). Better to say "try again" than to freeze the window.

    Args:
        chemin: the file; None = the one of the data folder.
        attente: seconds to wait for the lock.

    Yields:
        The freshly reread tracker, to modify in place.

    Raises:
        VerrouIndisponible: another program holds the tracker for more than `attente` s.
        SuiviIllisible: the file exists but cannot be read; it is left as is.
    """
    p = Path(chemin or CHEMIN)
    # `prendre_verrou` is reentrant, `rendre_verrou` is NOT: it releases
    # for good. If the caller already held the lock, we do not take it away from it.
    a_nous = not verrou.tenu(p)
    if a_nous and not verrou.prendre_verrou(p, attente=attente):
        raise VerrouIndisponible(
            f"{p.name} est modifié par un autre programme (attente {attente}s dépassée)"
        )
    try:
        suivi = _lire(p)  # raises SuiviIllisible rather than starting from {}
        _format.verifier_ecriture(p.parent)  # never over a newer JobHunter's data
        avant = {oid: (c.get("s"), c.get("d")) for oid, c in suivi.items() if isinstance(c, dict)}
        yield suivi
        historiser(avant, suivi)
        atomique.ecrire_json(p, suivi)  # reached only if the block did not raise
    finally:
        if a_nous:
            verrou.rendre_verrou(p)


def modifier[T](fn: Callable[[Suivi], T], chemin: Chemin | None = None, attente: float = 30) -> T:
    """`fn(suivi)` under lock, on the FRESHLY reread state.

    Args:
        fn: the transformation.
        chemin: the file; None = the one of the data folder.
        attente: seconds to wait for the lock.

    Returns:
        What `fn` returns.

    Raises:
        VerrouIndisponible: another program holds the tracker too long.
    """
    with transaction(chemin, attente=attente) as suivi:
        return fn(suivi)


def poser(
    oid: str, rec: Candidature | None, chemin: Chemin | None = None, attente: float = 30
) -> None:
    """Writes (or erases, if `rec` is empty) the entry of an application.

    `attente`: to shorten when the caller is an interface. Tkinter is
    single-threaded — waiting 30 s in a click handler freezes the whole
    window, and the user thinks the app has crashed. Better to hand back
    quickly and display "try again".

    Args:
        oid: the offer's identity (`queue_io.oid`).
        rec: the application; empty or None erases the entry.
        chemin: the file; None = the one of the data folder.
        attente: seconds to wait for the lock.

    Raises:
        VerrouIndisponible: another program holds the tracker too long.
    """

    def _f(s: Suivi) -> None:
        if rec:
            s[oid] = rec
        else:
            s.pop(oid, None)

    return modifier(_f, chemin, attente=attente)


# Statuses that come AFTER sending: declaring the sending does not move them back.
_APRES_ENVOI = ("relancé", "entretien", "refus")


def declarer_envoi(
    oid: str,
    envoi: str,
    preuve: Preuve | None = None,
    chemin: Chemin | None = None,
    attente: float = 30,
) -> Candidature:
    """Records an application sent by the user, with the state of its proof.

    A single write: status "postulé" (unless it is already further along: followed up,
    interview, refusal), today's date if the status changes, `envoi` and `preuve`. The note
    and the other fields of the reread entry are kept; a declaration without proof never
    replaces a proof already observed.

    Args:
        oid: the offer's identity (`queue_io.oid`).
        envoi: "confirmé", "incertain" or "déclaré" (ADR 0009).
        preuve: what the page displayed; None for a mere declaration.
        chemin: the file; None = the one of the data folder.
        attente: seconds to wait for the lock.

    Returns:
        The entry as written.

    Raises:
        VerrouIndisponible: another program holds the tracker too long.

    Decision: docs/adr/0009-proof-distinct-from-declaration.md
    """

    def _f(s: Suivi) -> Candidature:
        rec: Candidature = dict(s.get(oid) or {})  # type: ignore[assignment]  # copy of a Candidature
        if rec.get("s") not in ("postulé", *_APRES_ENVOI):
            rec["s"] = "postulé"
            rec["d"] = datetime.date.today().isoformat()
        rec.setdefault("d", datetime.date.today().isoformat())
        if preuve:
            rec["envoi"] = envoi
            rec["preuve"] = preuve
        else:  # mere declaration: never erases a proof already observed
            rec.setdefault("envoi", envoi)
        s[oid] = rec
        return rec

    return modifier(_f, chemin, attente)


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper
    s = charger()
    print(f"{len(s)} candidature(s) dans {CHEMIN.name}")  # noqa: T201
    for k, v in sorted(s.items())[:10]:
        print(f"  {k[:52]:52s} {v}")  # noqa: T201
