"""Stopping a program the application started: cleanly, and never behind its back.

The application gives each program it starts a pipe as standard input and the
environment variable `JH_ARRET_ENTREE=1` (`lancer`). It never writes to that pipe: it
only closes it, on « Stop », when the window closes (`arreter_tous`), and Windows
closes it too when the application dies. In the program, importing `jobhunter` starts
a thread that waits for the end of that input (`depuis_environnement`); there:

- `ARRET` is set;
- a program that stops by itself (`cooperer()`: the availability check, which still
  removes the closed offers it found) is left to it;
- any other gets a KeyboardInterrupt in its main thread: its `finally` and `with`
  blocks run, a queue transaction is cancelled, its lock is given back.

The variable is taken out of the environment once read: a program started by that
program (the pipeline's steps) does not inherit a stop it was not given; the pipeline,
interrupted, ends its step itself.

If the program is still there `DELAI_ARRET` seconds after the pipe closed, the
application kills it with its children (`taskkill /T` on Windows).
"""

from __future__ import annotations

import _thread
import contextlib
import os
import signal
import stat
import subprocess
import sys
import threading
from typing import Any

VARIABLE = "JH_ARRET_ENTREE"
DELAI_ARRET = 90

ARRET = threading.Event()
_etat = {"cooperatif": False, "surveille": False}
_verrou = threading.Lock()


# --- In the program ----------------------------------------------------------------------
class SortieSure:
    """A stream whose writes never raise.

    The application gone, its pipe is broken, and a print must not cut a `finally` short.
    """

    def __init__(self, flux: Any) -> None:
        """Wraps `flux`."""
        self._flux = flux

    def write(self, texte: str) -> int:
        """Writes; a broken stream swallows it."""
        try:
            return int(self._flux.write(texte))
        except (OSError, ValueError):
            return len(texte)

    def flush(self) -> None:
        """Flushes; a broken stream is ignored."""
        try:
            self._flux.flush()
        except (OSError, ValueError):
            pass

    def __getattr__(self, nom: str) -> Any:
        """Anything else: the wrapped stream's."""
        return getattr(self._flux, nom)


def cooperer() -> None:
    """This program watches `ARRET` itself: the end of input sets it, nothing more."""
    _etat["cooperatif"] = True


def _demander() -> None:
    ARRET.set()
    if _etat["cooperatif"]:
        return
    # A real SIGINT, not only _thread.interrupt_main: only the signal wakes a
    # time.sleep or a wait in the main thread (interrupt_main left a 60 s sleep to
    # run to its end). On POSIX it must reach the MAIN thread: raise_signal sends it
    # to this one, and the main thread slept on. SIGINT ignored: interrupt_main.
    if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
        _thread.interrupt_main()
    elif sys.platform == "win32":  # sys.platform: mypy then knows pthread_kill is POSIX
        signal.raise_signal(signal.SIGINT)
    else:
        signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)


def surveiller_entree(flux: Any = None) -> bool:
    """Waits in a thread for the end of `flux` (stdin), then asks for the stop.

    Once per process; False if already watched. stdout and stderr stop raising.
    """
    with _verrou:
        if _etat["surveille"]:
            return False
        _etat["surveille"] = True
    flux = sys.stdin if flux is None else flux

    def lire() -> None:
        try:
            while flux.readline():
                pass
        except (OSError, ValueError):
            pass
        _demander()

    if not isinstance(sys.stdout, SortieSure):
        sys.stdout = SortieSure(sys.stdout)
    if not isinstance(sys.stderr, SortieSure):
        sys.stderr = SortieSure(sys.stderr)
    threading.Thread(target=lire, name="jobhunter-arret", daemon=True).start()
    return True


def _entree_est_un_tuyau() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _entree_privee() -> Any:
    """The stop pipe on a descriptor of our own; standard input becomes the null device.

    A program started from here inherits standard input. While our thread waits on that
    pipe, Windows blocks whoever touches it: from 2026-12-17 LibreOffice, started by the
    pipeline's folders step, hung on it until its 90 s ran out, and no CV or letter got
    its PDF for six days. With the pipe moved away, every child gets an empty input.
    """
    entree = sys.stdin.fileno()
    prive = os.dup(entree)  # not inheritable
    nul = os.open(os.devnull, os.O_RDONLY)
    try:
        os.dup2(nul, entree)
    finally:
        os.close(nul)
    if sys.platform == "win32":
        # Popen reads the console API's handle, which dup2 leaves alone in a program
        # without a console (pythonw, the installed application).
        import ctypes
        import msvcrt

        ctypes.windll.kernel32.SetStdHandle(-10, ctypes.c_void_p(msvcrt.get_osfhandle(entree)))
    return os.fdopen(prive, encoding="utf-8", errors="replace")


def depuis_environnement() -> bool:
    """Started by the application (`JH_ARRET_ENTREE=1`, stdin a pipe): watch its input.

    Called when `jobhunter` is imported. The variable leaves the environment either way.
    """
    if os.environ.pop(VARIABLE, None) != "1" or not _entree_est_un_tuyau():
        return False
    return surveiller_entree(_entree_privee())


# --- In the application ------------------------------------------------------------------
_lances: set[subprocess.Popen[Any]] = set()


def lancer(cmd: list[str], **kw: Any) -> subprocess.Popen[Any]:
    """Popen with the stop pipe as stdin and the variable set.

    Remembered for `arreter_tous`. `kw` as for Popen (`env` completed, `stdin` imposed).
    """
    env = {**(kw.pop("env", None) or os.environ), VARIABLE: "1"}
    kw.pop("stdin", None)
    if os.name != "nt":
        kw.setdefault("start_new_session", True)  # its own group: `tuer` ends its children too
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, env=env, **kw)  # nosec B603 : callers pass our own programs
    with _verrou:
        _lances.add(proc)
    return proc


def oublier(proc: subprocess.Popen[Any]) -> None:
    """The program ended: no longer one to stop."""
    with _verrou:
        _lances.discard(proc)


def tuer(proc: subprocess.Popen[Any]) -> None:
    """Kills the program and the programs it started (Chrome, a pipeline step)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        # Bounded: a taskkill that hangs must not keep proc.kill() below from running.
        with contextlib.suppress(subprocess.TimeoutExpired):
            subprocess.run(  # nosec B603 B607 : a Windows tool, a pid of ours
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
                timeout=30,
            )
    elif _chef_de_groupe(proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]
        except OSError:
            pass
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(10)  # dead only once reaped: poll() said None right after kill()
    except subprocess.TimeoutExpired:
        pass


def _chef_de_groupe(proc: subprocess.Popen[Any]) -> bool:
    try:
        return os.getpgid(proc.pid) == proc.pid  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        return False


def arreter(proc: subprocess.Popen[Any], delai: float = DELAI_ARRET) -> None:
    """Closes its stop pipe; kills it, with its children, if still there `delai` s later.

    Without the pipe (not started by `lancer`): killed at once.
    """
    with _verrou:
        _lances.discard(proc)
    if proc.stdin is None:
        tuer(proc)
        return
    try:
        proc.stdin.close()
    except OSError:
        pass

    def au_besoin() -> None:
        try:
            proc.wait(delai)
        except subprocess.TimeoutExpired:
            tuer(proc)

    threading.Thread(target=au_besoin, name="jobhunter-arret-delai", daemon=True).start()


def arreter_et_attendre(proc: subprocess.Popen[Any], delai: float = DELAI_ARRET) -> None:
    """This program is stopping: closes the child's stop pipe, waits for its clean end.

    Past `delai` seconds, kills it with its children.
    """
    with _verrou:
        _lances.discard(proc)
    try:
        if proc.stdin is not None:
            proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(delai)
    except subprocess.TimeoutExpired:
        tuer(proc)


def arreter_tous() -> int:
    """Asks every program still running to stop (the window closes); how many."""
    with _verrou:
        vivants = [p for p in _lances if p.poll() is None]
        _lances.clear()
    for p in vivants:
        arreter(p)
    return len(vivants)
