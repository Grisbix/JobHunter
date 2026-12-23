"""The browser reader of career sites: which sites, in what order, and nothing lost when cut.

2026-12-23: the application stopped the program after 30 minutes, at the fifteenth site of
64, and the merge waited for the last one: 15 offers read, none in the queue, every time.
"""

import datetime
import json

import pytest

from jobhunter.programs import scrape_jobs as sj
from jobhunter.sources import common, feeds, site_rounds
from jobhunter.storage.queue import VerrouIndisponible

MAINTENANT = datetime.datetime(2026, 12, 23, 18, 0)


def _entree(url):
    return {"num": 1, "url": url, "domain": url.split("/")[2]}


def _il_y_a(**kw):
    return (datetime.datetime.now() - datetime.timedelta(**kw)).isoformat(timespec="minutes")


def _offre(url, titre="Analyste ESG"):
    return {"titre": titre, "url": url, "entreprise": "X", "location": "Paris"}


# ── Which sites are due ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("etat", "attendu"),
    [
        ({}, False),  # never read
        ({"lu": "2026-12-23T08:00", "vides": 0}, True),  # this morning
        ({"lu": "2026-12-22T17:00", "vides": 0}, False),  # yesterday
        ({"lu": "2026-12-20T18:00", "vides": 3}, True),  # nothing three times: a week
        ({"lu": "2026-12-15T18:00", "vides": 3}, False),
        ({"lu": "2026-12-20T18:00", "vides": 2}, False),
        ({"lu": "2026-12-01T18:00", "refus": "HTTP 403"}, True),  # refused: 30 days
        ({"lu": "2026-11-20T18:00", "refus": "HTTP 403"}, False),
        ({"lu": "2027-01-10T18:00"}, False),  # the clock went back
        ({"lu": "abîmé"}, False),
    ],
)
def test_attend(monkeypatch, etat, attendu):
    monkeypatch.setattr("jobhunter.collect_policy.attente_refus_jours", lambda: 30)
    assert site_rounds.attend(etat, MAINTENANT) is attendu


def test_le_plus_ancien_d_abord_et_les_autres_laisses():
    urls = [
        "https://www.kkr.com",
        "https://www.apax.com",
        "https://www.kearney.com",
        "https://recrutement.natixis.com",
        "https://www.glassdoor.fr",
        "https://www.bain.com",
    ]
    etat = {
        urls[0]: {"lu": _il_y_a(days=2)},
        urls[1]: {"lu": _il_y_a(days=5)},
        urls[5]: {"lu": _il_y_a(hours=2)},
    }
    a_lire, laisses = site_rounds.choisir(
        map(_entree, urls), etat, sj.extract_company_name, {"bpce"}
    )
    assert [e["url"] for e in a_lire] == [urls[2], urls[1], urls[0]]  # never read first
    assert laisses == {"flux": 1, "refus": 1, "recents": 1}


def test_un_flux_muet_ne_remplace_pas_le_navigateur(monkeypatch, tmp_path):
    cfg = {"workday_flux": [["ardian", "wd103", "X", "Ardian"]], "ats_slugs": {}}
    cfg["autres_flux"] = [
        ["bpce", "recrutement.bpce.fr", "Groupe BPCE"],
        ["sfrss", "careers.swissre.com", "Swiss Re"],
    ]
    cfg["flux_suspendus"] = ["sfrss:careers.swissre.com"]
    f = tmp_path / "sources_config.json"
    f.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(common, "SOURCES_CFG", f)
    for nom in ("ATS_SLUGS", "WORKDAY_FLUX", "AUTRES_FLUX"):
        monkeypatch.setattr(common, nom, getattr(common, nom))  # put back afterwards
    (tmp_path / feeds.FICHIER).write_text(
        json.dumps(
            {
                "workday:ardian": {"retenues_le": "2026-11-15T08:21"},  # refused since
                "bpce:recrutement.bpce.fr": {"retenues_le": "2026-12-23T08:06"},
                "sfrss:careers.swissre.com": {"retenues_le": "2026-12-23T08:06"},  # suspended
            }
        ),
        encoding="utf-8",
    )
    assert site_rounds.noms_par_flux(MAINTENANT) == {"bpce"}


def test_un_site_qui_fige_ne_reste_pas_le_premier(tmp_path):
    f = tmp_path / site_rounds.FICHIER
    site_rounds.noter(f, "https://www.kkr.com", 2, trouve="https://www.kkr.com/jobs")
    site_rounds.commencer(f, "https://www.kkr.com")  # then killed: no result written
    site_rounds.commencer(f, "https://www.apax.com")
    etat = site_rounds.lire(f)
    assert etat["https://www.kkr.com"]["chemin"] == "https://www.kkr.com/jobs"
    assert all(site_rounds.attend(e) for e in etat.values())


def test_noter_compte_les_vides_et_garde_la_page(tmp_path):
    f = tmp_path / site_rounds.FICHIER
    site_rounds.noter(f, "u", 3, trouve="u/jobs")
    site_rounds.noter(f, "u", 0)
    site_rounds.noter(f, "u", 0, limite=True)  # « slow down » is not an empty answer
    e = site_rounds.lire(f)["u"]
    assert (e["vides"], e["offres"], e["chemin"]) == (1, 0, "u/jobs")
    f.write_text("{", encoding="utf-8")
    assert site_rounds.lire(f) == {}


# ── One site ──────────────────────────────────────────────────────────────


class _Page:
    """A browser page answering `statuts` by address (404 elsewhere), and its offers."""

    def __init__(self, statuts, offres=(), arrivee=None):
        self.statuts, self.offres, self.arrivee = statuts, list(offres), arrivee or {}
        self.vues, self.url, self.evalues = [], "", 0

    def goto(self, url, **_kw):
        self.vues.append(url)
        self.url = self.arrivee.get(url, url)
        return type("R", (), {"status": self.statuts.get(url, 404)})()

    def evaluate(self, js):
        self.evalues += 1
        if js == sj.PAGE_ANALYZE_OFFERS_JS:
            return {"isJobPage": bool(self.offres)}
        return self.offres if js == sj.EXTRACT_OFFERS_JS else None


@pytest.fixture
def vite(monkeypatch):
    monkeypatch.setattr(sj.time, "sleep", lambda _s: None)
    monkeypatch.setattr(sj, "robots_autorise", lambda _u: True)
    monkeypatch.setattr(sj, "offre_retenue", lambda _t: True)
    monkeypatch.setattr("jobhunter.navigation.careers.goto_careers", lambda _p: {})


BASE = "https://www.exemple.com"


def test_un_refus_a_l_entree_arrete_le_site(vite):
    page, e = _Page({BASE: 403}), _entree(BASE)
    assert sj.scrape_site(page, e) == []
    assert page.vues == [BASE] and e["refus"] == "HTTP 403"


@pytest.mark.parametrize(
    "base", ["https://www.welcometothejungle.com", "https://exemple.breezy.hr"]
)
def test_un_refus_arrete_aussi_les_lecteurs_propres_a_un_site(vite, monkeypatch, base):
    # Welcome to the Jungle answered 403: its error page was read as « 0 offers » for each
    # of its companies in turn.
    monkeypatch.setattr(sj, "wtj_entreprises", lambda _u: ["axa", "ey", "natixis"])
    page = _Page({base: 403, base + "/fr/companies/axa/jobs": 403})
    e = _entree(base)
    assert sj.scrape_site(page, e) == []
    assert len(page.vues) == 1 and e["refus"] == "HTTP 403"


def test_un_429_arrete_le_site_sans_le_dire_refuse(vite):
    page, e = _Page({BASE: 200, BASE + "/careers": 429}), _entree(BASE)
    assert sj.scrape_site(page, e) == []
    assert page.vues[-1] == BASE + "/careers" and e["limite"] and "refus" not in e


def test_la_page_trouvee_la_derniere_fois_est_lue_d_abord(vite):
    jobs = BASE + "/nous-rejoindre"
    page = _Page({jobs: 200}, [{"title": "Analyste ESG", "url": jobs + "/1"}])
    e = {**_entree(BASE), "chemin": jobs}
    assert [o["url"] for o in sj.scrape_site(page, e)] == [jobs + "/1"]
    assert page.vues == [jobs] and e["trouve"] == jobs


def test_une_adresse_devinee_absente_n_est_pas_analysee(vite):
    # Every guess but one is a 404, and that one redirects to the home page already read.
    page = _Page({BASE: 200, BASE + "/jobs": 200}, arrivee={BASE + "/jobs": BASE + "/"})
    sj.scrape_site(page, _entree(BASE))
    assert page.evalues == 2  # cookies and analysis of the home page, nothing after it


def test_le_lien_carrieres_passe_avant_les_adresses_devinees(vite, monkeypatch):
    emplois = "https://jobs.exemple.com/liste"

    def goto_careers(p):
        p.url, p.offres = emplois, [{"title": "Analyste ESG", "url": emplois + "/1"}]
        return {"clicked": True, "label": "Nous rejoindre"}

    monkeypatch.setattr("jobhunter.navigation.careers.goto_careers", goto_careers)
    page, e = _Page({BASE: 200}), _entree(BASE)
    assert [o["url"] for o in sj.scrape_site(page, e)] == [emplois + "/1"]
    assert page.vues == [BASE] and e["trouve"] == emplois  # opened directly next time


def test_un_site_lent_est_quitte(vite, monkeypatch):
    horloge = iter(range(0, 10_000, 40))
    monkeypatch.setattr(sj.time, "monotonic", lambda: next(horloge))
    page = _Page({})
    assert sj.scrape_site(page, _entree(BASE)) == []
    assert len(page.vues) == sj.PAR_SITE_S // 40


# ── The round ─────────────────────────────────────────────────────────────


@pytest.fixture
def tournee(vite, monkeypatch, tmp_path):
    """tournee(lire_site, **options) → sites read; three sites, no browser, throwaway data."""
    monkeypatch.setattr(sj._racine, "scripts", lambda: tmp_path)
    monkeypatch.setattr(site_rounds, "noms_par_flux", lambda: set())
    f = tmp_path / "unique_domains.txt"
    f.write_text("https://a.com\nhttps://b.com\nhttps://c.com\n", encoding="utf-8")

    class Faux:
        def __getattr__(self, _nom):
            return lambda *a, **k: self

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("playwright.sync_api.sync_playwright", Faux)
    monkeypatch.setattr(sj, "_lancer", lambda *a, **k: Faux())
    monkeypatch.setattr("jobhunter.navigation.browser.block_resources", lambda *a, **k: None)

    def faire(lire_site, **options):
        lus = []

        def scrape(_page, entry, **_kw):
            lus.append(entry["domain"])
            return lire_site(entry)

        monkeypatch.setattr(sj, "scrape_site", scrape)
        options.setdefault("tournee", True)
        sj.scrape_all_sites(str(f), str(tmp_path / "offres.json"), **options)
        return lus

    return faire


def test_une_tournee_coupee_reprend_ou_elle_s_est_arretee(tournee):
    class Coupee(BaseException):
        """The application stopped the program."""

    def lire_site(entry):
        if entry["domain"] == "b.com":
            raise Coupee
        return [_offre(entry["url"] + "/1")]

    recues = []
    with pytest.raises(Coupee):
        tournee(lire_site, apres_site=recues.extend)
    assert [o["url"] for o in recues] == ["https://a.com/1"]  # already handed over
    assert tournee(lambda e: []) == ["c.com"]  # a and b had their turn
    assert tournee(lambda e: []) == []


def test_le_budget_arrete_entre_deux_sites(tournee, monkeypatch):
    horloge = iter([0, 0, 500, 2000, 9999])
    monkeypatch.setattr(sj.time, "monotonic", lambda: next(horloge))
    assert tournee(lambda e: [], budget_s=1400) == ["a.com", "b.com"]


def test_un_site_en_erreur_passe_son_tour(tournee):
    def casse(_entry):
        raise RuntimeError("page fermée")

    assert tournee(casse) == ["a.com", "b.com", "c.com"]
    assert tournee(casse) == []  # not retried at once, ahead of the others


def test_les_sites_demandes_sont_lus_meme_deja_lus(tournee):
    tournee(lambda e: [])
    assert tournee(lambda e: [], tournee=False) == ["a.com", "b.com", "c.com"]


# ── The queue ─────────────────────────────────────────────────────────────


@pytest.fixture
def fusions(monkeypatch):
    monkeypatch.setattr(
        "jobhunter.sources.ats._connues", lambda: {common._norm_url("https://a.com/vue")}
    )
    lots = []
    monkeypatch.setattr(sj, "merger", lambda o, dry=False: lots.append([x["url"] for x in o]))
    return lots


def test_les_neuves_entrent_aussitot_les_connues_a_la_fin(fusions):
    f = sj.Fusion()
    f.ajouter([_offre("https://a.com/1"), _offre("https://a.com/vue")])
    assert fusions == [["https://a.com/1"]]
    f.ajouter([_offre("https://a.com/vue")])
    assert len(fusions) == 1  # nothing new: the queue is not rewritten
    f.finir()
    assert fusions[1:] == [["https://a.com/vue", "https://a.com/vue"]]


def test_une_file_occupee_garde_les_offres(fusions, monkeypatch):
    f = sj.Fusion()
    bonne = sj.merger

    def occupee(*a, **k):
        raise VerrouIndisponible("occupée")

    monkeypatch.setattr(sj, "merger", occupee)
    f.ajouter([_offre("https://a.com/1")])
    monkeypatch.setattr(sj, "merger", bonne)
    f.ajouter([_offre("https://b.com/2")])
    assert fusions == [["https://a.com/1", "https://b.com/2"]]
