"""What the morning run says to look at: silent sources, documents without a PDF."""

import datetime

from jobhunter import alerts as A
from jobhunter import collect_state as E

JOUR = datetime.date(2026, 12, 22)


def _journal(**sources):
    """One line a day, the last one on JOUR; each source: [(ramenees, verdict), ...]."""
    n = max(len(v) for v in sources.values())
    return [
        {
            "le": (JOUR - datetime.timedelta(days=n - 1 - i)).isoformat() + "T08:00:00",
            "sources": {s: {"ramenees": v[i][0], "verdict": v[i][1]} for s, v in sources.items()},
        }
        for i in range(n)
    ]


def _codes(lignes):
    return {a["source"]: (a["code"], a["n"]) for a in A.sources(lignes, JOUR)}


def test_chaque_silence_a_son_nom():
    vide, ok = (0, "rien à prendre"), (9, "ok")
    assert _codes(
        _journal(
            vie=[ok] * 3 + [vide] * 5,
            jooble=[vide] * 8,
            workday=[ok] * 2 + [(0, "refusé")] * 6,
            eures=[ok] * 8,
            efc=[ok] * 4 + [vide] * 4,  # four quiet days: too early to say
            linkedin=[ok] * 2 + [(0, "limité")] * 6,  # waited out, resumes by itself
        )
    ) == {
        "vie": (A.MUETTE, 5),
        "jooble": (A.JAMAIS, 8),
        "workday": (A.REFUSEE, 6),
    }


def test_une_source_eteinte_ne_dit_rien():
    vieux = _journal(apec=[(0, "refusé")] * 6)
    assert A.sources(vieux, JOUR + datetime.timedelta(days=A.RECENT_JOURS + 1)) == []


def test_un_journal_abime_ne_casse_rien():
    assert A.sources([{}, {"sources": {"x": None}}, {"sources": {"x": {"ramenees": "?"}}}]) == []


def test_l_accueil_ne_montre_que_le_neuf():
    vieille = {"code": A.JAMAIS, "source": "jooble", "n": 60, "depuis": "2026-10-20"}
    neuve = {"code": A.PDF, "n": 3, "depuis": "2026-12-20"}
    assert A.recentes([vieille, neuve], JOUR) == [neuve]
    assert A.recentes(None, JOUR) == []


def test_chaque_code_a_sa_phrase():
    for code in (A.PDF, A.MUETTE, A.JAMAIS, A.REFUSEE):
        t = A.texte({"code": code, "source": "vie", "n": 7, "depuis": "2026-12-01"})
        assert "7" in t and "{" not in t


def test_l_etat_garde_les_alertes_et_les_efface(tmp_path):
    f = tmp_path / "etat.json"
    E.fin(0, [], f, alertes=[{"code": A.PDF, "n": 2}])
    assert E.lire(f)["alertes"] == [{"code": A.PDF, "n": 2}]
    E.fin(0, [], f)
    assert E.lire(f)["alertes"] == []
