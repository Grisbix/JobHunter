"""Workday: the public API of large groups.

Part of jobhunter.sources (formerly Scripts/job_sources.py, phase 3.4).

ONE RHYTHM FOR EVERY TENANT. Every `*.myworkdayjobs.com` host sits behind the same
Cloudflare front, which counts requests per client IP across all tenants. Six
tenants read in parallel, ~40 requests each, got 120 of 131 feeds refused (HTTP 429,
no Retry-After) from mid-November 2026; probes on 2026-12-08 refused 10 of 20
tenants hit one second apart, while a single request after a pause passed. So every
Workday request of the process goes through `RYTHME`: a minimum interval, a pause
for everyone on a 429, and no more Workday for the process after a few refusals in
a row. A pass has a request budget, and the next pass resumes at the first tenant
not read (`_workday_rotation.json` next to the queue). A 429 is waited, never
worked around (ADR 0004).
"""

import datetime
import threading
import time
from collections.abc import Callable
from typing import Any

from jobhunter import log as _journal
from jobhunter import network as _reseau
from jobhunter.sources import common as _commun
from jobhunter.sources import keywords as _mots
from jobhunter.sources.common import INCIDENTS, UA, _mk, _norm_url, _strip_html, title_ok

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

WORKDAY_PAGES = 2  # pages of 20 per keyword; the 2nd only when the 1st is full

WORKDAY_PAUSE = 0.6  # kept for the other ATS readers that borrow it

WORKDAY_DETAILS = 10  # detailed postings per feed in the collection (new offers only);
# step 3b of the pipeline (scrape_desc --api-seul) reads the others

# A catalogue of this many offers or fewer is read whole (5 requests at most) and
# filtered here, instead of one search per keyword (8 requests or more).
WORKDAY_TOUT_LIRE = 100

# The shared rhythm, measured on 2026-12-08 from one IP: one request every ~7 s
# passed 24 times in a row; every ~5 s, 7 passed then 429 for ~60 s; every ~2 s
# (the parallel scan sent several a second), 22 refusals in 115 requests.
# The window is not a plain per-minute count: after bursts, 3 requests 6 s apart were
# refused. Hence 8 s, doubled on every 429 (up to 30 s) for the rest of the process.
WORKDAY_INTERVALLE = 8.0  # seconds between two Workday requests of the whole process
WORKDAY_INTERVALLE_MAX = 30.0
# A 429 means "come back later" (ADR 0004): everybody waits what the host asks,
# bounded. Cloudflare sends no Retry-After here, hence the default.
WORKDAY_ATTENTE_429 = 60.0  # seconds, when the host gives no Retry-After
WORKDAY_ATTENTE_MAX = 300.0  # never longer: a pass has a time cap
WORKDAY_REFUS_MAX = 3  # 429s in a row, all tenants together: Workday closed for the process

WORKDAY_BUDGET = 100  # requests per scan pass (~14 min of pass 1a); the rotation does the rest
ROTATION = "_workday_rotation.json"

# A CLOUDFLARE CHALLENGE IS A REFUSAL, NOT A RATE LIMIT (ADR 0004). On 2026-12-16 every
# Workday host answered "429" with `cf-mitigated: challenge` and an HTML page: the
# anti-bot asks to prove a human is there. Read as a rate limit, it was waited out and
# asked again, 15 to 60 minutes at a time: 2 h of availability check for 1 offer out of
# 15, 9 min of collection for nothing, and 1,420 offers never checked. It now stops
# Workday for the process at once, is noted here, and nothing is asked of Workday
# before `collecte.attente_refus_jours` (collect_policy) days. Nothing is worked around.
REFUS = "_workday_refus.json"


def _refus_chemin() -> Any:
    from jobhunter import root as _racine

    return _racine.dans(_commun.HERE, REFUS)


def est_refus(r: Any) -> bool:
    """An anti-bot challenge, whatever its status code (Cloudflare marks it)."""
    entetes = getattr(r, "headers", None) or {}
    try:
        return str(entetes.get("cf-mitigated", "")).lower() == "challenge"
    except AttributeError:
        return False


def refus_recent(aujourd_hui: datetime.date | None = None) -> str | None:
    """The day of a refusal younger than the profile's wait, else None."""
    import json

    from jobhunter import collect_policy

    try:
        jour = json.loads(_refus_chemin().read_text(encoding="utf-8")).get("jour")
        depuis = datetime.date.fromisoformat(str(jour))
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    today = aujourd_hui or datetime.date.today()
    return str(jour) if 0 <= (today - depuis).days < collect_policy.attente_refus_jours() else None


def _noter_refus() -> None:
    from jobhunter.storage import atomic as _atomique

    try:
        _atomique.ecrire_json(
            _refus_chemin(),
            {"jour": datetime.date.today().isoformat(), "cause": "défi Cloudflare (cf-mitigated)"},
        )
    except OSError as e:
        _log.warning(f"  Workday : refus non enregistré ({e})")


class Rythme:
    """Minimum interval + shared pause + closing, for every Workday request.

    Thread-safe: `ats_liveness` and the company-site checks may call from threads.
    `budget` is None outside a scan pass (no request cap).
    """

    def __init__(self) -> None:
        """A fresh rhythm: no pause, no budget."""
        self._verrou = threading.Lock()
        self.reinitialiser()

    def reinitialiser(self, budget: int | None = None) -> None:
        """Start over (a new scan pass), with `budget` requests at most."""
        with self._verrou:
            self.prochain = 0.0  # time.monotonic() before which no request leaves
            self.refus_de_suite = 0
            self.ferme = False
            self.budget = budget
            self.envoyees = 0
            self.intervalle = WORKDAY_INTERVALLE
            self.refuse = False  # entry refused (anti-bot): closed, and never reopened
            self._refus_lu = False  # the refusal file is read at the first turn

    def tour(self) -> bool:
        """Wait for our turn. False: Workday is closed or the pass budget is spent."""
        with self._verrou:
            if not self._refus_lu:
                self._refus_lu = True
                jour = refus_recent()
                if jour:
                    self.ferme = self.refuse = True
                    INCIDENTS["workday"]["refus récent (défi anti-bot)"] += 1
                    _log.warning(
                        f"  ✋ Workday : entrée refusée le {jour} (défi anti-bot) — "
                        "aucune requête avant la fin de l'attente"
                    )
            if self.ferme or (self.budget is not None and self.envoyees >= self.budget):
                return False
            maintenant = time.monotonic()
            depart = max(maintenant, self.prochain)
            self.prochain = depart + self.intervalle
            self.envoyees += 1
        if depart > maintenant:
            time.sleep(depart - maintenant)
        return True

    def noter(self, r: Any) -> bool:
        """Record an answer. True if it was a 429 or a refusal (then nothing more is sent)."""
        if est_refus(r):
            with self._verrou:
                deja = self.refuse
                self.ferme = self.refuse = True
            if not deja:
                INCIDENTS["workday"]["défi anti-bot (cf-mitigated)"] += 1
                _log.warning(
                    "  ✋ Workday refuse l'entrée (défi anti-bot Cloudflare) — arrêt, "
                    "pas de nouvel essai avant la fin de l'attente"
                )
                _noter_refus()
            return True
        if getattr(r, "status_code", None) != 429:
            with self._verrou:
                self.refus_de_suite = 0
            return False
        entete = (getattr(r, "headers", None) or {}).get("Retry-After")
        pause = _reseau.retry_after(entete, WORKDAY_ATTENTE_429, WORKDAY_ATTENTE_MAX)
        with self._verrou:
            self.refus_de_suite += 1
            # Slower for the rest of the process: the host told us we went too fast.
            self.intervalle = min(self.intervalle * 2, WORKDAY_INTERVALLE_MAX)
            if self.refus_de_suite >= WORKDAY_REFUS_MAX:
                if not self.ferme:
                    _log.warning(
                        f"  ⏸ Workday : {self.refus_de_suite} refus 429 de suite, "
                        "plus de requête Workday pour ce passage"
                    )
                self.ferme = True
            else:
                self.prochain = max(self.prochain, time.monotonic() + pause)
        return True

    def rouvrir(self) -> None:
        """Open Workday again after a long pause, at the interval it slowed to.

        For a caller that waited a full rate-limit pause (the availability check):
        the refusals in a row are forgotten, the slower interval is kept, the budget
        is untouched. A 429 is waited out, never worked around (ADR 0004).
        """
        with self._verrou:
            if self.refuse:  # a refusal is not waited out: it stays closed
                return
            self.ferme = False
            self.refus_de_suite = 0
            self.prochain = max(self.prochain, time.monotonic())

    @property
    def epuise(self) -> bool:
        """No request will leave any more: closed, or budget spent."""
        return self.ferme or (self.budget is not None and self.envoyees >= self.budget)


RYTHME = Rythme()


def appel(faire: Callable[[], Any]) -> Any | None:
    """One Workday request at the shared rhythm; None when Workday is closed.

    For the callers outside this module (final site, liveness, discovery): they
    treat None like a network failure.
    """
    if not RYTHME.tour():
        return None
    r = faire()
    RYTHME.noter(r)
    return r


def _workday_detail(httpx: Any, base: str, tenant: str, site: str, chemin: str) -> dict[str, Any]:
    """An offer's posting: description, real date, country, working time.

    `{"limite": True}` on a second 429 in a row or when Workday is closed: the caller
    stops asking. GET first: the posting answered POST with 400 every time on
    2026-12-08 (Eiffage), which cost two requests per posting.
    """
    url = f"{base}/wday/cxs/{tenant}/{site}{chemin}"
    entetes = {**UA, "Accept": "application/json"}

    def demander() -> Any:
        return appel(lambda: _commun._get_borne(httpx, url, timeout=15, headers=entetes))

    try:
        r = demander()
        if r is not None and r.status_code == 429:
            INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
            r = demander()  # after the shared pause
        if r is not None and r.status_code not in (200, 429):
            r = appel(lambda: _commun._post_borne(httpx, url, timeout=15, headers=entetes))
        if r is None:
            return {"limite": True}
        if r.status_code == 429:
            INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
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


def lire_tenant(
    tenant: str, host: str, site: str, nom: str, connues: set[str] | None = None
) -> tuple[list[dict[str, Any]], bool]:
    """(offers that pass title_ok, read to the end?) for one Workday feed.

    A 429 is waited (by everybody, see `Rythme`) and the request made again; a
    second 429 in a row ends the tenant's pass. `connues`: normalised URLs already
    in the queue, whose posting is not asked again. Read to the end = every
    keyword searched, no refusal, budget not spent: the rotation moves on.
    """
    import httpx

    base = f"https://{tenant}.{host}.myworkdayjobs.com"
    vus, retenues = set(), []
    coupe = False
    connues = connues or set()

    def chercher(mot: str, page: int) -> Any:
        return appel(
            lambda: _commun._post_borne(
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
        )

    def page_de(mot: str, page: int) -> tuple[list[dict[str, Any]] | None, int]:
        """(postings, total). None: cut (refused twice, closed, budget); [] on an HTTP error."""
        nonlocal coupe
        r = chercher(mot, page)
        if r is not None and r.status_code == 429:
            INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
            r = chercher(mot, page)  # after the shared pause
            if r is not None and r.status_code == 429:
                INCIDENTS[f"workday:{tenant}"]["HTTP 429"] += 1
                r = None
        if r is None:  # refused twice, closed, or budget spent
            coupe = True
            return None, 0
        if r.status_code != 200:
            INCIDENTS[f"workday:{tenant}"][f"HTTP {r.status_code}"] += 1
            return [], 0
        corps = r.json() or {}
        return corps.get("jobPostings") or [], int(corps.get("total") or 0)

    def garder(postes: list[dict[str, Any]]) -> None:
        for j in postes:
            chemin = j.get("externalPath") or ""
            if not chemin or chemin in vus:
                continue
            vus.add(chemin)
            titre = (j.get("title") or "").strip()
            if titre and title_ok(titre):
                retenues.append((titre, chemin, j.get("locationsText") or ""))

    try:
        # First the whole catalogue's first page: its `total` says whether reading
        # everything costs less than searching keyword by keyword.
        postes, total = page_de("", 0)
        if postes:
            garder(postes)
            if total <= WORKDAY_TOUT_LIRE:
                page = 1
                while page * 20 < total and postes:
                    postes, _ = page_de("", page)
                    garder(postes or [])
                    page += 1
            else:
                for mot in _mots.mots("workday", WORKDAY_MOTS, len(WORKDAY_MOTS)):
                    for page in range(WORKDAY_PAGES):
                        postes, _ = page_de(mot, page)
                        garder(postes or [])
                        if not postes or len(postes) < 20:  # last page
                            break
                    if coupe:
                        break
    except Exception as e:  # noqa: BLE001
        INCIDENTS[f"workday:{tenant}"][type(e).__name__] += 1

    out = []
    a_detailler = (
        [] if coupe else [x for x in retenues if _norm_url(f"{base}/{site}{x[1]}") not in connues]
    )
    a_detailler = a_detailler[:WORKDAY_DETAILS]
    detaillees = set()
    for titre, chemin, lieu in a_detailler:
        d = _workday_detail(httpx, base, tenant, site, chemin)
        if d.get("limite"):
            coupe = True
            break
        # The COUNTRY is served in clear by the API. It is safer than guessing
        # from a city name, and en_france() can read "France".
        lieu_final = ", ".join(x for x in (d.get("location") or lieu, d.get("pays")) if x)
        out.append(
            _mk(
                titre,
                f"{base}/{site}{chemin}",
                nom,
                lieu_final,
                d.get("date", ""),
                f"workday:{tenant}",
                d.get("description", ""),
            )
        )
        detaillees.add(chemin)
    # Offers without a detailed posting get in anyway: the title and the link
    # are enough to make them exist, auto-enrichment will do the rest.
    for titre, chemin, lieu in retenues:
        if chemin not in detaillees:
            out.append(_mk(titre, f"{base}/{site}{chemin}", nom, lieu, "", f"workday:{tenant}"))
    return [o for o in out if o["titre"] and o["url"]], not coupe


def fetch_workday(tenant: str, host: str, site: str, nom: str) -> list[dict[str, Any]]:
    """The offers of a Workday feed that pass title_ok, descriptions included."""
    return lire_tenant(tenant, host, site, nom)[0]


def _ordre[T: tuple[str, ...]](flux: list[T], suivant: str | None) -> list[T]:
    """The feeds starting at `suivant` (the first one not read last time), then the others."""
    noms = [f[0] for f in flux]
    i = noms.index(suivant) if suivant in noms else 0
    return flux[i:] + flux[:i]


def _rotation() -> Any:
    from jobhunter import root as _racine

    return _racine.dans(_commun.HERE, ROTATION)


def _lire_rotation() -> str | None:
    import json

    try:
        suivant = json.loads(_rotation().read_text(encoding="utf-8")).get("suivant")
    except (OSError, ValueError, AttributeError):
        return None
    return suivant if isinstance(suivant, str) else None


def _ecrire_rotation(suivant: str | None) -> None:
    from jobhunter.storage import atomic as _atomique

    try:
        _atomique.ecrire_json(
            _rotation(),
            {"suivant": suivant, "date": datetime.datetime.now().isoformat(timespec="seconds")},
        )
    except OSError as e:
        _log.warning(f"  Workday : rotation non enregistrée ({e})")


def scan_workday() -> list[dict[str, Any]]:
    """The feeds ONE AT A TIME, within WORKDAY_BUDGET requests, from where the last pass stopped.

    The pass resumes at the first tenant not read (or read only in part) for lack of
    budget, or because Workday closed.

    In parallel (6 at a time, 2026-10-08 to 2026-12-08) the tenants were distinct
    sites but one Cloudflare front: 120 of 131 feeds ended in 429 and brought nothing.
    """
    from jobhunter.sources import feeds as _flux
    from jobhunter.storage import queue as queue_io

    suspendus = _flux.suspendus()
    flux = [f for f in _commun.WORKDAY_FLUX if _flux.cle("workday", f[0]) not in suspendus]
    if not flux:
        return []
    try:
        connues = {
            _norm_url(x.get("url"))
            for x in queue_io.charger(_commun.QUEUE, descriptions=False)
            if x.get("url")
        }
    except Exception:  # noqa: BLE001
        connues = set()

    RYTHME.reinitialiser(budget=WORKDAY_BUDGET)
    ordre = _ordre(flux, _lire_rotation())
    offres: list[dict[str, Any]] = []
    suivant: str | None = None
    lus = 0
    for tenant, host, site, nom in ordre:
        if RYTHME.epuise:
            suivant = tenant
            break
        avant = _flux.instantane(f"workday:{tenant}")
        got, complet = lire_tenant(tenant, host, site, nom, connues)
        _flux.noter(
            _flux.cle("workday", tenant), len(got), _flux.nouveaux(f"workday:{tenant}", avant)
        )
        _log.info(f"  ✓ workday:{tenant} → {len(got)} offres retenues")
        offres.extend(got)
        if complet:
            lus += 1
        elif RYTHME.epuise:
            suivant = tenant  # the budget ran out inside it: resumed first next time
            break
        # Cut by refusals but Workday still open: the next tenant gets its turn, this
        # one comes back at the next round.
    _ecrire_rotation(suivant)
    _log.info(
        f"  Workday : {lus}/{len(flux)} flux lus en entier, {RYTHME.envoyees} requêtes"
        + (f", reprise à {suivant}" if suivant else ", tour complet")
    )
    RYTHME.reinitialiser()
    return offres
