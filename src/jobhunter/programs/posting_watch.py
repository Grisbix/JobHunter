#!/usr/bin/env python3
"""posting_watch.py — Rereads the postings applied to and says what changed in them.

For each application still open (postulé, relancé, entretien), the posting is read
again every three days for 120 days and compared with the copy kept the day of the
application (jobhunter.posting_changes). A change is shown on the offer's sheet:
« Salaire : 45 000 – 50 000 → non précisé ». Observations only: nothing is removed,
neither the score nor the tracking changes.

Read where the text comes whole and without a browser: LinkedIn's public posting page,
the V.I.E API, and any page carrying a schema.org JobPosting. When the copy kept came
from somewhere else (a job board's summary), the first reading becomes the reference.
A refusal (401, 403, 999) or a rate limit stops that site for the run.

Run:
  python JobHunter.pyw posting_watch           # read, compare, note
  python JobHunter.pyw posting_watch --dry     # list what would be read
"""

import argparse
import datetime
import json
import re
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from jobhunter import links, posting_changes, postings
from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.storage import applications as suivi_io
from jobhunter.storage import queue as queue_io
from jobhunter.storage.atomic import ecrire_json

ETAT = "_annonces_suivies.json"
STATUTS = ("postulé", "relancé", "entretien")
TOUS_LES = 3  # days between two readings of a posting
PENDANT = 120  # days after the application
PAUSE = 1.5
ARRETS = (401, 403, 429, 999)
UA = {"User-Agent": "Grisbix/JobHunter (+https://github.com/Grisbix/JobHunter)"}
_RX_VIE = re.compile(r"businessfrance\.fr/.*?/?offres/(\d{4,})")


class Refus(Exception):
    """The site refuses or slows us down: no further request to it in this run."""


def _jours(depuis: object, jour: str) -> int | None:
    try:
        d = datetime.date.fromisoformat(str(depuis)[:10])
    except ValueError:
        return None
    return (datetime.date.fromisoformat(jour) - d).days


def a_lire(
    offres: list[Any], suivi: Mapping[str, Any], etat: Mapping[str, Any], jour: str
) -> list[Any]:
    """The offers applied to whose posting is due for a reading."""
    out = []
    for o in offres:
        k = queue_io.oid(o)
        s = suivi.get(k) or {}
        if o.get("link_status") == "EXPIREE":  # closed: nothing left to compare
            continue
        if s.get("s") not in STATUTS or not str(o.get("url") or "").startswith("http"):
            continue
        age = _jours(s.get("d"), jour)
        if age is not None and age > PENDANT:
            continue
        lu = _jours((etat.get(k) or {}).get("lu"), jour)
        if lu is None or lu >= TOUS_LES:
            out.append(o)
    return out


def _lire_linkedin(url: str) -> str:
    import httpx

    from jobhunter.programs import linkedin_desc as li

    jid = li.job_id(url)
    if not jid:
        return ""
    bridages = li.BRIDAGES["n"]
    with httpx.Client(follow_redirects=True) as client:
        texte = str(li.description(jid, client, essais=1))
    if li.REFUS.is_set() or li.BRIDAGES["n"] > bridages:
        raise Refus("linkedin")
    return texte


def _lire_vie(id_: str) -> str:
    import urllib.error

    from jobhunter.programs import add_vie

    if add_vie._refus_recent():
        raise Refus("vie")
    try:
        return str(add_vie.construire(add_vie.fiche(id_), id_)[5])
    except urllib.error.HTTPError as e:
        if e.code in ARRETS:
            raise Refus("vie") from e
        return ""


def _lire_page(url: str) -> str:
    import httpx

    from jobhunter.sources import common, jobposting

    r = common._get_borne(httpx, url, timeout=20, headers=UA, follow_redirects=True)
    if r.status_code in ARRETS:
        raise Refus(urlsplit(url).netloc)
    jp = jobposting.extraire(r.text) if r.status_code == 200 else None
    return common._strip_html(str(jp.get("description") or "")) if jp else ""


def lire(url: str) -> str:
    """The posting's text as its site gives it now; "" if it cannot be read whole."""
    if links.sur_site(url, "linkedin.com"):
        return _lire_linkedin(url)
    if m := _RX_VIE.search(url):
        return _lire_vie(m.group(1))
    return _lire_page(url)


def _copie(o: Mapping[str, Any]) -> str:
    """The description of the copy kept the day of the application, without its header."""
    p = postings.existante(o)
    try:
        brut = p.with_suffix(".txt").read_text(encoding="utf-8") if p else ""
    except OSError:
        return ""
    return brut.partition("\n\n")[2].strip()


def suivre(
    offres: list[Any],
    etat: dict[str, Any],
    jour: str,
    lecteur: Callable[[str], str] = lire,
    pause: float = PAUSE,
) -> dict[str, list[dict[str, str]]]:
    """Reads each posting and compares it; `etat` is brought up to date.

    Returns:
        {oid: its changes} for the postings read, [] for one that is as it was.
    """
    out: dict[str, list[dict[str, str]]] = {}
    fermes: set[str] = set()
    for i, o in enumerate(offres):
        k, url = queue_io.oid(o), str(o.get("url") or "")
        site = ".".join(urlsplit(url).netloc.lower().split(".")[-2:])
        if site in fermes:
            continue
        if i:
            time.sleep(pause)
        try:
            texte = lecteur(url)
        except Refus:
            fermes.add(site)
            continue
        except Exception:  # noqa: BLE001 — a page that fails is read again next time
            avalee()
            continue
        e = etat.setdefault(k, {})
        e["lu"] = jour
        if len(texte) < posting_changes.TEXTE_MIN:
            continue
        if not e.get("reference"):
            copie = _copie(o)
            e["reference"] = copie if posting_changes.comparable(copie, texte) else texte
        out[k] = posting_changes.comparer(e["reference"], texte, str(o.get("poste") or ""))
    return out


def noter(changes: Mapping[str, list[dict[str, str]]], jour: str) -> int:
    """Puts the changes on the offers of the queue. Returns how many are new."""
    neufs = 0
    with queue_io.transaction(descriptions=False) as q:
        for o in q:
            c = changes.get(queue_io.oid(o))
            if c is None or c == ((o.get("annonce_modifiee") or {}).get("quoi") or []):
                continue
            if c:
                o["annonce_modifiee"] = {"le": jour, "quoi": c}
                neufs += 1
            else:  # put back as it was
                o.pop("annonce_modifiee", None)
    return neufs


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # redirected output: never cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[1])
    ap.add_argument("--dry", action="store_true", help="lister sans rien lire ni écrire")
    a = ap.parse_args(argv)
    jour = datetime.date.today().isoformat()
    chemin = _racine.dans(_racine.scripts(), ETAT)
    try:
        etat = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        etat = {}
    suivi = suivi_io.charger()
    todo = a_lire(queue_io.charger(descriptions=False), suivi, etat, jour)
    if a.dry:
        for o in todo:
            print(f"  à relire : {queue_io.oid(o)[:80]}")
        print(f"{len(todo)} annonce(s) à relire (--dry)")
        return 0
    changes = suivre(todo, etat, jour)
    for k, c in changes.items():
        for x in c:
            print(
                f"  ✎ {k[:60]} — {x['quoi']} : {x['avant'] or 'non précisé'} → {x['apres'] or 'non précisé'}"
            )
    neufs = 0
    if changes:
        try:
            neufs = noter(changes, jour)
        except queue_io.VerrouIndisponible:
            print("file occupée : les changements seront notés au prochain passage")
            return 3
    ecrire_json(chemin, {k: v for k, v in etat.items() if k in suivi})
    print(f"{len(changes)} annonce(s) relue(s) sur {len(todo)}, {neufs} modifiée(s) depuis l'envoi")
    return 0


if __name__ == "__main__":
    sys.exit(main())
