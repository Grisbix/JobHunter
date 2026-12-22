#!/usr/bin/env python3
"""jobhunter.storage.queue — single access to the queue of offers (formerly Scripts/queue_io.py).

WHY THIS MODULE. Fourteen programs write the queue, and each reimplemented
the same sequence: take the lock, reread the disk, modify, write
atomically, release. Only one forgot it — the app — and it was a potential
data loss. A sequence copied fourteen times always ends up diverging.

    from queue_io import transaction, charger

    offres = charger()                     # read only, no lock

    with transaction() as offres:          # lock + fresh reread
        for o in offres:
            o["fit"] = 10
    # leaving the block: one write, then lock released

STORAGE. Since 3.77 the queue lives in a SQLite database, `queue.sqlite3`, next to
where `apply_queue.json` was: one table of offers, one of descriptions, written in ONE
transaction (two JSON files never made one: `sauver` needed a three-step order to
stand in for it), and only the rows that changed are written. The first write of a
3.77 migrates the JSON files and keeps them as `*.avant_sqlite`. `CHEMIN` keeps
naming `apply_queue.json`: it is the queue's identity, the lock file's name, and the
name of its JSON exports (backups, `exporter`). Any OTHER path stays a plain JSON
file (a test queue, a backup being read).

FILE NAME. Above all not `queue.py` in Scripts/: `queue` is a standard library module,
`Scripts/` is in sys.path, and JobHunter.pyw does `import queue`.
Shadowing it would break the application.

Decision: docs/adr/0002-three-files-three-contracts.md, docs/adr/0016-queue-in-sqlite.md
"""

import gzip
import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from jobhunter import root as racine
from jobhunter.storage import atomic as atomique
from jobhunter.storage import data_format as _format
from jobhunter.storage import lock as verrou
from jobhunter.types import Chemin, Offre

HERE = racine.scripts()
CHEMIN = HERE / "apply_queue.json"

# ── Descriptions kept apart ──────────────────────────────────────────────────────
# The descriptions weighed 8.3 MB of the queue's 11.6 MB, i.e. 64 %. Yet the 13
# programs that modify ONE offer rewrote the WHOLE file: 142 ms per
# cycle, most of it copying texts nobody had touched.
# So they live apart (a JSON annex until 3.76, a table since), indexed by offer.
#
# The separation is INVISIBLE to callers: `charger` reinjects the
# `description` field, writing takes it out. None of the 22 uses of `o["description"]`
# needed to change.
DESCRIPTIONS = HERE / "descriptions.json"

NOM_BASE = "queue.sqlite3"
SUFFIXE_ANCIEN = ".avant_sqlite"  # the JSON files once migrated, kept as they were
_SCHEMA = """
CREATE TABLE offres (rang INTEGER PRIMARY KEY, oid TEXT NOT NULL, data TEXT NOT NULL);
CREATE INDEX offres_oid ON offres (oid);
CREATE TABLE descriptions (oid TEXT PRIMARY KEY, texte TEXT NOT NULL);
PRAGMA user_version = 1;
"""


def oid(offre: Offre) -> str:
    """Stable identifier of an offer: "entreprise|poste".

    Unique over the 2613 real offers (checked), and already the app's convention.
    Above all NOT the URL: it changes when a better-ranked duplicate promotes it.

    Args:
        offre: an offer of the queue.

    Returns:
        "entreprise|poste", as written in the offer.
    """
    return f"{(offre.get('entreprise') or '').strip()}|{(offre.get('poste') or '').strip()}"


def base() -> Path:
    """The SQLite database of the queue (it may not exist yet: JSON before migration)."""
    return Path(CHEMIN).with_name(NOM_BASE)


def fichier() -> Path:
    """The file that holds the queue now: the database once migrated, else the JSON.

    For whoever watches the queue's modification time (the web interface's caches).
    """
    b = base()
    return b if b.is_file() else Path(CHEMIN)


def existe(chemin: Chemin | None = None) -> bool:
    """Is there a queue at `chemin` (None = the data folder's), in either storage?"""
    p = Path(chemin or CHEMIN)
    return p.is_file() or (_est_la_file(p) and base().is_file())


def _connexion(p: Path) -> sqlite3.Connection:
    # autocommit (isolation_level=None): the transactions are opened explicitly.
    # timeout: a reader waits for a writer's commit instead of failing at once.
    return sqlite3.connect(p, timeout=60, isolation_level=None)


def _en_base() -> bool:
    return base().is_file()


def _lire_base(descriptions: bool) -> tuple[list[Offre], dict[str, str]]:
    with closing(_connexion(base())) as c:
        c.execute("BEGIN")  # one snapshot for both tables
        offres: list[Offre] = [
            json.loads(d) for (d,) in c.execute("SELECT data FROM offres ORDER BY rang")
        ]
        textes = dict(c.execute("SELECT oid, texte FROM descriptions")) if descriptions else {}
        c.execute("COMMIT")
    return offres, textes


def _lire_descriptions() -> dict[str, str]:
    if _en_base():
        return _lire_base(True)[1]
    try:
        textes: dict[str, str] = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
        return textes
    except (FileNotFoundError, ValueError):
        return {}


def description(ident: str) -> str:
    """The text of ONE posting, by the offer's identity; "" if it has none.

    One row by its key is 0.3 ms; reading all of them to show one sheet was 0.9 s and
    165 MB for 19 469 postings (2026-11-10).
    """
    if not _en_base():
        return _lire_descriptions().get(ident, "")
    with closing(_connexion(base())) as c:
        ligne = c.execute("SELECT texte FROM descriptions WHERE oid = ?", (ident,)).fetchone()
    return str(ligne[0]) if ligne else ""


def _est_la_file(p: Chemin) -> bool:
    """Does `p` designate THE queue (the one whose descriptions live apart)?

    Compares the RESOLVED paths: `Path("apply_queue.json")` run from Scripts/
    is not equal to CHEMIN (absolute). Compared as is, it lost the 11,710
    descriptions on reading, and `sauver` would have rewritten them into the queue.
    """
    try:
        return Path(p).resolve() == Path(CHEMIN).resolve()
    except OSError:
        return False


def _nombres(offres: list[Offre]) -> None:
    """`fit` and `fit_fin` as numbers, whatever the file holds.

    A fit written as text ("9", "NaN": an old or hand-edited queue) made the Statistics
    page raise on `"9" >= 8`, and twenty other places compare it the same way. Read
    once here: a number stays, a numeric text becomes a number, anything else None.
    """

    def nombre(v: Any, conv: type) -> Any:
        if v is None or isinstance(v, (int, float)) and not isinstance(v, bool) and v == v:
            return v
        try:
            n = float(str(v).replace(",", "."))
        except ValueError:
            return None
        return conv(n) if n == n else None  # NaN is not a fit

    for o in offres:
        if "fit" in o:
            o["fit"] = nombre(o["fit"], int)
        if "fit_fin" in o:
            o["fit_fin"] = nombre(o["fit_fin"], float)


def charger(chemin: Chemin | None = None, descriptions: bool = True) -> list[Offre]:
    """The offers, READ ONLY, descriptions reinjected.

    No lock: a write is one SQLite transaction (or, for a JSON file, tmp +
    os.replace), so a read never sees a half-written queue. Do not use if you
    intend to rewrite — see `transaction`.

    `descriptions=False` avoids reading the postings' text when it is not
    needed: that is where the time saving is.

    Args:
        chemin: the queue to read; None = the queue of the data folder.
        descriptions: reinject the postings' text.

    Returns:
        The offers; an empty list if there is no queue.
    """
    p = Path(chemin or CHEMIN)
    la_file = _est_la_file(p)
    textes: dict[str, str] = {}
    if la_file and _en_base():
        offres, textes = _lire_base(descriptions)
    else:
        try:
            offres = json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if not (la_file and _en_base()):  # migrated between the two checks
                return []
            offres, textes = _lire_base(descriptions)
        else:
            if descriptions and la_file:
                textes = _lire_descriptions()
    _nombres(offres)
    if textes:
        for o in offres:
            if not (o.get("description") or "").strip():
                t = textes.get(oid(o))
                if t:
                    o["description"] = t
    return offres


# SQLite keeps the room of the rows it deletes: after a large sort, half of a 159 MB
# file was empty (22/12/2026), copied every day off the disk. Under these, not worth it.
COMPACTER_PART = 0.25
COMPACTER_OCTETS = 10 * 1024 * 1024


def compacter() -> int:
    """Gives the database's empty space back to the disk; the bytes freed, 0 if none.

    Takes the queue's lock (VerrouIndisponible if another program holds it): about a
    second for 80 MB, and it needs as much free room on the disk while it runs.
    """
    if not _en_base():
        return 0
    p = Path(CHEMIN)
    a_nous = not verrou.tenu(p)
    if a_nous and not verrou.prendre_verrou(p, attente=60):
        raise VerrouIndisponible(f"{p.name} est modifié par un autre programme")
    try:
        b = base()
        avant = b.stat().st_size
        with closing(_connexion(b)) as c:
            libres = c.execute("PRAGMA freelist_count").fetchone()[0]
            total = c.execute("PRAGMA page_count").fetchone()[0]
            page = c.execute("PRAGMA page_size").fetchone()[0]
            if libres < COMPACTER_PART * total or libres * page < COMPACTER_OCTETS:
                return 0
            c.execute("VACUUM")
        return max(0, avant - b.stat().st_size)
    finally:
        if a_nous:
            verrou.rendre_verrou(p)


def _ligne(o: Offre) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def _migrer() -> None:
    """The JSON queue and its annex into a new database; caller holds the lock.

    Built under a temporary name, then put in place in one rename: a failure leaves
    the JSON files as they were. They are then renamed `*.avant_sqlite`, never
    deleted, and the data folder's format goes up: a JSON-only JobHunter (3.76 or
    older) would read an empty queue there and must not write over it.
    """
    try:
        offres: list[Offre] = json.loads(Path(CHEMIN).read_text(encoding="utf-8"))
    except FileNotFoundError:
        offres = []
    try:
        textes: dict[str, str] = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        textes = {}
    b = base()
    tmp = b.with_name(f"{b.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        with closing(_connexion(tmp)) as c:
            c.executescript(_SCHEMA)
            c.execute("BEGIN")
            c.executemany(
                "INSERT INTO offres VALUES (?, ?, ?)",
                ((i, oid(o), _ligne(o)) for i, o in enumerate(offres)),
            )
            c.executemany(
                "INSERT INTO descriptions VALUES (?, ?)",
                ((k, t) for k, t in textes.items() if isinstance(t, str) and t.strip()),
            )
            c.execute("COMMIT")
        os.replace(tmp, b)
    finally:
        tmp.unlink(missing_ok=True)
    for f in (Path(CHEMIN), DESCRIPTIONS):
        if f.is_file():
            os.replace(f, f.with_name(f.name + SUFFIXE_ANCIEN))
    _format.marquer(b.parent)


def _migrable() -> bool:
    # The 2.x layout (Scripts/) stays in JSON: its migration to 3.0 (programs/migrate)
    # rewrites the document links inside apply_queue.json, and runs first.
    return Path(CHEMIN).parent.name != "Scripts"


def sauver(
    offres: list[Offre],
    chemin: Chemin | None = None,
    _avant: dict[str, str] | None = None,
    _purger: bool = True,
) -> None:
    """One write, WITHOUT lock.

    Reserved for cases where the caller already holds the lock. When in doubt, use
    `transaction`. The offers and their postings' text are written in ONE SQLite
    transaction, and only the rows that changed.

    Args:
        offres: all the offers; their `description` field is removed then put back.
        chemin: the queue to write; None = the one of the data folder.
        _avant: kept for the JSON layout (2.x): the descriptions the caller already read.
        _purger: remove the descriptions of offers no longer in the queue.
    """
    p = Path(chemin or CHEMIN)
    _format.verifier_ecriture(p.parent)  # never over a newer JobHunter's data
    if not _est_la_file(p):  # another file (a test queue, an export): plain JSON
        atomique.ecrire_json(p, offres)
        return
    if not _en_base():
        if not _migrable():
            _sauver_json(offres, p, _avant, _purger)
            return
        _migrer()
    retires: dict[int, str] = {}
    for i, o in enumerate(offres):
        t = (o.pop("description", "") or "").strip()
        if t:
            retires[i] = t
    try:
        lignes = [_ligne(o) for o in offres]
        with closing(_connexion(base())) as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                avant = dict(c.execute("SELECT rang, data FROM offres"))
                c.executemany(
                    "INSERT OR REPLACE INTO offres VALUES (?, ?, ?)",
                    ((i, oid(offres[i]), d) for i, d in enumerate(lignes) if avant.get(i) != d),
                )
                c.execute("DELETE FROM offres WHERE rang >= ?", (len(lignes),))
                # Unchanged texts are not rewritten: the WHERE keeps the row as it is.
                c.executemany(
                    "INSERT INTO descriptions VALUES (?, ?) ON CONFLICT (oid) DO UPDATE "
                    "SET texte = excluded.texte WHERE texte != excluded.texte",
                    ((oid(offres[i]), t) for i, t in retires.items()),
                )
                if _purger:
                    # An orphan is a text whose offer left the queue, read from the
                    # table itself: a transaction that did not load the texts cannot
                    # mistake "not loaded" for "orphan".
                    c.execute("DELETE FROM descriptions WHERE oid NOT IN (SELECT oid FROM offres)")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
    finally:
        for i, t in retires.items():  # the caller keeps its complete object, even after a failure
            offres[i]["description"] = t


def _sauver_json(
    offres: list[Offre], p: Path, _avant: dict[str, str] | None, _purger: bool
) -> None:
    """The JSON layout (before 3.77, kept for a 2.x folder until its migration)."""
    # THREE STEPS, so that no failure loses a description still
    # in use. 1) the annex receives the new texts, WITHOUT removing anything; 2) the
    # queue is published; 3) only then are the orphans purged. A failure
    # between two steps only leaves orphans, harmless (audit of 19/10/2026).
    avant = _lire_descriptions() if _avant is None else _avant
    textes = dict(avant)
    vivants = set()
    for o in offres:
        cle_o = oid(o)
        vivants.add(cle_o)
        t = (o.pop("description", "") or "").strip()
        if t:
            textes[cle_o] = t
    purgees = textes
    if _purger and (_avant is None or avant):
        # Skipped when the caller did not read the annex (transaction
        # descriptions=False): "orphan" and "not loaded" look the same.
        purgees = {k: v for k, v in textes.items() if k in vivants}
    try:
        if textes != avant:
            atomique.ecrire_json(DESCRIPTIONS, textes)  # 1) additions only
        atomique.ecrire_json(p, offres)  # 2) the queue
        if purgees != textes:
            atomique.ecrire_json(DESCRIPTIONS, purgees)  # 3) purge
    finally:
        for o in offres:
            texte = textes.get(oid(o))
            if texte:
                o["description"] = texte


def exporter(dossier: Path, compresser: bool = True) -> list[Path]:
    """The queue and its descriptions as JSON files in `dossier`: the backups' format.

    `apply_queue.json` and `descriptions.json` (`.gz` when `compresser`), as the
    queue was before 3.77, so the backups, `jobhunter restore` and `reposts` read
    every day alike, before and after the database.

    Returns:
        The files written.
    """
    from jobhunter.storage import backups

    offres = charger(descriptions=False)
    textes = _lire_descriptions()
    dossier.mkdir(parents=True, exist_ok=True)
    ecrits = []
    for nom, obj in ((Path(CHEMIN).name, offres), (DESCRIPTIONS.name, textes)):
        if compresser:
            dest = dossier / (nom + backups.SUFFIXE)
            tmp = dest.with_name(dest.name + ".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
                json.dump(obj, f, ensure_ascii=False, indent=1)
            os.replace(tmp, dest)
        else:
            dest = dossier / nom
            atomique.ecrire_json(dest, obj)
        ecrits.append(dest)
    return ecrits


class VerrouIndisponible(RuntimeError):
    """Another program is modifying the queue and did not release it in time."""


@contextmanager
def transaction(
    chemin: Chemin | None = None,
    attente: float = 180,
    relire: bool = True,
    descriptions: bool = True,
) -> Iterator[list[Offre]]:
    """Lock + fresh reread + one write on leaving the block.

    `relire`: rereads the disk INSIDE the lock. That is the essential point.
    Loading the queue then taking the lock leaves a window during which another
    program writes — we would then start from a stale state and
    erase its work.

    An exception in the block CANCELS the write: better to write nothing
    than to write a half-transformed state.

    `descriptions=False`: does NOT read the postings' text and leaves it as is.
    That is where the speed gain is — for programs that change a fit, a status or
    a URL without touching it. The offers will then have no `description` field;
    a text the block sets is still written.

    Args:
        chemin: the queue; None = the one of the data folder.
        attente: seconds to wait for the lock.
        relire: reread the disk once the lock is taken (keep true).
        descriptions: also read and rewrite the postings' text.

    Yields:
        The list of offers, to modify in place.

    Raises:
        VerrouIndisponible: another program holds the queue for more than `attente` s.
    """
    p = Path(chemin or CHEMIN)
    # `prendre_verrou` is reentrant, `rendre_verrou` is NOT: it releases for
    # good. A nested transaction released its caller's lock, which carried on
    # without it (audit of 19/10/2026). Like `suivi.transaction`: we only release the
    # lock we took.
    a_nous = not verrou.tenu(p)
    if a_nous and not verrou.prendre_verrou(p, attente=attente):
        raise VerrouIndisponible(
            f"{p.name} est modifié par un autre programme (attente {attente}s dépassée)"
        )
    try:
        if _est_la_file(p) and not _en_base() and not _migrable():
            yield from _transaction_json(p, relire, descriptions)
            return
        offres = charger(p, descriptions=descriptions) if relire else []
        yield offres
        # reached only if the block did not raise
        sauver(offres, p)
    finally:
        if a_nous:
            verrou.rendre_verrou(p)


def _transaction_json(p: Path, relire: bool, descriptions: bool) -> Iterator[list[Offre]]:
    # A single read of the descriptions for the whole transaction: it serves to
    # reinject them on entry, THEN to know on exit whether they changed.
    lues = relire and descriptions
    textes = _lire_descriptions() if lues else {}
    offres = charger(p, descriptions=False) if relire else []
    if textes:
        for o in offres:
            if not (o.get("description") or "").strip():
                t = textes.get(oid(o))
                if t:
                    o["description"] = t
    yield offres
    if not lues and any((o.get("description") or "").strip() for o in offres):
        # A text set in a block that did not read the annex: merged INTO it (audit
        # 2026-10-29: with the empty `textes`, every other offer lost its posting).
        _sauver_json(offres, p, None, False)
    else:
        _sauver_json(offres, p, textes, True)


def modifier[T](
    fn: Callable[[list[Offre]], T], chemin: Chemin | None = None, attente: float = 180
) -> T:
    """`fn(offres)` under lock. Returns what `fn` returns.

    Sugar for programs that only have one transformation to apply:

        n = modifier(lambda offres: sum(1 for o in offres if o.pop("vieux", None)))

    Args:
        fn: the transformation, applied to the freshly reread list.
        chemin: the queue; None = the one of the data folder.
        attente: seconds to wait for the lock.

    Returns:
        What `fn` returns.

    Raises:
        VerrouIndisponible: another program holds the queue too long.
    """
    with transaction(chemin, attente=attente) as offres:
        return fn(offres)


if __name__ == "__main__":
    q = charger()
    print(f"{len(q)} offres dans {fichier().name}")  # noqa: T201
