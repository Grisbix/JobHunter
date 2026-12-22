"""EURES: the official job portal of the European Union.

Part of jobhunter.sources (formerly Scripts/job_sources.py, phase 3.4).
"""

import re
import time
from typing import Any

from jobhunter import log as _journal
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources import keywords as _mots
from jobhunter.sources import seasonal as _saisonnier
from jobhunter.sources.common import INCIDENTS, UA, _mk, _strip_html, contrat_du_titre, title_ok
from jobhunter.sources.efc import _RX_EFC_ESG, _RX_EFC_SENIOR, _est_graduate

_log = _journal.journal(__name__)


# ═══════════════ 9. EURES — the OFFICIAL job portal of the European Union ═══
# WHY. 96 % of the foreign offers in the queue came from the LinkedIn
# "Worldwide" search alone, capped at 12 pages per keyword and drowned under the
# Indian and American volume. EURES aggregates the public employment services of the
# 30 EEA countries, description included, in JSON.
#
# WHAT IS ALLOWED (checked on 2026-09-24). europa.eu's robots.txt closes
# neither /eures/api/ nor /eures/portal/, and declares `crawl-delay: 10`, respected here.
# The API is the one the public portal calls itself, without authentication.
#
# TRAP: the search is BROAD. "ESG analyst" returns 255,000 results over one
# week: the keyword is searched in the description, and the "ESG" of
# German industrial purchasing come up. The BEST_MATCH ranking puts the good ones
# first; so we only read one page per keyword, and the title must pass
# eFC's profession filter (analyst, risk, ESG… and not senior).
EURES_URL = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"

EURES_FICHE = "https://europa.eu/eures/portal/jv-se/jv-details/{}?lang=en"

EURES_DELAI = 10  # europa.eu crawl-delay — do not lower

# A `mots_sources` equal to this list turns the strict ESG title filter on. Never
# searched by default.
EURES_MOTS = [
    "ESG analyst",
    "sustainable finance",
    "sustainability analyst",
    "climate risk analyst",
    "green bonds",
    "impact investing",
    "responsible investment",
    "graduate programme sustainability",
]

# EURES country codes -> English name, which zones.py recognises.
_EURES_PAYS = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "HR": "Croatia",
    "CY": "Cyprus",
    "CZ": "Czech Republic",
    "DK": "Denmark",
    "EE": "Estonia",
    "FI": "Finland",
    "FR": "France",
    "DE": "Germany",
    "GR": "Greece",
    "EL": "Greece",
    "HU": "Hungary",
    "IS": "Iceland",
    "IE": "Ireland",
    "IT": "Italy",
    "LV": "Latvia",
    "LI": "Liechtenstein",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "MT": "Malta",
    "NL": "Netherlands",
    "NO": "Norway",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SK": "Slovakia",
    "SI": "Slovenia",
    "ES": "Spain",
    "SE": "Sweden",
    "CH": "Switzerland",
}

# The French region of a posting, from its NUTS code (EURES `locationMap`, e.g.
# {"FR": ["FRY40"]}). Before 2026-12-08 only the country was kept: every French
# offer read « France », zone « inconnu », and an offer in La Réunion could not
# count as the priority zone of a profile there. NUTS 2021, by prefix: the
# longest one that matches wins (FRY4 before FRY).
_NUTS_FR = {
    "FR1": "Île-de-France",
    "FRB": "Centre-Val de Loire",
    "FRC": "Bourgogne-Franche-Comté",
    "FRD": "Normandie",
    "FRE": "Hauts-de-France",
    "FRF": "Grand Est",
    "FRG": "Pays de la Loire",
    "FRH": "Bretagne",
    "FRI": "Nouvelle-Aquitaine",
    "FRJ": "Occitanie",
    "FRK": "Auvergne-Rhône-Alpes",
    "FRL": "Provence-Alpes-Côte d'Azur",
    "FRM": "Corse",
    "FRY1": "Guadeloupe",
    "FRY2": "Martinique",
    "FRY3": "Guyane",
    "FRY4": "La Réunion",
    "FRY5": "Mayotte",
}

# Overseas department -> NUTS code. A search across France drowns them (255
# nursing offers in La Réunion, none in the first page of « infirmier »): a
# profile that targets one gets one more search per keyword, filtered on it.
# Pages read for a search filtered on an overseas department: 102 nursing offers
# in La Réunion over a week, 50 per page (2026-12-08). Few requests: one search per
# keyword and department, and it stops on the first short page.
EURES_PAGES_OUTRE_MER = 3

_NUTS_OUTRE_MER = {"971": "fry1", "972": "fry2", "973": "fry3", "974": "fry4", "976": "fry5"}

# Department -> NUTS 3 code (NUTS 2021, Eurostat GISCO, matched by name on 2026-12-08:
# 101 of 101). The search takes only NUTS 2 codes (« fri2 »: a NUTS 3 code returns
# nothing), its postings carry their NUTS 3 code (« FRI22 »): a chosen department is
# searched through its region, and only its own postings are kept. 3.92.
_NUTS_DEPARTEMENTS = {
    "01": "FRK21", "02": "FRE21", "03": "FRK11", "04": "FRL01", "05": "FRL02",
    "06": "FRL03", "07": "FRK22", "08": "FRF21", "09": "FRJ21", "10": "FRF22",
    "11": "FRJ11", "12": "FRJ22", "13": "FRL04", "14": "FRD11", "15": "FRK12",
    "16": "FRI31", "17": "FRI32", "18": "FRB01", "19": "FRI21", "21": "FRC11",
    "22": "FRH01", "23": "FRI22", "24": "FRI11", "25": "FRC21", "26": "FRK23",
    "27": "FRD21", "28": "FRB02", "29": "FRH02", "2A": "FRM01", "2B": "FRM02",
    "30": "FRJ12", "31": "FRJ23", "32": "FRJ24", "33": "FRI12", "34": "FRJ13",
    "35": "FRH03", "36": "FRB03", "37": "FRB04", "38": "FRK24", "39": "FRC22",
    "40": "FRI13", "41": "FRB05", "42": "FRK25", "43": "FRK13", "44": "FRG01",
    "45": "FRB06", "46": "FRJ25", "47": "FRI14", "48": "FRJ14", "49": "FRG02",
    "50": "FRD12", "51": "FRF23", "52": "FRF24", "53": "FRG03", "54": "FRF31",
    "55": "FRF32", "56": "FRH04", "57": "FRF33", "58": "FRC12", "59": "FRE11",
    "60": "FRE22", "61": "FRD13", "62": "FRE12", "63": "FRK14", "64": "FRI15",
    "65": "FRJ26", "66": "FRJ15", "67": "FRF11", "68": "FRF12", "69": "FRK26",
    "70": "FRC23", "71": "FRC13", "72": "FRG04", "73": "FRK27", "74": "FRK28",
    "75": "FR101", "76": "FRD22", "77": "FR102", "78": "FR103", "79": "FRI33",
    "80": "FRE23", "81": "FRJ27", "82": "FRJ28", "83": "FRL05", "84": "FRL06",
    "85": "FRG05", "86": "FRI34", "87": "FRI23", "88": "FRF34", "89": "FRC14",
    "90": "FRC24", "91": "FR104", "92": "FR105", "93": "FR106", "94": "FR107",
    "95": "FR108", "971": "FRY10", "972": "FRY20", "973": "FRY30", "974": "FRY40",
    "976": "FRY50",
}  # fmt: skip
_DEPARTEMENT_NUTS = {v: k for k, v in _NUTS_DEPARTEMENTS.items()}


def _lieu_eures(loc: Any) -> str:
    """The place of a posting: its French region when the NUTS code says it, else its country."""
    if not isinstance(loc, dict) or not loc:
        return ""
    pays, codes = next(iter(loc.items()))
    pays = str(pays).upper()
    nom = _EURES_PAYS.get(pays, pays)
    if pays == "FR":
        for code in codes if isinstance(codes, list) else []:
            c = str(code).upper()
            region = _NUTS_FR.get(c[:4]) or _NUTS_FR.get(c[:3])
            dep = _nom_departement(_DEPARTEMENT_NUTS.get(c[:5], ""))
            if region and dep and dep != region:
                return f"{dep}, {region}, {nom}"
            if region:
                return f"{region}, {nom}"
    return nom


def _nom_departement(code: str) -> str:
    """« Creuse » for « 23 », « » when unknown."""
    if not code:
        return ""
    from jobhunter.scoring import zones as _zones

    try:
        return next(
            (str(n) for c, n, *_ in _zones.geo_fr()["departements"] if str(c).upper() == code),
            "",
        )
    except Exception:  # noqa: BLE001 — the label falls back on the region
        avalee()
        return ""


def recherches_sur_place() -> list[tuple[str, frozenset[str] | None]]:
    """The regions to search for the departments the profile chose, with the codes to keep.

    Each region (NUTS 2) comes with the NUTS 3 codes of its chosen departments; None keeps
    the whole region (all its departments chosen, or an overseas region, one department).
    """
    from jobhunter.scoring import zones as _zones

    try:
        deps = _zones.departements_vises()
    except Exception:  # noqa: BLE001 — a missing profile never stops the source
        avalee()
        return []
    voulus: dict[str, set[str]] = {}
    for d in deps:
        n3 = _NUTS_DEPARTEMENTS.get(d)
        if n3:
            voulus.setdefault(n3[:4].lower(), set()).add(n3)
    sortie: list[tuple[str, frozenset[str] | None]] = []
    for n2, codes in voulus.items():
        region = {v for v in _NUTS_DEPARTEMENTS.values() if v[:4].lower() == n2}
        sortie.append((n2, None if codes >= region else frozenset(codes)))
    return sortie


def _du_lieu(j: Any, codes: frozenset[str] | None) -> bool:
    """Is the posting `j` in one of the NUTS 3 `codes`? Always, without codes."""
    if codes is None:
        return True
    loc = j.get("locationMap") or {}
    vus = loc.get("FR") if isinstance(loc, dict) else None
    return any(str(c).upper()[:5] in codes for c in vus or ())


def nuts_outre_mer() -> list[str]:
    """The NUTS codes of the overseas departments the profile targets."""
    from jobhunter.scoring import zones as _zones

    try:
        deps = _zones.departements_outre_mer()
    except Exception:  # noqa: BLE001 — a missing profile never stops the source
        avalee()
        return []
    return [_NUTS_OUTRE_MER[d] for d in deps if d in _NUTS_OUTRE_MER]


# In German, "ESG" is also safety glass (Einscheiben-
# Sicherheitsglas) : « Produktionsmitarbeiter ESG-Herstellung » remontait.
_RX_EURES_VERRE = re.compile(r"\bESG-?(?:fertigung|herstellung|glas)|einscheiben", re.I)

# Off-target professions that "sustainability" brings up at EURES — purchasing,
# engineering, sales, HSE, management — measured on 2026-09-24. fit_score rates them
# 9 or 10 (the word is enough to lift the ESG cap): so they must be
# set aside HERE, a filter on the fit would not catch them.
_RX_EURES_HORS = re.compile(
    r"procurement|einkauf|beschaffung|engineer|ingenieur|vertrieb|\bsales\b"
    r"|leiter|leitung|\blead\b|\bhse\b|\bqhse\b|athlete|bioeng|produktion"
    r"|circular economy",
    re.I,
)

# Employer hidden by the advertiser: we do not invent it.
_RX_EURES_ANONYME = re.compile(
    r"siehe beschreibung|confidential|non renseign|not specified|anonym|see description"
    r"|voir (?:la )?description|^\W*$",
    re.I,
)


def _eures_corps(
    mot: str, page: int, par_page: int, lieux: tuple[str, ...] = (), saisonnier: bool = False
) -> dict[str, Any]:
    return {
        "resultsPerPage": par_page,
        "page": page,
        "sortSearch": "BEST_MATCH",
        "keywords": [{"keyword": mot, "specificSearchCode": "EVERYWHERE"}] if mot else [],
        "publicationPeriod": "LAST_WEEK",
        "occupationUris": [],
        "skillUris": [],
        "requiredExperienceCodes": [],
        "positionScheduleCodes": [],
        "sectorCodes": [],
        "educationAndQualificationLevelCodes": [],
        "positionOfferingCodes": ["seasonal"] if saisonnier else [],
        "locationCodes": list(lieux),
        "euresFlagCodes": [],
        "otherBenefitsCodes": [],
        "requiredLanguages": [],
        "minNumberPost": None,
        "sessionId": "jobhunter",
    }


def _parle_de(titre: str, mots: list[str]) -> bool:
    """The title holds the first word of one of the searched phrases (« moniteur » de ski)."""
    t = titre.lower()
    return any(
        re.search(r"\b" + re.escape(m.split()[0].lower()) + r"\b", t) for m in mots if m.split()
    )


def _eures_offre(j: Any, _EX: Any, mots: list[str] | None = None) -> dict[str, Any] | None:
    """One EURES posting -> offer, or None if the title does not fit.

    Args:
        j: the posting.
        _EX: the contract types set aside.
        mots: the words searched, when they are the profile's: the title must then
            name one of them, instead of ESG or sustainability.
    """
    titre = __import__("html").unescape(str(j.get("title") or "")).strip()
    # STRICT FILTER, measured on 2026-09-24. With eFC's profession filter alone,
    # 55 of the 61 offers kept were generic German "Data Analyst" or "Business
    # Analyst" jobs, rated 1 or 2: the keyword is searched
    # in the DESCRIPTION. So we require the TITLE to talk about ESG or
    # sustainability, or to be a graduate programme.
    if not titre or not title_ok(titre):
        return None
    if mots is not None:  # []: any job, a profile whose only keyword is « saisonnier »
        if mots and not _parle_de(titre, mots):
            return None
    elif (
        # Off-target and senior titles too: until 2026-12-22 they were set aside for every
        # profile, and an engineer, a salesperson or a manager got nothing from EURES.
        not (_RX_EFC_ESG.search(titre) or _est_graduate(titre))
        or _RX_EURES_VERRE.search(titre)
        or _RX_EURES_HORS.search(titre)
        or _RX_EFC_SENIOR.search(titre)
    ):
        return None
    # EURES says it in a field of its own; most seasonal titles do not.
    contrat = _saisonnier.CONTRAT if j.get("positionOfferingCode") == "seasonal" else ""
    if (contrat_du_titre(titre) or contrat) in _EX:
        return None
    lieu = _lieu_eures(j.get("locationMap") or {})
    soc = str((j.get("employer") or {}).get("name") or "").strip()
    if _RX_EURES_ANONYME.search(soc):
        soc = "Employeur non précisé (EURES)"
    date = ""
    try:
        date = time.strftime("%Y-%m-%d", time.gmtime(int(j.get("creationDate")) / 1000))
    except Exception:  # noqa: BLE001
        avalee()
    o = _mk(
        titre,
        EURES_FICHE.format(j.get("id")),
        soc,
        lieu,
        date,
        "eures",
        _strip_html(str(j.get("description") or "")),
    )
    if contrat and not contrat_du_titre(titre):
        o["contrat"] = contrat
    return o


def scan_eures(
    pages: int = 1, par_page: int = 50, mots: list[str] | None = None
) -> list[dict[str, Any]]:
    """EURES offers of the last week, one page per keyword by default."""
    import httpx

    _EX = _commun.contrats_exclus()
    offers: list[dict[str, Any]] = []
    vus: set[Any] = set()
    n_req = 0
    with httpx.Client(follow_redirects=True) as client:
        cherches = mots or _mots.mots("eures", len(EURES_MOTS))
        # The strict ESG title filter goes with the ESG list tuned for it (`mots_sources`).
        du_profil = [m.lower() for m in cherches] != [m.lower() for m in EURES_MOTS]
        # The chosen departments, each through its region (since 3.92; overseas only
        # before): the search across Europe reads 50 postings, a small department is
        # never in them (Creuse: 0, its region search 47 of 170 nursing offers).
        sur_place = recherches_sur_place()
        ou_chercher: list[tuple[tuple[str, ...], frozenset[str] | None]] = [((), None)]
        ou_chercher += [((n,), codes) for n, codes in sur_place]
        # Seasonal work has its own filter, on the job alone: « serveur saisonnier » as
        # words found 1 seasonal posting in 50 (see `seasonal`). It replaces the keywords
        # that name the season, and adds to the others.
        saison = _saisonnier.mots() if mots is None and _saisonnier.actif() else []
        if saison:
            cherches = [m for m in cherches if not _saisonnier.est_saisonnier(m)]
        recherches = [(m, *ou, False) for ou in ou_chercher for m in cherches]
        recherches += [(m, *ou, True) for ou in ou_chercher for m in saison]
        for mot, lieux, codes, de_saison in recherches:
            for page in range(1, (max(pages, EURES_PAGES_OUTRE_MER) if lieux else pages) + 1):
                if n_req:
                    time.sleep(EURES_DELAI)  # crawl-delay: 10
                n_req += 1
                try:
                    r = _commun._post_borne(
                        client,
                        EURES_URL,
                        json=_eures_corps(mot, page, par_page, lieux, de_saison),
                        headers={
                            **UA,
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                        },
                        timeout=40,
                    )
                except Exception as e:  # noqa: BLE001
                    INCIDENTS["eures"][type(e).__name__] += 1
                    break
                if r.status_code != 200:
                    INCIDENTS["eures"][f"HTTP {r.status_code}"] += 1
                    if r.status_code in (401, 403, 429, 999):
                        # A refusal or a quota: the next keywords would get the same
                        # answer, asked again every 10 s (audit 2026-10-29).
                        _log.info(f"  ~ EURES : HTTP {r.status_code}, source arrêtée")
                        return offers
                    break
                try:
                    jvs = (r.json() or {}).get("jvs") or []
                except ValueError:
                    INCIDENTS["eures"]["réponse illisible"] += 1
                    break
                garde = 0
                for j in jvs:
                    if not j.get("id") or j.get("id") in vus or not _du_lieu(j, codes):
                        continue
                    vus.add(j.get("id"))
                    filtre = [m for m in saison if m] if de_saison else cherches
                    o = _eures_offre(j, _EX, filtre if du_profil or de_saison else None)
                    if o:
                        offers.append(o)
                        garde += 1
                ou = f" ({lieux[0].upper()})" if lieux else ""
                ou += " saisonniers" if de_saison else ""
                _log.info(
                    f"    « {mot or 'tous métiers'} »{ou} p{page} : {len(jvs)} lues, {garde} retenues"
                )
                if len(jvs) < par_page:
                    break
    _log.info(f"  ✓ EURES → {len(offers)} offres (avec description)")
    return offers
