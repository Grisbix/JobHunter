"""The collection's command line (python Scripts/job_sources.py ...).

Part of jobhunter.sources (formerly Scripts/job_sources.py, phase 3.4).
"""

import argparse
import importlib
import json
import sys
from collections.abc import Sequence
from typing import Any

from jobhunter import lazy as _paresseux
from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources import countries as _pays
from jobhunter.sources import source_yield as _rendement
from jobhunter.sources.aggregators import scan_adzuna, scan_jooble, scan_usajobs
from jobhunter.sources.apec import scan_apec
from jobhunter.sources.arbeitsagentur import scan_arbeitsagentur
from jobhunter.sources.ats import scan_ats
from jobhunter.sources.common import FRESH, INCIDENTS, _load_cfg, incidents_resume
from jobhunter.sources.company_sites import scan_company_sites
from jobhunter.sources.efc import EFC_SITES, scan_efc
from jobhunter.sources.eures import scan_eures
from jobhunter.sources.fir import scan_fir
from jobhunter.sources.francetravail import scan_france_travail
from jobhunter.sources.freehire import scan_freehire
from jobhunter.sources.glassdoor import scan_glassdoor
from jobhunter.sources.hellowork import scan_hellowork
from jobhunter.sources.indeed import scan_indeed
from jobhunter.sources.linkedin import scan_linkedin
from jobhunter.sources.makesense import scan_makesense
from jobhunter.sources.merge import merge_into_queue
from jobhunter.sources.talent import scan_talent
from jobhunter.sources.vie import scan_vie
from jobhunter.sources.workday import scan_workday
from jobhunter.sources.wtj import scan_wtj
from jobhunter.text import cle as _norm

_ici = sys.modules[__name__]
# Values taken from the profile: computed on first read, not at import
# (jobhunter.lazy). In this module, they are read through `_ici.NAME`.
_PARESSEUX: _paresseux.Fabriques = {}


def __getattr__(nom: str) -> Any:
    return _paresseux.lire(_ici, _PARESSEUX, nom)


# Typical titles of the finance-only sites (eFC, FIR).
_TITRES_FINANCE = (
    "Analyste financier",
    "Analyste ESG",
    "Financial analyst",
    "Contrôleur de gestion",
    "Gérant de portefeuille",
    "Risk analyst",
    "Analyste crédit",
)


def _vise_finance() -> bool:
    """Does the profile's title filter keep any finance title?"""
    return any(_commun.title_ok(t) for t in _TITRES_FINANCE)


def _vise_esg() -> bool:
    """Do the profile's core title words (scoring.intitules_coeur) cover ESG?"""
    from jobhunter import profile as _P

    rx = _P.motif(_P.get("scoring.intitules_coeur"))
    return bool(rx and rx.search("ESG analyst"))


_PARESSEUX["INDEED_LIEUX"] = lambda: (
    importlib.import_module("jobhunter.sources.indeed").INDEED_LIEUX
)


def main(argv: Sequence[str] | None = None) -> int:
    """The collection's command line: chosen sources, deduplication, merge.

    Returns:
        0, 3 if the queue is locked by another program, 4 if Indeed was throttled.
    """
    _load_cfg()  # sources edited from the app
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--ats", action="store_true")
    ap.add_argument(
        "--workday",
        action="store_true",
        help="flux Workday publics (Eiffage, Ardian, Lombard Odier)",
    )
    ap.add_argument("--linkedin", action="store_true")
    ap.add_argument("--wtj", action="store_true")
    ap.add_argument(
        "--hellowork",
        action="store_true",
        help="HelloWork : pages métier puis offres (30 lues par passe) ; hors --all",
    )
    ap.add_argument(
        "--makesense",
        action="store_true",
        help="Jobs that make sense : sitemap public, offres à impact (30 lues par passe)",
    )
    ap.add_argument("--vie", action="store_true")
    ap.add_argument("--fir", action="store_true")
    ap.add_argument("--talent", action="store_true")
    ap.add_argument(
        "--indeed",
        action="store_true",
        help="Indeed : page 1 des resultats (15 offres par requete)",
    )
    ap.add_argument(
        "--indeed-lieux",
        default=",".join(_ici.INDEED_LIEUX),
        help="villes Indeed, separees par des virgules",
    )
    ap.add_argument(
        "--glassdoor",
        action="store_true",
        help="Glassdoor : page 1 de la recherche (30 offres par mot-cle) ; hors --all",
    )
    ap.add_argument(
        "--apec",
        action="store_true",
        help="APEC : API publique, description entiere dans la liste ; hors --all",
    )
    ap.add_argument("--ft", action="store_true", help="France Travail (API officielle)")
    ap.add_argument(
        "--adzuna",
        action="store_true",
        help="Adzuna (API officielle, cle dans Scripts/adzuna.json)",
    )
    ap.add_argument(
        "--jooble",
        action="store_true",
        help="Jooble (API officielle, cle dans Scripts/jooble.json)",
    )
    ap.add_argument(
        "--usajobs",
        action="store_true",
        help="USAJOBS (API officielle du gouvernement américain, clé dans usajobs.json)",
    )
    ap.add_argument(
        "--freehire",
        action="store_true",
        help="freehire.me (API publique sans cle, sites carrieres des entreprises)",
    )
    ap.add_argument(
        "--entreprises-vues",
        action="store_true",
        help="offres des entreprises deja vues, sur leurs sites carrieres (outil ou freehire)",
    )
    ap.add_argument(
        "--arbeitsagentur",
        action="store_true",
        help="Bundesagentur fur Arbeit (API publique Jobsuche, Allemagne)",
    )
    ap.add_argument(
        "--efc", action="store_true", help="eFinancialCareers (sitemap public, crawl-delay 10 s)"
    )
    ap.add_argument(
        "--efc-graduate", action="store_true", help="eFC : programmes jeunes diplomes et V.I.E"
    )
    ap.add_argument(
        "--efc-tout", action="store_true", help="eFC sans le filtre ESG : ~2400 titres, tres long"
    )
    ap.add_argument(
        "--efc-metier",
        action="store_true",
        help="eFC : intitules compatibles avec le profil (869 sur 8478)",
    )
    ap.add_argument(
        "--efc-sites",
        default="fr",
        help="sites eFC a lire : fr, com, co.uk, de, ch, nl, lu, ie, sg "
        "(separes par des virgules) ou « monde » pour les neuf",
    )
    ap.add_argument(
        "--eures",
        action="store_true",
        help="EURES, portail officiel de l'UE (API publique, crawl-delay 10 s)",
    )
    ap.add_argument(
        "--efc-limite",
        type=int,
        default=40,
        help="nombre de fiches eFC lues par passe (10 s chacune)",
    )
    ap.add_argument("--pages", type=int, default=2)
    ap.add_argument(
        "--linkedin-minutes",
        type=float,
        default=None,
        help="durée de la passe LinkedIn (défaut 45) ; la suivante reprend où elle s'arrête",
    )
    ap.add_argument(
        "--days",
        type=int,
        default=None,
        help="fraicheur LinkedIn en jours pour toutes les recherches (31 = rattraper un mois) ;"
        " sans : depuis la derniere recherche de chaque mot-cle, 7 jours au plus",
    )
    ap.add_argument("--dry", action="store_true")
    ap.add_argument(
        "--monde",
        action="store_true",
        help="sans effet, c'est le defaut (garde pour compatibilite)",
    )
    ap.add_argument(
        "--france",
        action="store_true",
        help="ne garder QUE les offres en France (annule le defaut mondial)",
    )
    ap.add_argument(
        "--fusion-seule",
        action="store_true",
        help="refusionne le dernier scan (offres_scan.json) sans rien collecter",
    )
    ap.add_argument(
        "--budget-source",
        type=float,
        default=0,
        help="secondes max par source lue fiche par fiche (eFC, WTJ) ; 0 = sans plafond",
    )
    ap.add_argument(
        "--arret-vides",
        type=int,
        default=_rendement.VIDES,
        help="arrete ces sources apres N fiches de suite sans offre nouvelle ; 0 = jamais",
    )
    ap.add_argument(
        "--espacer",
        action="store_true",
        help="saute les sources qui n'ont rien apporte a CE profil depuis 14 collectes"
        " (une fois par semaine) ou tres peu (tous les 3 jours) ; la collecte quotidienne"
        " le passe, un lancement a la main ne l'a pas",
    )
    a = ap.parse_args(argv)
    _rendement.MESURES.clear()  # one measurement per collection, even if called several times
    _rendement.BUDGET, _rendement.VIDES = a.budget_source, a.arret_vides

    # TWO LOCKS, TWO ROLES. There used to be only one, on the QUEUE, taken at
    # start-up and kept for the whole collection — more than an hour with --all. On the
    # evening of 2026-09-22, the scheduled scan thus blocked an already verified
    # purge for its whole duration, while it only writes into the queue at the
    # very end. This lock actually played two roles:
    #
    #   1. protect the queue — that is the job of merge_into_queue, which takes
    #      the lock itself and re-reads the queue INSIDE it. A few seconds.
    #   2. prevent two scans in parallel — they would share the sources' quota
    #      and overwrite each other's offres_scan.json.
    #
    # Role 2 moves to a separate lock, set on offres_scan.json. The queue
    # stays free during the collection.
    #
    # AFTER argparse, and not before: `--help` and `--dry`, which write nothing,
    # must block nothing.
    from jobhunter.storage import lock as verrou

    if not a.dry and not verrou.garder(FRESH):
        return 3

    if a.fusion_seule:
        # A folder that never collected has no scan to merge: say so, do not crash
        # (FileNotFoundError in a new sandbox, 2026-11-11).
        if not FRESH.is_file():
            print(f"Aucun scan à fusionner : {FRESH.name} absent.")  # noqa: T201
            return 0
        return _fusionner(json.loads(FRESH.read_text(encoding="utf-8")), a.dry)
    # `monde` in the profile (first launch since 3.53): false = the home country only,
    # a list = the home country and those countries; absent = the whole world.
    from jobhunter import profile as _prof

    monde, en_plus, noms = _pays.etranger_vise(_prof.get("monde", None))
    if a.france or not monde:
        _commun.MONDE = False
        if not a.france and en_plus:
            _commun.PAYS_EN_PLUS, _commun.LIEUX_EN_PLUS = en_plus, noms
            print(f"── recherche : pays du profil + {', '.join(noms)} ──")  # noqa: T201
        else:
            print("── recherche restreinte au pays du profil ──")  # noqa: T201
    # --efc and --efc-tout count as a requested source. Without them in
    # this list, `--efc` alone fell back on a.all = True and started the WHOLE
    # daily scan again before reaching eFC.
    if not (
        a.all
        or a.ats
        or a.workday
        or a.linkedin
        or a.wtj
        or a.makesense
        or a.hellowork
        or a.vie
        or a.fir
        or a.talent
        or a.ft
        or a.efc
        or a.efc_tout
        or a.efc_graduate
        or a.efc_metier
        or a.indeed
        or a.glassdoor
        or a.apec
        or a.eures
        or a.adzuna
        or a.jooble
        or a.freehire
        or a.usajobs
        or a.arbeitsagentur
        or a.entreprises_vues
    ):
        a.all = True

    # A source that only lists another country's offers is skipped (countries.py):
    # France Travail for a profile in Ohio, USAJOBS for one in Lyon.
    du_pays = _pays.source_du_pays
    hors_pays = sorted(
        n
        for n, demande in (
            ("vie", a.all or a.vie),
            ("fir", a.all or a.fir),
            ("makesense", a.all or a.makesense),
            ("francetravail", a.all or a.ft),
            ("wtj", a.all or a.wtj),
            ("apec", a.apec),
            ("glassdoor", a.glassdoor),
            ("hellowork", a.hellowork),
            ("eures", a.all or a.eures),
            ("arbeitsagentur", a.all or a.arbeitsagentur),
            ("usajobs", a.usajobs),
        )
        if demande and not du_pays(n)
    )
    if hors_pays:
        print(  # noqa: T201
            f"── sautées, elles ne couvrent pas ton pays ({_pays.nom()}) : "
            f"{', '.join(hors_pays)} ──"
        )
    if not _vise_finance() and (a.all or a.fir or a.efc or a.efc_tout or a.efc_metier):
        print(  # noqa: T201
            "── FIR et eFinancialCareers sautés : ton filtre de titre ne garde aucun métier finance ──"
        )

    # The calls are listed first, so that the run announces them (a percentage and a
    # time left in the application), then made in that order.
    etapes: list[tuple[str, str, Any, dict[str, Any]]] = []
    if a.all or a.ats:
        etapes.append(
            (
                "── ATS APIs (greenhouse/lever/ashby/recruitee/smartrecruiters) ──",
                "ats",
                scan_ats,
                {},
            )
        )
    if a.all or a.workday:
        etapes.append(
            ("── Workday (API publique des grands groupes) ──", "workday", scan_workday, {})
        )
    if a.all or a.linkedin:
        etapes.append(
            (
                "── LinkedIn recherche publique (guest) ──",
                "linkedin",
                scan_linkedin,
                dict(
                    pages=a.pages,
                    days=a.days,
                    duree_max=None if a.linkedin_minutes is None else a.linkedin_minutes * 60,
                ),
            )
        )
    if (a.all or a.vie) and du_pays("vie"):
        etapes.append(("── V.I.E / V.I.A (Business France) ──", "vie", scan_vie, {}))
    # FIR and eFC only list finance and ESG jobs: every one of their offers would fail
    # a title filter that keeps no finance title (an engineer's profile). Skipped then.
    finance = _vise_finance()
    if (a.all or a.fir) and finance and du_pays("fir"):
        etapes.append(("── FIR / French SIF (100 % ISR-ESG) ──", "fir", scan_fir, {}))
    # TALENT AND INDEED OUT OF --all (2026-10-03). Talent: 0 offers in 30 min on
    # 30/09, 3 on 27/09. Indeed: 403 at the first request since 24/09.
    # They can still be run by hand (--talent, --indeed) to check whether they
    # come back; Adzuna and Jooble cover the same pool through an API.
    if a.talent:
        etapes.append(("── Talent.com (agrégateur) ──", "talent", scan_talent, {}))
    if a.indeed:
        etapes.append(
            (
                "── Indeed (page 1 des résultats — voir le commentaire de scan_indeed) ──",
                "indeed",
                scan_indeed,
                dict(
                    lieux=[v.strip() for v in a.indeed_lieux.split(",") if v.strip()],
                    persist=not a.dry,
                ),
            )
        )
    # APEC (DataDome) and Glassdoor (Cloudflare challenge) out of --all since 3.10.0:
    # every collection measured since 07/10 was refused (403 behind a CAPTCHA page,
    # checked again on 21/10). We do not get around it; their flag still runs them.
    if a.apec and du_pays("apec"):
        etapes.append(
            ("── APEC (API publique, annonce entière dans la liste) ──", "apec", scan_apec, {})
        )
    if a.glassdoor and du_pays("glassdoor"):
        etapes.append(
            (
                "── Glassdoor (page 1 de la recherche, France entière) ──",
                "glassdoor",
                scan_glassdoor,
                {},
            )
        )
    # eFC in --all, but BOUNDED: ESG filter (the profile's titles if not ESG), the nine sites, 30 postings at
    # most (the postings already in the queue are skipped, so each day moves forward in
    # the rest). Nine sitemaps + 30 postings at 10 s make ~6 min. The wide
    # filters (--efc-metier, --efc-tout) are still run separately, in passes.
    if (a.all or a.efc or a.efc_tout or a.efc_graduate or a.efc_metier) and finance:
        filtre = (
            "tout"
            if a.efc_tout
            else "graduate"
            if a.efc_graduate
            else "metier"
            if a.efc_metier or not _vise_esg()
            else "esg"
        )
        sites = (
            EFC_SITES
            if (a.all and not a.efc) or a.efc_sites == "monde"
            else tuple(x.strip() for x in a.efc_sites.split(",") if x.strip())
        )
        limite = 30 if (a.all and not a.efc) else a.efc_limite
        etapes.append(
            (
                f"── eFinancialCareers ({filtre}, {len(sites)} site(s), sitemap public, "
                "crawl-delay 10 s) ──",
                "efc",
                scan_efc,
                dict(limit=limite, filtre=filtre, sites=sites),
            )
        )
    # HelloWork outside --all until a few runs are measured (AGENTS.md, "Sites to try").
    if a.hellowork and du_pays("hellowork"):
        etapes.append(
            (
                "── HelloWork (pages métier puis offres, sans contournement) ──",
                "hellowork",
                scan_hellowork,
                {},
            )
        )
    if (a.all or a.makesense) and du_pays("makesense"):
        etapes.append(
            (
                "── Jobs that make sense (sitemap public, offres à impact) ──",
                "makesense",
                scan_makesense,
                {},
            )
        )
    if (a.all or a.eures) and du_pays("eures"):
        etapes.append(
            (
                "── EURES (portail officiel UE, API publique, crawl-delay 10 s) ──",
                "eures",
                scan_eures,
                {},
            )
        )
    if (a.all or a.ft) and du_pays("francetravail"):
        etapes.append(
            ("── France Travail (API officielle) ──", "francetravail", scan_france_travail, {})
        )
    if a.all or a.adzuna:
        etapes.append(("── Adzuna (API officielle) ──", "adzuna", scan_adzuna, {}))
    if a.all or a.jooble:
        etapes.append(("── Jooble (API officielle) ──", "jooble", scan_jooble, {}))
    # USAJOBS in --all for a profile in the United States; its flag runs it anywhere.
    if a.usajobs or (a.all and du_pays("usajobs")):
        etapes.append(("── USAJOBS (API officielle, États-Unis) ──", "usajobs", scan_usajobs, {}))
    if a.all or a.freehire:
        etapes.append(("── freehire (API publique) ──", "freehire", scan_freehire, {}))
    if a.all or a.entreprises_vues:
        etapes.append(
            (
                "── Sites carrières des entreprises vues ──",
                "sites-carrieres",
                scan_company_sites,
                {},
            )
        )
    if (a.all or a.arbeitsagentur) and du_pays("arbeitsagentur"):
        etapes.append(
            (
                "── Arbeitsagentur (API publique, Allemagne) ──",
                "arbeitsagentur",
                scan_arbeitsagentur,
                {},
            )
        )
    if (a.all or a.wtj) and du_pays("wtj"):
        etapes.append(
            (
                "── Welcome to the Jungle (sitemap public, débit bridé) ──",
                "wtj",
                scan_wtj,
                dict(pages=a.pages),
            )
        )

    try:
        journal = _rendement.lire_journal(_racine.dans(_commun.HERE, "_rendement.jsonl"))
    except Exception:  # an estimate never stops a collection  # noqa: BLE001
        avalee()
        journal = []
    durees = _rendement.durees_habituelles(journal)
    if a.espacer:
        # Only the daily pipeline asks for it: a source asked by hand (the
        # Collect button, a command) always runs.
        sautees = _rendement.espacees(journal)
        for _t, nom, _f, _k in etapes:
            if nom in sautees:
                jours, raison = sautees[nom]
                print(f"── {nom} espacée (une fois tous les {jours} jours) : {raison} ──")  # noqa: T201
        etapes = [e for e in etapes if e[1] not in sautees]
    _rendement.plan([nom for _t, nom, _f, _k in etapes], durees)
    # WORKDAY BESIDE THE ATS. Workday waits on its own rhythm (one request every 8 s,
    # pauses on 429, see workday.Rythme) and the ATS feeds are other hosts: one after
    # the other, the pass of 2026-12-16 took 16 + 9 minutes. Side by side, no host is
    # asked more often. Their incidents are told apart by their key ("workday:…").
    a_cote = next((e for e in etapes if e[1] == "workday"), None)
    if a_cote is None or not any(e[1] == "ats" for e in etapes):
        a_cote = None
    else:
        etapes = [e for e in etapes if e is not a_cote]

    def lancer(titre: str, nom: str, fn: Any, kw: dict[str, Any], **mesure: Any) -> list[Any]:
        print(titre)  # noqa: T201
        try:
            return _rendement.mesurer(nom, fn, **mesure, **kw)
        except Exception as e:  # noqa: BLE001 — one source's failure never loses the others
            # Before: an exception from any source ended the pass, and the offers of
            # the sources already run were never merged (audit 2026-10-29).
            print(f"  ! {nom} : {type(e).__name__}: {e} — source sautée, les autres continuent")  # noqa: T201
            _commun.INCIDENTS.noter(nom, type(e).__name__)
            return []

    def de_workday(source: str) -> bool:
        return source.startswith("workday")

    fresh = []
    for titre, nom, fn, kw in etapes:
        if nom == "ats" and a_cote is not None:
            import concurrent.futures as cf

            with cf.ThreadPoolExecutor(max_workers=1) as fond:
                wd = fond.submit(lancer, *a_cote, _incidents=de_workday)
                fresh += lancer(titre, nom, fn, kw, _incidents=lambda s: not de_workday(s))
                fresh += wd.result()
            continue
        fresh += lancer(titre, nom, fn, kw)

    uniq = dedoublonner(fresh)
    # --dry writes NOTHING, not even the scan: it does not hold the lock of
    # offres_scan.json, and overwriting it while a real scan held it ruined
    # the latter's `--fusion-seule`. Seen on 2026-09-23 on an --apec --dry.
    if not a.dry:
        FRESH.write_text(json.dumps(uniq, ensure_ascii=False, indent=1), encoding="utf-8")
    print(  # noqa: T201
        f"\nScan : {len(uniq)} offres uniques"
        + (" (non ecrit : --dry)" if a.dry else f" (→ {FRESH.name})")
    )

    # THE REFUSALS, BEFORE THE SUMMARY. Without that, a scan throttled from start to end
    # shows the same "0 offres" as a day with nothing new, and it is run again — which
    # is exactly what must not be done against a quota.
    refus = incidents_resume()
    if refus:
        print("\nRefus rencontrés (une collecte vide peut venir de là) :")  # noqa: T201
        for l in refus:
            print(l)  # noqa: T201

    code = _fusionner(uniq, a.dry)
    # The merge stays the priority; a degraded Indeed source is not a success.
    return code or (4 if a.indeed and INCIDENTS.get("indeed") else 0)


# The zones, from the best to the worst for the profile.
_ORDRE_ZONES = ("prioritaire", "secondaire", "ailleurs", "international", "inconnu")


def dedoublonner(fresh: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One offer per "entreprise|poste" in the scan, the most useful city kept.

    The SAME job published in several cities shares the same key: a single copy gets
    into the queue. Measured on 2026-10-19 on real replayed responses: 12 offers out
    of 86 (Forvis Mazars in Düsseldorf, Mannheim, Hamburg, Frankfurt…). We kept the
    FIRST one seen, by chance of the order; we now keep the one in the profile's best
    zone (priority, then secondary, then the rest of France), and the other cities go
    into `autres_lieux`, which the card displays. On a tie, the first one seen wins,
    as before.

    Args:
        fresh: the offers of all the collection's sources.

    Returns:
        The unique offers, in the order of first appearance of their key.
    """
    from jobhunter.scoring import zones as _zones

    def rang(o: dict[str, Any]) -> int:
        z = _zones.zone_lieu(o.get("location") or "")
        return -_ORDRE_ZONES.index(z) if z in _ORDRE_ZONES else -len(_ORDRE_ZONES)

    groupes: dict[str, list[dict[str, Any]]] = {}
    for o in fresh:
        groupes.setdefault(_norm(o["entreprise"]) + "|" + _norm(o["titre"]), []).append(o)
    uniq = []
    for lot in groupes.values():
        meilleur = max(lot, key=rang)  # max keeps the FIRST of the ties
        autres = sorted(
            {
                str(x.get("location"))
                for x in lot
                if x is not meilleur
                and x.get("location")
                and _norm(str(x.get("location"))) != _norm(str(meilleur.get("location") or ""))
            }
        )
        if autres:
            meilleur["autres_lieux"] = autres
        uniq.append(meilleur)
    return uniq


def _fusionner(uniq: Any, dry: bool) -> int:
    """Merges the scan into the queue. Returns an exit code.

    The queue lock is ONLY taken HERE. If another program holds it, we wait up to 30
    minutes: what came before cost an hour of network, and giving up after 3 minutes,
    as by default, would throw it away. If the wait still fails, nothing is lost —
    the scan is already in offres_scan.json, and `--fusion-seule` merges it again
    without collecting anything.
    """
    from jobhunter.storage import queue as queue_io

    try:
        r = merge_into_queue(uniq, dry=dry, attente=1800)
    except queue_io.VerrouIndisponible as e:
        print(f"! {e}")  # noqa: T201
        print(  # noqa: T201
            f"  Le scan est conserve dans {FRESH.name} : "
            f"`jobhunter collect --fusion-seule` le fusionnera."
        )
        return 3
    # YIELD PER SOURCE: what each one brought back, and why not more.
    _rendement.completer(uniq, r.get("par_source") or {})
    if _rendement.MESURES:
        print("\nRendement par source :")  # noqa: T201
        for ligne in _rendement.resume():
            print(ligne)  # noqa: T201
        if not dry:
            try:
                _rendement.enregistrer(_racine.dans(_commun.HERE, "_rendement.jsonl"))
            except OSError as e:
                print(f"  ! journal de rendement non écrit : {e}")  # noqa: T201
    if not dry:
        # Per company: last attempt, last success, incident (sources.feeds).
        from jobhunter.sources import feeds as _flux

        try:
            _flux.enregistrer(_racine.dans(_commun.HERE, _flux.FICHIER))
        except OSError as e:
            print(f"  ! état des entreprises non écrit : {e}")  # noqa: T201
    print(  # noqa: T201
        f"Merge {'[DRY] ' if dry else ''}: +{r['added']} nouvelles, {r['updated']} enrichies (desc), "
        f"{r['promus']} liens promus (LinkedIn -> vrai site), "
        f"{r['hors_zone']} hors zone, "
        f"{r['ecartees']} écartées à la main, {r.get('rejetees_tri', 0)} déjà rejetées par le tri, "
        f"{r['pays_ecartes']} pays écartés, "
        f"{r['purged']} bruits purgés — {r['total']} total"
    )
    _rendement.progres(f"bilan {r['added']} nouvelles")
    if r.get("modifiees"):
        print(  # noqa: T201
            f"  {r['modifiees']} offre(s) modifiée(s) par leur site (titre, salaire, contrat, lieu)"
        )
    if r["added"] and not dry:
        print("→ re-score + descriptions manquantes : automatiques au prochain lancement de l'app.")  # noqa: T201
    return 0
