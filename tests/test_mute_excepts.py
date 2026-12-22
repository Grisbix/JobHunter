"""An exception ignored on purpose leaves a trace (jobhunter.log.avalee)."""

import ast
import logging
from pathlib import Path

import pytest

from jobhunter import log

SRC = Path(__file__).resolve().parent.parent / "src" / "jobhunter"


def _muets(f):
    for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if not isinstance(n, ast.ExceptHandler) or n.name:
            continue
        noms = {x.id for x in ast.walk(n.type) if isinstance(x, ast.Name)} if n.type else {""}
        parle = any(isinstance(x, (ast.Raise, ast.Call)) for s in n.body for x in ast.walk(s))
        if noms & {"Exception", "BaseException", ""} and not parle:
            yield n.lineno


def test_aucun_except_large_n_est_muet():
    trouves = [
        f"{f.relative_to(SRC)}:{l}"
        for f in SRC.rglob("*.py")
        if f.name != "log.py" and not f.name.startswith("test_")
        for l in _muets(f)
    ]
    assert not trouves, "add `avalee()` (jobhunter.log) as the first line: " + ", ".join(trouves)


@pytest.fixture
def fichier(tmp_path):
    racine = logging.getLogger(log.RACINE)
    avant = list(racine.handlers)
    log.AVALEES.clear()
    f = tmp_path / "j.log"
    log.configurer(fichier=f)
    yield f
    for h in [h for h in racine.handlers if h not in avant]:
        racine.removeHandler(h)
        h.close()
    log.AVALEES.clear()


def _rate():
    try:
        int("abc")
    except Exception:  # noqa: BLE001
        log.avalee()


def test_la_premiere_est_ecrite_les_suivantes_comptees(fichier, capsys):
    for _ in range(3):
        _rate()
    log._bilan_avalees()
    lignes = fichier.read_text(encoding="utf-8").splitlines()
    assert len(lignes) == 2
    assert "ValueError" in lignes[0] and "test_mute_excepts.py" in lignes[0]
    assert "3 fois" in lignes[1]
    assert capsys.readouterr().out == ""  # programs read the console: nothing there


def test_hors_d_un_except_ne_fait_rien(fichier):
    log.avalee()
    assert not log.AVALEES


def test_le_journal_de_l_application_garde_quatorze_jours(tmp_path, monkeypatch, fichier):
    monkeypatch.setenv("JOBHUNTER_JOURNAL", "")
    for j in range(1, 21):
        (tmp_path / f"app_2026-01-{j:02}.log").write_text("x", encoding="utf-8")
    (tmp_path / "pipeline_2026-01-01_0800.log").write_text("x", encoding="utf-8")
    f = log.de_l_application(tmp_path)
    log.journal("essai").info("bonjour")
    assert f is not None and "bonjour" in f.read_text(encoding="utf-8")
    gardes = sorted(p.name for p in tmp_path.glob("app_*.log"))
    assert len(gardes) == 14 and gardes[0] == "app_2026-01-08.log"
    assert (tmp_path / "pipeline_2026-01-01_0800.log").exists()
