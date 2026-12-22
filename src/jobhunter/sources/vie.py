"""V.I.E / V.I.A : Business France (civiweb).

Partie de jobhunter.sources (ancien Scripts/job_sources.py, phase 3.4).
"""

import re
import time
from typing import Any

from jobhunter import log as _journal
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources.common import INCIDENTS, UA, _mk, title_ok

_log = _journal.journal(__name__)


# ═══════════════ 4. V.I.E / V.I.A — Business France (civiweb) ═══════════════
# The mon-vie-via site is a Nuxt SPA: the raw HTML is an empty shell, but
# its public config (window.__NUXT__.config) delivers the endpoint and an API key
# shipped to EVERY visitor. It only gives access to the PUBLIC offers, the same ones
# the page displays without an account — no login, no personal data.
# Expected header: x-api-key (Authorization and apikey return 401).
# The API's address is in the same config (OFFRE_API_ENDPOINT) and is read there:
# Business France moved it in December 2026 — the old host
# (civiweb-api-prd.azurewebsites.net) answered 403 « Web App - Unavailable » and the
# source brought 0 offers for weeks, logged as « nothing to take ».
VIE_API = "https://api-mon-vie-via.businessfrance.fr/api/Offers/search"

VIE_SITE = "https://mon-vie-via.businessfrance.fr/offres/recherche"

VIE_BASE = "https://mon-vie-via.businessfrance.fr"

_VIE_KEY_FALLBACK = "l+KwpoLPiXlsjxNT/NQ2iOFz8+iuygxAODs9FeAEWYM="


def _vie_conf() -> tuple[str, str]:
    r"""(key, search URL), read live in the site's public config.

    The fallbacks avoid breaking everything if the page changes, but frozen values end
    up stale: the key may rotate, the host did move (2026-12).

    Traps checked:
      - the values are escaped in the HTML (`\\u002F` for `/`) → to be decoded, else 401;
      - "API_KEY" also matches GMAPS_API_KEY (Google Maps key) → anchor the name.
    """
    import httpx

    cle, api = _VIE_KEY_FALLBACK, VIE_API
    try:
        r = _commun._get_borne(httpx, VIE_SITE, timeout=15, headers=UA, follow_redirects=True)
        m = re.search(r'(?:^|[^_A-Z])API_KEY\s*:\s*"([^"]{20,})"', r.text)
        if m:
            k = m.group(1).encode().decode("unicode_escape")
            if k.endswith("="):  # the civiweb key is base64
                cle = k
        m = re.search(r'OFFRE_API_ENDPOINT\s*:\s*"([^"]+)"', r.text)
        if m:
            base = m.group(1).encode().decode("unicode_escape").rstrip("/")
            if base.startswith("https://"):
                api = f"{base}/search"
    except Exception:  # noqa: BLE001
        avalee()
    return cle, api


def _vie_key() -> str:
    """The key alone (see _vie_conf)."""
    return _vie_conf()[0]


def fetch_vie(limit: int = 1000) -> list[dict[str, Any]]:
    """V.I.E/V.I.A offers.

    Interest for a junior profile: 12-24 month contract, net allowance, and many
    finance/ESG jobs in a subsidiary abroad.
    """
    import httpx

    key, api = _vie_conf()
    H = {**UA, "Content-Type": "application/json", "Accept": "application/json", "x-api-key": key}
    out: list[dict[str, Any]] = []
    skip = 0
    while len(out) < limit:
        try:
            r = _commun._post_borne(
                httpx, api, json={"limit": 100, "skip": skip}, timeout=30, headers=H
            )
            if r.status_code != 200:
                # A refusal, not an empty day: counted, so the scan says so.
                INCIDENTS["vie"][f"HTTP {r.status_code}"] += 1
                _log.info(f"  ✗ VIE http {r.status_code} (clé ou adresse changée ?)")
                break
            d = r.json()
        except Exception as e:  # noqa: BLE001
            INCIDENTS["vie"][type(e).__name__] += 1
            _log.info(f"  ✗ VIE {type(e).__name__}")
            break
        res = d.get("result") or []
        if not res:
            break
        for x in res:
            titre = str(x.get("missionTitle") or "").strip()
            if not title_ok(titre) or not x.get("id"):
                continue  # without an id, the link was « …/offres/None »
            pays = str(x.get("countryName") or "")
            ville = str(x.get("cityName") or "")
            try:
                ind = int(float(x.get("indemnite") or 0))
            except (TypeError, ValueError):
                ind = 0  # « selon profil »: one odd offer never stops the source
            dur = x.get("missionDuration") or ""
            desc = "\n".join(
                filter(
                    None,
                    [
                        str(x.get("missionDescription") or ""),
                        "PROFIL : " + str(x.get("missionProfile") or ""),
                        f"[{x.get('missionType') or 'VIE'} · {dur} mois · indemnité {ind} EUR/mois]",
                    ],
                )
            )
            # DEEP link to the offer. `{VIE_SITE}?id=<id>` led to the generic
            # SEARCH page: the Apply button did not open the offer.
            # The site itself points to /offres/<id> (checked: the page does render
            # the offer and its POSTULER button).
            out.append(
                _mk(
                    titre,
                    f"{VIE_BASE}/offres/{x.get('id')}",
                    str(x.get("organizationName") or "").strip() or "VIE",
                    f"{ville} ({pays})".strip(),
                    str(x.get("startBroadcastDate") or "")[:10],
                    f"vie:{x.get('reference') or x.get('id')}",
                    desc,
                )
            )
        skip += 100
        if skip >= (d.get("count") or 0):
            break
        time.sleep(0.3)
    return out


def ids_ouverts() -> set[str] | None:
    """The id of every V.I.E/V.I.A online now, whatever its profession.

    The list is the only proof that an offer closed: its page answers 200 with the same
    shell either way, and 177 of the 322 V.I.E of a real queue were gone unnoticed
    (2026-12-22).

    Returns:
        The ids; None unless the WHOLE list was read (a partial one would close
        offers that are open).
    """
    import httpx

    key, api = _vie_conf()
    h = {**UA, "Content-Type": "application/json", "Accept": "application/json", "x-api-key": key}
    ids: set[str] = set()
    skip = 0
    while True:
        try:
            r = _commun._post_borne(
                httpx, api, json={"limit": 100, "skip": skip}, timeout=30, headers=h
            )
            if r.status_code != 200:
                _log.info(f"  ✗ VIE http {r.status_code} : liste des offres ouvertes non lue")
                return None
            d = r.json()
            total = int(d.get("count") or 0)
            ids |= {str(x["id"]) for x in d.get("result") or [] if x.get("id")}
        except Exception as e:  # noqa: BLE001
            _log.info(f"  ✗ VIE {type(e).__name__} : liste des offres ouvertes non lue")
            return None
        skip += 100
        if skip >= total:
            # An offer published or withdrawn between two pages shifts the list by one or two.
            return ids if total and len(ids) >= total - 2 else None
        time.sleep(0.3)


def scan_vie() -> list[dict[str, Any]]:
    """Collects Business France's V.I.E and V.I.A, filtered by profession.

    Returns:
        The offers.
    """
    o = fetch_vie()
    _log.info(f"  ✓ V.I.E/V.I.A Business France → {len(o)} offres (après filtre métier)")
    return o
