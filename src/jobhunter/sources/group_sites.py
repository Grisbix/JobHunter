"""Readers of the careers sites large groups built for themselves.

Each one has its own page or public API, unlike the recruiting tools of sources.ats, which
thousands of employers share. Found and checked one by one on 2026-12-23, reading what the
group's own page reads: no account, no token, nothing a visitor does not receive.
"""

import datetime
import html
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from jobhunter.sources import common as _commun
from jobhunter.sources import keywords as _mots
from jobhunter.sources import workday as _workday
from jobhunter.sources.common import UA, _mk, _strip_html, title_ok

# BNP Paribas lists about 2,900 offers, ten a page, newest first. Its robots.txt closes the
# search (« ?q= ») and leaves the pages open: the newest are read, never the search.
BNP_PAGES = 25
# The offers of a pass whose own page is read, for its date and its description.
BNP_FICHES = 40
# La Banque Postale: four offers a page, about thirty pages.
LBP_PAGES = 45

_RX_BNP = re.compile(
    r'href="(/emploi-carriere/offre-emploi/[^"]+)".*?class="offer-location">(.*?)</div>'
    r'.*?<h3 class="title-4">(.*?)</h3>',
    re.S,
)

_RX_LBP = re.compile(
    r'class="m-jobOffer__push js.*?<h3[^>]*>(.*?)</h3>.*?</svg>\s*([^<]*?)\s*</span>'
    r'.*?href="([^"]*nos-offres-d-emploi\.job-\d+\.html[^"]*)"',
    re.S,
)

_RX_CDC_URL = re.compile(r"<loc>([^<]+/offre/([^<]+?)/?)</loc>\s*(?:<lastmod>(\d{4}-\d\d-\d\d))?")
_RX_CDC_TITRE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S)
_RX_CDC_DATE = re.compile(r'__meta-text">\s*(\d\d)/(\d\d)/(\d{4})')
_RX_CDC_RESUME = re.compile(r"<li><strong>([^<:]+?)\s*:\s*</strong>(.*?)</li>", re.S)
_RX_CDC_POSTE = re.compile(r">Description du poste</h2>(.*?)>Résumé de l.offre</h2>", re.S)


def _texte(fragment: str) -> str:
    """« <span>Paris &amp; Lyon</span> » → « Paris & Lyon », on one line."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _mots_cles() -> list[str]:
    return list(_mots.mots("workday", _workday.WORKDAY_N_MOTS))


def _refus(kind: str, cle: str, r: Any) -> bool:
    from jobhunter.sources import ats

    return ats._ats_ko(kind, cle, r)


def bpce(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """Groupe BPCE: Natixis, AEW, Ecofi, Mirova, the Caisses d'Epargne and Banques Populaires.

    The search of the group's own site, which carries six times the offers of the Oracle
    account behind part of them. The employer is the brand of each offer.
    """
    champs = "sector contract place job experience degree brands department city country channel"
    vide = {f"tax_{c}": "" for c in [*champs.split(), "community_job"]}
    out = []
    for mot in _mots_cles():
        r = _commun._post_borne(
            httpx,
            f"https://{cle}/wp-json/bpce/v1/search/jobs",
            timeout=40,
            headers=UA,
            json={
                **vide,
                "lang": "fr",
                "keyword": mot,
                "external": False,
                "userID": "",
                "from": 0,
                "size": 50,
            },
        )
        if _refus("bpce", cle, r):
            break
        for j in ((r.json() or {}).get("data") or {}).get("items") or []:
            chemin = (j.get("link") or {}).get("url") or ""
            if not chemin:
                continue
            out.append(
                _mk(
                    html.unescape(j.get("title") or ""),
                    f"https://{cle}{chemin}",
                    html.unescape((j.get("brand") or [""])[0]) or nom,
                    html.unescape(j.get("localisation") or ""),
                    str(j.get("date") or "")[:10],
                    f"bpce:{cle}",
                    _strip_html(j.get("description") or ""),
                )
            )
        time.sleep(_workday.WORKDAY_PAUSE)
    return out


def bnpparibas(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """BNP Paribas: the newest pages of the list, then the page of each offer worth it."""
    from jobhunter.sources import ats

    cartes: dict[str, tuple[str, str]] = {}
    for page in range(1, BNP_PAGES + 1):
        r = _commun._get_borne(
            httpx,
            f"https://{cle}/emploi-carriere/toutes-offres-emploi?page={page}",
            timeout=25,
            headers=UA,
            follow_redirects=True,
        )
        if _refus("bnpparibas", cle, r):
            break
        lues = _RX_BNP.findall(r.text)
        for chemin, lieu, titre in lues:
            cartes.setdefault(f"https://{cle}{chemin}", (_texte(titre), _texte(lieu)))
        if not lues:
            break
        time.sleep(_workday.WORKDAY_PAUSE)
    out = []
    fiches = 0
    for url, (titre, lieu) in cartes.items():
        if not title_ok(titre):
            continue
        fiche = None
        if fiches < BNP_FICHES and _commun._norm_url(url) not in ats._connues():
            fiches += 1
            fiche = ats._offre_jsonld(httpx, url, "", nom, f"bnpparibas:{cle}")
            time.sleep(_workday.WORKDAY_PAUSE)
        # The group and not the entity's legal name: one employer, one line in the queue.
        out.append(
            _mk(
                titre,
                url,
                nom,
                lieu,
                (fiche or {}).get("date", ""),
                f"bnpparibas:{cle}",
                (fiche or {}).get("description", ""),
            )
        )
    return out


def danone(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """Danone: the JSON behind the search box, description included, ten offers a word."""
    out = []
    for mot in _mots_cles():
        r = _commun._get_borne(
            httpx,
            f"https://{cle}/content/corp/global/career-rebrand/global/en/jobs.cfsearch.json"
            f"/_jcr_content/root/container/cfsearch?fulltext={quote(mot)}",
            timeout=25,
            headers=UA,
            follow_redirects=True,
        )
        if _refus("danone", cle, r):
            break
        for j in (r.json() or {}).get("contentFragments") or []:
            e = j.get("elements") or {}
            if not j.get("url"):
                continue
            poste = str(e.get("posted") or "")
            date = (
                datetime.datetime.fromtimestamp(int(poste) / 1000, datetime.UTC).date().isoformat()
                if poste.isdigit()
                else ""
            )
            corps = " ".join(
                str(e.get(c) or "")
                for c in ("descriptionHeader", "description", "descriptionFooter")
            )
            out.append(
                _mk(
                    str(e.get("title") or "").strip(),
                    f"https://{cle}{j['url']}",
                    nom,
                    ", ".join(str(x) for x in (e.get("city"), e.get("country")) if x),
                    date,
                    f"danone:{cle}",
                    _strip_html(corps),
                )
            )
        time.sleep(_workday.WORKDAY_PAUSE)
    return out


def mcloud(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """Symphony Talent « m-cloud » search (Stellantis). Key: the company id its page sends."""
    out = []
    for mot in _mots_cles():
        r = _commun._get_borne(
            httpx,
            "https://jobsapi-google.m-cloud.io/api/job/search"
            f"?pageSize=50&offset=0&companyName={quote(f'companies/{cle}', safe='')}"
            f"&query={quote(mot)}",
            timeout=25,
            headers=UA,
        )
        if _refus("mcloud", nom, r):
            break
        for x in (r.json() or {}).get("searchResults") or []:
            j = x.get("job") or {}
            out.append(
                _mk(
                    html.unescape(j.get("title") or ""),
                    j.get("url") or "",
                    nom,
                    ", ".join(
                        str(v) for v in (j.get("primary_city"), j.get("primary_country")) if v
                    ),
                    str(j.get("open_date") or "")[:10],
                    f"mcloud:{nom}",
                    _strip_html(j.get("description") or ""),
                )
            )
        time.sleep(_workday.WORKDAY_PAUSE)
    return out


def labanquepostale(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """La Banque Postale: its whole list, page after page, until a page brings nothing new."""
    base = f"https://{cle}/candidats/offres-d-emploi/nos-offres-d-emploi"
    out: list[dict[str, Any]] = []
    vus: set[str] = set()
    for page in range(1, LBP_PAGES + 1):
        r = _commun._get_borne(
            httpx,
            f"{base}.html" if page == 1 else f"{base}.p-{page}.html",
            timeout=25,
            headers=UA,
            follow_redirects=True,
        )
        if _refus("labanquepostale", cle, r):
            break
        neufs = 0
        for titre, lieu, chemin in _RX_LBP.findall(r.text):
            if chemin in vus:
                continue
            vus.add(chemin)
            neufs += 1
            out.append(
                _mk(_texte(titre), f"https://{cle}{chemin}", nom, _texte(lieu), "", f"lbp:{cle}")
            )
        if not neufs:
            break
        time.sleep(_workday.WORKDAY_PAUSE)
    return out


def caissedesdepots(httpx: Any, cle: str, nom: str) -> list[dict[str, Any]]:
    """Caisse des Dépôts: the offers of its sitemap, then the page of each one worth it.

    Its summary heads the description: a « Fonctionnaire » contract alone is a post kept
    for civil servants, and nothing else in the page says so.
    """
    from jobhunter.sources import ats

    r = _commun._get_borne(
        httpx, f"https://{cle}/offre-sitemap.xml", timeout=25, headers=UA, follow_redirects=True
    )
    if _refus("caissedesdepots", cle, r):
        return []
    limite = (datetime.date.today() - datetime.timedelta(days=ats.SITEMAP_JOURS)).isoformat()
    a_lire = []
    for url, slug, date in _RX_CDC_URL.findall(r.text):
        if (date and date < limite) or not title_ok(slug.replace("-", " ").capitalize()):
            continue
        if _commun._norm_url(url) not in ats._connues():
            a_lire.append((date, url))
    out = []
    for date, url in sorted(a_lire, reverse=True)[: ats.SITEMAP_PAGES]:
        p = _commun._get_borne(httpx, url, timeout=25, headers=UA, follow_redirects=True)
        if p.status_code in (403, 429):
            _refus("caissedesdepots", cle, p)
            break
        titre = _RX_CDC_TITRE.search(p.text) if p.status_code == 200 else None
        if titre:
            resume = {k.strip(): _texte(v) for k, v in _RX_CDC_RESUME.findall(p.text)}
            poste = _RX_CDC_POSTE.search(p.text)
            publiee = _RX_CDC_DATE.search(p.text)
            entete = "\n".join(f"{k} : {v}" for k, v in resume.items() if v)
            out.append(
                _mk(
                    _texte(titre.group(1)),
                    url,
                    nom,
                    resume.get("Localisation du poste", ""),
                    "-".join(reversed(publiee.groups())) if publiee else date,
                    f"caissedesdepots:{cle}",
                    entete + "\n\n" + _strip_html(html.unescape(poste.group(1)) if poste else ""),
                )
            )
        time.sleep(ats.SITEMAP_PAUSE)
    return out


# The kind of a feed in AUTRES_FLUX → its reader.
LECTEURS: dict[str, Callable[[Any, str, str], list[dict[str, Any]]]] = {
    "bpce": bpce,
    "bnpparibas": bnpparibas,
    "danone": danone,
    "mcloud": mcloud,
    "labanquepostale": labanquepostale,
    "caissedesdepots": caissedesdepots,
}
