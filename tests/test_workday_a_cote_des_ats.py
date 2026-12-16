"""Workday runs beside the ATS feeds, and each keeps its own incidents.

One after the other, the pass of 2026-12-16 took 16 + 9 minutes; the two read other
hosts, so side by side no host is asked more often. No network.
"""

import threading

from jobhunter.sources import cli as C
from jobhunter.sources import source_yield as R
from jobhunter.sources.common import INCIDENTS


def test_workday_a_cote_et_incidents_separes(monkeypatch):
    workday_parti = threading.Event()

    def ats():
        # Workday has started while the ATS still run: they are side by side.
        assert workday_parti.wait(5)
        INCIDENTS["ats:lever"]["HTTP 500"] += 1
        return [{"titre": "A", "entreprise": "X", "url": "https://x/a"}]

    def workday():
        workday_parti.set()
        INCIDENTS["workday:acme"]["HTTP 429"] += 1
        return [{"titre": "W", "entreprise": "Y", "url": "https://x/w"}]

    vus = []
    monkeypatch.setattr(C, "scan_ats", ats)
    monkeypatch.setattr(C, "scan_workday", workday)
    monkeypatch.setattr(C, "_fusionner", lambda uniq, dry: vus.extend(uniq) or 0)
    monkeypatch.setattr(R, "MESURES", {})

    assert C.main(["--ats", "--workday", "--dry"]) == 0

    assert {o["titre"] for o in vus} == {"A", "W"}
    assert R.MESURES["ats"]["incidents"] == {"ats:lever HTTP 500": 1}
    assert R.MESURES["workday"]["incidents"] == {"workday:acme HTTP 429": 1}


def test_workday_seul_reste_tel_quel(monkeypatch):
    monkeypatch.setattr(C, "scan_workday", lambda: [{"titre": "W", "entreprise": "Y", "url": "u"}])
    monkeypatch.setattr(C, "_fusionner", lambda uniq, dry: 0)
    monkeypatch.setattr(R, "MESURES", {})
    assert C.main(["--workday", "--dry"]) == 0
    assert R.MESURES["workday"]["ramenees"] == 1
