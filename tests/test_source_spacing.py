"""Spacing of the sources that bring nothing to this profile (--espacer).

Per profile: the yield log lives in the profile's folder, so a source dead for
a finance profile stays daily for a nurse. Only the daily pipeline spaces; a
source asked by hand always runs. No network.
"""

import datetime
import inspect

from jobhunter.programs import daily_pipeline
from jobhunter.sources import source_yield as R

J = datetime.date(2026, 12, 8)


def _journal(nom: str, pertinentes: list[int], duree: float = 60.0, dernier: str = "2026-12-07"):
    """One log line per run, the last one on `dernier`, one day apart."""
    fin = datetime.date.fromisoformat(dernier)
    n = len(pertinentes)
    return [
        {
            "le": (fin - datetime.timedelta(days=n - 1 - i)).isoformat() + "T08:00:00",
            "sources": {nom: {"ramenees": 10, "duree": duree, "pertinentes": p}},
        }
        for i, p in enumerate(pertinentes)
    ]


def test_rien_sur_quatorze_collectes_une_fois_par_semaine():
    s = R.espacees(_journal("jooble", [0] * 14), J)
    assert s["jooble"][0] == R.ESPACE_NUL
    assert "aucune offre pertinente" in s["jooble"][1]


def test_trop_peu_d_historique_ne_decide_rien():
    assert R.espacees(_journal("jooble", [0] * 13), J) == {}


def test_une_offre_pertinente_garde_la_source_quotidienne():
    assert R.espacees(_journal("adzuna", [0] * 13 + [3]), J) == {}


def test_tres_cher_par_offre_tous_les_trois_jours():
    # 14 runs of 15 min for one pertinent offer: 210 min per offer.
    s = R.espacees(_journal("linkedin", [0] * 13 + [1], duree=900), J)
    assert s["linkedin"][0] == R.ESPACE_FAIBLE


def test_la_source_espacee_revient_a_son_jour():
    # Last run seven days ago: today it runs, and its new result decides again.
    assert R.espacees(_journal("jooble", [0] * 14, dernier="2026-12-01"), J) == {}
    assert "jooble" in R.espacees(_journal("jooble", [0] * 14, dernier="2026-12-02"), J)


def test_les_lignes_sans_pertinentes_ne_comptent_pas():
    # Older log lines have no `pertinentes`: they must not read as zero.
    vieilles = [
        {"le": "2026-10-01T08:00:00", "sources": {"wtj": {"ramenees": 5, "duree": 60}}}
    ] * 20
    assert R.espacees(vieilles, J) == {}


def test_le_pipeline_quotidien_espace_le_lancement_a_la_main_non():
    # The flag is opt-in (store_true): `collect --wtj` by hand runs WTJ, see below.
    assert '["--espacer"]' in inspect.getsource(daily_pipeline)


def test_collecte_saute_la_source_espacee(monkeypatch, capsys):
    from jobhunter.sources import cli

    appels: list[str] = []
    monkeypatch.setattr(cli, "scan_jooble", lambda: appels.append("jooble") or [])
    monkeypatch.setattr(cli, "scan_adzuna", lambda: appels.append("adzuna") or [])
    monkeypatch.setattr(
        cli._rendement,
        "lire_journal",
        lambda _c: _journal("jooble", [0] * 14, dernier=datetime.date.today().isoformat()),
    )
    monkeypatch.setattr(cli, "_fusionner", lambda *_a, **_k: 0)
    cli.main(["--dry", "--jooble", "--adzuna", "--espacer"])
    assert appels == ["adzuna"]
    assert "jooble espacée" in capsys.readouterr().out
    # By hand, without --espacer, the same source runs.
    appels.clear()
    cli.main(["--dry", "--jooble"])
    assert appels == ["jooble"]
