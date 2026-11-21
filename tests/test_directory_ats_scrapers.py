"""The ats-scrapers directory: only feeds JobHunter reads, Workday tenants included."""

import importlib.util
from pathlib import Path

from jobhunter.sources import directory

OUTIL = Path(__file__).resolve().parent.parent / "tools" / "directories.py"


def _outil():
    spec = importlib.util.spec_from_file_location("directories_outil", OUTIL)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_depuis_ats_scrapers_garde_les_flux_lisibles():
    csv = (
        "name,slug,url\n"
        "Example Corp,examplecorp,https://job-boards.greenhouse.io/examplecorp\n"
        "Example Corp,EXAMPLECORP,https://job-boards.greenhouse.io/EXAMPLECORP\n"  # duplicate
        ",nameless,https://job-boards.greenhouse.io/nameless\n"
        "Elsewhere,elsewhere,https://jobs.lever.co/elsewhere\n"  # not this tool's CSV
        "Odd,odd,https://example.com/careers\n"
    )
    assert _outil().depuis_ats_scrapers("greenhouse", csv) == [
        ["Example Corp", "greenhouse", "examplecorp"]
    ]


def test_depuis_ats_scrapers_workday():
    csv = (
        "name,slug,url\n"
        "Sample Bank,samplebank/External,https://samplebank.wd3.myworkdayjobs.com/en-US/External\n"
    )
    out = _outil().depuis_ats_scrapers("workday", csv)
    assert out == [["Sample Bank", "workday", "samplebank.wd3/External"]]
    assert directory.workday_de_jeton(out[0][2]) == ("samplebank", "wd3", "External")


def test_annuaire_contient_ats_scrapers_et_workday():
    outils = {e.outil for e in directory.entrees()}
    assert {"workday", "smartrecruiters", "personio"} <= outils
    deja = [(e.outil, e.jeton.lower()) for e in directory.entrees()]
    assert len(deja) == len(set(deja))
    assert all(
        directory.workday_de_jeton(e.jeton) for e in directory.entrees() if e.outil == "workday"
    )
