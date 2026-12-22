"""France Travail : API officielle (identifiants requis).

Partie de jobhunter.sources (ancien Scripts/job_sources.py, phase 3.4).
"""

import time
from typing import Any

from jobhunter import log as _journal
from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.sources import common as _commun
from jobhunter.sources import quota as _quota
from jobhunter.sources import seasonal as _saisonnier
from jobhunter.sources.common import UA, _mk, title_ok

_log = _journal.journal(__name__)


# ═══════════════ 7. France Travail — API OFFICIELLE (identifiants requis) ═══════
# Formerly Pole emploi: the biggest deposit of offers in France, public API, free,
# legal. Covers very broadly what Indeed aggregates, without any workaround.
#
# ⚠ CREDENTIALS TO BE CREATED BY THE USER (I do not create accounts):
#   1. https://francetravail.io  ->  create an account, then an application
#   2. subscribe to the "Offres d'emploi v2" API
#   3. copy client_id / client_secret into Scripts/francetravail.json:
#        {"client_id": "...", "client_secret": "..."}
#      (file ignored by git: it contains a secret)
# Without this file, the source disables itself silently.
FT_CFG = _racine.dossier_cles() / "francetravail.json"

FT_TOKEN_URL = (
    "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire"
)

FT_SEARCH = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"
# Its `typeContrat` codes; the others (LIB, FRA, CCE…) are left to the title and the body.
_FT_CONTRAT = {"CDI": "CDI", "CDD": "CDD", "MIS": "Interim", "SAI": "Saisonnier"}


FT_DEPARTEMENTS_SAISON = 12  # departments asked for seasonal work: one request each per job


def _cause(r: Any) -> str:
    """What to do about a refused token, from the OAuth error code (never the secret)."""
    try:
        code = str((r.json() or {}).get("error") or "")
    except (ValueError, AttributeError):  # no JSON body
        code = ""
    if code == "invalid_scope":
        return (
            "identifiants reconnus, mais l'application n'est abonnée à aucune API : sur "
            "francetravail.io, ouvre ton application et ajoute l'API « Offres d'emploi v2 »"
        )
    if code in ("invalid_client", "unauthorized_client"):
        return "identifiants inconnus : recopie client_id et client_secret depuis francetravail.io"
    return "vérifie les identifiants et l'abonnement à l'API « Offres d'emploi v2 » sur francetravail.io"


def _ft_token() -> str | None:
    import httpx

    from jobhunter import api_keys

    if not FT_CFG.exists():
        return None
    try:
        c = api_keys.lire(FT_CFG)
    except api_keys.Illisible as e:
        _log.info(f"  ✗ France Travail : {e} (bouton « Saisir la clé » de la source)")
        return None
    try:
        r = _commun._post_borne(
            httpx,
            FT_TOKEN_URL,
            timeout=20,
            data={
                "grant_type": "client_credentials",
                "client_id": c["client_id"],
                "client_secret": c["client_secret"],
                "scope": "api_offresdemploiv2 o2dsoffre",
            },
        )
        if r.status_code != 200:
            # A REFUSED TOKEN IS A REFUSAL, not a calm day: counted, the yield says
            # « refusé ». From 20/10 to 03/11/2026 every collection read « rien à
            # prendre » while the token answered 400 `invalid_scope`: the credentials
            # were known, but the application was subscribed to no API.
            _commun.INCIDENTS["francetravail"][f"jeton refusé HTTP {r.status_code}"] += 1
            _log.warning(f"  ✗ France Travail : jeton refusé (HTTP {r.status_code}) — {_cause(r)}")
            return None
        jeton: str | None = r.json().get("access_token")
        return jeton
    except Exception as e:  # noqa: BLE001
        _log.info(f"  ✗ France Travail token {type(e).__name__}")
        return None


def fetch_france_travail(par_mot: int = 50) -> list[dict[str, Any]]:
    """The France Travail offers (official API), by keyword.

    Args:
        par_mot: maximum number of offers per keyword.

    Returns:
        The offers; [] without a token (credentials missing or refused).
    """
    import httpx

    tok = _ft_token()
    if not tok:
        return []
    H = {**UA, "Authorization": f"Bearer {tok}", "Accept": "application/json"}
    out, seen = [], set()
    _EX = _commun.contrats_exclus()
    # An overseas department the profile targets gets its own request: searched over
    # all of France, La Réunion's few offers never made the first `par_mot` (06/12/2026).
    from jobhunter.scoring import zones as _zones

    deps = ["", *_zones.departements_outre_mer()]
    mots = list(_commun.KEYWORDS)
    # Seasonal work: its contract is a filter of the API (see `seasonal`), and it is
    # local, so each chosen department is asked.
    saison = _saisonnier.mots() if _saisonnier.actif() else []
    if saison:
        mots = [m for m in mots if not _saisonnier.est_saisonnier(m)]
    deps_saison = ["", *_zones.departements_vises()[:FT_DEPARTEMENTS_SAISON]]
    recherches = [(kw, d, "") for kw in mots for d in deps]
    recherches += [(kw, d, "SAI") for kw in saison for d in deps_saison]
    for kw, dep, type_contrat in recherches:
        if not _quota.reserver("francetravail"):
            _log.warning("  ⏸ France Travail : quota du jour atteint (tous profils) — arret")
            break
        try:
            r = _commun._get_borne(
                httpx,
                FT_SEARCH,
                timeout=25,
                headers=H,
                params={
                    **({"motsCles": kw} if kw else {}),
                    "range": f"0-{par_mot - 1}",
                    **({"departement": dep} if dep else {}),
                    **({"typeContrat": type_contrat} if type_contrat else {}),
                },
            )
            # 204 = no result, 206 = partial result (pagination): both OK
            if r.status_code in (401, 403):
                _commun.INCIDENTS.noter("francetravail", r.status_code)
                _log.warning(f"  ~ France Travail : HTTP {r.status_code}, arrêt")
                break
            if r.status_code == 429:
                # The next keyword was asked at once: a quota answered by more
                # requests (audit 2026-10-29). Wait what the API asks, then go on.
                _commun.INCIDENTS.noter("francetravail", 429)
                from jobhunter.network import retry_after

                time.sleep(retry_after(r.headers.get("Retry-After"), 2, 60))
                continue
            if r.status_code not in (200, 204, 206):
                # Said, not swallowed: a parameter refused by the API read as a quiet day.
                _commun.INCIDENTS.noter("francetravail", f"HTTP {r.status_code}")
                continue
            if r.status_code == 204:
                continue
            res = r.json().get("resultats") or []
        except Exception:  # noqa: BLE001
            avalee()
            continue
        got = 0
        for j in res:
            u = (j.get("origineOffre") or {}).get(
                "urlOrigine"
            ) or f"https://candidat.francetravail.fr/offres/recherche/detail/{j.get('id')}"
            if u in seen:
                continue
            titre = str(j.get("intitule") or "").strip()
            if not title_ok(titre):
                continue
            seen.add(u)
            lieu = str((j.get("lieuTravail") or {}).get("libelle") or "")
            desc = str(j.get("description") or "")
            ctr = _FT_CONTRAT.get(str(j.get("typeContrat") or ""), "")
            if ctr and ctr in _EX:
                continue
            o = _mk(
                titre,
                u,
                str((j.get("entreprise") or {}).get("nom") or "France Travail"),
                lieu,
                str(j.get("dateCreation") or "")[:10],
                f"francetravail:{kw}",
                desc,
            )
            if ctr:
                o["contrat"] = ctr
            out.append(o)
            got += 1
        if got:
            _log.info(f"  ✓ france-travail «{kw}»{f' ({dep})' if dep else ''} → {got} offres")
        time.sleep(0.3)
    return out


def scan_france_travail() -> list[dict[str, Any]]:
    """France Travail collection; reports when the credentials are not configured.

    Returns:
        The offers.
    """
    o = fetch_france_travail()
    if not o and not FT_CFG.exists():
        _log.info(
            "  · France Travail ignore (Scripts/francetravail.json absent — voir le commentaire)"
        )
    else:
        _log.info(f"  ✓ France Travail → {len(o)} offres")
    return o
