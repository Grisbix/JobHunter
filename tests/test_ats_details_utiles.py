"""SmartRecruiters: a detail call only when the merge would use its description.

The list gives title and URL; the description costs one call per posting, made one
at a time. On 2026-12-16, 690 of 834 such calls were for postings the merge then
dropped or already had with their text: 13 of the 16 minutes of the ATS pass.
No network.
"""

import pytest
from conftest import Reponse

from jobhunter.sources import ats as A


@pytest.fixture
def sr(monkeypatch):
    details: list[str] = []
    postes = [
        {"id": "1", "name": "Analyste ESG neuf"},
        {"id": "2", "name": "Analyste ESG deja decrit"},
        {"id": "3", "name": "Analyste ESG sans texte"},
        {"id": "4", "name": "Analyste ESG rejete"},
        {"id": "5", "name": "Analyste ESG refuse"},
        {"id": "6", "name": "Analyste ESG autre titre"},
    ]

    def get(_mod, url, **_k):
        if url.endswith("limit=100"):
            return Reponse({"content": postes})
        details.append(url.rsplit("/", 1)[1])
        return Reponse({"jobAd": {"sections": {"a": {"text": "texte"}}}})

    monkeypatch.setattr(A._commun, "_get_borne", get)
    monkeypatch.setattr(A, "title_ok", lambda t: "ESG" in t)
    monkeypatch.setattr(A.time, "sleep", lambda _s: None)
    monkeypatch.setattr(A, "nom_ats", lambda _s: "Acme")
    monkeypatch.setattr(
        A,
        "_MEMOIRE",
        {
            "cles": {"acme|analyste esg deja decrit": True, "acme|analyste esg sans texte": False},
            # same posting, the title corrected at the source: found by URL
            "urls": {A._commun._norm_url("https://jobs.smartrecruiters.com/acme/6"): True},
            "refusees": {"Acme|Analyste ESG refuse"},
            "rejetees": {"Acme|Analyste ESG rejete"},
        },
    )
    return details


def test_detail_seulement_si_la_fusion_s_en_sert(sr):
    out = A.fetch_ats("smartrecruiters", "acme")
    # Every posting kept by title is still returned: the merge decides, as before.
    assert len(out) == 6
    assert sr == ["1", "3"]
    decrites = {o["titre"] for o in out if o.get("description")}
    assert decrites == {"Analyste ESG neuf", "Analyste ESG sans texte"}


def test_memoire_illisible_tout_est_detaille(monkeypatch):
    def casse(*_a, **_k):
        raise OSError("file absente")

    monkeypatch.setattr(A, "_MEMOIRE", None)
    from jobhunter.storage import queue as queue_io

    monkeypatch.setattr(queue_io, "charger", casse)
    assert A._detail_utile({"entreprise": "Acme", "titre": "x", "url": "https://x/1"})
