"""The schema.org JobPosting block an offer page publishes for search engines.

Part of jobhunter.sources. Career sites built in-house (no ATS with a public API)
often still describe each offer in a `<script type="application/ld+json">` block of
type JobPosting, because Google for Jobs reads it: title, place, date, description,
employer. Measured on 2026-12-08 on 20 large French employers' career sites: Orange
(orange.jobs) and Compass Group (recrute.compass-group.fr) did; their sitemap lists
every offer page. `sources.ats` (feed kind « sitemap », mode « jsonld ») reads them.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any

from jobhunter.log import avalee

_RX_LDJSON = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.S | re.I
)


def _est_offre(x: Any) -> bool:
    t = x.get("@type") if isinstance(x, dict) else None
    return t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t)


def _objets(o: Any) -> list[Any]:
    """The objects of a block: itself, the items of a list, those of an @graph."""
    if isinstance(o, list):
        return [y for x in o for y in _objets(x)]
    if isinstance(o, dict) and isinstance(o.get("@graph"), list):
        return [o, *_objets(o["@graph"])]
    return [o]


def extraire(html: str) -> dict[str, Any] | None:
    """The page's JobPosting, or None (no block, unreadable JSON, other types)."""
    for bloc in _RX_LDJSON.findall(html or ""):
        try:
            o = json.loads(bloc.strip())
        except ValueError:
            continue
        for x in _objets(o):
            if _est_offre(x):
                return x  # type: ignore[no-any-return]
    return None


def _texte(v: Any) -> str:
    """A schema.org value that may be a string, or an object carrying a name."""
    if isinstance(v, dict):
        v = v.get("name") or v.get("@value") or ""
    return str(v or "").strip()


def lieu(jp: dict[str, Any]) -> str:
    """« Lyon 69003, Auvergne-Rhône-Alpes, FR »: the first place of the offer."""
    lieux = jp.get("jobLocation")
    premier = (lieux[0] if lieux else None) if isinstance(lieux, list) else lieux
    if not isinstance(premier, dict):
        return ""
    adresse = premier.get("address")
    if isinstance(adresse, str):
        return adresse.strip()
    if not isinstance(adresse, dict):
        return _texte(premier)
    cp = _texte(adresse.get("postalCode"))
    if cp.isdigit() and len(cp) == 4:  # a number in the JSON: « 3200 » is Vichy's 03200
        cp = "0" + cp
    ville = " ".join(x for x in (_texte(adresse.get("addressLocality")), cp) if x)
    morceaux = (ville, _texte(adresse.get("addressRegion")), _texte(adresse.get("addressCountry")))
    return ", ".join(dict.fromkeys(x for x in morceaux if x))


def ouverte(jp: dict[str, Any], jour: datetime.date | None = None) -> bool:
    """False when its `validThrough` date has passed; True otherwise (or unreadable)."""
    fin = str(jp.get("validThrough") or "")[:10]
    try:
        return datetime.date.fromisoformat(fin) >= (jour or datetime.date.today())
    except ValueError:
        return True


def employeur(jp: dict[str, Any]) -> str:
    """The `hiringOrganization` name, "" if none."""
    return _texte(jp.get("hiringOrganization"))


# ── Finding such a site's feed ──────────────────────────────────────────────

# Words of an offer address; the paths of a career site's sitemap that carry none
# (news, products) are not worth a request.
_RX_MOT_OFFRE = re.compile(r"(job|emploi|career|carriere|offre|recrut|vacanc|poste|stelle)", re.I)
_RX_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
PAUSE = 1.0  # seconds between two requests to the same site
ESSAIS = 3  # offer pages tried per sitemap file
MINIMUM = 3  # offer addresses under the same path for a feed to be worth following


def _locs(texte: str) -> list[str]:
    import html as _html

    return [_html.unescape(u) for u in _RX_LOC.findall(texte or "")]


def _sitemaps(httpx: Any, hote: str) -> list[str]:
    """The sitemaps robots.txt declares, else the usual address."""
    from jobhunter.sources import common as _commun

    try:
        r = _commun._get_borne(
            httpx, hote + "/robots.txt", timeout=15, headers=_commun.UA, follow_redirects=True
        )
        declares = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text) if r.status_code == 200 else []
    except Exception:  # noqa: BLE001
        avalee()
        declares = []
    return declares[:5] or [hote + "/sitemap.xml"]


def flux_jsonld(httpx: Any, url: str) -> tuple[str, int] | None:
    """The « sitemap » feed key (`file|path|jsonld`) of a career site, and its offer count.

    Reads robots.txt, the sitemaps it declares (one level of index, job-like files
    first), and tries the deepest offer-like addresses of each file: the first whose
    page carries a JobPosting gives the path its offers live under. None when no page
    does, or when robots.txt forbids them: nothing is bypassed.
    """
    import time
    from urllib.parse import urlsplit

    from jobhunter.programs.scrape_jobs import robots_autorise
    from jobhunter.sources import common as _commun

    s = urlsplit(url)
    if not s.scheme or not s.netloc:
        return None
    hote = f"{s.scheme}://{s.netloc}"

    def lire(u: str) -> str | None:
        try:
            r = _commun._get_borne(httpx, u, timeout=20, headers=_commun.UA, follow_redirects=True)
        except Exception:  # noqa: BLE001
            avalee()
            return None
        time.sleep(PAUSE)
        return str(r.text) if r.status_code == 200 else None

    for sm in _sitemaps(httpx, hote):
        texte = lire(sm)
        if texte is None:
            continue
        fichiers = [(sm, texte)]
        if "<sitemapindex" in texte:
            enfants = sorted(_locs(texte), key=lambda u: not _RX_MOT_OFFRE.search(u))[:3]
            fichiers = [(u, t) for u in enfants if (t := lire(u)) is not None]
        for fichier, contenu in fichiers:
            urls = [
                u
                for u in _locs(contenu)
                if not u.endswith((".xml", ".xml.gz")) and _RX_MOT_OFFRE.search(urlsplit(u).path)
            ]
            if len(urls) < MINIMUM:
                continue
            # Offer pages sit below their listing pages: the deepest addresses first.
            for u in sorted(urls, key=lambda x: -urlsplit(x).path.count("/"))[:ESSAIS]:
                if not robots_autorise(u):
                    continue
                page = lire(u)
                if not page or not extraire(page):
                    continue
                chemin = urlsplit(u).path.rsplit("/", 1)[0] + "/"
                n = sum(1 for x in urls if urlsplit(x).path.startswith(chemin))
                if n >= MINIMUM:
                    return f"{fichier}|{chemin}|jsonld", n
    return None
