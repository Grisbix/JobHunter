"""Readers of the public ATS APIs (Greenhouse, Lever, Ashby...) and of the other recruiting APIs.

Part of jobhunter.sources (formerly Scripts/job_sources.py, phase 3.4).
"""

import collections
import datetime
import html
import json
import re
import threading
import time
from typing import Any
from urllib.parse import quote, unquote, urlparse

from jobhunter import log as _journal
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources import feeds as _feeds
from jobhunter.sources import group_sites as _group_sites
from jobhunter.sources import keywords as _mots
from jobhunter.sources import workday as _workday
from jobhunter.sources.common import INCIDENTS, UA, _mk, _strip_html, title_ok

_log = _journal.journal(__name__)


# ═══════════════ 1. ATS APIs (pure httpx, no browser) — WITH descriptions ═══════════════
# Seconds without a byte before a Lever feed is given up (see the lever branch).
LEVER_DELAI = 40


# The incidents of the feed the current thread is reading (see `_lire_flux`): read in
# parallel, two feeds of the same kind would mix their counts under INCIDENTS["ats:<kind>"].
_APPEL = threading.local()
_INCIDENTS_VERROU = threading.Lock()


def _incident(kind: str, cause: str) -> None:
    with _INCIDENTS_VERROU:
        INCIDENTS[f"ats:{kind}"][cause] += 1
    compte = getattr(_APPEL, "compte", None)
    if compte is not None:
        compte[cause] += 1


def _ats_ko(kind: str, slug: str, r: Any) -> bool:
    """Unusable response? And if so, should it be a concern?

    404: the slug does not exist at this ATS. It is the NORMAL case — the list is
    deliberately wide, we probe companies that are not there. Silence.
    Everything else (429 quota, 5xx failure) is a refusal: the company may have
    offers, we did not see them. It is counted, otherwise an entirely throttled scan
    looks like a scan with nothing new.
    """
    if r.status_code == 200:
        return False
    if r.status_code != 404:
        _incident(kind, f"HTTP {r.status_code}")
    return True


# The name of an ATS account is not the company's: `slug.title()` gave
# "Grantthornton", "Societegenerale", "Vestiairecollective". A badly named
# company escapes the sorting by company, the duplicate check with LinkedIn and any
# search (2026-10-08: Roland Berger "absent", 34 offers under
# "rolandberger"). The slugs missing from here keep `slug.title()`.
ATS_NOMS = {
    "backmarket": "Back Market",
    "clarityai": "Clarity AI",
    "ecovadis": "EcoVadis",
    "ibanfirst": "iBanFirst",
    "payfit": "PayFit",
    "vestiairecollective": "Vestiaire Collective",
    "forvismazars": "Forvis Mazars",
    "alixpartners": "AlixPartners",
    "descartesunderwriting": "Descartes Underwriting",
    "sfeir": "SFEIR",
    "dedale-intelligence": "Dedale Intelligence",
    "grantthornton": "Grant Thornton",
    "meridiam": "Meridiam",
    "bakertilly": "Baker Tilly",
    "tikehaucapital": "Tikehau Capital",
    "axa": "AXA",
    "amundi": "Amundi",
    "bnpparibas": "BNP Paribas",
    "societegenerale": "Société Générale",
    "sycomoreassetmanagement": "Sycomore Asset Management",
    "jobteaser": "JobTeaser",
    "rolandberger": "Roland Berger",
    "southpole": "South Pole",
    "positiongreen": "Position Green",
    "cdpworldwide": "CDP",
    "keplercheuvreux": "Kepler Cheuvreux",
    "jobs.tennaxia.com": "Tennaxia",
    "paipartners": "PAI Partners",
    "8advisory": "Eight Advisory",
    "eqtpartners": "EQT",
    "epsa": "EPSA (Ekodev)",
    "masdar": "Masdar",
    "repriskag": "RepRisk",
    "ifrsfoundation": "IFRS Foundation (ISSB)",
    "oecd": "OCDE (OECD)",
    "saintgobain": "Saint-Gobain",
}


def nom_ats(slug: str) -> str:
    """The readable company name of an ATS identifier ("rolandberger" → Roland Berger).

    Args:
        slug: the identifier of the account on the ATS.

    Returns:
        The known name, otherwise the identifier with initial capitals.
    """
    return ATS_NOMS.get(slug.lower()) or slug.title()


# Teamtailor: public RSS feed per company, place in <tt:city>/<tt:country>.
# Added on 2026-10-08 for South Pole, Indefi, Datamaran, Position Green — the
# European ESG consulting is there, and on none of the five ATS read until then.
_RX_TT_ITEM = re.compile(r"<item>(.*?)</item>", re.S)


def _tt(champ: str, item: Any) -> str:
    m = re.search(r"<" + re.escape(champ) + r">(.*?)</" + re.escape(champ) + r">", item, re.S)
    return html.unescape(m.group(1).strip()) if m else ""


def fetch_ats(kind: str, slug: str) -> list[dict[str, Any]]:
    """The offers of an account on a public ATS (Greenhouse, Lever, Ashby, Recruitee…).

    Args:
        kind: the type of ATS.
        slug: the identifier of the account.

    Returns:
        The offers with title and URL filled in; [] on refusal or failure (counted
        in INCIDENTS).
    """
    import httpx

    out = []
    # The title is judged BEFORE the description is cleaned: _strip_html on
    # every posting of a 500-offer board was most of the work, for offers
    # title_ok then threw away. `bruts` still counts the whole board (feeds.brut).
    bruts = 0

    def retenu(titre: str) -> bool:
        nonlocal bruts
        bruts += 1
        return title_ok(titre)

    try:
        if kind == "greenhouse":
            # ?content=true → HTML description included in the list
            r = _commun._get_borne(
                httpx,
                f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
                timeout=15,
                headers=UA,
            )
            if _ats_ko(kind, slug, r):
                return []
            for j in r.json().get("jobs", []):
                if not retenu(j.get("title", "")):
                    continue
                out.append(
                    _mk(
                        j.get("title", ""),
                        j.get("absolute_url", ""),
                        nom_ats(slug),
                        (j.get("location") or {}).get("name", ""),
                        str(j.get("updated_at") or "")[:10],
                        f"greenhouse:{slug}",
                        _strip_html(j.get("content", "")),
                    )
                )
        elif kind == "lever":
            # Lever hosts some companies in its European region: their feed
            # returns 404 on api.lever.co and answers on api.eu.lever.co.
            # Lever builds the whole feed before the first byte: theodo's (3.4 MB)
            # took 25 s on 03/11/2026, and 15 s ended in ReadTimeout three times a day.
            r = _commun._get_borne(
                httpx,
                f"https://api.lever.co/v0/postings/{slug}?mode=json",
                timeout=LEVER_DELAI,
                headers=UA,
            )
            if getattr(r, "status_code", 0) == 404:
                r = _commun._get_borne(
                    httpx,
                    f"https://api.eu.lever.co/v0/postings/{slug}?mode=json",
                    timeout=LEVER_DELAI,
                    headers=UA,
                )
            if _ats_ko(kind, slug, r):
                return []
            for j in r.json():
                if not retenu(j.get("text", "")):
                    continue
                out.append(
                    _mk(
                        j.get("text", ""),
                        j.get("hostedUrl", ""),
                        nom_ats(slug),
                        (j.get("categories") or {}).get("location", ""),
                        "",
                        f"lever:{slug}",
                        j.get("descriptionPlain", "") or _strip_html(j.get("description", "")),
                    )
                )
        elif kind == "ashby":
            r = _commun._get_borne(
                httpx,
                f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                timeout=15,
                headers=UA,
            )
            if _ats_ko(kind, slug, r):
                return []
            for j in r.json().get("jobs", []):
                if not retenu(j.get("title", "")):
                    continue
                out.append(
                    _mk(
                        j.get("title", ""),
                        j.get("jobUrl", ""),
                        nom_ats(slug),
                        j.get("location", ""),
                        "",
                        f"ashby:{slug}",
                        _strip_html(j.get("descriptionHtml", "")),
                    )
                )
        elif kind == "recruitee":
            # A company that renames its account answers 302 to the new one
            # (emerton → emertongroup, paipartners → paipartnerssas, 03/11/2026).
            r = _commun._get_borne(
                httpx,
                f"https://{slug}.recruitee.com/api/offers/",
                timeout=15,
                headers=UA,
                follow_redirects=True,
            )
            if _ats_ko(kind, slug, r):
                return []
            for j in r.json().get("offers", []):
                if not retenu(j.get("title", "")):
                    continue
                out.append(
                    _mk(
                        j.get("title", ""),
                        j.get("careers_url", ""),
                        nom_ats(slug),
                        j.get("location", ""),
                        "",
                        f"recruitee:{slug}",
                        _strip_html(j.get("description", "")),
                    )
                )
        elif kind == "teamtailor":
            # A domain of its own (jobs.tennaxia.com) serves the same feed.
            hote = slug if "." in slug else f"{slug}.teamtailor.com"
            r = _commun._get_borne(httpx, f"https://{hote}/jobs.rss", timeout=15, headers=UA)
            if _ats_ko(kind, slug, r):
                return []
            for it in _RX_TT_ITEM.findall(r.text):
                if not retenu(_tt("title", it)):
                    continue
                lieu = ", ".join(x for x in (_tt("tt:city", it), _tt("tt:country", it)) if x)
                out.append(
                    _mk(
                        _tt("title", it),
                        _tt("link", it),
                        nom_ats(slug),
                        lieu,
                        "",
                        f"teamtailor:{slug}",
                        _strip_html(_tt("description", it)),
                    )
                )
        elif kind == "smartrecruiters":
            r = _commun._get_borne(
                httpx,
                f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100",
                timeout=15,
                headers=UA,
            )
            if _ats_ko(kind, slug, r):
                return []
            for j in r.json().get("content", []):
                if not retenu(j.get("name", "")):
                    continue
                o = _mk(
                    j.get("name", ""),
                    f"https://jobs.smartrecruiters.com/{slug}/{j.get('id', '')}",
                    nom_ats(slug),
                    (j.get("location") or {}).get("city", ""),
                    str(j.get("releasedDate", ""))[:10],
                    f"smartrecruiters:{slug}",
                )
                out.append(o)
        # SmartRecruiters: description through a detail call — only for the titles kept,
        # and only when the merge would use it (see _detail_utile).
        if kind == "smartrecruiters":
            kept = [o for o in out if title_ok(o["titre"])]
            for o in kept:
                if not _detail_utile(o):
                    continue
                try:
                    jid = o["url"].rstrip("/").split("/")[-1]
                    rd = _commun._get_borne(
                        httpx,
                        f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{jid}",
                        timeout=12,
                        headers=UA,
                    )
                    if rd.status_code == 200:
                        secs = (rd.json().get("jobAd") or {}).get("sections") or {}
                        o["description"] = _strip_html(
                            " ".join(
                                str(v.get("text", "")) for v in secs.values() if isinstance(v, dict)
                            )
                        )[:30000]
                except Exception:  # noqa: BLE001
                    avalee()
                time.sleep(0.4)  # detail call per offer: we do not machine-gun
            # Same guard as the normal output: an offer without a URL is not
            # usable, it must not get in through this branch either.
            _feeds.brut(kind, slug, bruts)
            return [o for o in kept if o["titre"] and o["url"]]
    except Exception as e:  # noqa: BLE001
        _incident(kind, type(e).__name__)
        return []
    _feeds.brut(kind, slug, bruts)
    return [o for o in out if o["titre"] and o["url"]]


ATS_PAUSE = 0.5  # between two slugs: 40 calls in a row, better space them out

# Feeds read at the same time, each on ANOTHER domain. One after the other, the ATS
# then the other feeds took 1,003 s on 2026-11-04 (SmartRecruiters alone 340 s).
ATS_PARALLELE = 6

# One domain at a time across both pools (ATS, other feeds): a domain is asked
# exactly as often as when everything ran in series, pause included.
_DOMAINES: dict[str, threading.Lock] = {}
_DOMAINES_VERROU = threading.Lock()


def domaine(kind: str, cle: str) -> str:
    """The domain a feed is read from, by which the feeds are spaced out.

    A bare account name ("alan", "j") is read on the vendor's API: the domain is the
    kind. A feed on its own address ("careers.ey.com", "https://www.kbc.be/jobs/…")
    keeps the last two labels of its host — "fa.em2.oraclecloud.com" and
    "estm.fa.em2.oraclecloud.com" are both "oraclecloud.com", read one after the other.
    """
    c = re.sub(r"^https?://", "", str(cle).split("|")[0]).split("/")[0]
    if kind in ("greenhouse", "lever", "ashby", "recruitee", "smartrecruiters") or "." not in c:
        return kind
    return ".".join(c.lower().split(".")[-2:])


def _lire_flux(f: Any, *args: Any) -> tuple[list[dict[str, Any]], str]:
    """`f(*args)` and the incidents it counted, without those of the other threads."""
    from jobhunter.sources import feeds as _flux

    _APPEL.compte = collections.Counter()
    try:
        return f(*args), _flux.decrire(_APPEL.compte)
    finally:
        _APPEL.compte = None


def _en_chaines(taches: list[tuple[str, Any, tuple[Any, ...]]]) -> list[Any]:
    """Runs `(domain, f, args)` tasks, in series within a domain and in parallel across.

    ATS_PAUSE between two tasks of a domain, ATS_PARALLELE domains at once. Returns the
    `(offers, incidents)` of each task, in the order of `taches`.
    """
    import concurrent.futures as cf

    chaines: dict[str, list[int]] = {}
    for i, (dom, _, _) in enumerate(taches):
        chaines.setdefault(dom, []).append(i)
    res: list[Any] = [None] * len(taches)

    def chaine(dom: str) -> None:
        with _DOMAINES_VERROU:
            verrou = _DOMAINES.setdefault(dom, threading.Lock())
        with verrou:
            for i in chaines[dom]:
                _, f, args = taches[i]
                res[i] = _lire_flux(f, *args)
                time.sleep(ATS_PAUSE)

    # The longest chains first: they set the duration.
    ordre = sorted(chaines, key=lambda d: -len(chaines[d]))
    with cf.ThreadPoolExecutor(max_workers=ATS_PARALLELE) as ex:
        for fut in [ex.submit(chaine, d) for d in ordre]:
            fut.result()
    return res


def scan_ats() -> list[dict[str, Any]]:
    """Collects all the ATS accounts of the configuration.

    The other feeds (`scan_autres`) are read at the same time: none shares a domain
    with an ATS API, and `_en_chaines` holds each domain to one request at a time.

    Returns:
        The offers of all the accounts, in the order of the configuration.
    """
    import concurrent.futures as cf

    from jobhunter.sources import feeds as _flux

    suspendus = _flux.suspendus()
    comptes = [
        (kind, slug)
        for kind, slugs in _commun.ATS_SLUGS.items()
        for slug in slugs
        # suspended in the Companies panel: kept, not collected
        if _flux.cle(kind, slug) not in suspendus
    ]
    with cf.ThreadPoolExecutor(max_workers=1) as fond:
        autres = fond.submit(scan_autres)
        lus = _en_chaines([(domaine(k, s), fetch_ats, (k, s)) for k, s in comptes])
        offers = []
        for (kind, slug), (got, incident) in zip(comptes, lus, strict=True):
            _flux.noter(_flux.cle(kind, slug), len(got), incident)
            if got:
                _log.info(f"  ✓ {kind}:{slug} → {len(got)} offres")
            offers.extend(got)
        offers.extend(autres.result())
    return offers


_RX_CDATA = re.compile(r"^<!\[CDATA\[(.*)\]\]>$", re.S)

_RX_LIEU_FIN = re.compile(r"\s*\(([^()]*)\)\s*$")

_RX_TS_CAT = re.compile(r"<category>(.*?)</category>", re.S)

# « 2026-116250 - », « 26C0141-8130 - » (CNP), « 2026 OC-67184 - », « GLB-CP49CHOLET-66441 - »
# (Groupama): the reference each Talentsoft account puts before the title.
_RX_TS_REF = re.compile(r"^\s*(?:\d{4}\s+)?[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{3,}\s+-\s+")

_RX_AV_TITRE = re.compile(
    r'<h3 class="article__header__text__title[^"]*">\s*<a (?:class="[^"]*" )?href="([^"]+)">\s*([^<]+?)\s*</a>'
)

_RX_AV_PAYS = re.compile(r'(?:list-item-jobCountry|article__header__text__location)">([^<]+)<')

_RX_AV_DATE = re.compile(r'list-item-jobCreationDate">(\d{2})-(\d{2})-(\d{4})<')

# TalentBrew: each employer has its own theme around the same link. The title is the link's
# text (Moody's), an <h2> or <h3> inside it (ING, L'Oréal) or a <span class="…title">
# behind a hidden « View job » (IKEA, FDJ United).
_RX_TB_LIEN = re.compile(
    r'<a\b[^>]*href="(/[a-z-]+/job/[^"]+)"[^>]*data-job-id="\d+"[^>]*>(.*?)</a>', re.S
)

_RX_TB_TITRE = re.compile(r'<(?:h[2-4]\b|span\b[^>]*class="[^"]*title)[^>]*>\s*([^<]*[^<\s])\s*<')

# The place: text of a tag whose class names it, an empty icon possibly in between (Munich Re).
_RX_TB_LIEU = re.compile(
    r'class="[^"]*(?:\b|_)location"[^>]*>\s*(?:<i\b[^>]*></i>\s*)?(?:<span[^>]*>\s*)?([^<]*[^<\s])\s*<'
)

_RX_ADB_LIGNE = re.compile(
    r'<a href="(https://www\.adb\.org/careers/\d+)">([^<]+?)\s*/\s*\d+</a>(.*?)</tr>', re.S
)

_RX_ADB_LIEU = re.compile(r'field-location">\s*([^<]+?)\s*<')

_RX_ADB_DATE = re.compile(r'field-date-content"><time datetime="(\d{4}-\d{2}-\d{2})')

_RX_PS_CHAMP = re.compile(
    r"id='(SCH_JOB_TITLE|HRS_APP_JBSCH_I_HRS_JOB_OPENING_ID|SCH_OPENED|LOCATION)\$(\d+)'\s*>([^<]*)<"
)

_RX_CSOD_CTX = re.compile(r"csod\.context\s*=\s*(\{.*?\});", re.S)

_RX_ICIMS_CARTE = re.compile(r'<li class="iCIMS_JobCardItem">(.*?)</li>', re.S)

_RX_ICIMS_LIEN = re.compile(r'<a href="([^"]+/jobs/\d+/[^"]*)"[^>]*title="\d+ - ([^"]+)"')

_RX_ICIMS_LIEU = re.compile(r"Job Locations</span>\s*</dt>\s*<dd[^>]*><span\s*>\s*([^<]+)</span>")

ICIMS_PAGES = 15

SITEMAP_JOURS = 60

# Mode « jsonld »: offer pages read per feed and per pass, newest first, and the pause
# between two. The rest waits for the next pass; pages already in the queue are skipped.
SITEMAP_PAGES = 40
SITEMAP_PAUSE = 1.0

_CONNUES: set[str] | None = None

# What the merge already knows, for the detail calls (SmartRecruiters): read once per
# process, under a lock since the feeds are read from threads.
_MEMOIRE: dict[str, Any] | None = None
_MEMOIRE_VERROU = threading.Lock()


def _memoire_fusion() -> dict[str, Any]:
    """The queue's rows (key and URL → has a description), the offers set aside, the sort's rejections."""
    global _MEMOIRE
    with _MEMOIRE_VERROU:
        if _MEMOIRE is None:
            from jobhunter.programs import exclusions as _exc
            from jobhunter.programs import sort_rejections as _rej
            from jobhunter.storage import queue as queue_io
            from jobhunter.text import cle

            m: dict[str, Any] = {"cles": {}, "urls": {}, "refusees": set(), "rejetees": set()}
            try:
                for x in queue_io.charger(_commun.QUEUE):
                    avec = bool(str(x.get("description") or "").strip())
                    m["cles"][
                        cle(str(x.get("entreprise", ""))) + "|" + cle(str(x.get("poste", "")))
                    ] = avec
                    if x.get("url"):
                        m["urls"][_commun._norm_url(x.get("url"))] = avec
            except Exception:  # noqa: BLE001 — unreadable queue: every detail is made, as before
                avalee()
                m["cles"], m["urls"] = {}, {}
            try:
                m["refusees"] = set(_exc.charger())
                m["rejetees"] = set(_rej.charger(_commun.REJETS_TRI))
            except Exception:  # noqa: BLE001
                m["refusees"], m["rejetees"] = set(), set()
            _MEMOIRE = m
        return _MEMOIRE


def _detail_utile(o: dict[str, Any]) -> bool:
    """Would the merge use the description a detail call brings to `o`?

    Same order as merge._merge_into_queue: an offer set aside by hand is dropped; one
    already in the queue (by key or URL) only takes a description it lacks; one the
    sort removed and that is not in the queue is dropped. Measured on 2026-12-16: of
    834 SmartRecruiters postings kept by title, 690 fell in one of these cases, and
    their detail calls (one at a time, 0.4 s apart) made 13 of the 16 minutes of the
    ATS pass.
    """
    from jobhunter.text import cle

    m = _memoire_fusion()
    oid = f"{str(o.get('entreprise', '')).strip()}|{str(o.get('titre', '')).strip()}"
    if oid in m["refusees"]:
        return False
    key = cle(str(o.get("entreprise", ""))) + "|" + cle(str(o.get("titre", "")))
    if key in m["cles"]:
        return not m["cles"][key]
    if oid in m["rejetees"]:
        return False
    url = _commun._norm_url(o.get("url"))
    return not m["urls"][url] if url in m["urls"] else True


def _connues() -> set[str]:
    """Normalised URLs of the queue, read once per process (« jsonld » feeds skip them)."""
    global _CONNUES
    if _CONNUES is None:
        from jobhunter.storage import queue as queue_io

        try:
            _CONNUES = {
                _commun._norm_url(x.get("url"))
                for x in queue_io.charger(_commun.QUEUE, descriptions=False)
                if x.get("url")
            }
        except Exception:  # noqa: BLE001
            _CONNUES = set()
    return _CONNUES


def _offre_jsonld(httpx: Any, loc: str, date: str, nom: str, source: str) -> dict[str, Any] | None:
    """The offer of a page from its JobPosting block; None if refused, closed or absent."""
    from jobhunter.programs.scrape_jobs import robots_autorise
    from jobhunter.sources import jobposting

    if not robots_autorise(loc):
        return None
    p = _commun._get_borne(httpx, loc, timeout=20, headers=UA, follow_redirects=True)
    jp = jobposting.extraire(p.text) if p.status_code == 200 else None
    if not jp or not jobposting.ouverte(jp):
        return None
    titre = html.unescape(str(jp.get("title") or "")).strip()
    if not titre:
        return None
    # « Commerzbank AG », « Bpifrance Talents »: the followed name, the one other sources
    # give, or the same offer enters the queue twice. A subsidiary keeps its own.
    employeur = jobposting.employeur(jp) or nom
    if nom and employeur.lower().startswith(nom.lower() + " "):
        employeur = nom
    return _mk(
        titre,
        loc,
        employeur,
        jobposting.lieu(jp),
        str(jp.get("datePosted") or date)[:10],
        source,
        _strip_html(html.unescape(str(jp.get("description") or "")))[:30000],
    )


_RX_SM_INDEX = re.compile(r"<sitemap>\s*<loc>([^<]+)</loc>")

_RX_SM_URL = re.compile(r"<url>\s*<loc>([^<]+)</loc>(.*?)</url>", re.S)

_RX_SM_DATE = re.compile(r"<lastmod>(\d{4}-\d{2}-\d{2})")

_RX_SM_NUM = re.compile(r"\s+\d{1,2}$")

_RX_SM_ID = re.compile(r"^\d{3,}[\s/]+")

# « analyste-esg-26000NPF-fr » (Société Générale): a reference holding a digit, then the
# language, end the address. Not a title word: « Analyste esg 26000npf fr » read badly.
_RX_SM_REF = re.compile(r"\s+(?=[a-z]*\d)[a-z0-9]{3,}\s+(?:fr|en)$", re.I)

_RX_SM_H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S)

# One <position> of a Personio feed. Its <additionalOffices> holds <office> tags
# too: the first <office> of the block is the main one.
_RX_PERSONIO_POSTE = re.compile(r"<position>(.*?)</position>", re.S)


def _sans_cdata(s: str) -> str:
    m = _RX_CDATA.match(s.strip())
    return m.group(1) if m else s


def fetch_autre(kind: str, cle: str, nom: str) -> list[dict[str, Any]]:
    """The offers of another public feed (Workable, Pinpoint, Eightfold, Teamtailor…).

    Args:
        kind: the type of feed.
        cle: the identifier of the account (and its parameters).
        nom: the company name to display.

    Returns:
        The offers with title and URL filled in.
    """
    import httpx

    out = []
    try:
        if kind == "workable":
            r = _commun._get_borne(
                httpx,
                f"https://apply.workable.com/api/v1/widget/accounts/{cle}",
                timeout=15,
                headers=UA,
            )
            if _ats_ko(kind, cle, r):
                return []
            for j in r.json().get("jobs", []):
                lieu = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
                out.append(
                    _mk(
                        j.get("title", ""),
                        j.get("url", ""),
                        nom,
                        lieu,
                        j.get("published_on", ""),
                        f"workable:{cle}",
                    )
                )
        elif kind == "personio":
            # Public XML feed of the career page (start-ups and SMEs, Germany and France).
            # Key: the account ("acme" -> acme.jobs.personio.de) or the full host.
            hote = cle if "." in cle else f"{cle}.jobs.personio.de"
            r = _commun._get_borne(
                httpx, f"https://{hote}/xml", timeout=15, headers=UA, follow_redirects=True
            )
            if _ats_ko(kind, cle, r):
                return []
            for bloc in _RX_PERSONIO_POSTE.findall(r.text):

                def champ(nom_champ: str, b: str = bloc) -> str:
                    m = re.search(rf"<{nom_champ}>(.*?)</{nom_champ}>", b, re.S)
                    return html.unescape(_sans_cdata(m.group(1))).strip() if m else ""

                ident = champ("id")
                if not ident:
                    continue
                desc = " ".join(
                    _strip_html(_sans_cdata(v))
                    for v in re.findall(r"<value>(.*?)</value>", bloc, re.S)
                )
                out.append(
                    _mk(
                        champ("name"),
                        f"https://{hote}/job/{ident}",
                        nom,
                        champ("office"),
                        champ("createdAt")[:10],
                        f"personio:{cle}",
                        desc,
                    )
                )
        elif kind == "breezy":
            # Public JSON of a Breezy HR career page: <account>.breezy.hr/json.
            r = _commun._get_borne(httpx, f"https://{cle}.breezy.hr/json", timeout=15, headers=UA)
            if _ats_ko(kind, cle, r):
                return []
            for j in r.json() or []:
                endroit = j.get("location") or {}
                ville = ", ".join(
                    x
                    for x in (endroit.get("city"), (endroit.get("country") or {}).get("name"))
                    if x
                )
                out.append(
                    _mk(
                        j.get("name", ""),
                        j.get("url", ""),
                        nom,
                        ville,
                        str(j.get("published_date") or "")[:10],
                        f"breezy:{cle}",
                    )
                )
        elif kind == "pinpoint":
            hote = cle if "." in cle else f"{cle}.pinpointhq.com"  # domaine propre accepte
            r = _commun._get_borne(
                httpx,
                f"https://{hote}/postings.json",
                timeout=15,
                headers=UA,
                follow_redirects=True,
            )
            if _ats_ko(kind, cle, r):
                return []
            for j in r.json().get("data", []):
                out.append(
                    _mk(
                        j.get("title", ""),
                        j.get("url", ""),
                        nom,
                        (j.get("location") or {}).get("name", ""),
                        "",
                        f"pinpoint:{cle}",
                        _strip_html(j.get("description", "")),
                    )
                )
        elif kind == "sitemap":
            # In-house sites without an API, but whose sitemap lists each offer with
            # its date (Sia Partners, Carbone 4). Title drawn from the address: their
            # offer page displays "Offres d'emploi" in <h1>, not the title.
            # "root|path|h1": the address only carries an identifier (KBC),
            # the title is then read in the <h1> of each page.
            # "root|path|jsonld": each page's JobPosting block gives title, place, date
            # and description (in-house career sites, sources.jobposting); the address
            # only says whether the page is worth a request.
            racine, chemin, *mode = cle.split("|")
            limite = (datetime.date.today() - datetime.timedelta(days=SITEMAP_JOURS)).isoformat()
            r = _commun._get_borne(httpx, racine, timeout=20, headers=UA, follow_redirects=True)
            if _ats_ko(kind, racine, r):
                return []
            xml = [r.text]
            for enfant in _RX_SM_INDEX.findall(r.text) if "<sitemapindex" in r.text else []:
                re_ = _commun._get_borne(
                    httpx, html.unescape(enfant), timeout=20, headers=UA, follow_redirects=True
                )
                if re_.status_code == 200:
                    xml.append(re_.text)
            vus = set()
            a_lire: list[tuple[str, str, str]] = []  # mode jsonld: (date, loc, title)
            for x in xml:
                for loc, reste in _RX_SM_URL.findall(x):
                    loc = html.unescape(loc)
                    date = (_RX_SM_DATE.findall(reste) or [""])[0]
                    if chemin not in loc or loc in vus or (date and date < limite):
                        continue
                    vus.add(loc)
                    # Everything that follows the path: "internship-consultant-m/f-january-2027"
                    # contains a "/". The final "-0", "-1" is a slug duplicate.
                    slug = loc.split(chemin, 1)[1].strip("/")
                    titre = re.sub(r"[-_]+", " ", unquote(slug)).strip()
                    # "7827/senior-esg-risk-analyst" (ABN AMRO): the leading identifier drops.
                    titre = _RX_SM_ID.sub("", _RX_SM_NUM.sub("", _RX_SM_REF.sub("", titre)))
                    titre = titre.capitalize()
                    if mode == ["jsonld"]:
                        mots = re.findall(r"[^\W\d_]{2,}", titre)
                        if len(mots) >= 2 and not title_ok(titre):
                            continue
                        if _commun._norm_url(loc) not in _connues():
                            a_lire.append((date, loc, titre))
                        continue
                    if mode == ["h1"]:
                        p = _commun._get_borne(
                            httpx, loc, timeout=20, headers=UA, follow_redirects=True
                        )
                        h1 = _RX_SM_H1.search(p.text) if p.status_code == 200 else None
                        if not h1:
                            continue
                        titre = html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip()
                        time.sleep(_workday.WORKDAY_PAUSE)
                    out.append(_mk(titre, loc, nom, "", date, f"sitemap:{urlparse(racine).netloc}"))
            # Newest first: a pass that stops at SITEMAP_PAGES has read the freshest.
            for date, loc, _titre in sorted(a_lire, reverse=True)[:SITEMAP_PAGES]:
                o = _offre_jsonld(httpx, loc, date, nom, f"sitemap:{urlparse(racine).netloc}")
                if o:
                    out.append(o)
                time.sleep(SITEMAP_PAUSE)
        elif kind == "peoplesoft":
            # PeopleSoft Fluid (EIB): the server-rendered search page
            # lists all the open offers, fields indexed by row ($0, $1...).
            # The detail link requires the session: it opens the list, then the offer.
            base = f"https://{cle}/c/HRS_HRAM_FL.HRS_CG_SEARCH_FL.GBL"
            r = _commun._get_borne(
                httpx,
                f"{base}?Page=HRS_APP_SCHJOB_FL&Action=U",
                timeout=30,
                headers=UA,
                follow_redirects=True,
            )
            if _ats_ko(kind, cle, r):
                return []
            champs: dict[str, Any] = {}
            for nom_champ, i, val in _RX_PS_CHAMP.findall(r.text):
                champs.setdefault(i, {})[nom_champ] = html.unescape(val.strip())
            for i in sorted(champs, key=int):
                c = champs[i]
                ident = c.get("HRS_APP_JBSCH_I_HRS_JOB_OPENING_ID", "")
                if not c.get("SCH_JOB_TITLE") or not ident:
                    continue
                jj, mm, aa = (c.get("SCH_OPENED", "").split("/") + ["", "", ""])[:3]
                out.append(
                    _mk(
                        c["SCH_JOB_TITLE"],
                        f"{base}?Page=HRS_APP_JBPST_FL&Action=U"
                        f"&FOCUS=Applicant&SiteId=1&JobOpeningId={ident}&PostingSeq=1",
                        nom,
                        c.get("LOCATION", ""),
                        f"{aa}-{mm}-{jj}" if aa else "",
                        f"peoplesoft:{cle.split('/')[0]}",
                    )
                )
        elif kind == "gogenerali":
            # Generali (Italian portal, headquarters and subsidiaries): the page's API
            # answers without a token. The agencies (outside the "direzionale" scope) are
            # sales jobs, excluded. Posting: /home/job/{id}/{title}.
            r = _commun._get_borne(
                httpx,
                f"https://{cle}/rest-api/talent-farm-mediator/get-available-jobs-from-ats"
                f"?fromRecord=0&numRecords=1000&onlyDirectionalPerimeter=true",
                timeout=30,
                headers={**UA, "Accept": "application/json"},
            )
            if _ats_ko(kind, cle, r):
                return []
            for j in (r.json() or {}).get("response") or []:
                if not j.get("contestId") or j.get("currentStatus") != "PUBLISHED":
                    continue
                slug = re.sub(r"[^a-z0-9]+", "-", (j.get("title") or "").lower()).strip("-")
                desc = _strip_html(
                    (j.get("descriptionInternalHTML") or "")
                    + " "
                    + (j.get("internalQualificationHTML") or "")
                )
                out.append(
                    _mk(
                        j.get("title", ""),
                        f"https://{cle}/home/job/{j['contestId']}/{slug}",
                        nom,
                        j.get("primaryLocation") or "",
                        (j.get("currentStatusDate") or "")[:10],
                        f"gogenerali:{cle}",
                        desc,
                    )
                )
        elif kind == "adb":
            # Asian Development Bank: HTML table of all the
            # open offers, "Title / reference" in the link.
            r = _commun._get_borne(
                httpx, f"https://{cle}", timeout=30, headers=UA, follow_redirects=True
            )
            if _ats_ko(kind, cle, r):
                return []
            for url, titre, reste in _RX_ADB_LIGNE.findall(r.text):
                l, d = _RX_ADB_LIEU.search(reste), _RX_ADB_DATE.search(reste)
                out.append(
                    _mk(
                        html.unescape(titre),
                        url,
                        nom,
                        html.unescape(l.group(1)) if l else "",
                        d.group(1) if d else "",
                        "adb:adb.org",
                    )
                )
        elif kind == "icims":
            # Paginated HTML list (pr=0, 1, ...), then filtered by title_ok:
            # the iframe's keyword search returns nothing without a session.
            vus = set()
            for page in range(ICIMS_PAGES):
                r = _commun._get_borne(
                    httpx,
                    f"https://{cle}/jobs/search?ss=1&in_iframe=1&pr={page}",
                    timeout=20,
                    headers=UA,
                    follow_redirects=True,
                )
                if _ats_ko(kind, cle, r):
                    break
                neufs = 0
                for carte in _RX_ICIMS_CARTE.findall(r.text):
                    m = _RX_ICIMS_LIEN.search(carte)
                    if not m or m.group(1) in vus:
                        continue
                    vus.add(m.group(1))
                    neufs += 1
                    l = _RX_ICIMS_LIEU.search(carte)
                    out.append(
                        _mk(
                            html.unescape(m.group(2)),
                            m.group(1).replace("?in_iframe=1", ""),
                            nom,
                            html.unescape(l.group(1).strip()) if l else "",
                            "",
                            f"icims:{cle}",
                        )
                    )
                if not neufs:
                    break
                time.sleep(_workday.WORKDAY_PAUSE)
        elif kind in _group_sites.LECTEURS:
            vus = set()
            for o in _group_sites.LECTEURS[kind](httpx, cle, nom):
                if o["url"] not in vus:
                    vus.add(o["url"])
                    out.append(o)
        else:
            vus = set()
            for mot in _mots.mots("workday", _workday.WORKDAY_N_MOTS):
                for titre, url, lieu, date, desc in _cherche_autre(httpx, kind, cle, mot):
                    if url and url not in vus:
                        vus.add(url)
                        out.append(
                            _mk(titre, url, nom, lieu, date, f"{kind}:{cle.split('|')[0]}", desc)
                        )
                time.sleep(_workday.WORKDAY_PAUSE)
    except Exception as e:  # noqa: BLE001
        _incident(kind, type(e).__name__)
        return []
    # No raw count here: several of these feeds are searched by keyword, so an
    # empty answer does not mean an empty page (feeds.muet then says "nothing for you").
    return [o for o in out if o["titre"] and o["url"] and title_ok(o["titre"])]


_PHENOM_BASES: dict[str, str] = {}


def _phenom_base(httpx: Any, hote: str) -> str:
    """« careers.givaudan.com » → « careers.givaudan.com/global/en », asked once per run.

    A Phenom site sends its bare host to the visitor's language; the results page only
    exists under it. "" if the site refuses or sends elsewhere.
    """
    if hote not in _PHENOM_BASES:
        r = _commun._get_borne(
            httpx, f"https://{hote}/", timeout=20, headers=UA, follow_redirects=True
        )
        u = urlparse(str(r.url))
        ok = not _ats_ko("phenom", hote, r) and u.netloc.lower() == hote.lower()
        _PHENOM_BASES[hote] = f"{hote}{u.path.rstrip('/')}" if ok else ""
    return _PHENOM_BASES[hote]


def _cherche_autre(httpx: Any, kind: str, cle: str, mot: str) -> list[Any]:
    """[(title, url, place, date, description)] for a keyword, server side."""
    if kind == "eightfold":
        hote, domaine = cle.split("|")
        r = _commun._get_borne(
            httpx,
            f"https://{hote}/api/apply/v2/jobs?domain={domaine}&start=0&num=50&query={quote(mot)}",
            timeout=20,
            headers=UA,
        )
        if _ats_ko(kind, hote, r):
            return []
        return [
            (
                p.get("name", ""),
                p.get("canonicalPositionUrl", ""),
                p.get("location", ""),
                "",
                _strip_html(p.get("job_description", "")),
            )
            for p in r.json().get("positions", [])
        ]
    if kind == "sfrss":
        r = _commun._get_borne(
            httpx,
            f"https://{cle}/services/rss/job/?locale=en_US&keywords={quote(mot)}",
            timeout=20,
            headers=UA,
        )
        if _ats_ko(kind, cle, r):
            return []
        res = []
        for it in _RX_TT_ITEM.findall(r.text):
            titre = _sans_cdata(_tt("title", it))
            m = _RX_LIEU_FIN.search(titre)  # « Analyst - Paris (Paris, FR) »
            lieu = m.group(1) if m else ""
            titre = _RX_LIEU_FIN.sub("", titre) if m else titre
            titre = titre[6:] if titre.startswith("Job | ") else titre  # Belfius
            res.append(
                (
                    titre,
                    _sans_cdata(_tt("link", it)),
                    lieu,
                    "",
                    _strip_html(_sans_cdata(_tt("description", it))),
                )
            )
        return res
    if kind == "talentsoft":
        # Without Rss_Keywords the feed returns the last 20 offers, all professions.
        r = _commun._get_borne(
            httpx,
            f"https://{cle}/handlers/offerRss.ashx?LCID=1036&Rss_Keywords={quote(mot)}",
            timeout=20,
            headers=UA,
        )
        if _ats_ko(kind, cle, r):
            return []
        res = []
        for it in _RX_TT_ITEM.findall(r.text):
            cats = [html.unescape(c.strip()) for c in _RX_TS_CAT.findall(it)]
            titre = _RX_TS_REF.sub("", _tt("title", it))  # « 2026-116250 - Stage - ... »
            res.append(
                (
                    titre,
                    _tt("link", it),
                    cats[-1] if len(cats) >= 3 else "",
                    "",
                    _strip_html(_tt("description", it)),
                )
            )
        return res
    if kind == "phenom":
        # The results page embeds its offers as JSON (phApp.ddo), 10 per
        # page. It is the server render that every visitor receives.
        base = cle if "/" in cle else _phenom_base(httpx, cle)
        if not base:
            return []
        res = []
        for depart in (0, 10):
            r = _commun._get_borne(
                httpx,
                f"https://{base}/search-results?keywords={quote(mot)}&from={depart}",
                timeout=20,
                headers=UA,
            )
            if _ats_ko(kind, cle, r):
                break
            i = r.text.find("phApp.ddo = ")
            if i < 0:
                break
            try:
                ddo, _ = json.JSONDecoder().raw_decode(r.text[i + 12 :])
                jobs = ddo["eagerLoadRefineSearch"]["data"]["jobs"]
            except Exception:  # noqa: BLE001
                avalee()
                break
            res += [
                (
                    j.get("title", ""),
                    f"https://{base}/job/{j.get('jobId', '')}",
                    j.get("cityStateCountry") or j.get("location") or "",
                    str(j.get("postedDate") or "")[:10],
                    j.get("descriptionTeaser") or "",
                )
                for j in jobs
                if j.get("jobId")
            ]
            if len(jobs) < 10:
                break
        return res
    if kind == "jibe":
        # Jibe (Google Cloud Talent): the career page calls /api/jobs, JSON
        # public, description comprise. Schneider Electric (2026-10-08).
        r = _commun._get_borne(
            httpx,
            f"https://{cle}/api/jobs?page=1&keywords={quote(mot)}&sortBy=relevance&limit=50",
            timeout=20,
            headers={**UA, "Accept": "application/json"},
            follow_redirects=True,
        )
        if _ats_ko(kind, cle, r):
            return []
        res = []
        for j in (r.json() or {}).get("jobs") or []:
            d = j.get("data") or {}
            if not d.get("slug"):
                continue
            res.append(
                (
                    d.get("title", ""),
                    f"https://{cle}/jobs/{d['slug']}?lang=en-us",
                    d.get("location_name") or d.get("country") or "",
                    "",
                    _strip_html(d.get("description") or ""),
                )
            )
        return res
    if kind == "talentbrew":
        # Radancy TalentBrew: the search page (word in the path) is
        # rendue cote serveur. Moody's, ING (2026-10-08). cle = « hote/langue|org ».
        base, org = cle.split("|")
        r = _commun._get_borne(
            httpx,
            f"https://{base}/search-jobs/{quote(mot)}/{org}/1",
            timeout=20,
            headers=UA,
            follow_redirects=True,
        )
        if _ats_ko(kind, base, r):
            return []
        hote = base.split("/")[0]
        res, vus = [], set()
        liens = list(_RX_TB_LIEN.finditer(r.text))
        for n, m in enumerate(liens):
            if m.group(1) in vus:
                continue
            vus.add(m.group(1))
            t = _RX_TB_TITRE.search(m.group(2))
            titre = t.group(1) if t else re.sub(r"<[^>]+>", " ", m.group(2))
            # In the link, or after it, never beyond the next offer.
            suivant = next((x.start() for x in liens[n + 1 :] if x.group(1) != m.group(1)), None)
            fin = min(m.end() + 1500, suivant if suivant is not None else len(r.text))
            l = _RX_TB_LIEU.search(r.text, m.start(2), fin)
            res.append(
                (
                    html.unescape(titre).strip(),
                    f"https://{hote}{m.group(1)}",
                    html.unescape(l.group(1)).strip() if l else "",
                    "",
                    "",
                )
            )
        return res
    if kind == "avature":
        # Server-rendered search page, 50 cards per page. « host/path|Jobs »: the newer
        # portals (Siemens Energy) search under that name, the word in the path.
        base, _, page_ = cle.partition("|")
        r = _commun._get_borne(
            httpx,
            f"https://{base}/{page_}/{quote(mot)}"
            if page_
            else f"https://{base}/SearchJobs/?listFilterMode=1&jobRecordsPerPage=50"
            f"&search={quote(mot)}",
            timeout=20,
            headers=UA,
            follow_redirects=True,
        )
        if _ats_ko(kind, cle, r):
            return []
        res = []
        for carte in r.text.split('class="article article--result"')[1:]:
            m = _RX_AV_TITRE.search(carte)
            if not m:
                continue
            pays = _RX_AV_PAYS.search(carte)
            d = _RX_AV_DATE.search(carte)
            res.append(
                (
                    html.unescape(m.group(2).strip()),
                    m.group(1),
                    html.unescape(pays.group(1).strip()) if pays else "",
                    f"{d.group(3)}-{d.group(2)}-{d.group(1)}" if d else "",
                    "",
                )
            )
        return res
    if kind == "csod":
        # Cornerstone: the public page delivers to every visitor an anonymous
        # token, which its own script sends to the search API.
        hote, site = cle.split("|")
        tenant = hote.split(".")[0]
        page = _commun._get_borne(
            httpx,
            f"https://{hote}/ux/ats/careersite/{site}/home?c={tenant}",
            timeout=20,
            headers=UA,
        )
        if _ats_ko(kind, hote, page):
            return []
        m = _RX_CSOD_CTX.search(page.text)
        ctx = json.loads(m.group(1)) if m else {}
        api = ((ctx.get("endpoints") or {}).get("cloud") or "").rstrip("/")
        if not ctx.get("token") or not api:
            return []
        r = _commun._post_borne(
            httpx,
            f"{api}/rec-job-search/external/jobs",
            timeout=20,
            headers={
                **UA,
                "Authorization": "Bearer " + ctx["token"],
                "Content-Type": "application/json",
            },
            json={
                "careerSiteId": int(site),
                "careerSitePageId": int(site),
                "pageNumber": 1,
                "pageSize": 50,
                "cultureId": 1,
                "searchText": mot,
                "cultureName": "en-US",
                "states": [],
                "countryCodes": [],
                "cities": [],
                "placeID": "",
                "radius": None,
                "postingsWithinDays": None,
                "customFieldCheckboxKeys": [],
                "customFieldDropdowns": [],
                "customFieldRadios": [],
            },
        )
        if _ats_ko(kind, hote, r):
            return []
        res = []
        for j in ((r.json() or {}).get("data") or {}).get("requisitions") or []:
            loc = (j.get("locations") or [{}])[0]
            lieu = ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
            res.append(
                (
                    j.get("displayJobTitle", ""),
                    f"https://{hote}/ux/ats/careersite/{site}/home/requisition/"
                    f"{j.get('requisitionId', '')}?c={tenant}",
                    lieu,
                    "",
                    j.get("externalDescription") or "",
                )
            )
        return res
    if kind == "oracle":
        hote, site = cle.split("|")
        r = _commun._get_borne(
            httpx,
            f"https://{hote}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
            f"?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={site},"
            f"limit=50,keyword={quote(mot)}",
            timeout=20,
            headers=UA,
        )
        if _ats_ko(kind, hote, r):
            return []
        items = r.json().get("items") or [{}]
        return [
            (
                j.get("Title", ""),
                f"https://{hote}/hcmUI/CandidateExperience/en/sites/{site}/job/{j.get('Id', '')}",
                j.get("PrimaryLocation", ""),
                j.get("PostedDate", ""),
                j.get("ShortDescriptionStr") or "",
            )
            for j in items[0].get("requisitionList") or []
            if j.get("Id")
        ]
    return []


# Choisir le service public: the portal of the three French civil services (CDC,
# Banque de France, AMF, ACPR, ministries...). Found on 2026-10-08 while searching
# "Caisse des Depots recrutement": the CDC has no feed of its own, its offers
# are there. Wide full-text search (22,409 results for "esg"), sorted
# by relevance: two pages per word are enough, title_ok does the rest.
CSP = "https://choisirleservicepublic.gouv.fr"

# The ESG list tuned for this site: a `mots_sources` equal to it turns the public-finance
# filter below on. Never searched by default.
CSP_MOTS = [
    "esg",
    "finance durable",
    "analyste financier",
    "finance climat",
    "analyste investissement",
    "risques financiers",
    "taxonomie",
    "extra-financier",
]

# Measured on 2026-10-08: 178 offers pass title_ok, including 36 municipalities and 31
# inter-municipal bodies. We only keep public financial employers, or a
# frankly ESG / sustainable finance title whatever the employer.
_RX_CSP_EMPLOYEUR = re.compile(
    r"caisse des d[ée]p[ôo]ts|\bCDC\b|banque de france|\bAMF\b|autorit[ée] des march[ée]s|"
    r"\bACPR\b|contr[ôo]le prudentiel|\bAFD\b|agence fran[cç]aise de d[ée]veloppement|"
    r"bpifrance|tr[ée]sor|\bADEME\b|banque des territoires|cour des comptes|"
    r"\bIGF\b|inspection g[ée]n[ée]rale des finances|\bDGFIP\b|finances publiques|"
    r"[ée]conomie,? des finances|\bFRR\b|fonds de r[ée]serve|\bCNP\b|"
    r"agence des participations|\bAPE\b|\bIEDOM\b|\bIEOM\b",
    re.I,
)

_RX_CSP_INTITULE = re.compile(
    # Not "climat" alone: territorial climate plans, and even "climat scolaire".
    r"\bESG\b|\bRSE\b|finance durable|extra-?financ|taxonomie|\bISR\b|"
    r"analyste financ|analyste investissement|risques? financ|finance climat",
    re.I,
)

_RX_CSP_TITRE = re.compile(
    r'<h3 class="fr-card__title">\s*<a\s+href="([^"]+)"[^>]*>\s*([^<]+?)\s*</a>'
)

_RX_CSP_CHAMP = re.compile(r'<span class="sr-only">([^<]+?) : </span>\s*(.*?)\s*</li>', re.S)


def fetch_service_public() -> list[dict[str, Any]]:
    """Choisir le service public collection, by keywords.

    Returns:
        The offers, without duplicates.
    """
    import httpx

    from jobhunter.sources import keywords as _mots

    mots = _mots.mots("service_public", len(CSP_MOTS))
    # The public-finance filter goes with the ESG list tuned for it (`mots_sources`);
    # the profile's words keep what passes the title filter.
    filtre_esg = [m.lower() for m in mots] == [m.lower() for m in CSP_MOTS]
    out, vus = [], set()
    try:
        for mot in mots:
            for page in (1, 2):
                url = f"{CSP}/nos-offres/filtres/mot-cles/{quote(mot)}/" + (
                    f"page/{page}/" if page > 1 else ""
                )
                r = _commun._get_borne(httpx, url, timeout=20, headers=UA, follow_redirects=True)
                if _ats_ko("service_public", mot, r):
                    break
                # A card contains its own <li>: we cut on its
                # opening rather than looking for its closing.
                for carte in r.text.split('<li class="fr-col-12 item">')[1:]:
                    m = _RX_CSP_TITRE.search(carte)
                    if not m or m.group(1) in vus:
                        continue
                    vus.add(m.group(1))
                    ch = {k.strip(): _texte_brut(v) for k, v in _RX_CSP_CHAMP.findall(carte)}
                    out.append(
                        _mk(
                            html.unescape(m.group(2)),
                            m.group(1),
                            ch.get("Employeur") or "Fonction publique",
                            ch.get("Localisation", ""),
                            "",
                            "service_public",
                        )
                    )
                time.sleep(_workday.WORKDAY_PAUSE)
    except Exception as e:  # noqa: BLE001
        INCIDENTS["service_public"][type(e).__name__] += 1
    return [
        o
        for o in out
        if o["titre"]
        and o["url"]
        and title_ok(o["titre"])
        and (
            not filtre_esg
            or _RX_CSP_EMPLOYEUR.search(o["entreprise"])
            or _RX_CSP_INTITULE.search(o["titre"])
        )
    ]


# Impactpool: aggregator of international organisations (UN, OECD, EIB,
# development banks). robots.txt forbids nothing. Found on 2026-10-08
# while looking where the organisations whose shop window answers 403 publish:
# their shop window refuses, their offers are here.
IMPACTPOOL = "https://www.impactpool.org"

# Measured on 2026-10-08: 7 searches 0.6 s apart -> the 1st returns 200,
# the next 6 403. A refusal stops (project rule): few words, a
# long pause, and stop at the first refusal — no new attempt.
# NOT WIRED into scan_autres: run again 1 min later, the 1st request already
# returns 403 (address flagged). To try again on 2026-11-08 at the earliest, by hand.
IMPACTPOOL_MOTS = ["sustainable finance", "ESG", "climate finance"]

IMPACTPOOL_PAUSE = 15

_RX_IP_CARTE = re.compile(
    r"<div class='job'>.*?<a[^>]*href=\"(/jobs/\d+)\".*?<h3[^>]*>\s*([^<]+?)\s*</h3>"
    r".*?type='bodyEmphasis'>\s*([^<]+?)\s*<.*?type='bodyEmphasis'>([^<]*)</div>",
    re.S,
)


def fetch_impactpool() -> list[dict[str, Any]]:
    """Impactpool collection (international organisations), by keywords.

    Returns:
        The offers, without duplicates.
    """
    import httpx

    out, vus = [], set()
    try:
        for mot in IMPACTPOOL_MOTS:
            r = _commun._get_borne(
                httpx,
                f"{IMPACTPOOL}/search?q={quote(mot)}",
                timeout=20,
                headers=UA,
                follow_redirects=True,
            )
            if _ats_ko("impactpool", mot, r):
                break  # refusal: we stop
            for chemin, titre, org, lieu in _RX_IP_CARTE.findall(r.text):
                if chemin in vus:
                    continue
                vus.add(chemin)
                out.append(
                    _mk(
                        html.unescape(titre),
                        IMPACTPOOL + chemin,
                        html.unescape(org),
                        html.unescape(lieu.strip()),
                        "",
                        "impactpool",
                    )
                )
            time.sleep(IMPACTPOOL_PAUSE)
    except Exception as e:  # noqa: BLE001
        INCIDENTS["impactpool"][type(e).__name__] += 1
    return [o for o in out if o["titre"] and o["url"] and title_ok(o["titre"])]


def _texte_brut(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def scan_autres() -> list[dict[str, Any]]:
    """Collects all the "other feeds" of the configuration.

    Returns:
        The offers of all the feeds.
    """
    from jobhunter.sources import feeds as _flux

    offres = []
    suspendus = _flux.suspendus()
    flux = [f for f in _commun.AUTRES_FLUX if _flux.cle(f[0], f[1]) not in suspendus]
    lus = _en_chaines([(domaine(k, c), fetch_autre, (k, c, n)) for k, c, n in flux])
    for (kind, cle, _nom), (got, incident) in zip(flux, lus, strict=True):
        _flux.noter(_flux.cle(kind, cle), len(got), incident)
        _log.info(f"  ✓ {kind}:{cle.split('|')[0]} → {len(got)} offres")
        offres.extend(got)
    from jobhunter.sources import countries as _pays

    if _pays.en_france():  # the French civil service: for a profile in France
        got = fetch_service_public()
        _log.info(f"  ✓ choisirleservicepublic → {len(got)} offres")
        offres.extend(got)
    return offres
