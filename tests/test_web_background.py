"""The desktop's background work in the web window (web/background.py), programs faked."""

import subprocess

import pytest

from jobhunter.web import background as bg


@pytest.fixture
def lances(monkeypatch):
    """Records the programs started; each returns what `sortie` says."""

    class Lances(list):
        code, sortie = 0, ""

    vu = Lances()

    def lancer(args, delai, au_fil=None):
        if au_fil:
            au_fil("→ [3/7] Entreprise|Poste")
        vu.append(args[0])
        return subprocess.CompletedProcess(args, vu.code, vu.sortie, "")

    monkeypatch.setattr(bg, "_lancer", lancer)
    return vu


def test_les_descriptions_par_lots_tant_que_ca_avance(monkeypatch, lances):
    restes = iter([10, 4, 4, 4])
    monkeypatch.setattr(bg, "descriptions_manquantes", lambda: next(restes))
    f = bg.Fond(lambda: False)
    f.descriptions()
    assert lances == ["jobhunter.programs.scrape_desc"]  # re-scored after the last batch only
    assert f.version == 1 and "+6 récupérées (4 restantes)" in f.messages[-1]["texte"]
    assert "descriptions" in f.prochain  # it helped: another batch
    f.descriptions()
    assert f.version == 1 and "descriptions" not in f.prochain  # nothing gained: stop
    assert lances == [
        "jobhunter.programs.scrape_desc",
        "jobhunter.programs.scrape_desc",
        "jobhunter.programs.rescore_ats",  # once, for the six of the whole run
    ]


def test_rien_de_recupere_pas_de_rescore(monkeypatch, lances):
    restes = iter([5, 5])
    monkeypatch.setattr(bg, "descriptions_manquantes", lambda: next(restes))
    bg.Fond(lambda: False).descriptions()
    assert lances == ["jobhunter.programs.scrape_desc"]


def test_plafond_de_lots(monkeypatch, lances):
    monkeypatch.setattr(bg, "descriptions_manquantes", lambda: 99)
    f = bg.Fond(lambda: False)
    f.lots = bg.LOT_DESCRIPTIONS
    f.descriptions()
    assert lances == []


def test_la_synchro_ne_dit_rien_quand_rien_ne_change(lances):
    f = bg.Fond(lambda: False)
    lances.sortie = (  # sync_docs' real summary, nothing changed
        "pdf créés: 0 · pdf resynchronisés: 0 · pdf orphelins: 3\n"
        "liens queue réparés: 0 · liens toujours cassés: 1\n"
        "✅ docx = source, pdf = dérivé — tout est aligné.\n"
    )
    f.sync()
    assert f.messages == [] and f.version == 0
    lances.sortie = "pdf créés: 2 · pdf resynchronisés: 0\nliens queue réparés: 1\n"
    f.sync()
    assert f.version == 1 and "2 pdf créés, 0 refaits, 1 liens" in f.messages[-1]["texte"]


def test_le_scan_au_plus_quatre_fois(monkeypatch, lances):
    monkeypatch.setattr("jobhunter.storage.queue.charger", lambda descriptions=False: [])
    f = bg.Fond(lambda: False)
    for _ in range(bg.SCANS_MAX):
        f.scan()
    assert lances.count("jobhunter.programs.scrape_jobs") == bg.SCANS_MAX
    assert f.prochain["scan"] == float("inf")


def test_le_scan_s_arrete_avant_d_etre_tue(monkeypatch):
    monkeypatch.setattr("jobhunter.storage.queue.charger", lambda descriptions=False: [])
    vus = []

    def lancer(args, delai, au_fil=None):
        vus.append((args, delai))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(bg, "_lancer", lancer)
    bg.Fond(lambda: False).scan()
    ((args, delai),) = vus
    budget = int(args[args.index("--budget") + 1])
    assert budget + 300 <= delai  # the last site and its merge fit in what is left


def test_rien_quand_une_tache_tourne_ni_sans_fond(monkeypatch):
    class Api(bg.FondApi):
        pass

    a = Api()
    a._tache = type("T", (), {"code": None})()
    assert a._occupe() is True
    monkeypatch.setenv("JOBHUNTER_SANS_FOND", "1")
    a.demarrer_fond()
    assert a._fond is None
    assert a.fond_etat()["messages"] == []


def test_la_version_suit_la_file(monkeypatch, tmp_path):
    from jobhunter.storage import applications, queue

    f = tmp_path / "apply_queue.json"
    f.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(queue, "CHEMIN", f)
    monkeypatch.setattr(applications, "CHEMIN", tmp_path / "absent.json")
    avant = bg.FondApi().fond_etat()["version"]
    import os

    os.utime(f, (1, 2_000_000_000))  # another program wrote the queue
    assert bg.FondApi().fond_etat()["version"] != avant


def test_demarrage_dit_si_la_mise_a_jour_a_abouti(monkeypatch):
    monkeypatch.setattr(
        "jobhunter.programs.update.confirmer_demarrage", lambda: "Mise à jour confirmée"
    )
    assert bg.FondApi().demarrage() == "Mise à jour confirmée"


def test_la_toile_de_la_fenetre_n_ecrase_pas_la_boucle_de_fond(monkeypatch):
    # 2026-10-28: __main__ set `api._fond = cadre.fond`, the very attribute holding the
    # background loop: every fond_etat call raised and no news reached the page.
    from pathlib import Path

    from jobhunter.web import api as web_api

    monkeypatch.delenv("JOBHUNTER_SANS_FOND", raising=False)
    monkeypatch.setattr(bg.Fond, "demarrer", lambda self: None)
    a = web_api.Api()
    a.demarrer_fond()
    a._toile = lambda nom: None
    assert isinstance(a._fond, bg.Fond)
    assert "messages" in a.fond_etat()
    principal = Path(web_api.__file__).with_name("__main__.py").read_text(encoding="utf-8")
    assert "api._fond =" not in principal


def test_l_avancement_suit_le_programme(monkeypatch):
    vus = []

    def lancer(args, delai, au_fil=None):
        au_fil("→ [3/7] Entreprise|Poste")
        vus.append(dict(f.activite))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(bg, "_lancer", lancer)
    restes = iter([5, 5])
    monkeypatch.setattr(bg, "descriptions_manquantes", lambda: next(restes))
    f = bg.Fond(lambda: False)
    f.descriptions()
    assert vus == [{"libelle": "Descriptions des offres", "fait": 3, "total": 7}]
    assert f.activite is None  # finished: nothing shown
