"""jobhunter.stopping: a program the application started stops cleanly, never behind it."""

import io
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import jobhunter
from jobhunter import stopping

SRC = str(Path(jobhunter.__file__).resolve().parents[1])


@pytest.fixture(autouse=True)
def neuf(monkeypatch):
    monkeypatch.setattr(stopping, "_etat", {"cooperatif": False, "surveille": False})
    # never a real SIGINT in the test process
    monkeypatch.setattr(stopping.signal, "raise_signal", lambda s: None)
    monkeypatch.setattr(stopping._thread, "interrupt_main", lambda: None)
    if hasattr(stopping.signal, "pthread_kill"):
        monkeypatch.setattr(stopping.signal, "pthread_kill", lambda t, s: None)
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    stopping.ARRET.clear()
    yield
    stopping.ARRET.clear()


def test_fin_d_entree_cooperatif_pose_l_arret_sans_interrompre(monkeypatch):
    interrompu = []
    monkeypatch.setattr(stopping._thread, "interrupt_main", lambda: interrompu.append(1))
    stopping.cooperer()
    assert stopping.surveiller_entree(io.StringIO("rien\n"))
    assert stopping.ARRET.wait(5)
    assert interrompu == []


def test_fin_d_entree_interrompt_les_autres(monkeypatch):
    interrompu = []
    monkeypatch.setattr(stopping.signal, "raise_signal", lambda s: interrompu.append(1))
    if hasattr(stopping.signal, "pthread_kill"):
        monkeypatch.setattr(stopping.signal, "pthread_kill", lambda t, s: interrompu.append(1))
    monkeypatch.setattr(stopping._thread, "interrupt_main", lambda: interrompu.append(1))
    stopping.surveiller_entree(io.StringIO(""))
    assert stopping.ARRET.wait(5)
    for _ in range(100):
        if interrompu:
            break
        time.sleep(0.02)
    assert interrompu == [1]


def test_une_seule_surveillance(monkeypatch):
    monkeypatch.setattr(stopping._thread, "interrupt_main", lambda: None)
    assert stopping.surveiller_entree(io.StringIO("x\n" * 3))
    assert not stopping.surveiller_entree(io.StringIO(""))


def test_variable_lue_puis_retiree(monkeypatch):
    """Not a pipe (a terminal, NUL): nothing watched; the variable is not inherited."""
    monkeypatch.setenv(stopping.VARIABLE, "1")
    monkeypatch.setattr(stopping, "_entree_est_un_tuyau", lambda: False)
    assert not stopping.depuis_environnement()
    assert stopping.VARIABLE not in os.environ


def test_sans_variable_rien():
    assert not stopping.depuis_environnement()


def test_sortie_sure_sans_application():
    flux = io.StringIO()
    flux.close()
    sortie = stopping.SortieSure(flux)
    assert sortie.write("x") == 1
    sortie.flush()


def _lancer(code, **kw):
    env = {**os.environ, "PYTHONPATH": SRC}
    return stopping.lancer(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=env, **kw
    )


def test_programme_quelconque_interrompu_proprement():
    """Any program importing jobhunter: the closed pipe raises KeyboardInterrupt in it,
    its `finally` runs, it exits."""
    p = _lancer(
        "import jobhunter, time\n"
        "print('pret', flush=True)\n"
        "try:\n"
        "    time.sleep(60)\n"
        "finally:\n"
        "    print('nettoye', flush=True)\n"
    )
    assert p.stdout.readline().strip() == "pret"
    debut = time.monotonic()
    stopping.arreter(p)
    sortie = p.stdout.read()
    p.wait(20)
    assert "nettoye" in sortie
    assert time.monotonic() - debut < 15


def test_programme_cooperatif_finit_son_travail():
    p = _lancer(
        "import jobhunter, sys\n"
        "from jobhunter import stopping\n"
        "stopping.cooperer()\n"
        "print('pret', flush=True)\n"
        "stopping.ARRET.wait(60)\n"
        "print('retrait fait', flush=True)\n"
    )
    assert p.stdout.readline().strip() == "pret"
    stopping.arreter(p)
    assert p.stdout.read().strip() == "retrait fait"
    assert p.wait(20) == 0


def test_un_programme_lance_par_lui_n_herite_pas_du_tuyau():
    """LibreOffice hung on the inherited stop pipe: no PDF from 17 to 22/12/2026."""
    p = _lancer(
        "import jobhunter, subprocess, sys\n"
        "r = subprocess.run([sys.executable, '-c', 'import sys; print(len(sys.stdin.read()))'],\n"
        "                   capture_output=True, text=True, timeout=20)\n"
        "print(r.stdout.strip(), flush=True)\n"
    )
    try:
        assert p.stdout.readline().strip() == "0"
    finally:
        stopping.arreter(p)
        p.wait(20)


def test_tue_s_il_ne_s_arrete_pas():
    """A program that ignores its pipe is killed, with its children, after the delay."""
    p = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.PIPE
    )
    stopping.arreter_et_attendre(p, delai=0.5)
    assert p.poll() is not None


def test_sans_tuyau_tue_tout_de_suite():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    stopping.arreter(p)
    assert p.wait(10) != 0


def test_arreter_tous():
    p = _lancer("import sys; sys.stdin.read()")
    assert stopping.arreter_tous() == 1
    assert p.wait(10) == 0
    assert stopping.arreter_tous() == 0


def test_le_paquet_ne_charge_l_arret_que_sur_demande():
    # jobhunter/__init__.py names the variable itself, so as not to load this module.
    assert stopping.VARIABLE == "JH_ARRET_ENTREE"
