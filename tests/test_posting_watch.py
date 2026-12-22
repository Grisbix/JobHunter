"""The postings applied to, read again (programs/posting_watch): no network."""

import json

import pytest

from jobhunter import postings
from jobhunter.programs import posting_watch as pw
from jobhunter.storage import applications as suivi_io
from jobhunter.storage import queue as queue_io
from jobhunter.web import api

CORPS = (
    "We are looking for a sustainability analyst to join our reporting team in Paris. "
    "You will collect the data of our sites, prepare the annual report and work with the "
    "finance department on the indicators our investors ask for. You know spreadsheets well "
    "and you write clearly. The team has six people and meets every week. "
)
AVANT = CORPS + "Salary: €45,000 per year."
JOUR = "2026-12-23"


def offre(nom, url="https://jobs.example/1", **plus):
    return {"entreprise": nom, "poste": "Analyst", "url": url, **plus}


@pytest.fixture(autouse=True)
def sans_pause(monkeypatch, tmp_path):
    monkeypatch.setattr(pw.time, "sleep", lambda s: None)
    monkeypatch.setattr(postings, "dossier", lambda: tmp_path / "Postings")


def test_a_lire():
    offres = [
        offre("Envoyee"),
        offre("Recente"),
        offre("Vieille"),
        offre("Refusee"),
        offre("Fermee", link_status="EXPIREE"),
        offre("SansLien", url=""),
        offre("Jamais"),
    ]
    suivi = {
        "Envoyee|Analyst": {"s": "postulé", "d": "2026-12-10"},
        "Recente|Analyst": {"s": "relancé", "d": "2026-12-10"},
        "Vieille|Analyst": {"s": "postulé", "d": "2026-06-01"},
        "Refusee|Analyst": {"s": "refus", "d": "2026-12-10"},
        "Fermee|Analyst": {"s": "postulé", "d": "2026-12-10"},
        "SansLien|Analyst": {"s": "postulé", "d": "2026-12-10"},
    }
    etat = {"Envoyee|Analyst": {"lu": "2026-12-20"}, "Recente|Analyst": {"lu": "2026-12-22"}}
    assert [o["entreprise"] for o in pw.a_lire(offres, suivi, etat, JOUR)] == ["Envoyee"]


def test_compare_a_la_copie_du_jour_de_l_envoi(tmp_path):
    o = offre("Acme")
    assert postings.archiver({**o, "description": AVANT}, tmp_path / "Postings", "2026-12-10")
    etat = {}
    out = pw.suivre([o], etat, JOUR, lambda url: CORPS)
    assert out == {"Acme|Analyst": [{"quoi": "salaire", "avant": "45 000", "apres": ""}]}
    assert etat["Acme|Analyst"]["lu"] == JOUR


def test_la_premiere_lecture_sert_de_reference_sans_copie_comparable():
    o, etat = offre("Acme"), {}
    assert pw.suivre([o], etat, JOUR, lambda url: AVANT) == {"Acme|Analyst": []}
    assert pw.suivre([o], etat, "2026-12-26", lambda url: CORPS)["Acme|Analyst"]


def test_un_refus_arrete_le_site_pas_les_autres():
    lus = []

    def lecteur(url):
        lus.append(url)
        if "ferme" in url:
            raise pw.Refus("ferme.example")
        return AVANT

    offres = [
        offre("A", "https://fr.ferme.example/1"),
        offre("B", "https://www.ferme.example/2"),
        offre("C", "https://ouvert.example/3"),
    ]
    etat = {}
    assert list(pw.suivre(offres, etat, JOUR, lecteur)) == ["C|Analyst"]
    assert lus == ["https://fr.ferme.example/1", "https://ouvert.example/3"]
    assert "A|Analyst" not in etat  # asked again next time


def test_une_page_illisible_ne_conclut_rien():
    def panne(url):
        raise OSError("coupure")

    etat = {}
    assert pw.suivre([offre("A")], etat, JOUR, panne) == {} and etat == {}
    assert pw.suivre([offre("A")], etat, JOUR, lambda u: "") == {}
    assert "reference" not in etat["A|Analyst"]


class Rep:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


def test_lire_une_page_avec_jobposting(monkeypatch):
    from jobhunter.sources import common

    d = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Analyst"}
    page = json.dumps({**d, "description": f"<p>{AVANT}</p>"})
    rep = Rep(200, f'<script type="application/ld+json">{page}</script>')
    monkeypatch.setattr(common, "_get_borne", lambda *a, **k: rep)
    assert "sustainability analyst" in pw.lire("https://jobs.example/1")
    rep.text = "<html>rien</html>"
    assert pw.lire("https://jobs.example/1") == ""
    rep.status_code = 403
    with pytest.raises(pw.Refus):
        pw.lire("https://jobs.example/1")


def test_linkedin_bride_arrete(monkeypatch):
    from jobhunter.programs import linkedin_desc as li

    monkeypatch.setitem(li.BRIDAGES, "n", 0)

    def bride(jid, client, essais=4):
        li.BRIDAGES["n"] += 1
        return ""

    monkeypatch.setattr(li, "description", bride)
    with pytest.raises(pw.Refus):
        pw.lire("https://www.linkedin.com/jobs/view/4001234567")


def test_noter_pose_puis_retire(tmp_path, monkeypatch):
    monkeypatch.setattr(queue_io, "CHEMIN", tmp_path / "apply_queue.json", raising=False)
    file = [offre("Acme"), offre("Autre")]

    class T:
        def __enter__(self):
            return file

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(queue_io, "transaction", lambda **k: T())
    c = [{"quoi": "contrat", "avant": "CDI", "apres": "CDD"}]
    assert pw.noter({"Acme|Analyst": c}, JOUR) == 1
    assert file[0]["annonce_modifiee"] == {"le": JOUR, "quoi": c}
    assert pw.noter({"Acme|Analyst": c}, "2026-12-26") == 0
    assert file[0]["annonce_modifiee"]["le"] == JOUR
    assert api.fiche(file[0], {}, "")["annonce_modifiee"]["quoi"] == c
    assert api.fiche(file[1], {}, "")["annonce_modifiee"] is None
    suivi = {"Acme|Analyst": {"s": "postulé", "d": JOUR}, "Autre|Analyst": {"s": "postulé"}}
    d = api.candidatures(file, suivi)
    cartes = {e["entreprise"]: e for col in d["colonnes"] for e in col["entrees"]}
    assert cartes["Acme"]["modifiee"] is True and cartes["Autre"]["modifiee"] is False
    assert pw.noter({"Acme|Analyst": []}, "2026-12-29") == 0
    assert "annonce_modifiee" not in file[0]


def test_main_garde_l_etat_des_seules_candidatures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pw._racine, "scripts", lambda: tmp_path)
    monkeypatch.setattr(suivi_io, "charger", lambda: {"Acme|Analyst": {"s": "postulé"}})
    monkeypatch.setattr(queue_io, "charger", lambda **k: [offre("Acme")])
    (tmp_path / pw.ETAT).write_text(json.dumps({"Partie|X": {"lu": JOUR}}), encoding="utf-8")
    monkeypatch.setattr(
        pw, "suivre", lambda todo, etat, jour: etat.update({"Acme|Analyst": {}}) or {}
    )
    assert pw.main(["--dry"]) == 0
    assert "1 annonce(s) à relire" in capsys.readouterr().out
    assert pw.main([]) == 0
    assert list(json.loads((tmp_path / pw.ETAT).read_text(encoding="utf-8"))) == ["Acme|Analyst"]
    from jobhunter.programs.daily_pipeline import _COMPTEURS

    m = _COMPTEURS["suivi_annonces"].search(capsys.readouterr().out)
    assert m and m.group(1) == "0"
