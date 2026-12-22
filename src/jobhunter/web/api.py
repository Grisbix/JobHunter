"""What the web interface shows, computed from the queue and the applications.

Pure functions over plain lists and dicts, so the tests need neither a window nor files;
`Api` only loads the data through `storage` and hands the result to the page.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from jobhunter import app_settings, stopping
from jobhunter.log import avalee
from jobhunter.storage import atomic as _atomique
from jobhunter.storage.applications import JOURS_RELANCE as _JOURS_RELANCE
from jobhunter.storage.applications import SuiviIllisible as _SuiviIllisible
from jobhunter.storage.queue import oid as _oid  # one key definition (audit 2026-11-03)
from jobhunter.web.background import FondApi
from jobhunter.web.guided import CandidatureApi
from jobhunter.web.messages import echec
from jobhunter.web.onboarding import BienvenueApi
from jobhunter.web.panels import PanneauxApi
from jobhunter.web.trades import MetiersApi
from jobhunter.web.workshop import AtelierApi

# Statuses of an application still waiting for an answer (same as the follow-ups).
EN_ATTENTE = ("postulé", "relancé")
ENVOYEES = ("postulé", "relancé", "entretien", "refus")
# Entries of the follow-up file that are not applications (offer set aside).
ECARTEES = ("mauvaise", "pas intéressé", "expiré")
# A follow-up is due after this many days (the J+7 template).
JOURS_RELANCE = _JOURS_RELANCE  # storage.applications: one threshold everywhere
_RX_SCAN = re.compile(r"^Scan (\d{4}-\d{2}-\d{2})$")
# The daily triage shows the offers collected these last days only (the user,
# 2026-12-16: « pourquoi dans les offres du jour j'ai une offre du 3 novembre »). The
# older ones stay in « Toutes les offres ».
TRI_JOURS = 14
# A profile switch: seconds the old window stays once the new one says it is drawn.
RELAIS_MARGE = 0.25


def _fit(o: dict[str, Any], champ: str = "fit") -> float:
    try:
        return float(o.get(champ) or 0)
    except (TypeError, ValueError):
        return 0.0


# What ouvrir_fichier opens with its program: CVs, letters, drafts.
DOCUMENTS = frozenset({".docx", ".doc", ".pdf", ".txt", ".odt", ".rtf", ".md"})


def _python() -> str:
    """The interpreter of the programs the page starts: a console one (frozen.interpreteur).

    Not sys.executable: the window runs under pythonw.exe (the desktop shortcut) or the
    compiled JobHunter.exe, neither of which gets a console. A program that reads the
    keyboard opened in a new console without any window (login pages, tools).
    """
    from jobhunter import frozen

    return frozen.interpreteur()


def _date(texte: Any) -> date | None:
    return _date_texte(str(texte or ""))


@cache
def _date_texte(texte: str) -> date | None:
    # Cached: a few hundred distinct dates for 19 500 offers, and strptime cost 0.29 s
    # per sort by date on the offers screen (2026-11-11).
    try:
        return datetime.strptime(texte, "%Y-%m-%d").date()
    except ValueError:
        return None


def seuil_bon() -> int:
    """The score from which an offer is « good », the same on every screen.

    The home counted « notées 9 », its zones 7, its documents and the statistics 8
    (2026-11-03): three numbers for one question. Profile: scoring.seuil_bonnes (8).
    """
    from jobhunter import profile as _P

    try:
        return int(_P.get("scoring.seuil_bonnes", 8) or 8)
    except (TypeError, ValueError):
        return 8


def _par_rang() -> Callable[[Any], tuple[float, float]]:
    """The sort key of « best first », the same on every screen: the rank, bonuses included.

    The bare fit put a V.I.E. the profile lifts by 3 below everything else in the offers
    screen, while the daily triage showed it first (2026-12-22).
    """
    from jobhunter.scoring import ranking

    regles = ranking.reglages()
    return lambda o: (-ranking.niveau(o, regles), -ranking.rang(o, regles))


def tableau(
    offres: Sequence[Any],
    suivi: Mapping[str, Any],
    aujourd_hui: date | None = None,
) -> dict[str, Any]:
    """Everything the home screen draws, as JSON-ready data."""
    jour = aujourd_hui or date.today()
    seuil = seuil_bon()
    par_oid = {_oid(o): o for o in offres}
    postulees = [k for k, v in suivi.items() if v.get("s") in EN_ATTENTE]

    # New offers per morning scan, the last seven scans.
    scans = Counter(m.group(1) for o in offres if (m := _RX_SCAN.match(str(o.get("statut") or ""))))
    derniers = sorted(scans)[-7:]
    collecte = [{"jour": j, "n": scans[j]} for j in derniers]

    # To process, as on the offers screen: from a scan, and not followed yet. An offer one
    # had applied to (or dismissed) still counted among « notées 8+ à traiter » and
    # showed among the best offers (2026-11-11).
    a_traiter = [
        o for o in offres if _RX_SCAN.match(str(o.get("statut") or "")) and _oid(o) not in suivi
    ]
    # Six at most: the page shows as many as the chart beside them is tall (ajusterAccueil).
    par_rang = _par_rang()
    meilleures = sorted(a_traiter, key=par_rang)[:6]

    relances: list[dict[str, Any]] = []
    for k in postulees:
        d = _date(suivi[k].get("d"))
        if d and (jour - d).days >= JOURS_RELANCE:
            entreprise, _, poste = k.partition("|")
            relances.append({"entreprise": entreprise, "poste": poste, "jours": (jour - d).days})
    relances.sort(key=lambda r: -r["jours"])

    # « À faire »: the best offers with their CV and letter ready, not applied to yet.
    pretes = [o for o in a_traiter if o.get("cv") and o.get("lettre") and _oid(o) not in suivi]
    pretes.sort(key=par_rang)

    # The pace and the answers (the user, 2026-11-05: the home screen lacked them; « Par
    # zone » and the queue's size, which call for nothing, gave them their place).
    from jobhunter import funnel

    envois = [e for v in suivi.values() if isinstance(v, Mapping) and (e := funnel.envoi(v))]
    retours = funnel.entonnoir(suivi, jour=jour, par=())

    candidatures = []
    for k, v in suivi.items():
        if not v.get("s") or v.get("retiree") or v["s"] in ECARTEES:
            continue
        o = par_oid.get(k, {})
        entreprise, _, poste = k.partition("|")
        candidatures.append(
            {
                "entreprise": entreprise,
                "poste": poste,
                "statut": v["s"],
                "date": v.get("d") or "",
                "fit": _fit(o) if o else None,
            }
        )
    candidatures.sort(key=lambda c: c["date"], reverse=True)

    return {
        "stats": {
            # Sent in the last 7 days, and in the 7 before: the pace.
            "semaine": sum(1 for e in envois if 0 <= (jour - e).days < 7),
            "semaine_avant": sum(1 for e in envois if 7 <= (jour - e).days < 14),
            "neuf": sum(1 for o in a_traiter if _fit(o) >= seuil),
            "postulees": len(postulees),
        },
        "retours": {
            k: retours[k]
            for k in ("envoyees", "reponses", "entretiens", "refus", "delai_median", "silence")
        },
        "seuil": seuil,
        "collecte": collecte,
        "meilleures": [
            {
                "poste": o.get("poste") or "",
                "entreprise": o.get("entreprise") or "",
                "lieu": _lieu_propre(str(o.get("localisation") or "")),
                "fit": _fit(o),
                "url": o.get("url") or "",
            }
            for o in meilleures
        ],
        "relances": relances[:4],
        "a_postuler": [
            {"poste": o.get("poste") or "", "entreprise": o.get("entreprise") or "", "fit": _fit(o)}
            for o in pretes[:4]
        ],
        "relances_toutes": relances,
        "candidatures": candidatures[:6],
    }


# --- Offers screen ---------------------------------------------------------------

# What the "Statut" filter offers, and which queue statuses each one keeps.
# "écartées": the offers the desktop hides (pas intéressé, expiré, mauvaise).
FILTRES_STATUT = ("à traiter", "postulées", "écartées", "toutes")
PAR_PAGE = 40
PAR_PAGE_CHOIX = (20, 40, 100, 200)


def cle_du_jour(autres: bool, jour: date | None = None) -> bool:
    """Whether « À faire » suggests the missing key today.

    Every day it sat first in the list, over the real to-dos (the user, 2026-11-05:
    « qu'il y ait un roulement »). With other things to do, it comes back one day in
    three, after them; with nothing else, it fills the empty list.
    """
    return not autres or (jour or date.today()).toordinal() % 3 == 0


def _date_offre(o: Mapping[str, Any]) -> str:
    """The most telling date of an offer: its publication, else when it was seen, else its scan."""
    for champ in ("date_publication", "vu_le"):
        d = _date(str(o.get(champ) or "")[:10])
        if d:
            return d.isoformat()
    m = _RX_SCAN.match(str(o.get("statut") or ""))
    return m.group(1) if m else ""


@cache
def _pays(lieu: str) -> str:
    from jobhunter.scoring import zones as _zones

    return _zones.pays_lieu(lieu)


@cache
def _lieu_propre(lieu: str) -> str:
    from jobhunter.scoring import zones as _zones

    return _zones.lieu_propre(lieu)


def _cle_tri(nom: str) -> str:
    """Alphabetical order without accents: "Égypte" among the E, not after "Viêt Nam"."""
    from jobhunter.text import sans_accent

    return sans_accent(nom).lower()


@cache
def _region_du_pays(pays: str) -> str:
    from jobhunter.scoring import zones as _zones

    return _zones.region_pays(pays)


@cache
def _region(lieu: str) -> str:
    from jobhunter.scoring import zones as _zones

    return _zones.region_pays(_pays(lieu))


def _alerte(o: Mapping[str, Any]) -> str:
    """The desktop's ⚑ column: ⚠ knock-out, ↻ reposted again and again, ≡ same text."""
    from jobhunter.scoring import ranking

    s = str(o.get("signal") or "")
    if "⚠" in s:
        return "⚠"
    if (o.get("republiee") or 0) >= ranking.reglages()["republiee_des"]:
        return "↻"
    if "même texte" in s or "doublon" in s:
        return "≡"
    return ""


def _ligne(o: Mapping[str, Any], suivi: Mapping[str, Any]) -> dict[str, Any]:
    k = _oid(o)  # type: ignore[arg-type]
    lieu = str(o.get("localisation") or "")
    return {
        "id": k,
        "poste": o.get("poste") or "",
        "entreprise": o.get("entreprise") or "",
        "lieu": _lieu_propre(lieu),
        "fit": _fit(o),  # type: ignore[arg-type]
        "zone": o.get("zone") or "",
        "contrat": o.get("contrat") or "",
        "date": _date_offre(o),
        "suivi": (suivi.get(k) or {}).get("s") or "",
        "url": o.get("url") or "",
        # the desktop's other columns (app.common.COLS)
        "domaine": o.get("domaine") or "",
        "pays": _pays(lieu).replace("?", ""),
        "region": _region(lieu).replace("?", ""),
        "publiee": str(o.get("date_publication") or "")[:10],
        # last seen alive: link checked or served again, whichever is later
        "signal": o.get("signal") or "",
        "alerte": _alerte(o),
        "source": o.get("source") or "",  # its logo beside the company (3.67)
    }


def _choix(v: Any) -> set[str]:
    """A filter's chosen values: one value or several (the user, 2026-10-27); empty = all."""
    if isinstance(v, str):
        return {v} if v else set()
    if isinstance(v, (list, tuple, set)):
        return {str(x) for x in v if x}
    return set()


def _par_page(n: Any) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return PAR_PAGE
    return n if n in PAR_PAGE_CHOIX else PAR_PAGE


def offres(
    offres: Sequence[Any],
    suivi: Mapping[str, Any],
    texte: str = "",
    zone: str | Sequence[str] = "",
    fit_min: float = 0,
    statut: str = "à traiter",
    domaine: str | Sequence[str] = "",
    contrat: str | Sequence[str] = "",
    tri: str = "fit",
    page: int = 0,
    pays: str | Sequence[str] = "",
    region: str | Sequence[str] = "",
    par_page: int = PAR_PAGE,
    jours: int = 0,
) -> dict[str, Any]:
    """One page of the offers screen, filtered and sorted, with the filter choices.

    Each list filter takes one value or several (any of them matches). The countries
    offered are those of the chosen regions; a chosen country outside them is dropped.
    jours > 0 keeps the offers published (else seen) in the last `jours` days; an offer
    with no date at all is left out then.
    """
    mots = [m for m in (texte or "").lower().split() if m]
    zones_, domaines, contrats = _choix(zone), _choix(domaine), _choix(contrat)
    regions = _choix(region)
    tous_pays = {p for o in offres if (p := _pays(str(o.get("localisation") or ""))) != "?"}
    proposes = {p for p in tous_pays if not regions or _region_du_pays(p) in regions}
    pays_ = _choix(pays) & proposes if regions else _choix(pays)
    par_page = _par_page(par_page)
    depuis = (date.today() - timedelta(days=int(jours))).isoformat() if int(jours or 0) > 0 else ""
    # Places chosen: only those. The offers of the queue from elsewhere (collected
    # before the choice) leave the list to handle; an application is never hidden.
    from jobhunter.scoring import zones as _zones

    seulement = _zones.lieux_choisis()
    gardees = []
    for o in offres:
        st = str(o.get("statut") or "")
        k = _oid(o)
        if statut == "à traiter" and (not _RX_SCAN.match(st) or k in suivi):
            continue
        if statut == "à traiter" and seulement and o.get("zone") == _zones.AILLEURS:
            continue
        if statut == "postulées" and (suivi.get(k) or {}).get("s") not in EN_ATTENTE:
            continue
        if statut == "écartées" and (suivi.get(k) or {}).get("s") not in ECARTEES:
            continue
        if domaines and o.get("domaine") not in domaines:
            continue
        if contrats and o.get("contrat") not in contrats:
            continue
        if zones_ and o.get("zone") not in zones_:
            continue
        if pays_ and _pays(str(o.get("localisation") or "")) not in pays_:
            continue
        if regions and _region(str(o.get("localisation") or "")) not in regions:
            continue
        if fit_min and _fit(o) < fit_min:
            continue
        if depuis and (_date_offre(o) or "0") < depuis:
            continue
        if mots:
            botte = f"{o.get('poste') or ''} {o.get('entreprise') or ''} {o.get('localisation') or ''}".lower()
            if not all(m in botte for m in mots):
                continue
        gardees.append(o)
    cles: dict[str, Callable[[Any], Any]] = {
        "fit": _par_rang(),
        "date": lambda o: _date_offre(o),
        "entreprise": lambda o: str(o.get("entreprise") or "").lower(),
        "publiee": lambda o: str(o.get("date_publication") or "")[:10],
    }
    gardees.sort(key=cles.get(tri, cles["fit"]), reverse=tri in ("date", "publiee"))
    page = max(0, int(page))
    debut = page * par_page
    from jobhunter.scoring import ranking

    regles = ranking.reglages()
    return {
        "total": len(gardees),
        "page": page,
        "pages": max(1, -(-len(gardees) // par_page)),
        "par_page": par_page,
        # `bonus`: what the ranking settings add, or a 6 above an 8 looks like a mistake
        "lignes": [
            {**_ligne(o, suivi), "bonus": round(ranking.ajustement(o, regles), 2)}
            for o in gardees[debut : debut + par_page]
        ],
        # what the filters really applied: the countries left once the regions chosen
        "choisis": {"pays": sorted(pays_, key=_cle_tri)},
        "zones": sorted({str(o.get("zone")) for o in offres if o.get("zone")}),
        "domaines": sorted({str(o.get("domaine")) for o in offres if o.get("domaine")}),
        "noms_domaines": _noms_domaines(),
        "contrats": sorted({str(o.get("contrat")) for o in offres if o.get("contrat")}),
        # "?" is no choice: the offers it groups have no place (zones.lieu_deduit
        # finds most of them); "Tous les pays" still shows them.
        "pays": sorted(proposes, key=_cle_tri),
        "regions": sorted(
            {r for o in offres if (r := _region(str(o.get("localisation") or ""))) != "?"},
            key=_cle_tri,
        ),
        "statuts": list(FILTRES_STATUT),
    }


def fiche(o: Mapping[str, Any], suivi: Mapping[str, Any], description: str) -> dict[str, Any]:
    """Everything the detail sheet of one offer shows."""
    from jobhunter.scoring import season

    k = _oid(o)  # type: ignore[arg-type]
    s = suivi.get(k) or {}
    return {
        **_ligne(o, suivi),
        "saison": season.lire({**o, "description": description}),
        "statut": o.get("statut") or "",
        "domaine": o.get("domaine") or "",
        "source": o.get("source") or "",
        "fit_fin": _fit(o, "fit_fin"),  # type: ignore[arg-type]
        "description": description or "",
        "note": s.get("n") or "",
        "postule_le": s.get("d") or "",
        "envoi": s.get("envoi") or "",
        "pourquoi": o.get("pourquoi") or "",
        "republiee": o.get("republiee") or 0,  # programs/reposts: times reposted in 90 days
        "annonce_modifiee": o.get("annonce_modifiee") or None,  # programs/posting_watch
        "exp_requise": o.get("exp_requise") or "",
        "salaire": o.get("salaire") or "",
        "teletravail": o.get("teletravail") or "",
        "cv": o.get("cv") or "",
        "lettre": o.get("lettre") or "",
    }


# --- Applications screen ------------------------------------------------------------

# Columns of the applications board, in order; any other status goes to "Autres".
COLONNES = ("à postuler", "postulé", "relancé", "entretien", "refus")


def candidatures(
    offres: Sequence[Any],
    suivi: Mapping[str, Any],
    aujourd_hui: date | None = None,
) -> dict[str, Any]:
    """The applications grouped by status, most recent first in each column."""
    jour = aujourd_hui or date.today()
    par_oid = {_oid(o): o for o in offres}
    colonnes: dict[str, list[dict[str, Any]]] = {c: [] for c in (*COLONNES, "autres")}
    ecartees = 0
    for k, v in suivi.items():
        s = v.get("s")
        if not s or v.get("retiree"):
            continue
        if s in ECARTEES:
            ecartees += 1
            continue
        entreprise, _, poste = k.partition("|")
        o = par_oid.get(k, {})
        envoi = _date(v.get("d")) if s in EN_ATTENTE else None
        jours = (jour - envoi).days if envoi else None
        colonnes[s if s in colonnes else "autres"].append(
            {
                "id": k,
                "entreprise": entreprise,
                "poste": poste,
                "statut": s,
                "date": v.get("d") or "",
                "note": v.get("n") or "",
                "fit": _fit(o) if o else None,
                "url": o.get("url") or "",
                "modifiee": bool(o.get("annonce_modifiee")),  # edited since (posting_watch)
                # Sent and waiting: days since, and whether a follow-up is due (the
                # board showed only a date, the follow-ups lived on another screen).
                "jours": jours,
                "relance_due": jours is not None and jours >= JOURS_RELANCE,
            }
        )
    for c in colonnes.values():
        c.sort(key=lambda e: e["date"], reverse=True)
    return {
        "colonnes": [
            {"statut": c, "entrees": colonnes[c]} for c in colonnes if colonnes[c] or c in COLONNES
        ],
        "ecartees": ecartees,
    }


# --- Sources screen --------------------------------------------------------------------


def rendement(lignes: Sequence[Mapping[str, Any]], derniers: int = 7) -> list[dict[str, Any]]:
    """Per source, over the last runs of the yield log: offers brought, new, verdict."""
    par_source: dict[str, dict[str, Any]] = {}
    for ligne in list(lignes)[-derniers * 6 :]:
        le = str(ligne.get("le") or "")[:10]
        for nom, r in (ligne.get("sources") or {}).items():
            s = par_source.setdefault(
                nom, {"source": nom, "ramenees": 0, "nouvelles": 0, "dernier": "", "verdict": ""}
            )
            s["ramenees"] += int(r.get("ramenees") or 0)
            s["nouvelles"] += int(r.get("nouvelles") or 0)
            if le >= s["dernier"]:
                s["dernier"], s["verdict"] = le, str(r.get("verdict") or "")
    return sorted(par_source.values(), key=lambda s: -s["nouvelles"])


# --- Settings screen -------------------------------------------------------------------

# Windows 11 backdrops (DWMWA_SYSTEMBACKDROP_TYPE): acrylic blurs what is behind the
# window, mica only tints the wallpaper, "net" draws nothing so the desktop shows sharp
# through the see-through page, "aucun" draws nothing either but the page is opaque.
FONDS = {"acrylique": 3, "mica": 2, "net": 1, "aucun": 1}
# Accent families and fonts of the settings screen; their looks live in style.css / app.js.
TEINTES = ("terre", "vert", "bleu", "noir")
POLICES = ("segoe", "bahnschrift", "corbel", "sitka", "georgia")
# Light or dark; "auto" follows Windows.
MODES = ("auto", "clair", "sombre")
REGLAGES: dict[str, Any] = {
    "fond": "acrylique",
    # Opaque at first: the user chooses how much of the desktop shows through
    # (the user, 2026-10-28: « à la première ouverture, l'opacité au maximum »).
    "verre": 0,
    "teinte": "terre",
    "police": "segoe",
    "mode": "auto",
    "menu": "large",
    "par_page": PAR_PAGE,
    # Shares in Statistiques, off at first (the user, 2026-11-04: « de base ils ne doivent
    # pas y être, ça fait trop chargé »).
    "pourcentages": False,
}


def reglages(brut: Any) -> dict[str, Any]:
    """The display settings, each missing or wrong value replaced by its default.

    verre: 0 (opaque) to 100 (the blurred wallpaper shows the most), in steps of 1.
    """
    d = brut if isinstance(brut, Mapping) else {}
    fond = d.get("fond")
    try:
        verre = min(100, max(0, int(d.get("verre", REGLAGES["verre"]))))
    except (TypeError, ValueError):
        verre = REGLAGES["verre"]
    teinte, police = d.get("teinte"), d.get("police")
    return {
        "fond": fond if fond in FONDS else REGLAGES["fond"],
        "verre": verre,
        "teinte": teinte if teinte in TEINTES else REGLAGES["teinte"],
        "police": police if police in POLICES else REGLAGES["police"],
        "mode": d.get("mode") if d.get("mode") in MODES else REGLAGES["mode"],
        # the side menu folded to its icons, for more room (the user, 2026-10-27)
        "menu": d.get("menu") if d.get("menu") in ("large", "etroit") else REGLAGES["menu"],
        "par_page": _par_page(d.get("par_page")),
        "pourcentages": d.get("pourcentages") is True,
    }


def _fichier_reglages() -> Path | None:
    """The main folder's settings file, the same as the interface language's.

    `_interface.json` in the main folder's data, shared by all profiles.
    """
    from jobhunter import profiles, root

    try:
        p = profiles.principale()
    except RuntimeError:
        return None
    return p / root.nom("Scripts", p) / "_interface.json"


def lire_reglages() -> dict[str, Any]:
    """The saved display settings, defaults when there are none."""
    f = _fichier_reglages()
    try:
        brut = json.loads(f.read_text(encoding="utf-8")).get("web") if f else None
    except (OSError, ValueError, AttributeError):
        brut = None
    return reglages(brut)


def ecrire_reglages(valeurs: Any) -> dict[str, Any]:
    """Saves the display settings under "web", keeping the file's other keys.

    A file that exists but cannot be read is left alone: overwriting it would lose
    the interface language.
    """
    propres = reglages(valeurs)
    f = _fichier_reglages()
    if f is None:
        return propres
    try:
        tout = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        tout = {}
    except (OSError, ValueError):
        return propres
    if not isinstance(tout, dict):
        return propres
    tout["web"] = propres
    f.parent.mkdir(parents=True, exist_ok=True)
    _atomique.ecrire_json(f, tout, indent=None)
    return propres


# --- The Outils menu ------------------------------------------------------------------------

# Catalogue label → (name shown, what it is for, diagnostic). None: the window already has
# its button (named in the comment), the tool is not repeated (audit 2026-11-02).
OUTILS_WEB: dict[str, tuple[str | None, str, bool]] = {
    "Scrape les sites": (
        "Lire les sites carrières suivis",
        "Ouvre le site carrière de chaque entreprise suivie et garde ses offres récentes.",
        False,
    ),
    "Rattrapage 31 j": (
        "Rattraper le dernier mois",
        "Collecte les offres publiées ces 31 derniers jours, utile après une absence.",
        False,
    ),
    "Sonder mots-clés": (
        "Tester des mots-clés",
        "Mesure combien d'offres nouvelles chaque mot-clé ramène vraiment.",
        False,
    ),
    "Documents à comparer…": (
        "Comparer mes retouches…",
        "Un document retouché à la main et sa nouvelle version : choisis celle à garder.",
        False,
    ),
    "Sync docs+format": (
        "Remettre les PDF à jour",
        "Refait le PDF des CV et lettres modifiés dans Word.",
        False,
    ),
    "Export CSV": (
        "Exporter les offres (Excel)",
        "Copie lisible de toutes les offres, à ouvrir dans Excel.",
        False,
    ),
    "Relire les lettres": (
        "Relire les lettres",
        "Signale ce qui cloche dans les lettres préparées, sans rien changer.",
        False,
    ),
    "Contrôler les dossiers": (
        "Contrôler les dossiers",
        "Vérifie que chaque CV et lettre s'ouvre, tient sur une page et porte tes coordonnées.",
        False,
    ),
    "Recettes de nettoyage…": (
        "Nettoyer la file…",
        "Renomme ou corrige d'un coup les offres qui suivent une règle.",
        False,
    ),
    "Alerte matchs": (
        "Alerte des nouvelles offres",
        "Notification Windows quand arrivent des offres à score 8 et plus.",
        False,
    ),
    "Fermer Chrome": (
        "Fermer le navigateur de candidature",
        "Ferme le Chrome ouvert par la candidature guidée.",
        False,
    ),
    "Homepages": (
        "Trouver le site des entreprises",
        "Devine l'adresse du site des entreprises qui n'ont pas de lien d'offre.",
        True,
    ),
    "Sonder flux ATS": (
        "Chercher des sites carrières lisibles",
        "Teste quelles entreprises publient leurs offres dans un format que JobHunter lit.",
        True,
    ),
    "Sonder flux Workday": (
        "Chercher les offres Workday des grands groupes",
        "Trouve les offres que les grands groupes publient par Workday.",
        True,
    ),
    "Recheck 404": (
        "Repérer les offres pourvues",
        "Ouvre les annonces pour trouver celles « pourvues » que le contrôle simple ne voit pas.",
        True,
    ),
    "Tester accès aux sites": (
        "Tester l'accès aux sites",
        "Dit quels sites d'offres s'ouvrent et lesquels bloquent.",
        True,
    ),
    "Tests live (lent, ouvre un navigateur)": (
        "Tester la lecture des sites (lent)",
        "Ouvre de vrais sites carrières pour vérifier que JobHunter les comprend encore.",
        True,
    ),
    "CV/lettres…": (None, "", False),  # Documents, Accueil « Préparer les 30 meilleures »
    "Relances": (None, "", False),  # Candidatures → Relances
    "Re-score": (None, "", False),  # Profil « Recalculer les scores »
    "URLs mortes": (None, "", False),  # Offres « Vérifier les offres »
    "Statuts depuis mes courriels…": (
        None,
        "",
        False,
    ),  # Candidatures « Lire les réponses par mail »
    "Profils…": (None, "", False),  # Profil « Gérer les profils »
    "Clés France Travail": (None, "", False),  # Sources → Accès et clés
}


# --- Tasks -------------------------------------------------------------------------------

# What the buttons may start: programs the desktop app's buttons already run
# (app/execution.py, app/common.py), and nothing else. None of them sends anything.
TACHES: dict[str, tuple[str, list[str]]] = {
    "collecte": ("Collecte du matin", ["jobhunter.programs.daily_pipeline", "--un-profil"]),
    "scan": ("Collecte des offres", ["jobhunter.sources", "--all"]),  # the desktop's first step
    "brouillons": ("Brouillons de relance", ["jobhunter.programs.follow_ups", "--brouillons"]),
    # + the offer's identity: its own follow-up draft, J+7 or J+10 (the offer drawer)
    "relance": ("Brouillon de relance", ["jobhunter.programs.follow_ups", "--brouillon-de"]),
    "regenerer_cv": ("Refaire les CV", ["jobhunter.programs.regenerate_docs", "--cv"]),
    "regenerer_lettres": ("Refaire les lettres", ["jobhunter.programs.regenerate_docs"]),
    # One pause on a rate limit, like the morning step 4b: what is left resumes at the
    # next check (_availability_audit.json). Four pauses kept the window busy up to
    # 2 h 45 on LinkedIn 429s after the morning batch (the user, 2026-12-16).
    "disponibilite": (
        "Contrôle des offres fermées",
        ["jobhunter.programs.availability_audit", "--supprime", "--pauses", "1"],
    ),
    "sites_carrieres": (
        "Offres des entreprises vues",
        ["jobhunter.sources", "--entreprises-vues"],
    ),
    "annuaire_workday": (
        "Annuaire Workday (Common Crawl)",
        ["jobhunter.sources.discovery", "--workday"],
    ),
    "documents_top": (
        "CV et lettres des 30 meilleures offres",
        ["jobhunter.programs.generate_docs", "--top", "30"],
    ),
    # after a change of places / of skills (the desktop app runs the same)
    "zones": ("Zones des offres mises à jour", ["jobhunter.scoring.zones", "--ecrire"]),
    "rescore": ("Recalculer les scores", ["jobhunter.programs.rescore_ats"]),
    "domaines": ("Domaines des offres", ["jobhunter.programs.reclassify_domains"]),
    # signed release, checked before it is installed (programs.update)
    "maj": ("Mise à jour de JobHunter", ["jobhunter.programs.update"]),
    # + the offer's URL, which generate_docs matches by substring
    "documents": ("CV et lettre de l'offre", ["jobhunter.programs.generate_docs", "--oid"]),
    # + an http(s) link pasted by the user: title, company, description → queue
    "ajout": ("Ajouter une offre", ["jobhunter.programs.add_offer", "--url"]),
    # + the offer's identity: its description fetched online (headless)
    "description": ("Description de l'offre", ["jobhunter.programs.scrape_desc", "--key"]),
}

# Interface languages, by code.
LANGUES = {"fr": "Français", "en": "English", "de": "Deutsch", "es": "Español"}

# Statuses the page may set on an application: the desktop's list ("" clears it).
STATUTS = ("à postuler", "à vérifier", "postulé", "relancé", "entretien", "refus", *ECARTEES)


class Tache:
    """One program started by a button, its output kept for the page to poll.

    Started through `stopping.lancer`: on « Stop », when the window closes or when the
    application dies, its input pipe closes and it stops cleanly (the availability
    check removes what it found closed first); killed with its children only if still
    there `stopping.DELAI_ARRET` seconds later.
    """

    def __init__(self, cle: str, libelle: str, cmd: list[str], cwd: Path) -> None:
        """Starts `cmd` without a console window; a thread reads its output."""
        self.cle, self.libelle = cle, libelle
        self.lignes: list[str] = []
        self.etapes: list[str] = []  # the « ▶ » step lines, kept whole (web.activity)
        self.code: int | None = None
        self.debut = time.time()
        self.proc = stopping.lancer(
            cmd,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        threading.Thread(target=self._lire, daemon=True).start()

    def _lire(self) -> None:
        assert self.proc.stdout is not None
        for ligne in self.proc.stdout:
            self.lignes.append(ligne.rstrip("\n"))
            if ligne.lstrip().startswith("▶"):
                self.etapes.append(ligne.strip())
            if len(self.lignes) > 500:
                del self.lignes[:100]
        self.code = self.proc.wait()

    def arreter(self) -> None:
        """Asks the program to stop (stopping.arreter)."""
        stopping.arreter(self.proc)

    def etat(self) -> dict[str, Any]:
        """What the task panel shows: label, last lines, finished or not, exit code.

        The panel shows `resume` (web.activity), in words; `lignes` serve only for the
        progress percentage and the update button's tooltip.
        """
        from jobhunter.web import activity

        return {
            "cle": self.cle,
            "resume": activity.resume(self.cle, self.etapes, self.lignes[-60:]),
            "libelle": self.libelle,
            "lignes": [x for x in self.lignes if x.strip()][-8:],
            "fini": self.code is not None,
            "code": self.code,
            "duree": int(time.time() - self.debut),
        }


# --- Profile and search, edited ----------------------------------------------------------


def _textes(v: Any) -> list[str]:
    """A list of non-empty strings from whatever the page sent."""
    return [str(x).strip() for x in (v if isinstance(v, list) else []) if str(x).strip()]


def _entrees(v: Any) -> list[str]:
    """Words of a list as typed, repeats removed: NOT stripped.

    A space can be meant: the synonym "ia " finds "IA " but not "social", "git " not
    "digital". Stripping it, as the desktop's skill editor does, widens the match.
    """
    vus: dict[str, None] = {}
    for x in v if isinstance(v, list) else []:
        s = str(x)
        if s.strip() and s.lower() not in {k.lower() for k in vus}:
            vus[s] = None
    return list(vus)


def _lieu(e: Any) -> Any:
    """A zone entry the page sent back: a catalogue key, or a declared sector; else None."""
    from jobhunter import search_settings as rs

    return rs.entree_lieu(e)


_GARDEES = "Ces offres ont une candidature : elles restent dans la file avec leur annonce."


def _hors_suivi(oids: set[str]) -> tuple[set[str], int]:
    """The offers that may leave the queue (applications.hors_suivi)."""
    from jobhunter.storage import applications

    return applications.hors_suivi(oids)


def _ecrire_json(f: Path, donnees: Any) -> None:
    """Atomic write, the way search_settings writes sources_config.json."""
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def _version_installee() -> str:
    """The running JobHunter's version.

    The compiled application (installer, Store) carries no pip metadata: its version is
    the VERSION file shipped with it. Reading only the metadata showed « ? » there, and
    offered every release as new (the user, 2026-10-29).
    """
    from importlib.metadata import PackageNotFoundError, version

    from jobhunter import frozen

    if frozen.est_gele():
        from jobhunter.programs import update

        v = update.version_locale()
        return v if v != "0" else "?"
    try:
        return version("jobhunter")
    except PackageNotFoundError:
        return "?"


# A small Windows window with the step and a percentage bar, for the scripts that run
# once the application is closed (the user, 2026-11-06: uninstalling showed nothing,
# the window just vanished). Texts come translated by environment variables (JH_T_*,
# _textes_progres); without a desktop (no WinForms) the steps run all the same.
_FENETRE = r"""
$F = $null
try {
  if ($env:JH_SANS_FENETRE) { throw 'no window' }  # the tests
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  [System.Windows.Forms.Application]::EnableVisualStyles()
  $F = New-Object System.Windows.Forms.Form
  $F.Text = $env:JH_T_TITRE
  $F.ClientSize = New-Object System.Drawing.Size(500, 128)
  $F.FormBorderStyle = 'FixedDialog'; $F.MaximizeBox = $false; $F.MinimizeBox = $false
  $F.StartPosition = 'CenterScreen'; $F.TopMost = $true; $F.ShowInTaskbar = $true
  $F.Font = New-Object System.Drawing.Font('Segoe UI', 10)
  if ($env:JH_ICONE -and (Test-Path -LiteralPath $env:JH_ICONE)) {
    try { $F.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($env:JH_ICONE) } catch {}
  }
  $L = New-Object System.Windows.Forms.Label
  $L.SetBounds(20, 16, 460, 24); $L.AutoEllipsis = $true
  $B = New-Object System.Windows.Forms.ProgressBar
  $B.SetBounds(20, 46, 400, 20); $B.Style = 'Continuous'
  $P = New-Object System.Windows.Forms.Label
  $P.SetBounds(426, 46, 54, 20); $P.TextAlign = 'MiddleRight'
  $K = New-Object System.Windows.Forms.Button
  $K.SetBounds(380, 84, 100, 30); $K.Text = $env:JH_T_FERMER; $K.Visible = $false
  $K.Add_Click({ $F.Close() })
  $F.Controls.AddRange(@($L, $B, $P, $K))
  $F.Show()
} catch { $F = $null }
function Etape([int]$pct, [string]$texte) {
  if ($null -eq $F -or $F.IsDisposed) { return }
  if ($texte) { $L.Text = $texte }
  $B.Value = [Math]::Max(0, [Math]::Min(100, $pct)); $P.Text = "$($B.Value) %"
  [System.Windows.Forms.Application]::DoEvents()
}
function Fin([string]$texte, [bool]$echec) {
  if ($null -eq $F -or $F.IsDisposed) { return }
  $L.Text = $texte
  if (-not $echec) { $B.Value = 100; $P.Text = '100 %' }
  $K.Visible = $true; $F.AcceptButton = $K
  $limite = (Get-Date).AddSeconds($(if ($echec) { 120 } else { 6 }))
  while (-not $F.IsDisposed -and $F.Visible -and (Get-Date) -lt $limite) {
    [System.Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 100
  }
  if (-not $F.IsDisposed) { $F.Close() }
}
function Attendre([System.Diagnostics.Process]$proc, [string]$fichier, [int]$de, [int]$a) {
  # The bar creeps from $de toward $a while the process (and its copy) works: the
  # installer's uninstaller restarts from a temporary copy and deletes itself last.
  $pct = [double]$de; $limite = (Get-Date).AddMinutes(5)
  while ((Get-Date) -lt $limite) {
    $vivant = $proc -and -not $proc.HasExited
    if (-not $vivant -and -not ($fichier -and (Test-Path -LiteralPath $fichier))) { break }
    $pct += ($a - $pct) * 0.04; Etape ([int]$pct) ''
    Start-Sleep -Milliseconds 150
  }
}
Etape 5 $env:JH_T_FERMETURE
try { Wait-Process -Id ([int]$env:JH_PID) -Timeout 120 -ErrorAction Stop } catch {}
Add-Type -AssemblyName Microsoft.VisualBasic
"""


# Waits for the application to close, then sends its data folder to the Recycle Bin.
# Values come by environment variables, never pasted into the script.
_CORBEILLE = (
    _FENETRE
    + r"""
try {
  Etape 30 $env:JH_T_DONNEES
  [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory(
    $env:JH_DOSSIER, 'OnlyErrorDialogs', 'SendToRecycleBin')
  Fin $env:JH_T_FINI $false
} catch { Fin "$($env:JH_T_ECHEC) $($_.Exception.Message)" $true }
"""
)


# Waits for the application to close, sends its data to the Recycle Bin (when it may),
# then removes the application: the Store package, or the installer's uninstaller run
# silently (its own question about the data is not asked then: it was asked here).
_DESINSTALLER = (
    _FENETRE
    + r"""
try {
  if ($env:JH_DOSSIER -and (Test-Path -LiteralPath $env:JH_DOSSIER)) {
    Etape 20 $env:JH_T_DONNEES
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory(
      $env:JH_DOSSIER, 'OnlyErrorDialogs', 'SendToRecycleBin')
  }
  if ($env:JH_LIEN -and (Test-Path -LiteralPath $env:JH_LIEN)) {
    Remove-Item -LiteralPath $env:JH_LIEN -Force
  }
  Etape 45 $env:JH_T_RETRAIT
  if ($env:JH_FAMILLE) {
    Get-AppxPackage | Where-Object PackageFamilyName -eq $env:JH_FAMILLE | Remove-AppxPackage
  } else {
    $u = Start-Process -FilePath $env:JH_DESINSTALLEUR -PassThru `
      -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
    Attendre $u $env:JH_DESINSTALLEUR 45 95
  }
  Fin $env:JH_T_FINI $false
} catch { Fin "$($env:JH_T_ECHEC) $($_.Exception.Message)" $true }
"""
)


def _textes_progres(**cles: str) -> dict[str, str]:
    """The progress window's texts (_FENETRE) in the interface language, as JH_T_*."""
    from jobhunter.web import i18n

    try:
        textes = i18n.catalogue(i18n.langue())["textes"]
    except Exception:  # noqa: BLE001 : French rather than no window at all
        avalee()
        textes = {}
    cles = {"FERMER": "Fermer", "FERMETURE": "Fermeture de JobHunter…", **cles}
    from jobhunter import frozen

    icone = sys.executable if frozen.est_gele() else ""
    return {"JH_ICONE": icone} | {f"JH_T_{k}": str(textes.get(v, v)) for k, v in cles.items()}


def _setup_silencieux() -> bool:
    """The installer's copy: its updates download in the background (setup_update)."""
    from jobhunter import setup_update

    return setup_update.concerne()


def _desinstalleur() -> dict[str, str] | None:
    """How « Désinstaller JobHunter » removes this installation, None when it cannot.

    The Store package by its family name; the installer's copy by the unins000.exe
    beside JobHunter.exe. A source or pip installation has neither: pip uninstalls it.
    """
    from jobhunter import frozen
    from jobhunter.programs import sandbox

    if not frozen.est_gele() or sandbox.actif():
        return None  # the sandbox (3.85) never removes the real installation
    famille = frozen.famille_msix()
    if famille:
        from jobhunter.programs import shortcut

        # the desktop icon made at the first start (shortcut.bureau_msix): ours to remove
        lien = shortcut.dossier_bureau() / "JobHunter.lnk"
        return {"JH_FAMILLE": famille, "JH_LIEN": str(lien) if lien.is_file() else ""}
    exe = Path(sys.executable).with_name("unins000.exe")
    return {"JH_DESINSTALLEUR": str(exe)} if exe.is_file() else None


def _dossier_effacable() -> Path | None:
    """The data folder « Effacer mes données » may remove, None when there is none.

    Only the installed application's own folder (Documents/JobHunter): never a folder
    named by JOBHUNTER_RACINE, nor a source or pip installation's, which may hold
    anything else (a git repository, the author's own files).
    """
    from jobhunter import frozen, profiles

    if not frozen.est_gele():
        return None
    dossier = profiles.principale().resolve()
    defauts = {
        (Path.home() / "Documents" / "JobHunter").resolve(),
        (frozen.documents() / "JobHunter").resolve(),
    }
    return dossier if dossier in defauts and dossier.is_dir() else None


def _derniere_version(timeout: float = 6) -> str:
    """The latest release tag of the public repository, "" when offline."""
    import urllib.request

    req = urllib.request.Request(
        "https://api.github.com/repos/Grisbix/JobHunter/releases/latest",
        headers={"User-Agent": "JobHunter-web", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310 : fixed https URL
            return str(json.loads(r.read()).get("tag_name") or "").removeprefix("v")
    except (OSError, ValueError):
        return ""


def _beta() -> bool:
    """Has this copy asked for the test releases too (programs.update.beta)?"""
    from jobhunter.programs import update

    return update.beta()


def _signee(version: str, timeout: float = 6) -> bool:
    """Is the author's signature of `version` published (the release asset)?

    A release exists as soon as it is merged, before the author signs it: offering it
    then led to "pas encore signée" on the click (programs.update.prete).
    """
    import urllib.request

    from jobhunter import signature

    url = f"https://github.com/Grisbix/JobHunter/releases/download/v{version}/{signature.FICHIER}"
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "JobHunter-web"})
    try:
        with urllib.request.urlopen(req, timeout=timeout):  # nosec B310 : fixed https URL
            return True
    except (OSError, ValueError):
        return False


def _plus_recente(a: str, b: str) -> bool:
    """Is version `a` more recent than `b`? ("3.28.0" > "3.27.2")."""

    def cle(v: str) -> tuple[int, ...]:
        return tuple(int(x) if x.isdigit() else 0 for x in v.strip().split("."))

    return bool(a) and cle(a) > cle(b)


def bureau_a_distance() -> bool:
    """True in a Remote Desktop session (Windows' SM_REMOTESESSION).

    There every frame is encoded and sent over the network, at about 30 per second:
    the frosted panels and the blurred backdrop are redrawn and sent with each scroll
    (the user's session, 2026-10-28: « je trouve ça lent »).
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))  # type: ignore[attr-defined,unused-ignore]
    except (AttributeError, OSError):
        return False


class Api(PanneauxApi, AtelierApi, MetiersApi, CandidatureApi, FondApi, BienvenueApi):
    """Methods the page calls through `window.pywebview.api`.

    Nothing here writes to the queue, the applications or the profile; only the
    display settings are saved.
    """

    # Set by __main__ once the window exists; private, so pywebview does not expose it.
    _fenetre: Any = None
    _basculer: Any = None  # full screen <-> rounded window
    _plein: Any = None  # () -> bool: is the window full screen
    _rect: Any = None  # () -> (x, y, w, h) | None: the window's place, for the next one
    _devant: Any = None  # () -> None: keeps the window above the one opening under it
    _relais = ""  # a profile switch's file: written once the first screen is drawn
    # Applies a backdrop by name, see FONDS. Not `_fond`: that is the background loop
    # (web.background), which this attribute overwrote — every fond_etat call failed
    # and the background's news never reached the page (found 2026-10-28).
    _toile: Any = None
    _tache: Tache | None = None
    # The installer of a newer version, downloaded and checked (setup_update): (path, version)
    _setup_pret: tuple[Path, str] | None = None
    # The Store's update, downloaded and waiting for the window to close (store_update)
    _store_pret = False

    def __init__(self) -> None:
        """An empty cache: each data file is read on first use."""
        self._cache: dict[str, tuple[float, Any]] = {}
        # One reader per file: the page's first call waits for the start-up read
        # (_prechauffer) instead of reading the same file a second time.
        self._verrous: dict[str, threading.RLock] = {}
        self._propositions: list[Any] = []  # last email suggestions, applied by index
        # Undo (the desktop's Ctrl+Z): per gesture, each application as it was before.
        self._annuler: list[list[tuple[str, dict[str, Any]]]] = []

    # Data, reloaded only when its file changed.
    def _lire(self, cle: str, fichier: Path, charger: Any) -> Any:
        with self._verrous.setdefault(cle, threading.RLock()):
            try:
                mtime = fichier.stat().st_mtime
            except OSError:
                mtime = 0.0
            vu = self._cache.get(cle)
            if vu is None or vu[0] != mtime:
                vu = (mtime, charger())
                self._cache[cle] = vu
            return vu[1]

    def _prechauffer(self) -> None:
        """Reads the queue and the applications while the window starts (__main__).

        The first screen waited for them: 0.3 s for 17 000 offers, read only once the
        page had loaded, after a second of WebView2 starting with Python idle (the user,
        2026-11-05: « regarde le temps d'ouverture de l'app »).
        """
        try:
            file = self._file()
            self._suivi()
            # Then each place's country and region, cached: the offers screen's first
            # page spent 0.86 s on them (6 685 places, 2026-11-11).
            for lieu in {str(o.get("localisation") or "") for o in file}:
                _region(lieu)
        except Exception:  # noqa: BLE001 — the page reads them again and says what failed
            avalee()

    def _file(self) -> list[Any]:
        from jobhunter.storage import queue

        return self._lire("file", queue.fichier(), lambda: queue.charger(descriptions=False))

    def _suivi(self) -> Mapping[str, Any]:
        from jobhunter.storage import applications

        return self._lire("suivi", applications.CHEMIN, applications.charger)

    def _descriptions(self) -> Mapping[str, str]:
        from jobhunter.storage import queue

        # The database holds both: its time stands for the descriptions too.
        f = queue.fichier() if queue.base().is_file() else queue.DESCRIPTIONS
        return self._lire("desc", f, queue._lire_descriptions)

    def _description(self, ident: str) -> str:
        """The text of one posting: one row of the database, not all of them.

        Reading every text to show one sheet took 0.9 s and held 165 MB for 19 469
        postings, again after each write to the queue (measured 2026-11-10). The
        statistics panel still needs them all (`_descriptions`).
        """
        from jobhunter.storage import queue

        if queue.base().is_file():
            return queue.description(ident)
        # The 2.x layout keeps them in one JSON file: read once per change, as before.
        return self._descriptions().get(ident, "")

    # Screens.
    def tableau(self) -> dict[str, Any]:
        """The home screen data, from the real queue and applications."""
        from jobhunter.links import existe

        d = tableau(self._file(), self._suivi())
        seuil = seuil_bon()  # once: it reads the profile, and was called per offer
        bonnes = [o for o in self._file() if (o.get("fit") or 0) >= seuil]
        prets = sum(1 for o in bonnes if existe(o.get("cv")) and existe(o.get("lettre")))
        d["documents"] = {
            "seuil": seuil,
            "bonnes": len(bonnes),
            "prets": prets,
            "a_preparer": len(bonnes) - prets,
        }
        d["a_trier"] = self.a_trier()["total"]
        from jobhunter import alerts, collect_state

        d["alertes"] = alerts.recentes(collect_state.lire().get("alertes"))
        from jobhunter import api_keys, root
        from jobhunter.sources import countries

        nom = api_keys.conseillee(root.dossier_cles(), countries.maison())
        if not cle_du_jour(bool(d["a_trier"] or d.get("a_postuler"))):
            nom = None
        d["cle_conseillee"] = (
            {
                "nom": nom,
                "libelle": api_keys.CLES[nom].libelle,
                "obtenir": api_keys.CLES[nom].obtenir,
            }
            if nom
            else None
        )
        return d

    # Saved views of the offers screen and its columns (web.saved_views).
    def vues(self) -> dict[str, Any]:
        """The saved views and the visible columns."""
        from jobhunter.web import saved_views

        return saved_views.lire()

    def enregistrer_vue(self, nom: str, filtres: dict[str, Any]) -> dict[str, Any]:
        """Keeps the screen's filters and sort under a name (same name: replaced)."""
        from jobhunter.web import saved_views

        if not saved_views.enregistrer(nom, filtres):
            return {"ok": False, "erreur": "Donne un nom à la vue"}
        return {"ok": True}

    def supprimer_vue(self, nom: str) -> dict[str, Any]:
        """Forgets a saved view (the offers are not touched)."""
        from jobhunter.web import saved_views

        if not saved_views.supprimer(nom):
            return {"ok": False, "erreur": "Vue inconnue"}
        return {"ok": True}

    def memoriser_colonnes(self, colonnes: list[str]) -> dict[str, Any]:
        """Remembers the visible columns for the next start."""
        from jobhunter.web import saved_views

        if not saved_views.memoriser_colonnes(colonnes):
            return {"ok": False, "erreur": "Garde au moins une colonne"}
        return {"ok": True}

    def offres(self, filtres: dict[str, Any] | None = None) -> dict[str, Any]:
        """One page of the offers screen; filtres: texte, zone, fit_min, statut, tri, page, par_page, jours."""
        f = filtres or {}
        d = offres(
            self._file(),
            self._suivi(),
            texte=str(f.get("texte") or ""),
            zone=sorted(_choix(f.get("zone"))),
            fit_min=float(f.get("fit_min") or 0),
            statut=str(f.get("statut") or "à traiter"),
            domaine=sorted(_choix(f.get("domaine"))),
            contrat=sorted(_choix(f.get("contrat"))),
            pays=sorted(_choix(f.get("pays"))),
            region=sorted(_choix(f.get("region"))),
            tri=str(f.get("tri") or "fit"),
            page=int(f.get("page") or 0),
            par_page=_par_page(f.get("par_page")),
            jours=int(f.get("jours") or 0),
        )
        # The season and the housing, for the page's seasonal offers alone: each reads its text.
        from jobhunter.scoring import season

        for o in d["lignes"]:
            if o["contrat"] == "Saisonnier":
                o["saison"] = season.lire({**o, "description": self._description(o["id"])})
        return d

    def offre(self, ident: str) -> dict[str, Any] | None:
        """The detail sheet of one offer, by its "entreprise|poste" identity."""
        from jobhunter.web import opened

        for o in self._file():
            if _oid(o) == ident:
                opened.noter(ident)
                return fiche(o, self._suivi(), self._description(ident))
        return None

    def a_trier(self) -> dict[str, Any]:
        """The daily triage: good offers of the last TRI_JOURS days, never opened, best first.

        One at a time, keep or set aside (the user went through 2 855 offers at 8 or
        more in a table, 2026-11-03). Opening one, here or elsewhere, takes it out.
        """
        from jobhunter.scoring import ranking
        from jobhunter.web import opened

        vues = opened.lire()
        suivi = self._suivi()
        seuil = seuil_bon()
        depuis = (date.today() - timedelta(days=TRI_JOURS)).isoformat()
        # The RANK, not the bare fit (2026-12-22): the profile's contract and zone
        # bonuses (`classement`) brought V.I.E. offers up everywhere but here, and a
        # V.I.E. in finance scored 6 — the user's main target — never showed.
        r = ranking.reglages()
        nouvelles = [
            o
            for o in self._file()
            if (m := _RX_SCAN.match(str(o.get("statut") or "")))
            and m.group(1) >= depuis
            and ranking.niveau(o, r) >= seuil
            and _oid(o) not in vues
            and not (suivi.get(_oid(o)) or {}).get("s")
        ]
        nouvelles.sort(
            key=lambda o: (-ranking.niveau(o, r), -ranking.rang(o, r), str(o.get("statut") or ""))
        )
        # Passed ones last, in the order they were passed.
        rang = {k: i for i, k in enumerate(opened.passees())}
        nouvelles.sort(key=lambda o: rang.get(_oid(o), -1))
        return {"total": len(nouvelles), "ids": [_oid(o) for o in nouvelles[:100]]}

    def passer(self, ident: str) -> dict[str, Any]:
        """« Passer » in the daily triage: the offer comes back after the others, unchanged."""
        from jobhunter.web import opened

        return {"ok": opened.passer(ident)}

    def _archivables(self, jours: int) -> list[str]:
        """What nobody will read again: old, under the threshold, never opened, never applied."""
        from jobhunter.scoring import ranking
        from jobhunter.web import opened

        vues = opened.lire()
        suivi = self._suivi()
        seuil = seuil_bon()
        r = ranking.reglages()  # an offer the triage calls good is not one to archive
        limite = (date.today() - timedelta(days=max(14, int(jours)))).isoformat()
        ids = []
        for o in self._file():
            m = _RX_SCAN.match(str(o.get("statut") or ""))
            k = _oid(o)
            if (
                m
                and m.group(1) < limite
                and ranking.niveau(o, r) < seuil
                and k not in vues
                and k not in suivi
            ):
                ids.append(k)
        return ids

    def archivables(self, jours: int = 60) -> int:
        """How many offers « Archiver les vieilles offres » would take out."""
        return len(self._archivables(jours))

    def archiver(self, jours: int = 60) -> dict[str, Any]:
        """Old offers never opened leave the queue, copied first to _corbeille/ (supprimer).

        A button, not a nightly job: opened offers are counted only since 3.80, so the
        first run would take every old offer, read or not, without asking.
        """
        ids = self._archivables(jours)
        if not ids:
            return {"ok": True, "n": 0, "gardees": 0}
        return self.supprimer(ids)

    def candidatures(self) -> dict[str, Any]:
        """The applications board, each card knowing whether its follow-up draft exists."""
        d = candidatures(self._file(), self._suivi())
        dossier = _dossier_relances()
        noms = [_compact(p.stem) for p in dossier.glob("*.txt")] if dossier.is_dir() else []
        for c in d["colonnes"]:
            for e in c["entrees"]:
                cle = _compact(e["entreprise"])
                e["brouillon"] = bool(cle) and any(cle in n for n in noms)
        return d

    def relances(self) -> dict[str, Any]:
        """Follow-ups due, and the drafts already written in Letters/Follow_ups."""
        dossier = _dossier_relances()
        brouillons = []
        if dossier.is_dir():
            for p in sorted(dossier.glob("*.txt"), key=lambda p: -p.stat().st_mtime):
                brouillons.append(
                    {
                        "nom": p.name,
                        "titre": p.stem.replace("_", " "),
                        "date": datetime.fromtimestamp(p.stat().st_mtime).date().isoformat(),
                    }
                )
        d = tableau(self._file(), self._suivi())
        return {"dues": d["relances_toutes"], "brouillons": brouillons[:60]}

    def brouillon(self, nom: str) -> str:
        """The text of one follow-up draft; only a plain file name of that folder."""
        if not re.fullmatch(r"[^\\/:*?\"<>|]+\.txt", nom or ""):
            return ""
        try:
            return (_dossier_relances() / nom).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    def documents(self, filtres: dict[str, Any] | None = None) -> dict[str, Any]:
        """CVs and letters made per offer, most recent first, filtered by text.

        One line per document: its .docx (the text to change) and its .pdf (what is
        sent) are the same CV, listed twice before 3.35. `dossiers` says where they are.
        """
        f = filtres or {}
        mots = [m for m in str(f.get("texte") or "").lower().split() if m]
        seul = f.get("genre")  # "CV" or "Lettre"; anything else: both
        # Whose document is it: the offer whose cv/lettre points to it, and its status
        # (the screen listed file names only; « which ones did I send? », 2026-11-03).
        suivi = self._suivi()
        a_qui: dict[str, tuple[str, str]] = {}
        for o in self._file():
            for champ in ("cv", "lettre"):
                if o.get(champ):
                    k = _oid(o)
                    a_qui[Path(str(o[champ])).stem.lower()] = (
                        k,
                        (suivi.get(k) or {}).get("s") or "",
                    )
        en_cours = bool(f.get("en_cours"))
        par_doc: dict[tuple[str, str], dict[str, Any]] = {}
        # How many exist, whatever the filters: « Refaire » shows only when there is
        # something to redo (the user, 2026-10-28).
        existants: dict[str, set[str]] = {"CV": set(), "Lettre": set()}
        for genre, dossier in _dossiers_documents().items():
            if not dossier.is_dir():
                continue
            # os.scandir, not Path.iterdir: Windows gives each file's date with the
            # listing, where p.stat() asked the disk again for each of 11 000 documents
            # (0.14 s of this screen's 0.42 s, 2026-11-15).
            with os.scandir(dossier) as entrees:
                documents = [(e.name, e.path, e.stat().st_mtime) for e in entrees]
            for nom_fichier, chemin, modifie in documents:
                stem, suffixe = os.path.splitext(nom_fichier)
                suffixe = suffixe.lower()
                if suffixe not in (".pdf", ".docx"):
                    continue
                cle = stem.lower()
                existants.setdefault(genre, set()).add(cle)
                if seul in ("CV", "Lettre") and genre != seul:
                    continue
                if mots and not all(m in cle for m in mots):
                    continue
                offre, statut = a_qui.get(cle, ("", ""))
                if en_cours and statut not in ENVOYEES:
                    continue
                date = datetime.fromtimestamp(modifie).date().isoformat()
                # Windows ignores case: « CV_X.pdf » and « cv_x.docx » are one document.
                d = par_doc.setdefault(
                    (genre, cle),
                    {
                        "genre": genre,
                        "nom": stem.replace("_", " "),
                        "date": date,
                        "offre": offre,
                        "statut": statut,
                    },
                )
                d["date"] = max(d["date"], date)
                d[suffixe[1:]] = chemin
        fichiers = [
            {
                **{k: v for k, v in d.items() if k not in ("docx", "pdf")},
                "chemin": d.get("docx") or d["pdf"],
                "modifiable": "docx" in d,
            }
            for d in par_doc.values()
        ]
        fichiers.sort(key=lambda x: x["date"], reverse=True)
        page = max(0, int(f.get("page") or 0))
        return {
            "total": len(fichiers),
            "existants": {g: len(s) for g, s in existants.items()},
            "page": page,
            "pages": max(1, -(-len(fichiers) // PAR_PAGE)),
            "fichiers": fichiers[page * PAR_PAGE : (page + 1) * PAR_PAGE],
            "dossiers": [{"genre": g, "chemin": str(d)} for g, d in _dossiers_documents().items()],
        }

    def ouvrir_dossier_documents(self, genre: str) -> bool:
        """Opens the folder of the CVs or of the letters made per offer in the Explorer."""
        d = _dossiers_documents().get(genre)
        if d is None or not d.is_dir():
            return False
        os.startfile(d)  # type: ignore[attr-defined,unused-ignore]  # nosec B606
        return True

    def profil(self) -> dict[str, Any]:
        """What the profile says, without the application form fields."""
        from jobhunter import profile, search_settings

        p = profile.charger()
        ident = p.get("identite") or {}
        reg = search_settings.lire(p)
        sc = p.get("scoring") or {}
        return {
            "identite": {
                k: ident.get(k) or "" for k in ("prenom", "nom", "ville", "email", "linkedin")
            },
            "langues": p.get("langues_parlees") or [],
            "domaines": [
                {"libelle": d.get("libelle") or d.get("cle") or "", "cle": d.get("cle") or ""}
                for d in (p.get("domaines") or [])
            ],
            "competences": list((p.get("competences") or {}).keys()),
            "outils": list((p.get("termes") or {}).keys()),
            "prioritaires": [search_settings.libelle_lieu(e) for e in reg.prioritaires or []],
            "secondaires": [search_settings.libelle_lieu(e) for e in reg.secondaires or []],
            "garder": reg.garder,
            "ecarter": reg.ecarter,
            "scoring": {
                k: sc.get(k)
                for k in (
                    "cible_score",
                    "plafond_complement",
                    "plafond_sans_coeur",
                    "plafond_second",
                )
                if k in sc
            },
        }

    def sources(self) -> dict[str, Any]:
        """Collection keywords, career-site slugs, exclusions and the yield of each source."""
        import json

        from jobhunter import root

        donnees = root.scripts()
        try:
            conf = json.loads((donnees / "sources_config.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            conf = {}
        from jobhunter.sources import seasonal

        lignes = []
        try:
            texte = (donnees / root.nom("_rendement.jsonl")).read_text(encoding="utf-8")
        except OSError:
            texte = ""
        for t in texte.splitlines():
            try:
                lignes.append(json.loads(t))
            except ValueError:
                continue
        slugs = conf.get("ats_slugs") or {}
        return {
            "mots_cles": conf.get("keywords") or [],
            "saisonnier": seasonal.actif(),
            "ats": {k: len(v) if isinstance(v, (list, dict)) else 1 for k, v in slugs.items()},
            "contrats_exclus": conf.get("contrats_exclus") or [],
            "pays_exclus": conf.get("pays_exclus") or [],
            "rendement": rendement(lignes),
        }

    def maintenance(self) -> dict[str, Any]:
        """Engine version, last collection, backups and data sizes."""
        import json

        from jobhunter import frozen, root

        donnees = root.scripts()
        v = _version_installee()
        try:
            c = json.loads((donnees / "_derniere_collecte.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            c = {}
        sauvegardes = root.dans(donnees, "_sauvegardes")
        tailles = []
        for nom in (
            "queue.sqlite3",
            "apply_queue.json",
            "descriptions.json",
            root.nom("suivi.json"),
        ):
            p = donnees / nom
            if p.exists():
                tailles.append({"nom": nom, "octets": p.stat().st_size})
        jours = (
            sorted((p.name for p in sauvegardes.iterdir() if p.is_dir()), reverse=True)[:7]
            if sauvegardes.is_dir()
            else []
        )
        collecte = {k: c.get(k) for k in ("etat", "debut", "fin", "code", "dernier_succes")}
        collecte["erreurs"] = len(c.get("erreurs") or [])
        collecte["alertes"] = c.get("alertes") or []
        return {
            "version": v,
            "effacable": _dossier_effacable() is not None,
            "desinstallable": _desinstalleur() is not None,
            "collecte": collecte,
            "sauvegardes": jours,
            "tailles": tailles,
            "offres": len(self._file()),
            "candidatures": sum(1 for e in self._suivi().values() if e.get("s")),
            # « Candidatures 49 » counted the offers set aside too; the board showed 19
            # and the home 15 (2026-11-03). Sent = left the user's hands.
            "envoyees": sum(1 for e in self._suivi().values() if e.get("s") in ENVOYEES),
            "archivables": self.archivables(),
            # The Store installs its own updates: no test releases there.
            "beta": None if frozen.paquet_msix() else _beta(),
        }

    def regler_beta(self, oui: bool) -> dict[str, Any]:
        """« Recevoir les versions de test » (3.85): GitHub pre-releases, signed too."""
        from jobhunter import frozen
        from jobhunter.programs import update

        if frozen.paquet_msix():
            return {"ok": False, "erreur": "Le Store installe ses propres mises à jour."}
        return {"ok": True, "beta": update.regler_beta(bool(oui))}

    def reglages(self) -> dict[str, Any]:
        """The display settings: window backdrop and glass strength."""
        return lire_reglages()

    def session(self) -> dict[str, Any]:
        """Is the window seen through Remote Desktop (no blurs)? In the sandbox (a badge)?"""
        from jobhunter.programs import sandbox

        return {"distance": bureau_a_distance(), "bac_a_sable": sandbox.actif()}

    def textes(self) -> dict[str, Any]:
        """The interface language and its catalogue, for app.js (jobhunter.web.i18n)."""
        from jobhunter.web import i18n

        return i18n.catalogue(i18n.langue())

    def regler(self, valeurs: dict[str, Any]) -> dict[str, Any]:
        """Saves the display settings; a new backdrop applies at once."""
        r = ecrire_reglages(valeurs)
        if self._toile:
            self._toile(r["fond"])
        return r

    # Profile and search, edited: the same functions as the desktop app's panels
    # (search_settings, skills_settings): checked first, previous profile kept as .bak.
    def _profil_brut(self) -> dict[str, Any]:
        from jobhunter import profile

        return dict(json.loads(Path(profile.FICHIER).read_text(encoding="utf-8")))

    def _ecrire_profil(self, nouveau: dict[str, Any]) -> str:
        from jobhunter import profile, search_settings

        bak = search_settings.ecrire(Path(profile.FICHIER), nouveau)
        profile.recharger()
        return bak.name

    def recherche(self) -> dict[str, Any]:
        """Collection keywords, titles kept and set aside, places, as the page edits them."""
        from jobhunter import search_settings as rs

        p = self._profil_brut()
        r = rs.lire(p)

        def lieux(v: list[Any] | None) -> list[dict[str, Any]]:
            return [
                {"entree": e, "libelle": rs.libelle_lieu(e), "genre": rs.genre_lieu(e)}
                for e in v or []
            ]

        return {
            "mots_cles": rs.mots_cles_collecte(p),
            "garder": rs.eclater(r.garder),
            "ecarter": rs.eclater(r.ecarter),
            "prioritaires": lieux(r.prioritaires),
            "secondaires": lieux(r.secondaires),
        }

    def lieux(self, texte: str) -> list[dict[str, Any]]:
        """Places matching what is typed: the catalogue, then the text as a free place."""
        from jobhunter import search_settings as rs

        return [rs.vue_lieu(e, lib) for e, lib in rs.chercher_lieux(str(texte or ""))]

    def enregistrer_recherche(self, d: dict[str, Any]) -> dict[str, Any]:
        """Saves the search (profile + sources_config keywords); new places re-zone the queue."""
        from jobhunter import search_settings as rs

        def places(cle: str) -> list[Any]:
            return [x for x in (_lieu((e or {}).get("entree")) for e in d.get(cle) or []) if x]

        p = self._profil_brut()
        avant = rs.lire(p)
        mots, garder, ecarter = (_entrees(d.get(k)) for k in ("mots_cles", "garder", "ecarter"))
        # A list left as it was keeps its form in the file: the page shows "re:(a|b)" as
        # one word per line (eclater), which would otherwise be rewritten at each save.
        mots_changes = mots != rs.mots_cles_collecte(p)
        r = rs.Reglages(
            mots_cles=mots if mots_changes else avant.mots_cles or mots,
            garder=avant.garder if garder == rs.eclater(avant.garder) else garder,
            ecarter=avant.ecarter if ecarter == rs.eclater(avant.ecarter) else ecarter,
            prioritaires=places("prioritaires"),
            secondaires=places("secondaires"),
        )
        if erreurs := rs.valider(r):
            return {"ok": False, "erreurs": erreurs}
        bak = self._ecrire_profil(rs.appliquer(p, r))
        if mots_changes:
            rs.ecrire_mots_cles(r.mots_cles)  # what the collection reads
        zones = (avant.prioritaires, avant.secondaires) != (r.prioritaires, r.secondaires)
        if zones:
            self.lancer("zones")  # the Zone column follows the new places
        return {"ok": True, "bak": bak, "zones": zones}

    def competences(self) -> dict[str, Any]:
        """The skills, the axes they count for, and which are CV base skills (not removable)."""
        from jobhunter import skills_settings as sk

        p = self._profil_brut()
        base = set(p.get("competences_de_base") or [])
        return {
            "axes": sk.axes(p),
            "liste": [
                {
                    "nom": c.nom,
                    "axes": c.axes,
                    "synonymes": c.synonymes,
                    "en": c.en,
                    "base": c.nom in base,
                }
                for c in sk.lire(p)
            ],
        }

    def enregistrer_competences(self, liste: list[dict[str, Any]]) -> dict[str, Any]:
        """Saves the skills; what the page does not show (prose_fr…) is kept by name."""
        from jobhunter import skills_settings as sk

        p = self._profil_brut()
        autres = {c.nom: c.autres for c in sk.lire(p)}
        nouvelles = []
        for x in liste if isinstance(liste, list) else []:
            nom = str(x.get("nom") or "").strip()
            nouvelles.append(
                sk.Competence(
                    nom=nom,
                    axes=_textes(x.get("axes")),
                    synonymes=_entrees(x.get("synonymes")),
                    en=str(x.get("en") or "").strip(),
                    autres=dict(autres.get(nom, {})),
                )
            )
        if erreurs := sk.valider(nouvelles, p):
            return {"ok": False, "erreurs": erreurs}
        return {"ok": True, "bak": self._ecrire_profil(sk.appliquer(p, nouvelles))}

    def enregistrer_identite(self, d: dict[str, Any]) -> dict[str, Any]:
        """Saves name, town, email, LinkedIn and the languages spoken."""
        p = self._profil_brut()
        ident = dict(p.get("identite") or {})
        for k in ("prenom", "nom", "ville", "email", "linkedin"):
            if k in d:
                ident[k] = str(d.get(k) or "").strip()
        if not ident.get("prenom") or not ident.get("nom"):
            return {"ok": False, "erreurs": ["le prénom et le nom sont nécessaires (lettres, CV)"]}
        nouveau = json.loads(json.dumps(p))
        nouveau["identite"] = ident
        if "langues" in d:
            codes = [c.lower() for c in _textes(d.get("langues"))]
            if bad := [c for c in codes if not re.fullmatch(r"[a-z]{2}", c)]:
                return {
                    "ok": False,
                    "erreurs": [f"code de langue à deux lettres : {', '.join(bad)}"],
                }
            nouveau["langues_parlees"] = list(dict.fromkeys(codes))
        return {"ok": True, "bak": self._ecrire_profil(nouveau)}

    def enregistrer_saisonnier(self, oui: Any) -> dict[str, Any]:
        """Switches the search for seasonal work on or off, with its ranking bonus."""
        from jobhunter.sources import seasonal

        return {
            "ok": True,
            "bak": self._ecrire_profil(seasonal.regler(self._profil_brut(), bool(oui))),
        }

    def enregistrer_exclusions(self, d: dict[str, Any]) -> dict[str, Any]:
        """Saves the contracts and countries the collection leaves out (sources_config.json)."""
        from jobhunter import search_settings as rs

        f = rs._fichier_sources()
        try:
            conf = json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            conf = {}
        except (OSError, ValueError) as e:
            return {"ok": False, "erreurs": [f"sources_config.json illisible : {e}"]}
        for cle in ("contrats_exclus", "pays_exclus"):
            if cle in d:
                conf[cle] = list(dict.fromkeys(_textes(d.get(cle))))
        _ecrire_json(f, conf)
        return {"ok": True}

    # Statuses from emails: read an export the user chose, suggest, apply one by one.
    def lire_courriels(self, source: str) -> dict[str, Any]:
        """Reads the emails and returns the status suggestions; nothing is written here."""
        from jobhunter.mail import reading, statuses
        from jobhunter.storage import applications

        if source in ("mbox", "eml"):
            if self._fenetre is None:
                return {"ok": False, "erreur": "Il faut l'application pour choisir un fichier"}
            import webview

            if source == "mbox":
                choix = self._fenetre.create_file_dialog(
                    webview.FileDialog.OPEN,
                    file_types=("Courriels (*.mbox)", "Tous les fichiers (*.*)"),
                )
            else:
                choix = self._fenetre.create_file_dialog(webview.FileDialog.FOLDER)
            if not choix:
                return {"ok": False, "annule": True}
            chemin = Path(choix[0])
            lot = (
                (lambda: reading.depuis_mbox(chemin))
                if source == "mbox"
                else (lambda: reading.depuis_eml(chemin))
            )
        else:
            return {"ok": False, "erreur": f"Source inconnue : {source}"}
        try:
            tous = list(lot())
            self._propositions = statuses.propositions(tous, applications.charger())
        except Exception as e:  # noqa: BLE001 — shown to the user, never swallowed
            return {"ok": False, "erreur": echec(e)}
        champs = ("oid", "actuel", "propose", "raison", "de", "sujet", "le")
        return {
            "ok": True,
            "lus": len(tous),
            "propositions": [
                {k: str(getattr(x, k, "")) for k in champs} for x in self._propositions
            ],
        }

    def appliquer_proposition(self, i: int) -> dict[str, Any]:
        """Applies one suggestion if it still moves the application forward."""
        from jobhunter.programs import mail_statuses
        from jobhunter.storage import applications

        if not 0 <= int(i) < len(self._propositions):
            return {"ok": False, "erreur": "Proposition inconnue"}
        try:
            ecrit = mail_statuses.appliquer(self._propositions[int(i)], attente=3)
        except applications.VerrouIndisponible:
            return {"ok": False, "erreur": "Suivi occupé : réessaie dans un instant."}
        except applications.SuiviIllisible as e:
            return {"ok": False, "erreur": str(e)}
        if not ecrit:
            return {"ok": False, "erreur": "Le suivi a changé entre-temps : rien écrit."}
        return {"ok": True}

    # Actions that write: a status, or a program started by a button.
    def _ecrire_suivi(
        self, changements: dict[str, Callable[[dict[str, Any]], dict[str, Any]]]
    ) -> dict[str, Any]:
        """Applies one change per application in ONE locked write; the gesture can be undone.

        Each change receives the entry as re-read on disk (a note or a follow-up
        written meanwhile survives) and returns the new one; empty erases it.
        """
        from jobhunter.storage import applications

        geste: list[tuple[str, dict[str, Any]]] = []

        def _f(s: dict[str, Any]) -> None:
            geste.clear()
            for oid, changer in changements.items():
                avant = dict(s.get(oid) or {})
                apres = changer(dict(avant))
                if apres:
                    s[oid] = apres
                else:
                    s.pop(oid, None)
                geste.append((oid, avant))

        try:
            applications.modifier(_f, attente=4)
        except applications.VerrouIndisponible:
            return {
                "ok": False,
                "erreur": "Un autre programme écrit le suivi : réessaie dans un instant.",
            }
        except applications.SuiviIllisible as e:
            return {"ok": False, "erreur": str(e)}
        self._annuler.append(list(geste))
        del self._annuler[:-50]
        return {"ok": True, "n": len(geste)}

    def _connue(self, ident: str) -> bool:
        return ident in self._suivi() or any(_oid(o) == ident for o in self._file())

    def _garder_annonces(self, idents: list[str], statut: str) -> None:
        """Keeps the posting's copy of an offer applied to (postings), in a thread."""
        from jobhunter import postings

        if statut not in postings.ENVOYEES:
            return
        offres = [o for o in self._file() if _oid(o) in idents]

        def garder() -> None:
            for o in offres:
                try:
                    postings.archiver(o)
                except Exception:  # noqa: BLE001,S110 — the morning pipeline tries again
                    avalee()

        threading.Thread(target=garder, daemon=True).start()

    def marquer(self, ident: str | list[str], statut: str) -> dict[str, Any]:
        """Sets the status of one or several applications; "" clears it (undoable).

        The date is today's when the status changes; the note and the rest stay,
        also when the status is cleared (it erased the whole entry, note and
        sending record included: audit 2026-10-29).
        """
        idents = [ident] if isinstance(ident, str) else [str(x) for x in ident or []]
        if statut and statut not in STATUTS:
            return {"ok": False, "erreur": f"Statut inconnu : {statut}"}
        if not idents or not all(self._connue(i) for i in idents):
            return {"ok": False, "erreur": "Offre introuvable"}
        jour = date.today().isoformat()

        def changer(rec: dict[str, Any]) -> dict[str, Any]:
            if not statut:
                rec.pop("s", None)
                rec.pop("d", None)
                return rec if any(v for v in rec.values()) else {}
            if rec.get("s") != statut:
                rec["d"] = jour
            rec["s"] = statut
            return rec

        r = self._ecrire_suivi(dict.fromkeys(idents, changer))
        if r["ok"]:
            self._garder_annonces(idents, statut)
        return r

    def suivre(self, ident: str, d: dict[str, Any]) -> dict[str, Any]:
        """The tracking fields of the offer sheet: status, note, date (the desktop's card)."""
        if not self._connue(ident):
            return {"ok": False, "erreur": "Offre introuvable"}
        statut = str(d.get("statut") or "")
        if statut and statut not in STATUTS:
            return {"ok": False, "erreur": f"Statut inconnu : {statut}"}
        le = str(d.get("date") or "").strip()
        if le and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", le):
            return {"ok": False, "erreur": "Date au format AAAA-MM-JJ"}

        def changer(rec: dict[str, Any]) -> dict[str, Any]:
            for cle, val in (("s", statut), ("n", str(d.get("note") or "").strip()), ("d", le)):
                if val:
                    rec[cle] = val
                else:
                    rec.pop(cle, None)
            return rec if any(rec.get(k) for k in ("s", "n", "d")) else {}

        r = self._ecrire_suivi({ident: changer})
        if r["ok"]:
            self._garder_annonces([ident], statut)
        return r

    def declarer_envoi(self, ident: str) -> dict[str, Any]:
        """Records an application the user says they sent ("déclaré", ADR 0009).

        Nothing is sent here: the page asks "As-tu envoyé cette candidature ?" first.
        """
        from jobhunter.storage import applications

        if not self._connue(ident):
            return {"ok": False, "erreur": "Offre introuvable"}
        avant = dict(self._suivi().get(ident) or {})
        try:
            applications.declarer_envoi(ident, "déclaré", attente=4)
        except applications.VerrouIndisponible:
            return {
                "ok": False,
                "erreur": "Un autre programme écrit le suivi : réessaie dans un instant.",
            }
        except applications.SuiviIllisible as e:
            return {"ok": False, "erreur": str(e)}
        self._annuler.append([(ident, avant)])
        self._garder_annonces([ident], "postulé")
        return {"ok": True}

    def annuler(self) -> dict[str, Any]:
        """Puts the tracking of the last gesture back as it was (the desktop's Ctrl+Z)."""
        from jobhunter.storage import applications

        if not self._annuler:
            return {"ok": False, "erreur": "Rien à annuler."}
        geste = self._annuler.pop()

        def _f(s: dict[str, Any]) -> None:
            for oid, avant in geste:
                if avant:
                    s[oid] = avant
                else:
                    s.pop(oid, None)

        try:
            applications.modifier(_f, attente=4)
        except applications.VerrouIndisponible:
            self._annuler.append(geste)
            return {"ok": False, "erreur": "Suivi occupé : réessaie dans un instant."}
        except applications.SuiviIllisible as e:
            self._annuler.append(geste)
            return {"ok": False, "erreur": str(e)}
        return {"ok": True, "n": len(geste)}

    def motifs(self) -> list[str]:
        """The frequent reasons to set offers aside (exclusions.MOTIFS)."""
        from jobhunter.programs import exclusions

        return list(exclusions.MOTIFS)

    def ecarter(self, idents: list[str], motif: str) -> dict[str, Any]:
        """Sets offers aside WITH a reason: out of the queue, and the scan will not re-add them.

        The refusal is recorded before the offers leave: one exclusion too many is
        better than an offer gone without its reason.
        """
        from jobhunter.programs import exclusions
        from jobhunter.storage import queue as queue_io

        motif = str(motif or "").strip()
        oids = {str(x) for x in idents or []}
        if not motif or not oids:
            return {"ok": False, "erreur": "Il faut des offres et un motif"}
        try:
            oids, gardees = _hors_suivi(oids)
        except _SuiviIllisible as e:
            return {"ok": False, "erreur": str(e)}
        if not oids:
            return {"ok": False, "erreur": _GARDEES}
        try:
            with queue_io.transaction(attente=20) as file:
                n_exc = exclusions.ajouter([o for o in file if queue_io.oid(o) in oids], motif)
                avant = len(file)
                file[:] = [o for o in file if queue_io.oid(o) not in oids]
                retirees = avant - len(file)
        except queue_io.VerrouIndisponible:
            return {
                "ok": False,
                "erreur": "Un autre programme modifie la file : réessaie dans un instant.",
            }
        return {"ok": True, "retirees": retirees, "exclusions": n_exc, "gardees": gardees}

    def supprimer(self, idents: list[str]) -> dict[str, Any]:
        """Removes offers from the queue after a dated copy in _corbeille/ (nothing lost).

        The refusal is remembered (exclusions, reason « Supprimée »): the collection finds
        a deleted offer again at its source and added it back the next morning (the
        user, 2026-11-02: « est-ce que la suppression fonctionne bien »).
        """
        from jobhunter import root
        from jobhunter.programs import exclusions
        from jobhunter.storage import queue as queue_io

        oids = {str(x) for x in idents or []}
        if not oids:
            return {"ok": False, "erreur": "Aucune offre"}
        try:
            oids, gardees = _hors_suivi(oids)
        except _SuiviIllisible as e:
            return {"ok": False, "erreur": str(e)}
        if not oids:
            return {"ok": False, "erreur": _GARDEES}
        corbeille = root.scripts() / "_corbeille"
        try:
            with queue_io.transaction(attente=20) as file:
                partantes = [o for o in file if queue_io.oid(o) in oids]
                # THE COPY FIRST: if it fails, the block raises and nothing is written.
                corbeille.mkdir(parents=True, exist_ok=True)
                f = corbeille / f"supprimees_{datetime.now():%Y-%m-%d_%H%M%S}.json"
                _ecrire_json(f, partantes)
                exclusions.ajouter(partantes, exclusions.SUPPRIMEE)
                file[:] = [o for o in file if queue_io.oid(o) not in oids]
        except queue_io.VerrouIndisponible:
            return {
                "ok": False,
                "erreur": "Un autre programme modifie la file : réessaie dans un instant.",
            }
        except OSError as e:
            return {"ok": False, "erreur": f"Copie impossible, rien supprimé : {e}"}
        return {"ok": True, "n": len(partantes), "copie": f.name, "gardees": gardees}

    def ajouter_offre(self, url: str) -> dict[str, Any]:
        """Analyses a pasted offer link (add_offer) and adds it to the queue."""
        url = str(url or "").strip()
        if not re.match(r"^https?://", url):
            return {"ok": False, "erreur": "Colle un lien http(s) d'offre"}
        if self._tache and self._tache.code is None:
            return {"ok": False, "erreur": f"« {self._tache.libelle} » tourne encore."}
        return self._demarrer("ajout", TACHES["ajout"][0], [*TACHES["ajout"][1], url])

    def chercher_web(self, ident: str) -> bool:
        """Searches the company and the job on the web (the desktop's right-click entry)."""
        from urllib.parse import quote

        entreprise, _, poste = str(ident).partition("|")
        return webbrowser.open(
            f"https://www.google.com/search?q={quote(f'{entreprise} {poste} recrutement')}"
        )

    def compte(self, ident: str) -> dict[str, Any]:
        """Marks or unmarks "I have an account on this site" (comptes_sites.json, no password)."""
        from urllib.parse import urlparse

        from jobhunter import profile, root

        o = next((x for x in self._file() if _oid(x) == ident), None)
        url = str((o or {}).get("url") or "")
        if not url.startswith("http"):
            return {"ok": False, "erreur": "Pas de lien, donc pas de site"}
        hote = urlparse(url).netloc.replace("www.", "").lower()
        f = root.dans(root.scripts(), "comptes_sites.json")
        try:
            comptes = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except (OSError, ValueError) as e:
            return {"ok": False, "erreur": f"La liste de tes comptes est illisible : {e}"}
        lies = [h for h in comptes if hote == h or hote.endswith("." + h) or h.endswith("." + hote)]
        if lies:
            for h in lies:
                comptes.pop(h, None)
        else:
            email = str((profile.charger().get("identite") or {}).get("email") or "")
            comptes[hote] = {
                "site": (o or {}).get("entreprise", ""),
                "login": url,
                "email": email,
                "src": "manuel",
            }
        _ecrire_json(f, comptes)
        return {"ok": True, "compte": not lies, "site": hote}

    def lancer(self, cle: str, ident: str = "") -> dict[str, Any]:
        """Starts one of TACHES, one at a time. `ident`: the offer, for "documents"."""
        if self._tache and self._tache.code is None:
            return {"ok": False, "erreur": f"« {self._tache.libelle} » tourne encore."}
        if cle not in TACHES:
            return {"ok": False, "erreur": f"Tâche inconnue : {cle}"}
        libelle, args = TACHES[cle][0], list(TACHES[cle][1])
        if cle == "ajout":
            return {"ok": False, "erreur": "Pour ajouter une offre, utilise « Ajouter une offre »."}
        if cle == "description":
            if not any(_oid(o) == ident for o in self._file()):
                return {"ok": False, "erreur": "Offre introuvable"}
            args.append(ident)
            libelle = f"{libelle} · {ident.partition('|')[0]}"
        elif cle in ("documents", "relance"):
            # By its identity, not its link: an offer without a link, or two offers
            # sharing one, were refused or both redone (the user, 2026-11-02:
            # « création de cv et lettre pour offre individuelle ne fonctionne pas »).
            if not any(_oid(o) == ident for o in self._file()):
                return {"ok": False, "erreur": "Offre introuvable"}
            args.append(ident)
            libelle = f"{libelle} · {ident.partition('|')[0]}"
        return self._demarrer(cle, libelle, args)

    def _demarrer(self, cle: str, libelle: str, args: list[str]) -> dict[str, Any]:
        from jobhunter import root

        try:
            self._tache = Tache(cle, libelle, [_python(), "-m", *args], root.scripts())
        except OSError as e:
            return {"ok": False, "erreur": str(e)}
        return {"ok": True}

    def outils(self) -> list[dict[str, Any]]:
        """The Outils menu: the desktop's tools (tools_catalog) this window has no button for.

        Each with a clear name and a line on what it is for; the diagnostics fold away.
        A tool OUTILS_WEB does not know shows under its catalogue label.
        """
        from jobhunter import tools_catalog as cat

        def genre(quoi: list[str] | str) -> str:
            args = cat.programme(quoi)
            return "action" if args is None else "console" if cat.interactif(args) else "tache"

        simples: dict[str, list[dict[str, Any]]] = {}
        avances: list[dict[str, Any]] = []
        for groupe, items in cat.OUTILS:
            for lib, q in items:
                nom, aide, avance = OUTILS_WEB.get(lib, (lib, "", False))
                if nom is None:
                    continue
                o = {
                    "libelle": lib,
                    "nom": nom,
                    "aide": aide,
                    "genre": genre(q),
                    "action": q if isinstance(q, str) else "",
                }
                (avances if avance else simples.setdefault(groupe, [])).append(o)
        sortie = [{"groupe": g, "outils": o, "avance": False} for g, o in simples.items()]
        if avances:
            sortie.append({"groupe": "Diagnostic", "outils": avances, "avance": True})
        return sortie

    def lancer_outil(self, libelle: str) -> dict[str, Any]:
        """Runs one tool of the Outils menu, found by its label (never a command sent by the page).

        A program that reads the keyboard opens in a console of its own, as on the
        desktop: its output is not followed here. An action is the page's to open.
        """
        from jobhunter import root
        from jobhunter import tools_catalog as cat

        quoi = next((q for _g, items in cat.OUTILS for lib, q in items if lib == libelle), None)
        if quoi is None:
            return {"ok": False, "erreur": f"Outil inconnu : {libelle}"}
        args = cat.programme(quoi)
        if args is None:
            return {"ok": True, "action": quoi}
        if cat.interactif(args):
            try:
                subprocess.Popen(  # nosec B603 : a program of tools_catalog
                    [_python(), "-m", *args],
                    cwd=str(root.scripts()),
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10),
                )
            except OSError as e:
                return {"ok": False, "erreur": str(e)}
            return {"ok": True, "console": True}
        if self._tache and self._tache.code is None:
            return {"ok": False, "erreur": f"« {self._tache.libelle} » tourne encore."}
        return self._demarrer("outil", libelle, args)

    def tache(self) -> dict[str, Any] | None:
        """The running (or last) task for the task panel; None when none was started."""
        return self._tache.etat() if self._tache else None

    def arreter(self) -> bool:
        """Stops the running task."""
        if self._tache and self._tache.code is None:
            self._tache.arreter()
            return True
        return False

    def mise_a_jour(self) -> dict[str, Any]:
        """Installed engine version and the latest published one (a check only).

        `store`: the Microsoft Store installed it and installs its updates. Then the
        Store says whether one is there, not GitHub: a release reaches it once Microsoft
        has certified it, and `attente` is the published one still on its way;
        `erreur`, why the Store did not answer.
        """
        from jobhunter import frozen

        installee = _version_installee()
        derniere = _derniere_version()
        store = frozen.paquet_msix() and frozen.msix_du_store()
        if not store and _beta():
            from jobhunter.programs import update

            try:
                test = update.derniere_signee(6, avec_beta=True)
            except Exception:  # noqa: BLE001 — offline, rate limit: the release only
                avalee()
                test = ""
            if _plus_recente(test, derniere):
                derniere = test
        nouvelle = installee != "?" and _plus_recente(derniere, installee)
        signee = nouvelle and not store and _signee(derniere)
        attente = erreur = ""
        if store:
            from jobhunter import store_update

            # Shown only when the Store has it, with the Store's number (the user,
            # 2026-11-05: « affiché que quand c'est disponible sur le store »).
            n, erreur, version_store = store_update.verifier()
            if store_update.introuvable(erreur):
                # 0x803F6101: the Store's catalogue does not find JobHunter (not public
                # yet, or a new submission in certification). Asking again changes
                # nothing, and the Store still delivers the updates to this copy: no
                # error shown, the published version said to be on its way (the user,
                # 2026-11-07: « le Microsoft Store ne répond pas (erreur 0x803F6101) »).
                n, erreur = 0, ""
            attente = derniere if nouvelle and n == 0 else ""
            nouvelle = bool(n)
            derniere = version_store or derniere
        if nouvelle and not store and not signee:
            # The latest waits for its author's signature (up to an hour): an earlier
            # signed one newer than the installed one is offered meanwhile.
            from jobhunter.programs import update

            attente = derniere
            try:
                proposee = update.derniere_signee(6)
            except Exception:  # noqa: BLE001 — offline, rate limit: nothing offered
                avalee()
                proposee = ""
            if _plus_recente(proposee, installee):
                derniere, signee = proposee, True
            else:
                nouvelle = False
        return {
            "installee": installee,
            "derniere": derniere,
            "nouvelle": nouvelle,
            "signee": signee,
            "attente": attente,
            "store": store,
            "erreur": erreur,
            "silencieux": not store and _setup_silencieux(),
        }

    def annonce_maj(self) -> dict[str, Any] | None:
        """A newer signed version, for the button of the title bar; None otherwise.

        The installer's copy downloads and checks it first, then shows the button as
        « Redémarrer pour mettre à jour » (`pret`); a failed download shows nothing,
        the next start tries again.
        """
        v = self.mise_a_jour()
        # The Store's package: no signature to wait for, the Store checked it (3.74).
        if v["store"]:
            if not v["nouvelle"]:
                return None
            # Downloaded now, JobHunter running; installed at closing (store_update).
            from jobhunter import store_update

            if self._store_pret or store_update.telecharger() == "Completed":
                self._store_pret = v["pret"] = True
            return v
        if not v["signee"]:
            return None
        if v.get("silencieux"):
            if not self._preparer_setup(v["derniere"]):
                return None
            v["pret"] = True
        return v

    def _preparer_setup(self, version: str) -> bool:
        """Downloads and checks the installer of `version` once; True when it is ready."""
        if self._setup_pret and self._setup_pret[1] == version:
            return True
        from jobhunter import setup_update

        try:
            self._setup_pret = (setup_update.preparer(version), version)
        except Exception:  # noqa: BLE001 — offline, refused signature: no button
            avalee()
            return False
        return True

    def installer_maj(self) -> dict[str, Any]:
        """Installs the ready version without a window, then JobHunter opens again.

        From « Redémarrer pour mettre à jour » or Réglages. Downloads it first when the
        start-up did not (Réglages' « Chercher une mise à jour »).
        """
        v = self.mise_a_jour()
        if not (v["signee"] and v.get("silencieux")):
            return {"ok": False, "message": "Aucune mise à jour à installer ici."}
        if not self._preparer_setup(v["derniere"]):
            return {
                "ok": False,
                "message": "Téléchargement ou signature refusés : rien n'a été installé.",
            }
        from jobhunter.programs import update

        if not update.file_libre(garder=False):
            return {"ok": False, "message": "Une tâche tourne : réessaie quand elle est finie."}
        self._lancer_setup(relancer=True)
        return {"ok": True}

    def _lancer_setup(self, relancer: bool) -> None:
        from jobhunter import setup_update

        assert self._setup_pret is not None
        chemin, version = self._setup_pret
        self._setup_pret = None
        setup_update.appliquer(chemin, version, relancer)
        if relancer and self._fenetre is not None:
            self._fenetre.destroy()

    def _maj_a_la_fermeture(self) -> None:
        """Closing the window installs a ready version, silently, as Chrome does.

        Not during a collection (the queue's lock): the next start offers it again. The
        Store's update installs here, the window hidden: Windows ends JobHunter to put
        it in, and does not open it again (the user closed it).
        """
        if self._setup_pret is None and not self._store_pret:
            return
        from jobhunter.programs import update

        if not update.file_libre(garder=False):
            return
        if self._setup_pret is not None:
            self._lancer_setup(relancer=False)
            return
        from jobhunter import store_update

        store_update.ne_pas_redemarrer()
        if self._fenetre is not None:
            self._fenetre.hide()
        store_update.installer(300)  # returns only if it failed: the window closes anyway

    def effacer_donnees(self) -> dict[str, Any]:
        """Sends the installed application's data to the Recycle Bin, then closes it.

        Uninstalling never touches Documents/JobHunter (the installer asks, the Store
        cannot): this is how to start again from nothing (the user, 2026-10-29). The
        daily collection is unscheduled first, else it would make the folder again.
        """
        dossier = _dossier_effacable()
        if dossier is None:
            return {"ok": False, "message": "Réservé à l'application installée."}
        textes = _textes_progres(
            TITRE="Effacement des données",
            DONNEES="Données envoyées à la Corbeille…",
            FINI="Données à la Corbeille : restaurables tant qu'elle n'est pas vidée.",
            ECHEC="L'effacement a échoué :",
        )
        refus = self._partir(_CORBEILLE, {"JH_DOSSIER": str(dossier), **textes})
        return refus or {"ok": True, "dossier": str(dossier)}

    def desinstaller(self) -> dict[str, Any]:
        """Removes the installed application and sends its data to the Recycle Bin.

        Uninstalling from Windows kept everything (the user, 2026-11-04: reinstalled on
        another computer, the offers and CVs were still there): the installer asks with
        « No » by default, the Store cannot ask. A data folder named by JOBHUNTER_RACINE
        stays where it is (see _dossier_effacable).
        """
        moyen = _desinstalleur()
        if moyen is None:
            return {"ok": False, "message": "Réservé à l'application installée."}
        dossier = _dossier_effacable()
        textes = _textes_progres(
            TITRE="Désinstallation de JobHunter",
            DONNEES="Données envoyées à la Corbeille…",
            RETRAIT="Retrait de l'application…",
            FINI="JobHunter est désinstallé.",
            ECHEC="La désinstallation a échoué :",
        )
        valeurs = {"JH_DOSSIER": str(dossier or ""), **moyen, **textes}
        refus = self._partir(_DESINSTALLER, valeurs)
        return refus or {"ok": True, "dossier": str(dossier or "")}

    def _partir(self, script: str, valeurs: dict[str, str]) -> dict[str, Any] | None:
        """Closes the application and runs `script` after it; a refusal if a task runs.

        The daily collection is unscheduled first, else it would make the folder again.
        """
        from jobhunter import scheduling
        from jobhunter.programs import update

        if not update.file_libre(garder=False):
            return {"ok": False, "message": "Une tâche tourne : réessaie quand elle est finie."}
        if scheduling.disponible() and scheduling.planifiee():
            scheduling.supprimer()
        from jobhunter import setup_update

        setup_update.apres_fermeture(script, valeurs)
        if self._fenetre is not None:
            self._fenetre.destroy()
        return None

    # Settings: language, daily collection, profiles (the desktop's Paramètres page).
    def parametres(self) -> dict[str, Any]:
        """Interface language, daily collection state, profiles."""
        from jobhunter import profiles, scheduling

        f = _fichier_reglages()
        try:
            langue = (
                str(json.loads(f.read_text(encoding="utf-8")).get("langue") or "fr") if f else "fr"
            )
        except (OSError, ValueError, AttributeError):
            langue = "fr"
        try:
            liste = profiles.liste()
            actif = profiles.actif()
        except Exception:  # noqa: BLE001 — no profiles folder: the main one only
            avalee()
            liste, actif = [], ""
        return {
            "langue": langue,
            "langues": LANGUES,
            "planif": {
                "disponible": scheduling.disponible(),
                "planifiee": scheduling.disponible() and scheduling.planifiee(),
            },
            "profils": [{"slug": x.slug, "nom": x.nom or "Principal"} for x in liste],
            "actif": actif,
            "titulaire": self._titulaire(),
            "sauvegarde": self._etat_sauvegarde(),
            "retention": app_settings.retention_jours(),
        }

    @staticmethod
    def _etat_sauvegarde() -> dict[str, Any]:
        """The off-disk copy: its folder, OneDrive's when there is one, the last day copied."""
        from jobhunter import root
        from jobhunter.storage import offsite

        dest = app_settings.sauvegarde_externe()
        conseille = offsite.dossier_conseille()
        derniere = None
        if dest is not None:
            try:
                base = dest / root.racine().name
                jours = sorted(p.name for p in base.iterdir() if p.is_dir())
                derniere = jours[-1] if jours else None
            except (OSError, RuntimeError):
                derniere = None
        return {
            "dossier": str(dest) if dest else None,
            "conseille": str(conseille) if conseille else None,
            "derniere": derniere,
        }

    def regler_sauvegarde(self, mode: str = "") -> dict[str, Any]:
        """The off-disk copy: "onedrive", "dossier" (a folder picked), "maintenant" (copy now), or "" to stop it.

        The first copy is made at once: a folder that cannot be written is refused here,
        not discovered at tomorrow's collection.
        """
        import datetime

        from jobhunter import root
        from jobhunter.storage import offsite

        try:
            if not mode:
                app_settings.poser("sauvegarde_externe", None)
                return {"ok": True}
            if mode == "maintenant":
                dest = app_settings.sauvegarde_externe()
                if dest is None:
                    return {"ok": False, "erreur": "Aucun dossier de copie réglé."}
            elif mode == "onedrive":
                dest = offsite.dossier_conseille()
                if dest is None:
                    return {"ok": False, "erreur": "Pas de dossier OneDrive sur ce compte."}
            elif mode == "dossier":
                if self._fenetre is None:
                    return {"ok": False, "erreur": "Il faut l'application pour choisir un dossier"}
                import webview

                choix = self._fenetre.create_file_dialog(webview.FileDialog.FOLDER)
                if not choix:
                    return {"ok": False, "annule": True}
                dest = Path(choix[0])
                if root.racine() in (dest, *dest.parents):
                    return {
                        "ok": False,
                        "erreur": "Ce dossier est dans les données : choisis-en un hors de ce disque.",
                    }
            else:
                return {"ok": False, "erreur": f"Mode inconnu : {mode}"}
            cible = offsite.copier(dest, root.racine(), datetime.date.today().isoformat())
            app_settings.poser("sauvegarde_externe", str(dest))
        except OSError as e:
            return {"ok": False, "erreur": f"Copie impossible : {e}"}
        return {"ok": True, "dossier": str(dest), "cible": str(cible)}

    def regler_retention(self, jours: int = 0) -> dict[str, Any]:
        """Archive the untouched offers after `jours` days (30 at least); 0 stops it."""
        try:
            n = int(jours or 0)
        except (TypeError, ValueError):
            return {"ok": False, "erreur": "Nombre de jours attendu"}
        if n and n < 30:
            return {"ok": False, "erreur": "30 jours au moins"}
        try:
            app_settings.poser("retention_jours", n or None)
        except OSError as e:
            return {"ok": False, "erreur": str(e)}
        return {"ok": True, "retention": n or None}

    def _titulaire(self) -> str:
        """The open profile's "Prénom Nom" (the menu's badge), "" when unknown."""
        try:
            ident = self._profil_brut().get("identite") or {}
        except (OSError, ValueError, AttributeError):
            return ""
        return " ".join(str(ident.get(k) or "").strip() for k in ("prenom", "nom")).strip()

    def choisir_langue(self, code: str) -> dict[str, Any]:
        """The interface language, both windows' (same file and key as the desktop).

        Only the interface: letters, messages and the profile keep their language.
        """
        if code not in LANGUES:
            return {"ok": False, "erreur": f"Langue inconnue : {code}"}
        f = _fichier_reglages()
        if f is None:
            return {"ok": False, "erreur": "Dossier de données introuvable"}
        try:
            tout = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except (OSError, ValueError):
            return {"ok": False, "erreur": "Fichier des réglages illisible : rien n'est écrit."}
        if not isinstance(tout, dict):
            tout = {}
        tout["langue"] = code
        f.parent.mkdir(parents=True, exist_ok=True)
        _ecrire_json(f, tout)
        return {"ok": True}

    def planifier(self, heure: str = "") -> dict[str, Any]:
        """Creates the daily collection at `heure` (HH:MM), or removes it when heure is ""."""
        from jobhunter import scheduling

        if not scheduling.disponible():
            return {"ok": False, "erreur": "Planification disponible sous Windows seulement."}
        heure = str(heure or "").strip()
        if heure and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", heure):
            return {"ok": False, "erreur": "Heure au format 08:00"}
        ok, msg = scheduling.creer(heure) if heure else scheduling.supprimer()
        return {"ok": ok, "message": msg, "erreur": "" if ok else msg}

    def _relancer(self, dans: Path | None = None, cv: str = "") -> None:
        """Starts the web interface again on the active profile, then closes this window.

        `dans`: another data folder instead (a new profile's, still empty: the welcome
        opens there, `cv` already chosen).

        The new window opens at the same size and says when its page is drawn (a file,
        JH_RELAIS); only then does this one close, so the switch looks like a reload,
        not like the application shutting down (the user, 2026-11-02: « plus smooth le
        changement de profil, pas éteindre l'application »). The paths of the profile
        are fixed when the modules load: a fresh process is the only safe switch.
        """
        import tempfile
        import threading
        import time

        from jobhunter import frozen, profiles

        principale = profiles.principale()
        env = {k: v for k, v in os.environ.items() if k != profiles.ENV_PRINCIPALE}
        env["JOBHUNTER_RACINE"] = str(principale)
        if dans is not None:
            env["JOBHUNTER_RACINE"] = str(dans)
            env[profiles.ENV_PRINCIPALE] = str(principale)
        if cv:
            env["JH_CV"] = cv
        # As the desktop's _relancer: the compiled app, else the folder's launcher.
        if frozen.est_gele():
            cmd = [sys.executable]
        elif (principale / "JobHunter.pyw").exists():
            cmd = [sys.executable, str(principale / "JobHunter.pyw")]
        else:
            cmd = [sys.executable, "-m", "jobhunter.launch"]
        relais = Path(tempfile.gettempdir()) / f"jobhunter_relais_{os.getpid()}"
        relais.unlink(missing_ok=True)
        env["JH_RELAIS"] = str(relais)
        env["JH_PLEIN"] = "1" if (self._plein is None or self._plein()) else "0"
        rect = self._rect() if self._rect else None
        if rect:
            env["JH_RECT"] = ",".join(str(v) for v in rect)
        # Drawn under this window, the new page was not painted at all (Chromium skips a
        # covered window) and showed grey for 0.4 s once uncovered. pywebview's own
        # arguments are repeated: this variable may replace them.
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--disable-features=ElasticOverscroll,CalculateNativeWinOcclusion"
            " --allow-file-access-from-files"
        )
        fenetre = self._fenetre
        if fenetre is not None:
            try:
                fenetre.evaluate_js("document.body.classList.add('relais')")
            except Exception:  # noqa: BLE001 — only the veil
                avalee()
            # The new window opens under this one, at its place, and draws there unseen:
            # it appeared at once, empty and at the default size, then jumped to its
            # size (the user, 2026-11-05: « plus rapide et plus smooth »).
            if self._devant:
                try:
                    self._devant()
                except Exception:  # noqa: BLE001 — only the order of the windows
                    avalee()
        subprocess.Popen(cmd, cwd=str(principale), env=env)  # nosec B603 : our own program
        if fenetre is None:
            return

        def fermer() -> None:
            fin = time.time() + 45  # a new window that never says ready: close anyway
            while time.time() < fin and not relais.exists():
                time.sleep(0.03)
            # The new window may still hold the file open (Windows: PermissionError):
            # the thread died there and this window never closed. Left behind, the
            # file is harmless: the next switch's path carries another PID.
            with contextlib.suppress(OSError):
                relais.unlink(missing_ok=True)
            # Drawn is not yet shown: uncovered at once, the new window showed its bare
            # page for up to 0.15 s, one switch in three (filmed 2026-11-05).
            time.sleep(RELAIS_MARGE)
            fenetre.destroy()

        threading.Thread(target=fermer, daemon=True).start()

    def affiche(self) -> bool:
        """The page's first screen is drawn: the previous window (a profile switch) closes."""
        relais, self._relais = self._relais, ""
        if not relais:
            return False
        # Written aside then renamed: the old window sees the file whole, and never
        # while this process still holds it open.
        cible = Path(relais)
        brouillon = cible.with_name(cible.name + ".tmp")
        try:
            brouillon.write_text("pret", encoding="utf-8")
            os.replace(brouillon, cible)
        except OSError:
            return False
        return True

    def changer_profil(self, slug: str) -> dict[str, Any]:
        """Opens another profile: the window restarts on its data (paths are fixed at start)."""
        from jobhunter import profiles

        if slug not in {x.slug for x in profiles.liste()}:
            return {"ok": False, "erreur": "Profil inconnu"}
        if self._tache and self._tache.code is None:
            return {
                "ok": False,
                "erreur": "Une tâche tourne sur ce profil : attends qu'elle finisse.",
            }
        profiles.activer(slug)
        self._relancer()
        return {"ok": True}

    def renommer_profil(self, nom: str) -> dict[str, Any]:
        """Renames the open profile (its displayed name only; its folder never changes)."""
        from jobhunter import profiles

        nom = str(nom or "").strip()
        if not nom:
            return {"ok": False, "erreur": "Nom vide"}
        profiles.renommer(profiles.actif(), nom)
        return {"ok": True}

    def archiver_profil(self) -> dict[str, Any]:
        """Moves the open profile to the archives (never deleted), then opens the main one."""
        from jobhunter import profiles

        s = profiles.actif()
        if not s:
            return {"ok": False, "erreur": "Le profil principal ne s'archive pas."}
        if self._tache and self._tache.code is None:
            return {"ok": False, "erreur": "Une tâche tourne : attends qu'elle finisse."}
        try:
            profiles.archiver(s)  # the main profile becomes the active one
        except (ValueError, RuntimeError) as e:
            return {"ok": False, "erreur": str(e)}
        self._relancer()
        return {"ok": True}

    def nouveau_profil(self, nom: str) -> dict[str, Any]:
        """A new profile from a CV: its folder, then the window restarts in it.

        The welcome opens there with the CV already chosen (jobhunter.web.onboarding);
        giving up puts the empty folder in the archives and reopens this profile.
        """
        from jobhunter import profiles

        nom = str(nom or "").strip()
        if not nom:
            return {"ok": False, "erreur": "Donne un nom au profil"}
        if self._fenetre is None:
            return {"ok": False, "erreur": "Il faut l'application pour choisir un CV"}
        cv = self._dialogue()
        if not cv:
            return {"ok": False, "annule": True}
        try:
            racine = profiles.creer(nom)
        except FileExistsError:
            return {"ok": False, "erreur": "Un profil de ce nom existe déjà."}
        self._relancer(dans=racine, cv=cv)
        return {"ok": True, "slug": racine.name}

    def ouvrir_dossier(self) -> bool:
        """Opens the data folder in the Explorer (the desktop's "Ouvrir le dossier")."""
        from jobhunter import root

        os.startfile(root.racine())  # type: ignore[attr-defined,unused-ignore]  # nosec B606
        return True

    def ouvrir(self, url: str) -> bool:
        """Opens an offer in the default browser; only web links."""
        if not re.match(r"^https?://", url or ""):
            return False
        return webbrowser.open(url)

    def ouvrir_fichier(self, chemin: str) -> bool:
        """Opens a CV or a letter with its program; only files under CV/ or Letters/."""
        p = _document_permis(chemin)
        if p is None:
            return False
        os.startfile(p)  # type: ignore[attr-defined,unused-ignore]  # Windows only
        return True

    # A CV or a letter seen and edited in the window (the user, 2026-10-27): its PDF to
    # look at, the text of its .docx to change; the PDF is made again after a change.
    def document(self, chemin: str) -> dict[str, Any]:
        """The PDF (base64) and the paragraphs of the .docx next to `chemin`.

        A base CV given as a .docx has no PDF yet: it is made here (LibreOffice), else
        the page shows the paragraphs. A PDF alone is shown, not edited. Before 3.58
        both showed nothing (the user, 2026-10-28: « si le CV de base est docx, je ne
        peux pas le voir dans Profil »).
        """
        import base64

        from jobhunter.documents import editing, rendering

        p = _document_permis(chemin)
        docx = p.with_suffix(".docx") if p else None
        if p is not None and docx is not None and not docx.is_file() and p.suffix.lower() == ".pdf":
            return {
                "ok": True,
                "nom": p.stem,
                "docx": "",
                "paragraphes": [],
                "modifiables": [],
                "pdf": base64.b64encode(p.read_bytes()).decode("ascii"),
                "pages": _pages(p),
            }
        if docx is None or not docx.is_file():
            return {"ok": False, "erreur": "Document introuvable (seul un .docx se modifie)"}
        pdf = docx.with_suffix(".pdf")
        if not pdf.is_file():
            rendering.to_pdf(docx)
        try:
            return {
                "ok": True,
                "nom": docx.stem,
                "docx": str(docx),
                "paragraphes": editing.lire(docx),
                "modifiables": editing.modifiables(docx),
                "pdf": base64.b64encode(pdf.read_bytes()).decode("ascii") if pdf.is_file() else "",
                "pages": _pages(pdf) if pdf.is_file() else [],
            }
        except Exception as e:  # noqa: BLE001 — a damaged file is said, not hidden
            return {"ok": False, "erreur": echec(e)}

    def enregistrer_document(
        self, chemin: str, avant: list[str], apres: list[str]
    ) -> dict[str, Any]:
        """Writes the changed paragraphs into the .docx (first copy kept), remakes the PDF."""
        import shutil

        from jobhunter.documents import editing, rendering

        p = _document_permis(chemin)
        docx = p.with_suffix(".docx") if p else None
        if docx is None or not docx.is_file():
            return {"ok": False, "erreur": "Document introuvable"}
        if not isinstance(avant, list) or not isinstance(apres, list) or len(avant) != len(apres):
            return {"ok": False, "erreur": "Texte reçu incomplet"}
        origine = docx.with_name(docx.name + ".orig")
        if not origine.exists():
            shutil.copy2(docx, origine)  # the generated version, kept once
        try:
            faits, refus = editing.modifier(docx, [str(x) for x in avant], [str(x) for x in apres])
        except PermissionError:
            return {"ok": False, "erreur": "Le fichier est ouvert ailleurs (Word ?) : ferme-le"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "erreur": echec(e)}
        pdf = rendering.to_pdf(docx) if faits else None
        return {"ok": True, "modifies": faits, "refuses": refus, "pdf": pdf is not None}

    def structurer_document(
        self, chemin: str, action: str, i: int, texte: str, nouveau: str = ""
    ) -> dict[str, Any]:
        """Removes a paragraph or adds one after it, then remakes the PDF."""
        import shutil

        from jobhunter.documents import editing, rendering

        p = _document_permis(chemin)
        docx = p.with_suffix(".docx") if p else None
        if docx is None or not docx.is_file():
            return {"ok": False, "erreur": "Document introuvable"}
        if action not in ("supprimer", "ajouter"):
            return {"ok": False, "erreur": "Action inconnue"}
        origine = docx.with_name(docx.name + ".orig")
        if not origine.exists():
            shutil.copy2(docx, origine)  # the generated version, kept once
        try:
            fait = editing.structurer(docx, action, int(i), str(texte), str(nouveau or ""))
        except PermissionError:
            return {"ok": False, "erreur": "Le fichier est ouvert ailleurs (Word ?) : ferme-le"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "erreur": echec(e)}
        if not fait:
            return {"ok": False, "erreur": "Le document a changé depuis : recharge-le"}
        pdf = rendering.to_pdf(docx)
        return {"ok": True, "pdf": pdf is not None}

    def fenetre(self, action: str) -> bool | None:
        """The title bar buttons of the frameless window: reduire, agrandir, fermer.

        Returns whether the window is full screen ("etat" only asks), for the button's icon.
        """
        f = self._fenetre
        if f is None:
            return None
        if action == "reduire":
            f.minimize()
        elif action == "agrandir":
            if self._basculer:
                self._basculer()
        elif action == "fermer":
            self._fermer_seance()  # a guided application running: stopped, Chrome closed
            stopping.arreter_tous()  # every program started here stops cleanly, none runs on
            self._maj_a_la_fermeture()  # a downloaded update installs now (setup_update)
            f.destroy()
            return None
        return bool(self._plein()) if self._plein else None


def _compact(s: str) -> str:
    """Letters and digits only, lower case: « DAHER BUSINESS » matches « Relance_J7_DAHER_BUSINESS_… »."""
    return re.sub(r"[\W_]+", "", str(s or "").lower())


def _dossier_relances() -> Path:
    from jobhunter import root

    return root.dans(root.dossier("Lettres"), "Relances")


def _dossiers_documents() -> dict[str, Path]:
    """Where the CVs and letters made per offer are: CV/By_offer, Letters/By_offer."""
    from jobhunter import root

    return {
        "CV": root.dans(root.racine() / "CV", "Par_offre"),
        "Lettre": root.dans(root.dossier("Lettres"), "Par_offre"),
    }


def _pages(pdf: Path) -> list[str]:
    """The PDF's pages as PNG in base64, for the window's preview."""
    import base64

    from jobhunter.documents import rendering

    return [base64.b64encode(b).decode("ascii") for b in rendering.pages_png(pdf)]


def _noms_domaines() -> dict[str, str]:
    """Each domain's key -> its trade's name, for the Offres screen's filter (3.74)."""
    from jobhunter import profile

    try:
        return {
            str(d["cle"]): str(d.get("libelle") or d["cle"])
            for d in profile.domaines()
            if isinstance(d, dict) and d.get("cle")
        }
    except Exception:  # noqa: BLE001 — no profile: the keys are shown
        avalee()
        return {}


def _document_permis(chemin: str) -> Path | None:
    """`chemin` if it is a document under CV/ or Letters/; never a program dropped there."""
    from jobhunter import root

    p = _chemin_local(chemin)
    if p is None or not p.is_file() or p.suffix.lower() not in DOCUMENTS:
        return None
    permis = (root.racine() / "CV", root.dossier("Lettres"))
    if not any(p.is_relative_to(d.resolve()) for d in permis):
        return None
    return p


def _chemin_local(chemin: str) -> Path | None:
    """A local path from a path or a file:// URL, resolved; None for anything else."""
    from urllib.parse import unquote, urlparse

    t = (chemin or "").strip()
    if t.lower().startswith("file:"):
        t = unquote(urlparse(t).path)
        if re.match(r"^/[A-Za-z]:", t):
            t = t[1:]
    elif re.match(r"^[a-z][a-z0-9+.-]*://", t, re.I):
        return None
    if not t:
        return None
    try:
        return Path(t).resolve()
    except OSError:
        return None
