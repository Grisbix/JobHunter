"""Workday: the public API of large groups.

Part of jobhunter.sources (formerly Scripts/job_sources.py, phase 3.4).
"""

import time
from typing import Any

from jobhunter import log as _journal
from jobhunter import network as _reseau
from jobhunter.sources import common as _commun
from jobhunter.sources import keywords as _mots
from jobhunter.sources.common import INCIDENTS, UA, _mk, _strip_html, title_ok

_log = _journal.journal(__name__)


# Used when the profile has no keyword (sources.keywords): only its first 8 are searched.
# Short on purpose. The 55 keywords of KEYWORDS would target LinkedIn, not a company
# feed where we look for a PROFESSION in an already narrow catalogue.
WORKDAY_MOTS = [
    "ESG",
    "durable",
    "sustainability",
    "finance",
    "analyste",
    "analyst",
    "climat",
    "risque",
]

WORKDAY_PAGES = 2  # pages of 20 per keyword

WORKDAY_PAUSE = 0.6

WORKDAY_DETAILS = 25  # detailed postings per feed, at most

# A 429 means "come back later" (ADR 0004): we wait what the tenant asks, bounded,
# try once more, then leave that tenant alone for the rest of the pass. Before
# 2026-12-08 the 429 only ended the current keyword: the next keywords hit the
# same tenant at once, ~176 refusals per tenant in the yield log.
WORKDAY_ATTENTE_429 = 30.0  # seconds, when the tenant gives no Retry-After
WORKDAY_ATTENTE_MAX = 120.0  # never longer: a pass has a time cap

WORKDAY_PARALLELE = (
    6  # feeds read at the same time (one tenant = one site); 42 feeds as of 2026-10-08
)


def _attendre_429(r: Any) -> None:
    """Sleep as long as the tenant asks in Retry-After, within WORKDAY_ATTENTE_MAX."""
    entete = (getattr(r, "headers", None) or {}).get("Retry-After")
    time.sleep(_reseau.retry_after(entete, WORKDAY_ATTENTE_429, WORKDAY_ATTENTE_MAX))


def _workday_detail(httpx: Any, base: str, tenant: str, site: str, chemin: str) -> dict[str, Any]:
    """An offer's posting: description, real date, country, working time.

    `{"limite": True}` when the tenant answers 429: the caller stops asking.
    """
    try:
        r = _commun._post_borne(
            httpx,
            f"{base}/wday/cxs/{tenant}/{site}{chemin}",
            timeout=15,
            headers={**UA, "Accept": "application/json"},
        )
        if r.status_code == 429:
            return {"limite": True}
        if r.status_code != 200:
            r = _commun._get_borne(
                httpx,
                f"{base}/wday/cxs/{tenant}/{site}{chemin}",
                timeout=15,
                headers={**UA, "Accept": "application/json"},
            )
        if r.status_code == 429:
            return {"limite": True}
        if r.status_code != 200:
            return {}
        ji = (r.json() or {}).get("jobPostingInfo") or {}
    except Exception:  # noqa: BLE001
        return {}
    pays = (ji.get("country") or {}).get("descriptor") or ""
    return {
        "description": _strip_html(ji.get("jobDescription") or "")[:30000],
        "date": str(ji.get("startDate") or "")[:10],
        "location": ji.get("location") or "",
        "pays": pays,
        # "Full time" / "Part time" is a working time, not a contract:
        # we do not let it fill the `contrat` column, which is used for filtering.
        "temps": ji.get("timeType") or "",
    }


def fetch_workday(tenant: str, host: str, site: str, nom: str) -> list[dict[str, Any]]:
    """The offers of a Workday feed that pass title_ok, descriptions included.

    A 429 is waited once (Retry-After, bounded), then ends the tenant's pass:
    no further keyword and no detailed posting. What was found so far is kept.
    """
    import httpx

    base = f"https://{tenant}.{host}.myworkdayjobs.com"
    vus, retenues = set(), []
    limite = False

    def chercher(mot: str, page: int) -> Any:
        return _commun._post_borne(
            httpx,
            f"{base}/wday/cxs/{tenant}/{site}/jobs",
            json={"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": mot},
            timeout=20,
            headers={
                **UA,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )

    try:
        for mot in _mots.mots("workday", WORKDAY_MOTS, len(WORKDAY_MOTS)):
            for page in range(WORKDAY_PAGES):
                r = chercher(mot, page)
                if r.status_code == 429:
                    INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
                    _attendre_429(r)
                    r = chercher(mot, page)
                    if r.status_code == 429:
                        INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
                        limite = True
                        break
                if r.status_code != 200:
                    INCIDENTS[f"workday:{tenant}"][f"HTTP {r.status_code}"] += 1
                    break
                postes = (r.json() or {}).get("jobPostings") or []
                if not postes:
                    break
                for j in postes:
                    chemin = j.get("externalPath") or ""
                    if not chemin or chemin in vus:
                        continue
                    vus.add(chemin)
                    titre = (j.get("title") or "").strip()
                    if titre and title_ok(titre):
                        retenues.append((titre, chemin, j.get("locationsText") or ""))
                time.sleep(WORKDAY_PAUSE)
            if limite:
                break
    except Exception as e:  # noqa: BLE001
        INCIDENTS[f"workday:{tenant}"][type(e).__name__] += 1

    out = []
    detaillees = 0 if limite else min(WORKDAY_DETAILS, len(retenues))
    for i, (titre, chemin, lieu) in enumerate(retenues[:detaillees]):
        d = _workday_detail(httpx, base, tenant, site, chemin)
        if d.get("limite"):
            INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
            detaillees = i
            break
        # The COUNTRY is served in clear by the API. It is safer than guessing
        # from a city name, and en_france() can read "France".
        lieu_final = ", ".join(x for x in (d.get("location") or lieu, d.get("pays")) if x)
        o = _mk(
            titre,
            f"{base}/{site}{chemin}",
            nom,
            lieu_final,
            d.get("date", ""),
            f"workday:{tenant}",
            d.get("description", ""),
        )
        out.append(o)
        time.sleep(WORKDAY_PAUSE)
    # Offers without a detailed posting get in anyway: the title and the link
    # are enough to make them exist, auto-enrichment will do the rest.
    for titre, chemin, lieu in retenues[detaillees:]:
        out.append(_mk(titre, f"{base}/{site}{chemin}", nom, lieu, "", f"workday:{tenant}"))
    return [o for o in out if o["titre"] and o["url"]]


def scan_workday() -> list[dict[str, Any]]:
    """The feeds in parallel, WORKDAY_PARALLELE at a time.

    Each tenant is a distinct site: the per-feed pause still holds, none is
    hit faster than before. In series, 27 feeds at ~70 s exceeded the 30
    min cap of pass 1a (2026-10-08).
    """
    import concurrent.futures as cf

    from jobhunter.sources import feeds as _flux

    offres = []
    suspendus = _flux.suspendus()
    flux = [f for f in _commun.WORKDAY_FLUX if _flux.cle("workday", f[0]) not in suspendus]
    with cf.ThreadPoolExecutor(max_workers=WORKDAY_PARALLELE) as ex:
        # Each tenant counts its incidents under its own key: no mixing in parallel.
        avant = {f[0]: _flux.instantane(f"workday:{f[0]}") for f in flux}
        futs = [(f[0], ex.submit(fetch_workday, *f)) for f in flux]
        for tenant, fut in futs:
            got = fut.result()
            _flux.noter(
                _flux.cle("workday", tenant),
                len(got),
                _flux.nouveaux(f"workday:{tenant}", avant[tenant]),
            )
            _log.info(f"  ✓ workday:{tenant} → {len(got)} offres retenues")
            offres.extend(got)
    return offres
