#!/usr/bin/env python3
"""audit_dispo.py — Checks that the queue's offers are still open, and removes those that
no longer are.

TWO ROUTES, without a browser:
  - LinkedIn: the guest API `jobPosting/<id>` carries `closed-job` / "No longer
    accepting applications" when the job is closed (same detector as
    recheck_dead.linkedin_fast). ~1 s per offer.
  - Workday, Ashby, Greenhouse: their public API first (ats_liveness). Their page is
    the same JavaScript shell whether the offer is open or not: 304 Workday offers
    read "OK 200" on 21/10/2026, half of them withdrawn.
  - the other sites: HTTP 404/410, or an expiry message in the page.

THE LOOP, AND ITS LIMIT. LinkedIn answers 429 ("too many requests") after about 1900
checks: it is a rate limit, which says "try again later". The program then WAITS —
the Retry-After header if there is one, otherwise 15 min, doubled at each refusal up
to 60 — then resumes where it stopped. After --pauses waits, it saves and gives
control back; the next run resumes thanks to the state on disk.

THE DURATION (--duree N, in minutes). The program stops ON ITS OWN after N minutes of
checking, then removes what it found closed. Without it, the pipeline's timer killed
it: from 08 to 18/10/2026, step 4b was cut at 45 min EVERY day, before reaching the
deletion — 30 to 60 closed offers found per day, none removed. A rate-limit wait that
would exceed the duration is not started.

STOPPING. Ctrl+C, or the application closed (`--arret-entree`: its standard input
reaches its end), stops the checks within a second or two; the state is saved and,
with --supprime, the offers already found closed are removed before leaving. A
second Ctrl+C quits at once. Nothing keeps running once the application is gone.

A 403, a 999 or a CAPTCHA page are a refusal, not a limit (ADR 0004 below): the offer
is marked "invérifiable" and the program moves to the next one.

THE STATE lives in `_audit_dispo.json` (oid -> [status, note, url, date]). An offer
checked less than --frais days ago is not checked again: a stop, intended or not,
only costs the check in progress.

THE DELETION (--supprime) goes through queue_io.transaction, after copying the queue
into _sauvegardes/<date>_avant_audit/. It ALWAYS spares the offers of suivi.json and
the SEARCH rows. Reasons:
  - closed, verified (LinkedIn API, 404/410);
  - closed according to the page text;
  - already marked MORT / EXPIREE / FERMEE;
  - with --age-max N: unverifiable AND collected more than N days ago;
  - with --refus-age N (60 by default): refused by its site (403, 401, 999, CAPTCHA)
    AND collected more than N days ago — a site that turns robots away will not
    answer later either, and its offer is past the age most postings close at.

WORKDAY runs in its own thread, next to LinkedIn and the other sites, for the whole
duration: every Workday host shares one per-IP limit (sources.workday.RYTHME, 8 s or
more between requests), so it is the slowest route and must not wait for the others.
Workday closed by 429s in a row: the thread waits (15 min, doubled, --pauses times at
most) and resumes. An offer Workday did not answer for is NOT stamped: it stays due.
`--workday-seul` checks only Workday: the pipeline runs it for a few minutes on the
days without the weekly check, so the Workday stock is gone through in a week or two.

Run:
  python JobHunter.pyw availability                    # check, only writes the state
  python JobHunter.pyw availability --supprime         # check then remove the closed ones
  python JobHunter.pyw availability --supprime --age-max 60
  python JobHunter.pyw availability --rapport          # summary of the state, without network

Decision: docs/adr/0004-429-wait-403-stop.md
"""

import argparse
import collections
import datetime
import json
import re
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from jobhunter import root as _racine
from jobhunter import stopping as _arret
from jobhunter.log import avalee

sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)  # type: ignore[union-attr]  # console : TextIOWrapper

HERE = _racine.scripts()

from jobhunter.scoring import ranking  # noqa: E402
from jobhunter.storage import applications as suivi_io  # noqa: E402
from jobhunter.storage import atomic as _atomique  # noqa: E402
from jobhunter.storage import queue as queue_io  # noqa: E402
from jobhunter.storage import retention  # noqa: E402

ETAT = _racine.dans(HERE, "_audit_dispo.json")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# Same patterns as recheck_dead: two formats of LinkedIn offer URL.
_RX_LI_ID = re.compile(r"/jobs/view/(?:[^/?#]*?-)?(\d{6,})(?:[/?#]|$)")
_RX_LI_FERME = re.compile(r"closed-job|no longer accepting applications", re.I)

# Expiry message in an HTTP 200 page. Checked on Talent ("Cette
# offre n'est plus disponible"), SmartRecruiters ("offre a expiré"), WTJ.
#
# Searched in the text as `texte_ferme` normalises it: typographic apostrophes and
# quotes made ASCII, accents removed, blanks collapsed. Portals write "n’est plus"
# with U+2019 and German pages "verfügbar": a pattern spelled one way silently
# missed the other. So every pattern here is spelled in that alphabet — "a expire",
# "verfugbar", "e piu" — and nowhere else.
#
# The offers abroad are wanted, so their closure banners are too: German, Dutch,
# Spanish, Italian, Portuguese, besides French and English. Only sentences that
# speak of THIS offer: a false "closed" makes the user lose a live offer, which is
# worse than checking a dead one again. Hence `closed\b(?!-)`: "this role is
# closed-loop control" is a live job (career-ops #4194).
_RX_MORT = re.compile(
    # English
    r"no longer (?:available|accepting|active)|job (?:posting )?has expired"
    r"|this (?:job|role|position|posting|vacancy)(?: listing)? (?:is|has been) "
    r"(?:closed\b(?!-)|filled|removed|expired)"
    r"|position has been filled|job is no longer"
    # French
    r"|(?:offre|annonce) (?:n'est plus|n'est desormais plus) (?:disponible|en ligne|active|accessible)"
    r"|annonce (?:a expire|n'est plus|est expiree)"
    r"|offre (?:a expire|est expiree|a ete pourvue|est pourvue|a ete cloturee|est cloturee)"
    r"|poste (?:a ete|est deja) pourvu|cette offre n.est plus"
    # German
    r"|(?:diese )?stelle (?:ist )?(?:bereits |leider )?(?:besetzt|vergeben)"
    r"|(?:stellenanzeige|stellenangebot|stelle|anzeige) (?:ist )?(?:leider )?nicht mehr "
    r"(?:verfugbar|aktiv|online|vorhanden|ausgeschrieben)"
    r"|(?:stellenanzeige|bewerbungsfrist) (?:ist )?abgelaufen"
    # Dutch
    r"|vacature is (?:niet (?:meer|langer) (?:beschikbaar|actief|online)|gesloten|vervuld|verlopen)"
    r"|solliciteren is niet meer mogelijk"
    # Spanish
    r"|(?:oferta|vacante) (?:ya )?no (?:esta|se encuentra) disponible"
    r"|(?:oferta|vacante) (?:ha )?(?:caducado|expirado|sido cerrada|sido cubierta)"
    # Italian
    r"|(?:offerta|annuncio|posizione) (?:di lavoro )?non e piu (?:disponibile|attiv[ao])"
    r"|(?:offerta|annuncio) (?:e )?scadut[oa]|posizione e stata (?:chiusa|coperta)"
    # Portuguese
    r"|vaga (?:nao esta mais|ja nao esta) disponivel|vaga (?:encerrada|expirada|preenchida)",
    re.I,
)


def _normaliser(texte: str) -> str:
    """The alphabet `_RX_MORT` is spelled in: ASCII quotes, no accents, single blanks."""
    import unicodedata

    texte = re.sub(r"[‘’ʼ′´`]", "'", texte)
    texte = re.sub(r"[“”″«»]", '"', texte)
    texte = "".join(c for c in unicodedata.normalize("NFD", texte) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texte)


def texte_ferme(texte: str) -> str | None:
    """The closure sentence of a page (normalised by `_normaliser`); None if none."""
    m = _RX_MORT.search(_normaliser(texte))
    return m.group(0) if m else None


# A generic careers page often says "no longer available" somewhere:
# the text only counts if the URL designates a specific offer.
_RX_URL_GENERIQUE = re.compile(r"^https?://[^/]+/?(?:[a-z]{2}(?:-[a-z]{2})?/?)?$", re.I)

REFUS_DEBIT = {429}  # rate limit: we wait and resume
REFUS_ENTREE = {401, 403, 999}  # anti-bot: we do not loop

# An offer at or under this fit is never shown in the daily triage: it is checked
# every 20 days instead of 5 to 10. On 2026-11-03, 1366 of the 3902 LinkedIn checks
# left were at fit 4 or less, and the step stopped at its 100 minutes.
FIT_FAIBLE = 4
JOURS_FAIBLE = 20

# Workday offers checked per pass. Every Workday host shares one per-IP limit, so the
# shared rhythm (sources.workday.RYTHME) spaces its requests 8 s or more apart: the
# 3289 Workday offers of 2026-12-11 would take over seven hours, and the pipeline's
# timer would kill the step before any deletion. The best fits first; the rest wait
# for the next pass (their state is not touched, so they stay due).
WORKDAY_PAR_PASSE = 100  # without --duree only: with it, the duration is the bound

# A Workday offer read open by its API is asked again after 14 days (28 under the
# triage's reach), not 5 to 10: at 8 s a request, 3289 Workday offers asked every
# 5 to 10 days is ~3000 requests a week, four times what the rhythm allows (2026-12-12).
WORKDAY_JOURS = 14
WORKDAY_JOURS_FAIBLE = 28
WORKDAY_MUETTE = "workday: API muette (limite)"

# An offer refused by its site (403, 401, 999, CAPTCHA) and collected more than this
# many days ago is removed (--refus-age). 1244 refused offers on 2026-12-12 (APEC,
# WhatJobs, JobLeads, Adzuna's landing pages...): no request can settle them, and
# APEC's search channel is behind the same wall. 0 = never.
REFUS_AGE = 60
_RX_REFUS = re.compile(r"HTTP (?:401|403|999)|captcha", re.I)

# The shared state is written by the Workday thread and the main loop together.
_VERROU_ETAT = threading.Lock()

# STOP REQUESTED (Ctrl+C, or the application gone: jobhunter.stopping): every loop
# checks it, every wait ends on it. The checks stop; the state and the removal still
# happen.
ARRET = _arret.ARRET


def _dormir(secondes):
    """Waits `secondes`, ended early by a stop. By one-second slices: a Ctrl+C
    handler runs only between them in the main thread."""
    fin = time.monotonic() + secondes
    while not ARRET.is_set():
        reste = fin - time.monotonic()
        if reste <= 0:
            return
        ARRET.wait(min(reste, 1.0))


def _fini(fin, marge=0):
    """Stop requested, or `fin` (time.monotonic) reached within `marge` seconds."""
    return ARRET.is_set() or (fin is not None and time.monotonic() + marge >= fin)


def _noter(etat, oid, valeur):
    with _VERROU_ETAT:
        etat[oid] = valeur


def _sauver(etat):
    """Saves a copy taken under the lock: the other thread may be writing."""
    with _VERROU_ETAT:
        copie = dict(etat)
    sauver_etat(copie)


# Pause between two LinkedIn requests, in seconds: doubled after each isolated 429,
# shortened again while LinkedIn answers. With a fixed 0.5 s, 250 checks took 29 min
# (2026-11-03): one request in a few was a 429 and cost 30 s, unseen in the log.
PAS_MIN, PAS_MAX = 0.5, 8.0


def _date_collecte(o):
    for k in ("source", "process", "date_pub"):
        m = re.search(r"20\d\d-\d\d-\d\d", str(o.get(k) or ""))
        if m:
            return m.group()
    return ""


def charger_etat():
    try:
        return json.loads(ETAT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sauver_etat(etat):
    _atomique.ecrire_json(ETAT, etat, indent=None)


def _attente(r, n):
    """Seconds to wait after the n-th 429 in a row."""
    try:
        ra = int(r.headers.get("Retry-After", ""))
        if 0 < ra <= 3600:
            return ra
    except (ValueError, AttributeError):
        pass
    return min(15 * 60 * 2 ** (n - 1), 60 * 60)


def controle_autre(url):
    # job_sources' shared client: one TLS connection per host, not per
    # request (~3 s saved at each call, see _client_partage).
    from jobhunter import ats_liveness
    from jobhunter import sources as job_sources

    client = job_sources._client_partage()
    # Workday, Ashby, Greenhouse: their page is the same shell, open or closed; their
    # API answers for real (ats_liveness). Inconclusive → the page, as before.
    v = ats_liveness.controle(
        url, lambda u, **kw: job_sources._get_borne(client, u, timeout=20, **kw)
    )
    if v:
        return v
    # Not for Workday: its page proves nothing (same shell, open or closed) and sits
    # behind the same per-IP limit — reading it would skip the shared rhythm.
    if est_workday(url):
        return None, WORKDAY_MUETTE
    try:
        r = job_sources._get_borne(client, url, timeout=20, headers=UA, follow_redirects=True)
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__
    if r.status_code in (404, 410):
        return "FERMEE", f"HTTP {r.status_code}"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    if "captcha" in str(r.url).lower():
        return None, "captcha"
    m = texte_ferme(r.text[:300000])
    if m and not _RX_URL_GENERIQUE.match(url):
        return "FERMEE_TEXTE", m
    return "OK", "200"


def statut_linkedin(r):
    """(status, note) from the LinkedIn guest API's answer to one posting."""
    if r.status_code == 404:
        return "FERMEE", "guest 404"
    if r.status_code == 200 and len(r.text) >= 400:
        if _RX_LI_FERME.search(r.text):
            return "FERMEE", "no longer accepting"
        return "OK", "ouverte"
    return None, f"HTTP {r.status_code}"


def controle_linkedin(url, client):
    """One LinkedIn offer through the guest API: (status, note), None when unknown."""
    m = _RX_LI_ID.search(url or "")
    if not m:
        return None, "pas une offre LinkedIn"
    api = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}"
    try:
        r = client.get(api)
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__
    return statut_linkedin(r)


# ── RIGHT BEFORE THE DOCUMENTS ────────────────────────────────────────────────
# A CV and a letter cost work and are read by the user: the offers about to get them
# are checked on the spot (when not checked for FRAIS_AVANT_DOCS days), the closed
# ones skipped. A few dozen requests a day, on the offers that matter.
FRAIS_AVANT_DOCS = 2


def garder_ouvertes(offres, n, aujourd_hui=None, frais=FRAIS_AVANT_DOCS, pause=1.0):
    """The first `n` offers of `offres` (already in order) that are not closed.

    Each one not checked for `frais` days is checked now: LinkedIn through its guest
    API, the other sites as the weekly check does; Workday is left to its own shared
    rhythm. Unknown (403, 429, error) = kept: only a proven closure removes an offer
    from today's documents. LinkedIn stops at its first rate limit or refusal, for
    this pass. The verdicts go to the shared state (the next check removes the closed
    offers from the queue), merged into a fresh read: another program may have written
    it meanwhile.

    Returns:
        (kept, closed): the offers to make documents for, and those found closed.
    """
    import httpx

    aujourd_hui = aujourd_hui or datetime.date.today().isoformat()
    seuil = (datetime.date.fromisoformat(aujourd_hui) - datetime.timedelta(days=frais)).isoformat()
    etat = charger_etat()
    nouveaux = {}
    gardees, fermees = [], []
    linkedin_ok = True
    with httpx.Client(timeout=15, headers=UA, follow_redirects=True) as cl:
        for o in offres:
            if len(gardees) >= n:
                break
            oid = queue_io.oid(o)
            url = str(o.get("url") or "")
            v = etat.get(oid)
            recent = bool(v and len(v) > 3 and str(v[3]) >= seuil)
            st = v[0] if recent else None
            if not recent and url.startswith("http") and not est_workday(url):
                if _RX_LI_ID.search(url):
                    if linkedin_ok:
                        st, note = controle_linkedin(url, cl)
                        if note in (f"HTTP {c}" for c in REFUS_DEBIT | REFUS_ENTREE):
                            linkedin_ok = False  # a limit: the rest waits for tomorrow
                        else:
                            nouveaux[oid] = [st, note, url, aujourd_hui]
                        time.sleep(pause)
                else:
                    st, note = controle_autre(url)
                    nouveaux[oid] = [st, note, url, aujourd_hui]
            if st in ("FERMEE", "FERMEE_TEXTE"):
                fermees.append(o)
            else:
                gardees.append(o)
    if nouveaux:
        frais_lu = charger_etat()
        frais_lu.update(nouveaux)
        sauver_etat(frais_lu)
    return gardees, fermees


def est_workday(url):
    from jobhunter import ats_liveness

    return bool(ats_liveness._WORKDAY.match(str(url or "")))


def borner_workday(cibles, n=WORKDAY_PAR_PASSE):
    """The targets, with at most `n` Workday offers (the first ones: best fits)."""
    garde, vus = [], 0
    for o in cibles:
        if est_workday(o.get("url")):
            vus += 1
            if vus > n:
                continue
        garde.append(o)
    return garde, max(0, vus - n)


def verifier_workday(cibles, etat, pauses_max, aujourd_hui, fin=None):
    """Checks Workday offers one after the other, at the shared rhythm.

    Returns a Counter; "reportee" counts the offers left for the next pass. An offer
    Workday did not answer for (429, closed) is not stamped: it stays due. Workday
    closed by 429s in a row: wait (15 min, doubled, `pauses_max` times at most, never
    past `fin`), open again, resume at the same offer.
    """
    from jobhunter.sources import workday as _wd

    c = collections.Counter()
    pauses = 0
    for i, o in enumerate(cibles):
        st, note = None, WORKDAY_MUETTE
        for _essai in range(2):  # a lone 429: the rhythm paused everybody, ask again
            if _fini(fin):
                c["reportee"] += len(cibles) - i
                return c
            if _wd.RYTHME.refuse:
                # An anti-bot refusal is not waited out (ADR 0004): no pause, the
                # offers stay due for the pass after the refusal's wait.
                print(
                    f"  ✋ Workday refuse l'entrée (défi anti-bot) — "
                    f"{len(cibles) - i} offre(s) non controlee(s), pas de pause"
                )
                c["reportee"] += len(cibles) - i
                return c
            if _wd.RYTHME.ferme:
                attente = min(15 * 60 * 2**pauses, 60 * 60)
                if pauses >= pauses_max or (fin is not None and time.monotonic() + attente >= fin):
                    print(
                        f"  ⏸ Workday limite toujours apres {pauses} pause(s) — "
                        f"{len(cibles) - i} offre(s) a la prochaine passe"
                    )
                    c["reportee"] += len(cibles) - i
                    return c
                pauses += 1
                print(
                    f"  ⏸ Workday : limite de debit (429) a {i}/{len(cibles)} — "
                    f"pause {pauses}/{pauses_max} de {attente // 60} min, puis reprise"
                )
                _dormir(attente)
                if ARRET.is_set():
                    c["reportee"] += len(cibles) - i
                    return c
                _wd.RYTHME.rouvrir()
            st, note = controle_autre(o["url"])
            if st is not None or note != WORKDAY_MUETTE:
                break
        if st is None and note == WORKDAY_MUETTE:
            c["sans reponse"] += 1  # not stamped: due again at the next pass
            continue
        _noter(etat, queue_io.oid(o), [st, note, o["url"], aujourd_hui])
        c[st or "invérifiable"] += 1
        if (i + 1) % 25 == 0:
            _sauver(etat)
    return c


def purger_etat(etat, oids, aujourd_hui, jours=60):
    """Forgets the checks of offers no longer in the queue, older than `jours` days.

    The state kept every offer ever checked: 11953 of 34683 entries on 2026-12-11
    were offers gone from the queue. A recent one stays: a reposted offer reuses it."""
    seuil = (datetime.date.fromisoformat(aujourd_hui) - datetime.timedelta(days=jours)).isoformat()
    vieux = [
        k for k, v in etat.items() if k not in oids and not (len(v) > 3 and str(v[3]) >= seuil)
    ]
    for k in vieux:
        del etat[k]
    return len(vieux)


def _progres(fait, total, fermees, fin=None):
    """One progress line for the application (app.progress), printed at once:
    `»» verif <checked> <total> <closed> [<seconds left before --duree>]`."""
    reste = f" {max(0, int(fin - time.monotonic()))}" if fin is not None else ""
    print(f"»» verif {fait} {total} {fermees}{reste}", flush=True)


def verifier(cibles, etat, pauses_max, aujourd_hui, fin=None):
    """Checks the targets; returns True if all of them were. `fin`: instant
    (time.monotonic) at which to stop on its own, None = no duration."""
    from jobhunter import ats_liveness

    ats_liveness.oublier_tableaux()
    li = [o for o in cibles if _RX_LI_ID.search(o["url"])]
    reste = [o for o in cibles if not _RX_LI_ID.search(o["url"])]
    wd = [o for o in reste if est_workday(o.get("url"))]
    autres = [o for o in reste if not est_workday(o.get("url"))]
    reportees = 0
    if fin is None:  # no duration to bound it: a fixed number of Workday offers
        wd, reportees = borner_workday(wd)
    print(f"{len(li)} LinkedIn, {len(autres)} autres sites, {len(wd)} Workday a controler")
    if reportees:
        print(f"  Workday : {reportees} offre(s) reportee(s) a la prochaine passe (rythme commun)")

    # Workday in its own thread for the whole pass: its shared rhythm makes it the
    # slowest route, and it shares no limit with LinkedIn or the other sites.
    res_wd = collections.Counter()

    def fil_workday():
        try:
            res_wd.update(verifier_workday(wd, etat, pauses_max, aujourd_hui, fin))
        except Exception as e:  # noqa: BLE001 — a crash here must not lose the pass
            print(f"  ~ Workday : controle interrompu ({type(e).__name__})")
            res_wd["erreur"] += 1

    fil = threading.Thread(target=fil_workday, name="dispo-workday", daemon=True)
    fil.start()
    try:
        complet = _verifier_reste(li, autres, etat, pauses_max, aujourd_hui, fin)
    finally:
        fil.join()
    _sauver(etat)
    if wd:
        print(f"  Workday : {dict(res_wd)}")
    return complet and not reportees and not res_wd["reportee"] and not res_wd["erreur"]


def _verifier_reste(li, autres, etat, pauses_max, aujourd_hui, fin):
    """LinkedIn and the other sites (not Workday); True if all of them were checked."""
    import httpx

    def temps_ecoule(marge=0):
        return _fini(fin, marge)

    total = len(autres) + len(li)
    _progres(0, total, 0, fin)

    c = collections.Counter()
    hors_temps = object()

    def un(o):
        # The duration counts here too: with Workday's shared rhythm this pass
        # alone could outlast the step (only the LinkedIn loop watched it).
        return hors_temps if temps_ecoule() else controle_autre(o["url"])

    with ThreadPoolExecutor(8) as ex:
        resultats = ex.map(un, autres)
        for n, (o, res) in enumerate(zip(autres, resultats), 1):
            if res is hors_temps:
                c["non fait (duree)"] += 1
                continue
            st, note = res
            _noter(etat, queue_io.oid(o), [st, note, o["url"], aujourd_hui])
            c[st or "invérifiable"] += 1
            if n % 20 == 0:
                _progres(n, total, c["FERMEE"], fin)
    _sauver(etat)
    print(f"  autres sites : {dict(c)}")
    fermees = c["FERMEE"]
    if c["non fait (duree)"]:
        print(
            "  ⏹ arret demande pendant les autres sites — LinkedIn a la prochaine relance"
            if ARRET.is_set()
            else "  ⏱ duree ecoulee pendant les autres sites — LinkedIn a la prochaine relance"
        )
        return False
    _progres(len(autres), total, fermees, fin)

    c = collections.Counter()
    pauses = refus = isoles = 0
    pas = PAS_MIN
    cl = httpx.Client(timeout=15, headers=UA, follow_redirects=True)
    i = 0
    while i < len(li):
        if temps_ecoule():
            quoi = "arret demande" if ARRET.is_set() else "duree ecoulee"
            print(f"  ⏹ {quoi} — arret a {i}/{len(li)}, la prochaine relance reprendra ici")
            break
        o = li[i]
        oid = queue_io.oid(o)
        url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{_RX_LI_ID.search(o['url']).group(1)}"
        try:
            r = cl.get(url)
        except Exception as e:  # noqa: BLE001
            _noter(etat, oid, [None, type(e).__name__, o["url"], aujourd_hui])
            i += 1
            continue
        if r.status_code in REFUS_DEBIT:
            refus += 1
            if refus < 3:  # an isolated 429: short pause, and a slower pace after it
                isoles += 1
                pas = min(pas * 2, PAS_MAX)
                _dormir(30)
                continue
            if pauses >= pauses_max or temps_ecoule(_attente(r, pauses + 1)):
                print(
                    f"  ⏸ LinkedIn limite toujours apres {pauses} pause(s) — "
                    f"arret a {i}/{len(li)}, la prochaine relance reprendra ici"
                )
                break
            pauses += 1
            s = _attente(r, pauses)
            _sauver(etat)
            print(
                f"  ⏸ LinkedIn : limite de debit (429) a {i}/{len(li)} — "
                f"pause {pauses}/{pauses_max} de {s // 60} min, puis reprise"
            )
            _dormir(s)
            refus = 0
            continue
        refus = 0
        if r.status_code in REFUS_ENTREE:
            print(f"  ✋ LinkedIn refuse l'entree (HTTP {r.status_code}) — arret, pas de boucle")
            break
        st, note = statut_linkedin(r)
        _noter(etat, oid, [st, note, o["url"], aujourd_hui])
        c[st or "invérifiable"] += 1
        fermees += st == "FERMEE"
        i += 1
        if i % 10 == 0:
            _progres(len(autres) + i, total, fermees, fin)
            pas = max(PAS_MIN, pas * 0.8)  # every ten answers: a little faster again
        _dormir(pas)
        if i % 250 == 0:
            _sauver(etat)
            print(f"  -- {i}/{len(li)} {dict(c)}")
    _sauver(etat)
    print(f"  LinkedIn : {dict(c)}")
    if isoles:
        print(f"  ({isoles} limite(s) de debit isolee(s), 30 s chacune ; pause finale {pas:.1f} s)")
    _progres(len(autres) + i, total, fermees, fin)
    return i >= len(li)


# ── FIND THE OFFER AGAIN THROUGH THE CHANNEL THAT FOUND IT ───────────────────
# APEC, Glassdoor, Indeed and WTJ refuse robots on the offer's PAGE
# (403, CAPTCHA, 202): the direct check returns "invérifiable" — 951 offers
# on 2026-10-02. But these offers came in through a channel that does answer:
# the APEC search API, the WTJ sitemap, the Glassdoor search. What
# served to find them serves to find them again.


def _domaine(url):
    from urllib.parse import urlparse

    return urlparse(str(url or "")).netloc.lower().replace("www.", "")


def _wtj_urls():
    """All the offer URLs of the WTJ sitemap, or None if unreadable.

    The sitemap lists the postings ONLINE (88,000 on 24/09): an offer that is no
    longer in it was withdrawn. No offer page visited, hence no anti-bot wall."""
    import gzip

    import httpx

    from jobhunter.programs.wtj_desc import UA as _WUA
    from jobhunter.sources import WTJ_SITEMAP, _get_borne

    def lire(client, url):
        r = _get_borne(client, url, headers=_WUA, timeout=90)
        if r.status_code != 200:
            return ""
        b = r.content
        if b[:2] == b"\x1f\x8b":
            b = gzip.decompress(b)
        return b.decode("utf-8", "replace")

    urls = set()
    try:
        with httpx.Client(follow_redirects=True) as client:
            idx = lire(client, WTJ_SITEMAP)
            for f in re.findall(r"<loc>([^<]+)</loc>", idx):
                if "job-listings" in f:
                    page = lire(client, f)
                    if not page:
                        # One part missing: its offers would all look withdrawn (audit
                        # 2026-10-29). Nothing judged from an incomplete list.
                        print("  ~ WTJ : une partie du sitemap manque, contrôle sauté")
                        return None
                    urls.update(
                        u.rstrip("/").lower() for u in re.findall(r"<loc>([^<]+)</loc>", page)
                    )
    except Exception as e:  # noqa: BLE001
        print(f"  ~ WTJ : sitemap illisible ({type(e).__name__})")
        return None
    # A truncated sitemap would make all our offers look withdrawn.
    return urls if len(urls) > 10000 else None


def _apec_numero(url):
    m = re.search(r"detail-offre/([0-9]+[A-Z]?)", str(url or ""))
    return m.group(1) if m else None


# APEC is behind DataDome: ~540 requests in a burst closed it on the evening of
# 02/10, collection included. At most 150 offers per pass (~300 requests):
# the stock is checked in a few days without exposing the collection.
APEC_PAR_PASSE = 150


def par_la_source(q, etat, aujourd_hui, limite):
    """Settles APEC and WTJ unverifiables through their collection channel."""
    from jobhunter import sources as job_sources

    a_voir = []
    for o in q:
        v = etat.get(queue_io.oid(o))
        if not v or v[0] is not None:
            continue  # already decided, or never seen
        if len(v) > 3 and str(v[1]).startswith("source") and v[3] >= limite:
            continue
        a_voir.append(o)
    wtj = [o for o in a_voir if "welcometothejungle" in _domaine(o["url"])]
    apec = [o for o in a_voir if _apec_numero(o["url"])][:APEC_PAR_PASSE]
    c = collections.Counter()

    if wtj:
        en_ligne = _wtj_urls()
        if en_ligne is None:
            print("  WTJ : sitemap indisponible, rien tranche")
        else:
            for o in wtj:
                u = o["url"].split("?")[0].rstrip("/").lower()
                st = "OK" if u in en_ligne else "FERMEE_SOURCE"
                etat[queue_io.oid(o)] = [st, "source: sitemap WTJ", o["url"], aujourd_hui]
                c[f"wtj {st}"] += 1

    refus = 0
    for i, o in enumerate(apec):
        if ARRET.is_set():
            break
        if refus >= job_sources.APEC_ABANDON:
            print(f"  ⏸ APEC : {refus} refus d'affilee — reprise a la prochaine passe")
            break
        num, titre = _apec_numero(o["url"]), (o.get("poste") or "").strip()
        vus, total, refuse = set(), 0, False
        # The exact title, two pages of 50. Missing WHILE the search
        # returned everything (total <= what we read): withdrawn. Missing from a search
        # longer than two pages: we do not know, we do not decide.
        for page in range(2):
            res, total = job_sources._apec_page(titre, page * job_sources.APEC_PAR_PAGE)
            time.sleep(job_sources.APEC_PAUSE)
            if res is None:
                refus += 1
                refuse = True
                break
            refus = 0
            vus.update(str(r.get("numeroOffre") or r.get("id") or "") for r in res)
            if num in vus or len(vus) >= total or not res:
                break
        if refuse:
            continue
        if num in vus:
            st = "OK"
        elif total and len(vus) >= total:
            st = "FERMEE_SOURCE"
        else:
            st = None
        etat[queue_io.oid(o)] = [st, "source: recherche APEC", o["url"], aujourd_hui]
        c[f"apec {st or 'indecis'}"] += 1
        if (i + 1) % 50 == 0:
            sauver_etat(etat)
            print(f"  -- APEC {i + 1}/{len(apec)} {dict(c)}")
    sauver_etat(etat)
    print(f"  par la source : {dict(c)}")


def motif(o, etat, suivi, seuil, absente=None, seuil_refus=""):
    oid = queue_io.oid(o)
    if oid in suivi or o.get("url_type") == "RECHERCHE":
        return None
    v = etat.get(oid)
    st = v[0] if v else None
    if st == "FERMEE":
        return "fermee (verifiee)"
    if st == "FERMEE_TEXTE":
        return "fermee (texte de la page)"
    if st == "FERMEE_SOURCE":
        return "retiree par sa source (sitemap, recherche)"
    if (o.get("link_status") or "") in ("MORT", "EXPIREE", "FERMEE"):
        return "deja marquee morte"
    if seuil and st is None:
        d = _date_collecte(o)
        if d and d < seuil:
            return "invérifiable et ancienne"
    # REFUSED AND OLD. A site that turns robots away (403, CAPTCHA) will not answer
    # later either: past `seuil_refus`, the offer is past the age most postings
    # close at, and nothing can settle it. A 429 is not a refusal: it waits.
    if seuil_refus and st is None and _RX_REFUS.match(str(v[1] if v else "")):
        d = _date_collecte(o)
        if d and d < seuil_refus:
            return "refusee par son site et ancienne"
    # NO LONGER SERVED BY ITS SOURCE. Glassdoor and Indeed offer neither a sitemap nor
    # a targeted search: only the daily collection sees them again, and it sets
    # `vu_le`. If the channel works (it served other offers in the last three
    # days) and has not served this one for `absente` days, it is
    # withdrawn. Channel down: we conclude nothing.
    if absente and st is None:
        limite_vue, canal_vivant = absente
        if canal_vivant.get(_domaine(o.get("url"))):
            vue = max(str(o.get("vu_le") or ""), _date_collecte(o))
            if vue and vue < limite_vue:
                return "plus servie par sa source"
    return None


def supprimer(etat, age_max, aujourd_hui, copier=True, absente_jours=30, refus_age=0):
    def il_y_a(n):
        return (datetime.date.fromisoformat(aujourd_hui) - datetime.timedelta(days=n)).isoformat()

    seuil = il_y_a(age_max) if age_max else ""
    seuil_refus = il_y_a(refus_age) if refus_age else ""
    # In the pipeline, today's backup already exists (taken before any
    # step): a second copy would count in its seven rolling days.
    copie = None
    if copier:
        copie = _racine.dans(HERE, "_sauvegardes") / f"{aujourd_hui}_avant_audit"
        copie.mkdir(parents=True, exist_ok=True)
        if queue_io.existe():
            queue_io.exporter(copie)
    suivi = suivi_io.charger(strict=True)  # unreadable: stop, never purge blind
    motifs = collections.Counter()
    with queue_io.transaction(descriptions=False) as q:
        absente = None
        if absente_jours:
            j = datetime.date.fromisoformat(aujourd_hui)
            recent = (j - datetime.timedelta(days=3)).isoformat()
            canal_vivant = collections.defaultdict(bool)
            for o in q:
                if str(o.get("vu_le") or "") >= recent:
                    canal_vivant[_domaine(o.get("url"))] = True
            absente = ((j - datetime.timedelta(days=absente_jours)).isoformat(), canal_vivant)
        avant, garde = len(q), []
        for o in q:
            m = motif(o, etat, suivi, seuil, absente, seuil_refus)
            if m:
                motifs[m] += 1
                continue
            v = etat.get(queue_io.oid(o))
            if v and v[0] == "OK":
                o["link_status"], o["ls_check"] = "OK", v[3]
            garde.append(o)
        q[:] = garde
    print(
        f"file {avant} -> {len(garde)} : {avant - len(garde)} retirees"
        + (f" (copie : {copie.relative_to(HERE)})" if copie else "")
    )
    for m, n in motifs.most_common():
        print(f"  {n:5}  {m}")
    print(f"»» verif retirees {avant - len(garde)}", flush=True)


def _fit(o):
    try:
        return int(str(o.get("fit") or 0))
    except ValueError:
        return 0


def _seuil_bonnes():
    """The profile's « good offer » score (`scoring.seuil_bonnes`, 8), as on every screen."""
    from jobhunter import profile as _P

    try:
        return int(_P.get("scoring.seuil_bonnes", 8) or 8)
    except Exception:  # noqa: BLE001 — no profile (tests, first launch): the default
        avalee()
        return 8


def choisir_cibles(q, etat, suivi, j, frais=0, sans_faibles=False):
    """The offers to check today, the most important first.

    Sets in passing, in `etat`, "OK" for those that a source has just served again:
    no request for a known answer."""
    jours = lambda n: (j - datetime.timedelta(days=n)).isoformat()
    # THE PACE FOLLOWS THE AGE. Measured on 5441 LinkedIn checks of 02/10:
    # 8% of offers closed before 7 days, ~20% between 7 and 20, 37-40% beyond
    # three weeks. A young offer is checked again every 10 days, an
    # offer older than two weeks every 5.
    # SPREADING. A full audit dates all the offers on the same day, which
    # would then all come back together: ~4000 checks on the 6th day, three
    # hours in a step capped at 45 min. Each offer gets a fixed offset
    # of 0 to 2 days, drawn from its identity (stable from one day to the next).
    import zlib

    def limite_pour(o):
        if frais:
            return jours(frais)
        d = _date_collecte(o)
        if est_workday(o.get("url")):
            base = WORKDAY_JOURS_FAIBLE if _fit(o) <= FIT_FAIBLE else WORKDAY_JOURS
        elif _fit(o) <= FIT_FAIBLE:
            base = JOURS_FAIBLE
        else:
            base = 10 if d and d >= jours(14) else 5
        return jours(base + zlib.crc32(queue_io.oid(o).encode()) % 3)

    revue_recente = jours(2)
    seuil_bonnes = _seuil_bonnes()
    reglages = ranking.reglages()  # good as the triage counts it, bonuses included
    # A site that refused entry (APEC behind DataDome, Glassdoor, Indeed)
    # will refuse again tomorrow: asking again every day proves nothing and
    # exposes us to being banned from the collection TOO. Once a month is enough.
    limite_refus = jours(30)
    cibles = []
    for o in q:
        oid = queue_io.oid(o)
        if oid in suivi or o.get("url_type") == "RECHERCHE":
            continue
        if not str(o.get("url") or "").startswith("http"):
            continue
        # A LOW FIT IS NOT CHECKED. Nobody applies to it: a request for nothing, and
        # LinkedIn's limit spent on it is missing for the good offers. Untouched, it
        # leaves the queue with the retention (storage.retention, 90 days unseen) —
        # so only when a retention is set (`sans_faibles`), or it would stay forever.
        # One with a CV, a letter or an action is still checked.
        if sans_faibles and _fit(o) <= FIT_FAIBLE and retention.intacte(o):
            continue
        # WORKDAY: ONLY THE GOOD OFFERS. One request every 8 s at best, behind an
        # anti-bot: on 2026-12-16, 1,152 of the 1,420 Workday offers due had a fit of 5
        # to 7, never shown in the triage. Same exceptions as above.
        if (
            sans_faibles
            and est_workday(o.get("url"))
            and ranking.niveau(o, reglages) < seuil_bonnes
            and retention.intacte(o)
        ):
            continue
        # SEEN AGAIN BY THE COLLECTION = OPEN. If a source served the offer again in the
        # last two days (vu_le, set at merge), it is online: checking
        # it again would cost a request for a known answer.
        if str(o.get("vu_le") or "") >= revue_recente:
            etat[oid] = ["OK", "source: revue par la collecte", o["url"], o["vu_le"]]
            continue
        v = etat.get(oid)
        if v and len(v) > 3:
            # A Workday non-answer (429, rhythm closed) settled nothing: due at once.
            muette = (
                v[0] is None
                and est_workday(o.get("url"))
                and (str(v[1]) == WORKDAY_MUETTE or str(v[1]) == "HTTP 429")
            )
            refus = v[0] is None and re.match(r"HTTP (?:401|403|999)|captcha", str(v[1]))
            if not muette and v[3] >= (limite_refus if refus else limite_pour(o)):
                continue
        cibles.append(o)

    # THE BEST FIRST. A rate limit or the maximum duration of
    # the step cut the pass; what remains to be done must be what matters
    # least. Decreasing fit, then never settled before settled (an "invérifiable" has
    # no answer at all), then the oldest (the most often closed).
    def tranchee(o):
        v = etat.get(queue_io.oid(o))
        return bool(v and v[0] is not None)

    cibles.sort(key=lambda o: (-_fit(o), tranchee(o), _date_collecte(o) or "9999"))
    return cibles


def rapport(etat):
    c = collections.Counter(v[0] or "invérifiable" for v in etat.values())
    print(f"{len(etat)} offres controlees : {dict(c)}")


class _ctrl_c:
    """Ctrl+C (and Ctrl+Break) ask for a stop instead of killing the process mid-way;
    a second one quits at once. The handlers are put back on leaving."""

    _SIGNAUX = [s for s in ("SIGINT", "SIGBREAK") if hasattr(signal, s)]

    def __enter__(self):
        self._avant = {}
        if threading.current_thread() is not threading.main_thread():
            return self  # signal handlers live in the main thread only (tests)

        def gerer(_num, _cadre):
            if ARRET.is_set():
                raise KeyboardInterrupt
            print("\n⏹ arret demande — fin de l'offre en cours, puis retrait des fermees")
            ARRET.set()

        for nom in self._SIGNAUX:
            num = getattr(signal, nom)
            self._avant[num] = signal.signal(num, gerer)
        return self

    def __exit__(self, *_exc):
        for num, avant in self._avant.items():
            signal.signal(num, avant)
        return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--supprime", action="store_true", help="retire les offres fermees")
    ap.add_argument(
        "--age-max",
        type=int,
        default=0,
        help="retire aussi les invérifiables collectees il y a plus de N jours",
    )
    ap.add_argument(
        "--frais",
        type=int,
        default=0,
        help="intervalle fixe de recontrole en jours (0 = selon l'age de l'offre)",
    )
    ap.add_argument(
        "--pauses",
        type=int,
        default=4,
        help="nombre max de pauses sur limite de debit avant de rendre la main",
    )
    ap.add_argument("--rapport", action="store_true", help="bilan de l'etat, sans reseau")
    ap.add_argument(
        "--sans-copie",
        action="store_true",
        help="pas de copie avant suppression (le pipeline a deja la sienne)",
    )
    ap.add_argument("--limite", type=int, default=0, help="plafond d'offres a controler (essai)")
    ap.add_argument(
        "--duree",
        type=float,
        default=0,
        help="minutes de controle au plus, puis suppression (0 = sans limite)",
    )
    ap.add_argument(
        "--absente",
        type=int,
        default=30,
        help="retire une invérifiable que sa source ne sert plus depuis N jours (0 = non)",
    )
    ap.add_argument(
        "--refus-age",
        type=int,
        default=REFUS_AGE,
        help="retire une offre refusee par son site (403, CAPTCHA) collectee il y a plus de N jours (0 = non)",
    )
    ap.add_argument(
        "--workday-seul",
        action="store_true",
        help="ne controle que les offres Workday (passe quotidienne courte du pipeline)",
    )
    ap.add_argument(
        "--linkedin",
        type=int,
        default=0,
        help="LinkedIn : N offres au plus, les meilleures d'abord (avec --workday-seul : "
        "Workday + ce lot ; 0 = sans plafond, ou aucune avec --workday-seul)",
    )
    ap.add_argument(
        "--arret-entree",
        action="store_true",
        help="s'arrete proprement quand l'entree standard se ferme (l'application le fait seule)",
    )
    ap.add_argument(
        "--sans-source",
        action="store_true",
        help="ne pas retrouver les invérifiables par leur canal (APEC, WTJ)",
    )
    a = ap.parse_args(argv)

    etat = charger_etat()
    _arret.cooperer()  # the end of input sets ARRET: the removal still happens
    if a.rapport:
        rapport(etat)
        return 0
    aujourd_hui = datetime.date.today().isoformat()
    suivi = suivi_io.charger()
    q = queue_io.charger(descriptions=False)
    oublies = purger_etat(etat, {queue_io.oid(o) for o in q}, aujourd_hui)
    if oublies:
        print(f"etat : {oublies} controle(s) d'offres sorties de la file oublie(s)")
    from jobhunter import app_settings

    cibles = choisir_cibles(
        q,
        etat,
        suivi,
        datetime.date.today(),
        a.frais,
        sans_faibles=bool(app_settings.retention_jours()),
    )
    if a.workday_seul or a.linkedin:
        li = [o for o in cibles if _RX_LI_ID.search(str(o.get("url") or ""))]
        if a.linkedin:
            li = li[: a.linkedin]
        reste = [o for o in cibles if not _RX_LI_ID.search(str(o.get("url") or ""))]
        if a.workday_seul:
            reste = [o for o in reste if est_workday(o.get("url"))]
            li = li if a.linkedin else []
        cibles = reste + li
    limite = (datetime.date.today() - datetime.timedelta(days=a.frais or 5)).isoformat()
    if a.limite:
        cibles = cibles[: a.limite]
    fin = time.monotonic() + a.duree * 60 if a.duree else None
    if a.arret_entree:
        _arret.surveiller_entree(sys.stdin)
    with _ctrl_c():
        complet = verifier(cibles, etat, a.pauses, aujourd_hui, fin)
        if not (a.sans_source or a.workday_seul) and not _fini(fin):
            par_la_source(q, etat, aujourd_hui, limite)
    if ARRET.is_set():
        print("⏹ arret demande : controle interrompu, etat garde, la prochaine relance reprendra")
        complet = False
    rapport(etat)
    if a.supprime:
        supprimer(
            etat,
            a.age_max,
            aujourd_hui,
            copier=not a.sans_copie,
            absente_jours=a.absente,
            refus_age=a.refus_age,
        )
    return 0 if complet else 4


if __name__ == "__main__":
    sys.exit(main())
