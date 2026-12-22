"""HelloWork: the job-category pages, then the offer pages. Outside `--all`.

Part of jobhunter.sources. Tried on 2026-10-24 at the owner's request (AGENTS.md,
"Sites to try"): HelloWork's terms (art. 8.2) forbid automated extraction, a risk
the owner accepts for personal use. What robots.txt allows is all that is read:

- `/fr-fr/emploi/index-categorie.html`, then `index-domaine_<x>.html`: the list of
  HelloWork's job names ("analyste-isr", "analyste-financier"…), kept in
  `_hellowork_metiers.json` and read again every 30 days (about 65 pages).
- `/fr-fr/emploi/metier_<job>.html`: the category pages of the jobs whose name passes
  the profile's title filter, plus the profile keywords that are job names; their
  first 20 offers each. Pagination and search take a `?`, which robots.txt
  disallows: not used. Two other allowed pages give OTHER offers of the same job:
  - `metier_<job>-ville_<city>-<zip>.html`, linked from the job page, for the cities
    in the profile's priority zones;
  - `/fr-fr/stage/` and `/fr-fr/alternance/metier_<job>.html`, unless the profile
    excludes internships or work-study (`contrats_exclus`).
- `/fr-fr/emplois/<id>.html`: the offer, with a JobPosting ld+json block.

The declared sitemap (`/fr-fr/horizon.xml`) answers 403 behind Cloudflare: not used.

The card's title is filtered first (profile title filter), then at most `limite`
new offers are opened, one at a time, with a pause. A refusal (403, 429, a Cloudflare
page) stops the pass and is counted in INCIDENTS; no workaround is tried.
"""

import datetime
import html
import json
import re
import time
import unicodedata
from typing import Any

from jobhunter import log as _journal
from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources.common import (
    INCIDENTS,
    _mk,
    _norm_url,
    _strip_html,
    contrat_du_titre,
    en_france,
    title_ok,
)
from jobhunter.sources.efc import _efc_lieu

_log = _journal.journal(__name__)

BASE = "https://www.hellowork.com"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
HELLOWORK_PAUSE = 2.0  # seconds between two pages
HELLOWORK_METIERS = 15  # jobs whose pages are read per pass at most
HELLOWORK_PAGES = 40  # listing pages read per pass at most (job, city, contract)
# A profile in an overseas department: its city pages are followed page after page
# (?p=2…) while they bring offers not seen in this pass, within their own budget,
# and their offers are read within their own budget too. The island's market is
# small: page 1 of two cities left out most of it (vendeur, 2026-12-08: 198
# offers on 10 pages in La Réunion, 52 collected). Since 3.92 the budget covers every
# department the profile chose (pages_sur_place), the names stay for compatibility.
HELLOWORK_PAGES_OUTRE_MER = 30
HELLOWORK_FICHES_OUTRE_MER = 60
METIERS_JOURS = 30  # age of the job-name list before it is read again
METIERS_FICHIER = "_hellowork_metiers.json"

# The offer card of a category page: link, then "Title - Company" in its title attribute.
_RX_CARTE = re.compile(r'href="(/fr-fr/emplois/\d+\.html)"\s+title="([^"]*)"')
# The page writes the type as `application/ld&#x2B;json`: the "+" is HTML-escaped.
_RX_LDJSON = re.compile(
    r'<script[^>]*type="application/ld(?:\+|&#x2B;|&#43;)json"[^>]*>(.*?)</script>', re.S
)
_RX_SLUG = re.compile(r"[^a-z0-9]+")
_RX_DOMAINE = re.compile(r'href="/fr-fr/emploi/(index-domaine_[\w-]+\.html)"')
_RX_METIER = re.compile(r'href="/fr-fr/emploi/metier_([\w-]+)\.html"')
# A city page of a job: metier_<job>-ville_<city>-<zip>.html.
_RX_VILLE = re.compile(r'href="/fr-fr/emploi/(metier_[\w-]+?-ville_([a-z-]+)-(\d{5})\.html)"')


class Refus(Exception):
    """HelloWork refused a page: the pass stops."""


def slug_metier(mot: str) -> str:
    """The job slug of HelloWork's category pages: "Analyste ESG" -> "analyste-esg"."""
    t = unicodedata.normalize("NFKD", mot.lower()).encode("ascii", "ignore").decode()
    return _RX_SLUG.sub("-", t).strip("-")


def cartes(texte: str) -> list[tuple[str, str]]:
    """(offer URL, card title) of a category page, without duplicates."""
    vues: set[str] = set()
    sortie = []
    for chemin, titre in _RX_CARTE.findall(texte):
        url = BASE + chemin
        if url in vues:
            continue
        vues.add(url)
        # "Title - Company": the company is after the last " - ".
        sortie.append((url, html.unescape(titre).rsplit(" - ", 1)[0].strip()))
    return sortie


def fiche(texte: str) -> dict[str, Any] | None:
    """The JobPosting of an offer page, or None."""
    for bloc in _RX_LDJSON.findall(texte):
        try:
            o = json.loads(bloc)
        except ValueError:
            continue
        for x in o if isinstance(o, list) else [o]:
            if isinstance(x, dict) and x.get("@type") == "JobPosting":
                return x
    return None


def metiers_de_page(texte: str) -> list[str]:
    """The job names linked from an index page, in order, without duplicates."""
    return [m for m in dict.fromkeys(_RX_METIER.findall(texte)) if "-ville_" not in m]


def pages_villes(texte: str, metier: str) -> list[str]:
    """City pages of `metier` linked from its page, for the profile's priority zones."""
    from jobhunter.scoring import zones as _zones

    sortie = []
    for page, ville, cp in _RX_VILLE.findall(texte):
        if not page.startswith(f"metier_{metier}-ville_"):
            continue
        if _zones.zone_lieu(f"{ville.replace('-', ' ')} {cp}") == _zones.PRIORITAIRE:
            sortie.append(f"{BASE}/fr-fr/emploi/{page}")
    return list(dict.fromkeys(sortie))


# The job's page links only to large cities of mainland France: an overseas
# department is never reached that way (0 offer in La Réunion for four test
# profiles there, 2026-12-08). These city pages exist for every job and serve
# offers of the whole department (checked 2026-12-08; Saint-Paul 97460 is a 404).
VILLES_OUTRE_MER = {
    "971": ("pointe-a-pitre-97110", "baie-mahault-97122"),
    "972": ("fort-de-france-97200", "le-lamentin-97232"),
    "973": ("cayenne-97300", "kourou-97310"),
    "974": ("saint-denis-97400", "saint-pierre-97410"),
    "976": ("mamoudzou-97600",),
}


def pages_outre_mer(metier: str) -> list[str]:
    """City pages of `metier` in the overseas departments the profile targets."""
    from jobhunter.scoring import zones as _zones

    try:
        deps = _zones.departements_outre_mer()
    except Exception:  # noqa: BLE001 — a missing profile never stops the source
        avalee()
        return []
    return [
        f"{BASE}/fr-fr/emploi/metier_{metier}-ville_{v}.html"
        for d in deps
        for v in VILLES_OUTRE_MER.get(d, ())
    ]


# Corsica's department pages are empty (2A and 2B, 2026-12-08), its city pages are not:
# 20 nursing offers in Ajaccio, 20 in Bastia (20200 is a 404, 20600 is the page).
VILLES_CORSE = {"2A": ("ajaccio-20000",), "2B": ("bastia-20600",)}


def _slug_lieu(nom: str) -> str:
    """« Côte-d'Or » → « cote-d-or », as HelloWork writes a department in its URLs."""
    s = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def pages_sur_place(metier: str) -> list[str]:
    """Local pages of `metier` for every department the profile chose.

    The department's own page on the mainland (all 101 answer, checked 2026-12-08),
    city pages in Corsica and overseas, where the department pages are empty or absent.
    A national page shows 20 offers of tens of thousands: a small department is never in
    it (Creuse, Lozère: 0 on the page, 13 to 25 on their own).
    """
    from jobhunter.scoring import zones as _zones

    try:
        deps = _zones.departements_vises()
        noms = {str(c).upper(): str(n) for c, n, *_ in _zones.geo_fr()["departements"]}
    except Exception:  # noqa: BLE001 — a missing profile never stops the source
        avalee()
        return []
    pages: list[str] = []
    for d in deps:
        villes = VILLES_OUTRE_MER.get(d) or VILLES_CORSE.get(d)
        if villes:
            pages += [f"{BASE}/fr-fr/emploi/metier_{metier}-ville_{v}.html" for v in villes]
        elif d in noms:
            slug = f"{_slug_lieu(noms[d])}-{d.lower()}"
            pages.append(f"{BASE}/fr-fr/emploi/metier_{metier}-departement_{slug}.html")
    return pages


def pages_contrats(metier: str, exclus: set[str]) -> list[str]:
    """The internship and work-study pages of `metier`, unless the profile excludes them."""
    return [
        f"{BASE}/fr-fr/{chemin}/metier_{metier}.html"
        for chemin, contrat in (("stage", "Stage"), ("alternance", "Alternance"))
        if contrat not in exclus
    ]


def _metiers(client: Any) -> list[str]:
    """HelloWork's job names: from the local list, read again when it is 30 days old."""
    chemin = _racine.dans(_commun.HERE, METIERS_FICHIER)
    limite = (datetime.date.today() - datetime.timedelta(days=METIERS_JOURS)).isoformat()
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"))
        if str(d.get("le", "")) >= limite and d.get("metiers"):
            return list(d["metiers"])
    except (OSError, ValueError, AttributeError):
        pass
    r = _lire(client, f"{BASE}/fr-fr/emploi/index-categorie.html")
    metiers = metiers_de_page(r.text) if r is not None else []
    for page in dict.fromkeys(_RX_DOMAINE.findall(r.text if r is not None else "")):
        time.sleep(HELLOWORK_PAUSE)
        rp = _lire(client, f"{BASE}/fr-fr/emploi/{page}")
        if rp is not None:
            metiers += metiers_de_page(rp.text)
    metiers = list(dict.fromkeys(metiers))
    if metiers:
        try:
            chemin.write_text(
                json.dumps({"le": datetime.date.today().isoformat(), "metiers": metiers}),
                encoding="utf-8",
            )
        except OSError:
            pass
    return metiers


def choisir_metiers(metiers: list[str], mots: list[str]) -> list[str]:
    """The job names to read, the closest to the profile's keywords first.

    Each keyword word (3 letters or more) weighs 1 / the number of keywords that use it:
    "isr" or "carbone" (one keyword) outweighs "analyste" (twenty). A job name scores the
    weights of the words it shares; the keywords that are job names come first, then the
    names that pass the title filter, best score first. Without it the 15 pages read were
    whatever the title filter let through first (measured: accounting assistants, then
    "analyste-isr" in 69th place, for a sustainable-finance profile).
    """
    connus = set(metiers)
    exacts = [m for m in (slug_metier(x) for x in mots) if m in connus]
    usages: dict[str, int] = {}
    for x in mots:
        for j in set(slug_metier(x).split("-")):
            if len(j) >= 3:
                usages[j] = usages.get(j, 0) + 1

    def proximite(m: str) -> float:
        return sum(1 / usages[j] for j in set(m.split("-")) if j in usages)

    autres = [m for m in metiers if proximite(m) and title_ok(m.replace("-", " "))]
    autres.sort(key=proximite, reverse=True)  # stable: HelloWork's order among equals
    return list(dict.fromkeys(exacts + autres))


def _lire(client: Any, url: str) -> Any:
    """The page, None when it does not exist; raises Refus on a refusal of entry."""
    r = _commun._get_borne(client, url, headers=UA, timeout=30)
    if r.status_code in (404, 410):
        return None
    if r.status_code != 200 or "cf-error-details" in r.text[:20000]:
        INCIDENTS.noter("hellowork", f"HTTP {r.status_code}")
        raise Refus(r.status_code)
    return r


def scan_hellowork(limite: int = 30) -> list[dict[str, Any]]:
    """HelloWork offers of the profile's keywords that pass its filters, description included."""
    import httpx

    _EX = _commun.contrats_exclus()
    offers: list[dict[str, Any]] = []
    from jobhunter.storage import queue as queue_io

    connues = {
        _norm_url(x.get("url"))
        for x in queue_io.charger(_commun.QUEUE, descriptions=False)
        if x.get("url")
    }
    cibles: dict[str, str] = {}
    with httpx.Client(follow_redirects=True) as client:
        try:
            metiers = choisir_metiers(_metiers(client), list(_commun.KEYWORDS))
            _log.info(f"  HelloWork : {len(metiers)} métier(s) au filtre du titre")
            lues = 0

            devant: set[str] = set()  # offers of a priority overseas page: read first
            cartes_vues: set[str] = set()  # every card of this pass, kept or not

            def lire_liste(url: str, prioritaire: bool = False) -> Any:
                nonlocal lues
                lues += 1
                r = _lire(client, url)
                time.sleep(HELLOWORK_PAUSE)
                if r is None:
                    return None  # no such page for this job
                for offre, titre in cartes(r.text):
                    cartes_vues.add(offre)
                    if (
                        title_ok(titre)
                        and contrat_du_titre(titre) not in _EX
                        and _norm_url(offre) not in connues
                    ):
                        cibles.setdefault(offre, titre)
                        if prioritaire:
                            devant.add(offre)
                return r

            # Each job's own page first, so that every job is seen once before the
            # page budget goes to the city and contract pages.
            suites: list[str] = []
            sur_place: list[str] = []
            for m in metiers[:HELLOWORK_METIERS]:
                if lues >= HELLOWORK_PAGES:
                    break
                r = lire_liste(f"{BASE}/fr-fr/emploi/metier_{m}.html")
                if r is not None:
                    sur_place += pages_sur_place(m)
                    suites += pages_villes(r.text, m) + pages_contrats(m, _EX)
            # The pages of the chosen departments first, in turns: page 1 of each, then
            # page 2 of those that brought new cards, and so on, so that one large
            # department does not take the whole budget. Then the national city and
            # contract pages.
            lues_om = 0
            en_cours = list(dict.fromkeys(sur_place))
            page = 1
            while en_cours and lues_om < HELLOWORK_PAGES_OUTRE_MER:
                suivants = []
                for url in en_cours:
                    if lues_om >= HELLOWORK_PAGES_OUTRE_MER:
                        break
                    avant = len(cartes_vues)
                    lues_om += 1
                    r = lire_liste(url + (f"?p={page}" if page > 1 else ""), True)
                    if r is not None and len(cartes_vues) > avant:
                        suivants.append(url)
                en_cours, page = suivants, page + 1
            for url in suites:
                if lues >= HELLOWORK_PAGES + lues_om:
                    break
                lire_liste(url)
            ordre = [u for u in cibles if u in devant][:HELLOWORK_FICHES_OUTRE_MER] + [
                u for u in cibles if u not in devant
            ][:limite]
            _log.info(
                f"  HelloWork : {len(cibles)} offres nouvelles au filtre du titre "
                f"— {len(ordre)} lue(s) cette passe"
            )
            for url in ordre:
                r = _lire(client, url)
                time.sleep(HELLOWORK_PAUSE)
                jp = fiche(r.text) if r is not None else None
                if not jp:
                    continue
                titre = html.unescape(str(jp.get("title") or "")).strip()
                lieu = _efc_lieu(jp)
                if not titre or not title_ok(titre) or contrat_du_titre(titre) in _EX:
                    continue
                if not en_france(lieu):
                    continue
                soc = (jp.get("hiringOrganization") or {}).get("name") or "HelloWork"
                d = _strip_html(str(jp.get("description") or ""))
                quand = str(jp.get("datePosted") or "")[:10]
                offers.append(_mk(titre, url, str(soc), lieu, quand, "hellowork", d))
        except Refus as e:
            _log.info(f"  ~ HelloWork : refus (HTTP {e}) — arrêt de la passe, sans contournement")
        except Exception as e:  # noqa: BLE001
            INCIDENTS.noter("hellowork", type(e).__name__)
            _log.info(f"  ~ HelloWork : {type(e).__name__} — arrêt de la passe")
    _log.info(f"  ✓ HelloWork → {len(offers)} offres (avec description)")
    return offers
