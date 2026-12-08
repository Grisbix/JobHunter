"""3.92: large employers of the profile's departments, and career sites read by JobPosting.

No network: every request goes through a fake that serves a small site.
"""

import datetime
import json
from typing import Any

import pytest

from jobhunter import inventory
from jobhunter.sources import ats, jobposting
from jobhunter.sources import company_sites as cs
from jobhunter.sources import directories as d


class Rep:
    def __init__(self, code: int, texte: str = "", url: str = "", entetes=None, corps=None):
        self.status_code = code
        self.text = texte
        self.url = url
        self.headers = entetes or {}
        self._corps = corps

    def json(self) -> Any:
        return self._corps


def _ld(**champs: Any) -> str:
    jp = {"@context": "https://schema.org", "@type": "JobPosting", **champs}
    return f'<html><script type="application/ld+json">{json.dumps(jp)}</script></html>'


def _sitemap(urls: list[str], date: str = "") -> str:
    lm = f"<lastmod>{date}</lastmod>" if date else ""
    corps = "".join(f"<url><loc>{u}</loc>{lm}</url>" for u in urls)
    return f'<?xml version="1.0"?><urlset>{corps}</urlset>'


# ── the JobPosting block ─────────────────────────────────────────────────────


def test_extraire_un_bloc_simple():
    jp = jobposting.extraire(_ld(title="Analyste ESG"))
    assert jp and jp["title"] == "Analyste ESG"


def test_extraire_dans_un_graph_et_un_type_liste():
    graphe = {"@graph": [{"@type": "WebPage"}, {"@type": ["JobPosting"], "title": "Infirmier"}]}
    html = f'<script type="application/ld+json">{json.dumps(graphe)}</script>'
    assert jobposting.extraire(html)["title"] == "Infirmier"


def test_extraire_rien():
    assert jobposting.extraire("<html>pas de bloc</html>") is None
    assert jobposting.extraire('<script type="application/ld+json">{oups</script>') is None
    assert jobposting.extraire(_ld().replace("JobPosting", "Organization")) is None


def test_le_lieu():
    jp = {
        "jobLocation": [
            {
                "address": {
                    "addressLocality": "Guéret",
                    "postalCode": "23000",
                    "addressRegion": "Nouvelle-Aquitaine",
                    "addressCountry": {"name": "FR"},
                }
            }
        ]
    }
    assert jobposting.lieu(jp) == "Guéret 23000, Nouvelle-Aquitaine, FR"
    assert jobposting.lieu({"jobLocation": {"address": "Paris"}}) == "Paris"
    vichy = {"jobLocation": {"address": {"addressLocality": "VICHY", "postalCode": 3200}}}
    assert jobposting.lieu(vichy) == "VICHY 03200"
    assert jobposting.lieu({}) == ""


def test_une_offre_echue_est_fermee():
    jour = datetime.date(2026, 12, 8)
    assert not jobposting.ouverte({"validThrough": "2026-12-01T00:00"}, jour)
    assert jobposting.ouverte({"validThrough": "2027-01-01"}, jour)
    assert jobposting.ouverte({}, jour)


# ── finding a career site's feed ─────────────────────────────────────────────

OFFRES = [f"https://jobs.example/fr/offres/analyste-esg-{i}" for i in range(4)]


@pytest.fixture
def site(monkeypatch):
    """jobs.example: robots.txt → sitemap index → offers sitemap → JobPosting pages."""
    pages = {
        "https://jobs.example/robots.txt": Rep(
            200, "User-agent: *\nSitemap: https://jobs.example/sm.xml"
        ),
        "https://jobs.example/sm.xml": Rep(
            200,
            "<sitemapindex><sitemap><loc>https://jobs.example/sm-news.xml</loc></sitemap>"
            "<sitemap><loc>https://jobs.example/sm-offres.xml</loc></sitemap></sitemapindex>",
        ),
        "https://jobs.example/sm-news.xml": Rep(200, _sitemap(["https://jobs.example/news/a"])),
        "https://jobs.example/sm-offres.xml": Rep(200, _sitemap(OFFRES, "2026-12-01")),
    }
    for i, u in enumerate(OFFRES):
        pages[u] = Rep(
            200,
            _ld(
                title=f"Analyste ESG {i}",
                datePosted="2026-12-01",
                description="<p>Le poste</p>",
                hiringOrganization={"name": "Example Group"},
                jobLocation={"address": {"addressLocality": "Limoges"}},
            ),
        )
    demandes: list[str] = []

    def get(_httpx, url, **_kw):
        demandes.append(url)
        return pages.get(url, Rep(404))

    monkeypatch.setattr(ats._commun, "_get_borne", get)
    monkeypatch.setattr(jobposting, "PAUSE", 0)
    monkeypatch.setattr(ats, "SITEMAP_PAUSE", 0)
    from jobhunter.programs import scrape_jobs

    monkeypatch.setattr(scrape_jobs, "robots_autorise", lambda _u: True)
    return {"pages": pages, "demandes": demandes}


def test_flux_jsonld_trouve_le_chemin_des_offres(site):
    trouve = jobposting.flux_jsonld(None, "https://jobs.example/fr/")
    assert trouve == ("https://jobs.example/sm-offres.xml|/fr/offres/|jsonld", 4)


def test_flux_jsonld_respecte_robots(site, monkeypatch):
    from jobhunter.programs import scrape_jobs

    monkeypatch.setattr(scrape_jobs, "robots_autorise", lambda _u: False)
    assert jobposting.flux_jsonld(None, "https://jobs.example/") is None
    assert not any("/fr/offres/" in u for u in site["demandes"])


def test_sans_jobposting_pas_de_flux(site):
    for u in OFFRES:
        site["pages"][u] = Rep(200, "<html>offre sans bloc</html>")
    assert jobposting.flux_jsonld(None, "https://jobs.example/") is None


# ── reading it (feed kind « sitemap », mode « jsonld ») ──────────────────────


def test_lecture_par_jsonld(site, monkeypatch):
    monkeypatch.setattr(ats, "title_ok", lambda t: "esg" in t.lower())
    monkeypatch.setattr(ats, "_connues", lambda: {ats._commun._norm_url(OFFRES[0])})
    monkeypatch.setattr(ats, "SITEMAP_JOURS", 10_000)
    site["pages"][OFFRES[3]] = Rep(200, _ld(title="Analyste ESG 3", validThrough="2020-01-01"))
    out = ats.fetch_autre("sitemap", "https://jobs.example/sm-offres.xml|/fr/offres/|jsonld", "Ex")
    # OFFRES[0] is already in the queue (not read again), OFFRES[3] has closed.
    assert sorted(o["titre"] for o in out) == ["Analyste ESG 1", "Analyste ESG 2"]
    assert OFFRES[0] not in site["demandes"]
    o = min(out, key=lambda x: x["titre"])
    assert o["entreprise"] == "Example Group"
    assert o["location"] == "Limoges"
    assert "Le poste" in o["description"]


def test_un_titre_hors_metier_n_est_pas_lu(site, monkeypatch):
    autre = "https://jobs.example/fr/offres/chef-de-rayon-9"
    site["pages"]["https://jobs.example/sm-offres.xml"] = Rep(200, _sitemap([autre]))
    monkeypatch.setattr(ats, "title_ok", lambda t: "esg" in t.lower())
    monkeypatch.setattr(ats, "_connues", set)
    out = ats.fetch_autre("sitemap", "https://jobs.example/sm-offres.xml|/fr/offres/|jsonld", "Ex")
    assert out == [] and autre not in site["demandes"]


def test_la_passe_est_bornee(site, monkeypatch):
    monkeypatch.setattr(ats, "title_ok", lambda _t: True)
    monkeypatch.setattr(ats, "_connues", set)
    monkeypatch.setattr(ats, "SITEMAP_JOURS", 10_000)
    monkeypatch.setattr(ats, "SITEMAP_PAGES", 2)
    out = ats.fetch_autre("sitemap", "https://jobs.example/sm-offres.xml|/fr/offres/|jsonld", "Ex")
    assert len(out) == 2


# ── the register's companies: way 5, and following the feed ──────────────────


def test_par_jsonld_suit_le_lien_carrieres(monkeypatch):
    accueil = '<a href="https://jobs.example/fr/">Carrières</a>'
    monkeypatch.setattr(
        cs._commun, "_get_borne", lambda *_a, **_k: Rep(200, accueil, "https://www.example.fr/")
    )
    vus = []

    def flux(_httpx, url):
        vus.append(url)
        return ("https://jobs.example/sm.xml|/fr/offres/|jsonld", 12) if "jobs." in url else None

    monkeypatch.setattr(jobposting, "flux_jsonld", flux)
    trouve = cs.par_jsonld(None, "https://www.example.fr/")
    assert trouve == {
        "outil": "sitemap",
        "cle": "https://jobs.example/sm.xml|/fr/offres/|jsonld",
        "url": "https://jobs.example/fr/",
        "par": "jsonld",
    }
    assert vus == ["https://jobs.example/fr/"]


def test_suivre_un_flux_jsonld():
    cfg: dict[str, Any] = {}
    cle = "https://jobs.example.com/sm.xml|/fr/offres/|jsonld"
    msg = inventory.ajouter_flux(cfg, {"autres_flux": []}, ("sitemap", cle))
    assert msg.startswith("＋")
    assert cfg["autres_flux"] == [
        ["sitemap", cle, inventory.nom_de_site("https://jobs.example.com")]
    ]
    assert inventory.ajouter_flux(cfg, {}, ("sitemap", cle)).startswith("déjà suivi")


# ── SIRENE by the profile's departments, websites by SIREN ───────────────────


def test_sirene_par_departement_et_429(monkeypatch):
    vus: list[dict[str, Any]] = []
    reponses = [
        Rep(429, entetes={"Retry-After": "1"}),
        Rep(
            200,
            corps={
                "results": [{"nom_raison_sociale": "HOPITAL", "siren": "123456789"}],
                "total_pages": 1,
            },
        ),
    ]

    def get(_httpx, _url, params=None, **_kw):
        vus.append(dict(params))
        return reponses.pop(0)

    monkeypatch.setattr(d._reseau, "get_borne", get)
    monkeypatch.setattr(d.time, "sleep", lambda _s: None)
    out = d.sirene("Q", departements=["23", "87"])
    assert [e["siren"] for e in out] == ["123456789"]
    assert vus[0]["departement"] == "23,87"
    assert vus[0]["tranche_effectif_salarie"].startswith("41,")
    assert len(vus) == 2  # the 429 was waited once, then asked again


def test_sites_par_siren(monkeypatch):
    corps = {
        "results": {
            "bindings": [
                {"n": {"value": "123456789"}, "s": {"value": "https://www.hopital.example"}},
                {"n": {"value": "123456789"}, "s": {"value": "https://autre.example"}},
            ]
        }
    }
    monkeypatch.setattr(d._reseau, "get_borne", lambda *_a, **_k: Rep(200, corps=corps))
    assert d.sites_par_siren(["123456789", "pas-un-siren"]) == {
        "123456789": "https://www.hopital.example"
    }


def test_importer_met_les_departements_d_abord(monkeypatch):
    from jobhunter.scoring import zones
    from jobhunter.sources import countries
    from jobhunter.storage import companies

    monkeypatch.setattr(countries, "maison", lambda: "fr")
    monkeypatch.setattr(zones, "departements_vises", lambda: ["23"])
    monkeypatch.setattr(d, "wikidata", lambda _iso: [])
    monkeypatch.setattr(d, "familles_du_profil", lambda: [])
    monkeypatch.setattr(d.time, "sleep", lambda _s: None)

    def sirene(_sections="", limite=400, departements=()):
        if departements:
            return [{"nom": "LOCALE", "siren": "111111111", "source": "sirene"}]
        return [
            {"nom": "NATIONALE", "siren": "222222222", "source": "sirene"},
            {"nom": "LOCALE", "siren": "111111111", "source": "sirene"},
        ]

    monkeypatch.setattr(d, "sirene", sirene)
    monkeypatch.setattr(d, "sites_par_siren", lambda s: {"111111111": "https://locale.example"})
    gardes: list[Any] = []
    monkeypatch.setattr(companies, "charger", lambda _q: {})
    monkeypatch.setattr(
        companies, "ajouter_annuaire", lambda _q, g, *_a: gardes.extend(g) or len(g)
    )
    from jobhunter.storage import lock

    monkeypatch.setattr(lock, "prendre_verrou", lambda *_a, **_k: True)
    monkeypatch.setattr(lock, "rendre_verrou", lambda *_a, **_k: None)
    r = d.importer(10)
    assert [e["nom"] for e in gardes] == ["LOCALE", "NATIONALE"]
    assert gardes[0]["site_web"] == "https://locale.example"
    assert r["ajoutes"] == 2
