"""Engine logs: `logging`, a common format, one file per run.

    _log = journal.journal(__name__)
    _log.info("LinkedIn : %d offres", n)

The whole engine writes under the `jobhunter` logger. Its console shows the message
alone, on the current standard output: what the programs displayed through `print`
is displayed identically, and the pipeline, which captures the output of each step,
keeps it in its log as before.

`JOBHUNTER_JOURNAL=<file>` adds a timestamped file (level, module): the pipeline sets
it to have one file per run. `configurer()` does the same from the code.

Nothing is opened at import: the file is opened at the first message.
"""

import atexit
import collections
import logging
import os
import sys
import time
from pathlib import Path
from typing import TextIO

RACINE = "jobhunter"
FORMAT_FICHIER = "%(asctime)s %(levelname)-7s %(name)s : %(message)s"


class _Console(logging.StreamHandler[TextIO]):
    """The CURRENT standard output: a test (capsys) or a redirection replaces it."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property
    def stream(self) -> TextIO:
        return sys.stdout

    @stream.setter
    def stream(self, _valeur: TextIO) -> None:
        pass


def _installer() -> logging.Logger:
    racine = logging.getLogger(RACINE)
    if not any(isinstance(h, _Console) for h in racine.handlers):
        racine.addHandler(_Console())
        racine.setLevel(logging.INFO)
        racine.propagate = False
        fichier = os.environ.get("JOBHUNTER_JOURNAL")
        if fichier:
            configurer(fichier=Path(fichier))
    return racine


# What the `except` blocks chose to ignore: {(where it was caught, type): times}.
AVALEES: collections.Counter[tuple[str, str]] = collections.Counter()


def _dans_le_fichier(message: str) -> None:
    """One line for the log file only: the console is read by the user and by programs."""
    racine = _installer()
    fichiers = [h for h in racine.handlers if isinstance(h, logging.FileHandler)]
    if fichiers:
        r = racine.makeRecord(RACINE, logging.INFO, "", 0, message, (), None)
        for h in fichiers:
            h.handle(r)


def avalee() -> None:
    """Leaves a trace of the exception the calling `except` block ignores on purpose.

    First line of every `except Exception` that says nothing (tests/test_mute_excepts.py
    refuses a new one without it). Two hundred and seventy-seven of them hid real faults
    behind « nothing found ». The first of each kind goes to the run's log with where it
    was caught and raised, the others are counted; nothing reaches the console, and it
    never raises.
    """
    try:
        genre, erreur, tb = sys.exc_info()
        if genre is None or tb is None:
            return
        ou = f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}"
        cle = (ou, genre.__name__)
        AVALEES[cle] += 1
        if AVALEES[cle] > 1:
            return
        fond = tb
        while fond.tb_next is not None:
            fond = fond.tb_next
        leve = f"{Path(fond.tb_frame.f_code.co_filename).name}:{fond.tb_lineno}"
        texte = " ".join(str(erreur).split())[:160]
        _dans_le_fichier(f"ignorée en {ou} : {genre.__name__}: {texte} (levée en {leve})")
    except Exception:  # noqa: BLE001 — a trace must never break what it watches
        return


def _bilan_avalees() -> None:
    repetees = [(n, c) for c, n in AVALEES.items() if n > 1]
    for n, (ou, genre) in sorted(repetees, reverse=True)[:20]:
        _dans_le_fichier(f"ignorée {n} fois en {ou} : {genre}")


atexit.register(_bilan_avalees)


def de_l_application(dossier: Path, garder: int = 14) -> Path | None:
    """The application's log of the day, for its window and the programs it starts.

    Set in the environment, so a program started from a button writes there too: only
    the morning run had a log file, and the guided application, where a form that does
    not fill is hardest to explain, left none. `garder`: days kept.
    """
    try:
        dossier.mkdir(parents=True, exist_ok=True)
        fichier = dossier / f"app_{time.strftime('%Y-%m-%d')}.log"
        jours = sorted(dossier.glob("app_????-??-??.log"))
        for vieux in [f for f in jours if f != fichier][: -(garder - 1)]:
            vieux.unlink(missing_ok=True)
    except OSError:
        return None  # a read-only folder: no log, the application opens all the same
    os.environ["JOBHUNTER_JOURNAL"] = str(fichier)
    configurer(fichier=fichier)
    return fichier


def journal(nom: str) -> logging.Logger:
    """The logger of an engine module (`journal(__name__)`)."""
    _installer()
    return logging.getLogger(nom if nom.startswith(RACINE) else f"{RACINE}.{nom}")


def configurer(niveau: int | None = None, fichier: Path | None = None) -> None:
    """Sets the level, and adds a timestamped file (opened at the first message)."""
    racine = _installer()
    if niveau is not None:
        racine.setLevel(niveau)
    if fichier is not None and not any(
        isinstance(h, logging.FileHandler) and Path(h.baseFilename) == Path(fichier).resolve()
        for h in racine.handlers
    ):
        h = logging.FileHandler(fichier, encoding="utf-8", delay=True)
        h.setFormatter(logging.Formatter(FORMAT_FICHIER))
        racine.addHandler(h)
