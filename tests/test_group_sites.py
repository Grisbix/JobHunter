"""Readers of the large groups' own careers sites (sources.group_sites), and the themes of
the shared tools met the same day. Without network: responses cut from the real pages of
2026-12-23."""

import datetime

import pytest
from conftest import Reponse

from jobhunter import sources as J
from jobhunter.sources import ats, common, company_lists, group_sites


@pytest.fixture
def lire(monkeypatch):
    """lire(kind, cle, reponse) -> (offers, calls); `reponse(url, json)` gives the body."""
    monkeypatch.setattr("jobhunter.sources.keywords.mots", lambda source, n: ["esg"])
    monkeypatch.setattr(J, "WORKDAY_PAUSE", 0)
    monkeypatch.setattr(ats, "SITEMAP_PAUSE", 0)
    monkeypatch.setattr(ats, "_connues", set)
    monkeypatch.setattr("jobhunter.programs.scrape_jobs.robots_autorise", lambda url: True)

    def faire(kind, cle, reponse, nom="Groupe", statut=200):
        appels = []

        def envoi(_httpx, url, **kw):
            appels.append((url, kw.get("json")))
            return Reponse(reponse(url), statut)

        monkeypatch.setattr(J, "_get_borne", envoi)
        monkeypatch.setattr(J, "_post_borne", envoi)
        J.INCIDENTS.clear()
        return J.fetch_autre(kind, cle, nom), appels

    yield faire
    J.INCIDENTS.clear()


def test_bpce_la_marque_est_l_employeur(lire):
    offre = {
        "title": "Analyste ISR/ESG (F/H)",
        "link": {"url": "/job/analyste-isr-esg-f-h"},
        "brand": ["Caisse d&#039;Epargne Ile de France"],
        "localisation": "Paris",
        "date": "2026-12-16",
        "description": "<h2>Le poste</h2><p>Analyse ESG</p>",
    }
    sans_lien = {"title": "Analyste ESG", "link": None, "brand": []}
    r, appels = lire(
        "bpce", "recrutement.bpce.fr", lambda u: {"data": {"items": [offre, sans_lien]}}
    )
    assert len(r) == 1
    assert r[0]["entreprise"] == "Caisse d'Epargne Ile de France"
    assert r[0]["url"] == "https://recrutement.bpce.fr/job/analyste-isr-esg-f-h"
    assert r[0]["date"] == "2026-12-16" and "Analyse ESG" in r[0]["description"]
    assert appels[0][1]["keyword"] == "esg" and appels[0][1]["size"] == 50


CARTE_BNP = """<article class="card-custom"><a href="/emploi-carriere/offre-emploi/{slug}" class="card-link">
<div class="offer-type">CDI</div><div class="offer-location">
<span class="icon icon-location" aria-hidden="true"></span> Paris, Île-de-France, France </div>
<h3 class="title-4">{titre}</h3></a></article>"""

FICHE_BNP = """<script type="application/ld+json">{"@type": "JobPosting", "title": "ESG Analyst",
"datePosted": "2026-12-20", "description": "Climate risk",
"hiringOrganization": {"name": "BNP Paribas SA"}}</script>"""


def test_bnp_lit_les_pages_et_jamais_la_recherche(lire):
    def reponse(url):
        if "page=1" in url:
            return CARTE_BNP.format(slug="esg-analyst", titre="ESG &amp; Climate Analyst") + (
                CARTE_BNP.format(slug="chauffeur", titre="Chauffeur")
            )
        return FICHE_BNP if "/offre-emploi/" in url else "<html>fin</html>"

    r, appels = lire("bnpparibas", "group.bnpparibas", reponse, nom="BNP Paribas")
    urls = [u for u, _ in appels]
    assert not any("q=" in u for u in urls)  # closed by its robots.txt
    assert sum("page=" in u for u in urls) == 2  # stops at the first empty page
    assert not any("chauffeur" in u for u in urls)  # a page is read only for a wanted title
    assert [(o["titre"], o["location"], o["entreprise"], o["date"]) for o in r] == [
        ("ESG & Climate Analyst", "Paris, Île-de-France, France", "BNP Paribas", "2026-12-20")
    ]
    assert "Climate risk" in r[0]["description"]


def test_bnp_une_offre_deja_connue_n_est_pas_rouverte(lire, monkeypatch):
    url = "https://group.bnpparibas/emploi-carriere/offre-emploi/esg-analyst"
    page = CARTE_BNP.format(slug="esg-analyst", titre="ESG Analyst")
    connue = {common._norm_url(url)}

    def reponse(u):
        monkeypatch.setattr(ats, "_connues", lambda: connue)
        return page if "page=1" in u else ""

    r, appels = lire("bnpparibas", "group.bnpparibas", reponse)
    assert len(r) == 1 and url not in [u for u, _ in appels]


def test_danone_lieu_date_et_texte(lire):
    j = {
        "url": "/en-global/jobs/sustainable-finance-36134-nl-nl.html",
        "elements": {
            "title": "Internship Sustainable Finance ",
            "city": "Paris",
            "country": "France",
            "posted": "1796810820000",
            "descriptionHeader": "<p>Do you love finance?</p>",
            "description": "<p>Nature</p>",
        },
    }
    r, _ = lire("danone", "careers.danone.com", lambda u: {"contentFragments": [j, {"url": ""}]})
    assert len(r) == 1
    assert r[0]["titre"] == "Internship Sustainable Finance"
    assert r[0]["location"] == "Paris, France" and r[0]["date"].startswith("2026-12-")
    assert "love finance" in r[0]["description"] and "Nature" in r[0]["description"]


def test_mcloud_identifiant_dans_l_adresse(lire):
    j = {
        "title": "ESG Analyst",
        "url": "https://careers.stellantis.com/job/1/esg-analyst/",
        "primary_city": "Poissy",
        "primary_country": "FR",
        "open_date": "2026-12-01T10:00:00",
    }
    r, appels = lire("mcloud", "abc-123", lambda u: {"searchResults": [{"job": j}, {}]})
    assert "companyName=companies%2Fabc-123" in appels[0][0]
    assert [(o["location"], o["date"]) for o in r] == [("Poissy, FR", "2026-12-01")]


CARTE_LBP = """<div class="m-jobOffer__push js-has-link"><h3 class="a-body--large-bold" data-clamp="3">{titre}</h3>
<p class="m-jobOffer__push__infos"><span> <svg><use href="#x"></use> </svg> Toulouse </span>
<span> <svg></svg> PARIS DGP </span></p>
<a href="/candidats/offres-d-emploi/nos-offres-d-emploi.job-{n}.html/x.html" class="m-cta">Détails</a></div>"""


def test_banque_postale_s_arrete_quand_une_page_se_repete(lire):
    page = "".join(CARTE_LBP.format(n=n, titre=f"Analyste ESG {n} - F/H") for n in (1, 2))
    r, appels = lire("labanquepostale", "www.labanquepostale.com", lambda u: page)
    assert [o["titre"] for o in r] == ["Analyste ESG 1 - F/H", "Analyste ESG 2 - F/H"]
    assert {o["location"] for o in r} == {"Toulouse"}
    assert len(appels) == 2 and appels[1][0].endswith(".p-2.html")


FICHE_CDC = """<h1 class="t">CHEF DE PROJET FINANCE DURABLE &#8211; CDD</h1>
<li><img alt="Date"><span class="single-offer__meta-text">18/12/2026</span></li>
<h2 class="t">Description du poste</h2><div><p>Structurer l&#039;offre verte</p></div>
<h2 class="t">Résumé de l'offre</h2><ul class="offre-summary">
<li><strong>Localisation du poste :</strong> Paris (75001)</li>
<li><strong>Type de contrat :</strong> <span class="contract-types">Fonctionnaire</span></li></ul>"""


def test_caisse_des_depots_lit_son_plan_puis_les_fiches(lire):
    base = "https://caissedesdepots-recrute.fr/offre/"
    ici = datetime.date.today()
    dates = {
        "chef-de-projet-finance-durable-fh-paris": ici,
        "analyste-esg-paris": ici - datetime.timedelta(days=200),  # too old
        "plombier-chauffagiste-paris": ici,  # not this profile's trade
    }
    plan = "".join(
        f"<url>\n<loc>{base}{s}/</loc>\n<lastmod>{d}T09:00:00+00:00</lastmod></url>"
        for s, d in dates.items()
    )
    r, appels = lire(
        "caissedesdepots",
        "caissedesdepots-recrute.fr",
        lambda u: plan if u.endswith(".xml") else FICHE_CDC,
        nom="Caisse des Dépôts",
    )
    assert [u for u, _ in appels[1:]] == [f"{base}chef-de-projet-finance-durable-fh-paris/"]
    (o,) = r
    assert o["titre"] == "CHEF DE PROJET FINANCE DURABLE – CDD"
    assert (o["location"], o["date"]) == ("Paris (75001)", "2026-12-18")
    # A post kept for civil servants says so at the top.
    assert "Type de contrat : Fonctionnaire" in o["description"].split("\n\n")[0]
    assert "Structurer l'offre verte" in o["description"]


@pytest.mark.parametrize("kind", sorted(group_sites.LECTEURS))
def test_un_refus_arrete_la_lecture(lire, kind):
    r, appels = lire(kind, "www.example.com", lambda u: "", statut=403)
    assert r == [] and len(appels) == 1
    assert J.INCIDENTS  # said, not taken for a quiet day


# ── TalentBrew themes ────────────────────────────────────────────────────────
LOREAL = """<a class="search-results-list__job-link" href="/en/job/paris/esg-analyst/3456/1" data-job-id="1">
<h3 class="search-results-list__job-title">ESG Analyst</h3>
<span class="search-results-list__job-info job-location">Paris, &#xCE;le-de-France</span></a>"""
IKEA = """<a href="/en/job/leiden/esg-analyst/24107/1" data-job-id="1" class="job-list__anchor">
<span class="job-list__anchor-arrow-text visually-hidden">View job</span>
<span class="job-list__title">&#xA; ESG Analyst</span><ul><li>
<span class="job-list__location"> Leiden </span></li></ul></a>
<a href="/en/job/leiden/esg-analyst/24107/1" data-job-id="1">View</a>"""
FDJ = """<a href="/en/job/x/esg-analyst/3226/1" data-job-id="1" class="section18__job-link">
<span class="section18__job-title font-chance-bold">ESG Analyst</span>
<span class="fs-container"><span class="location">BOULOGNE</span></span></a>"""
MUNICH = """<h5><a class="x" href="/en/job/toronto/esg-analyst/3342/1" data-job-id="1" id="job-1">ESG Analyst</a></h5>
<ul><li class="job-info job-list-01-list__job-info--location"><i class="icon"></i> <span>Toronto, Canada</span></li></ul>"""


@pytest.mark.parametrize(
    ("page", "lieu"),
    [
        (LOREAL, "Paris, Île-de-France"),
        (IKEA, "Leiden"),
        (FDJ, "BOULOGNE"),
        (MUNICH, "Toronto, Canada"),
    ],
)
def test_talentbrew_themes(lire, page, lieu):
    r, _ = lire("talentbrew", "careers.example.com/en|1", lambda u: page)
    assert [(o["titre"], o["location"]) for o in r] == [("ESG Analyst", lieu)]


def test_talentbrew_ne_prend_pas_le_lieu_de_l_offre_suivante(lire):
    sans = '<a href="/en/job/x/esg-lead/3342/2" data-job-id="2">ESG Lead</a>'
    r, _ = lire("talentbrew", "careers.example.com/en|1", lambda u: sans + MUNICH)
    assert [(o["titre"], o["location"]) for o in r] == [
        ("ESG Lead", ""),
        ("ESG Analyst", "Toronto, Canada"),
    ]


def test_avature_portail_recent(lire):
    page = """<article class="article article--result"><h3 class="article__header__text__title article__header__text__title--4">
    <a class="article__header__focusable" href="https://jobs.example.com/en_US/jobs/FolderDetail/ESG-Analyst/1">
    ESG Analyst </a></h3><p class="article__header__text__subtitle article__header__text__location">
    Amadora, Lisboa, Portugal </p></article>"""
    r, appels = lire("avature", "jobs.example.com/en_US/jobs|Jobs", lambda u: page)
    assert appels[0][0] == "https://jobs.example.com/en_US/jobs/Jobs/esg"
    assert [(o["titre"], o["location"]) for o in r] == [
        ("ESG Analyst", "Amadora, Lisboa, Portugal")
    ]


@pytest.mark.parametrize(
    "titre",
    [
        "26C0141-8130 - Analyste ESG",
        "10321-8208 - Analyste ESG",
        "2026 OC-67184 - Analyste ESG",
        "GLB-CP49CHOLET-66441 - Analyste ESG",
        "2026-116250 - Analyste ESG",
        "Analyste ESG",
    ],
)
def test_talentsoft_references(titre):
    assert ats._RX_TS_REF.sub("", titre) == "Analyste ESG"


@pytest.mark.parametrize("titre", ["Stage - 6 mois - Analyste", "CDD 2026 - Analyste ESG"])
def test_talentsoft_un_titre_n_est_pas_une_reference(titre):
    assert ats._RX_TS_REF.sub("", titre) == titre


@pytest.mark.parametrize(
    ("employeur", "attendu"),
    [("Bpifrance Talents", "Bpifrance"), ("Bpifrance", "Bpifrance"), ("Filiale X", "Filiale X")],
)
def test_jsonld_garde_le_nom_suivi(lire, employeur, attendu):
    ld = (
        '<script type="application/ld+json">{"@type": "JobPosting", "title": "Analyste ESG",'
        f'"hiringOrganization": {{"name": "{employeur}"}}}}</script>'
    )
    plan = "<urlset><url><loc>https://t.example.fr/opportunites/analyste-esg/</loc></url></urlset>"
    r, _ = lire(
        "sitemap",
        "https://t.example.fr/job-sitemap.xml|/opportunites/|jsonld",
        lambda u: plan if u.endswith(".xml") else ld,
        nom="Bpifrance",
    )
    assert [o["entreprise"] for o in r] == [attendu]


def test_chaque_flux_suivi_a_un_lecteur():
    """A kind nobody reads would be a silent feed: 0 offer, no incident."""
    lus = {"workable", "personio", "breezy", "pinpoint", "sitemap", "peoplesoft", "gogenerali"}
    lus |= {"adb", "icims", "eightfold", "sfrss", "talentsoft", "phenom", "jibe", "talentbrew"}
    lus |= {"avature", "csod", "oracle", *group_sites.LECTEURS}
    for liste in company_lists.toutes():
        assert {f[0] for f in liste.autres_flux} <= lus, liste.ident
