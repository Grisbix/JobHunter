#!/usr/bin/env python3
"""scrape_desc.py — Fetches an offer's DESCRIPTION from its web page and
records it in apply_queue.json ('description' field). Reuses the standard
Playwright engine, without a personal session.

Usage:
  python JobHunter.pyw scrape_desc --key "Entreprise|Poste"            # 1 offer (URL read in the queue)
  python JobHunter.pyw scrape_desc --all --canal auto --limit 50       # batch (offers without description)

No sending, no login typed. Read-only of the page → text."""

import argparse
import sys
import time

from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.navigation.browser import lancer as _lancer
from jobhunter.sources.common import completer_contrat

# line_buffering: otherwise nothing comes out when the output is redirected (background run = blind)
sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)  # type: ignore[union-attr]  # console : TextIOWrapper

HERE = _racine.scripts()
QUEUE = HERE / "apply_queue.json"

CAP = 30000  # FULL description (no cut at 8000)

# Unfolds the "voir plus / see more / afficher plus / lire la suite" buttons (LinkedIn/Indeed/WTJ truncate).
_EXPAND_JS = r"""
() => {
  const RX = /(voir plus|afficher plus|lire la suite|see more|show more|read more|plus de détails|développer)/i;
  let n = 0;
  document.querySelectorAll('button,a,[role=button],span[aria-expanded]').forEach(b => {
    const t = (b.innerText || b.getAttribute('aria-label') || '').trim();
    if (t && t.length < 40 && RX.test(t)) { try { b.click(); n++; } catch(e){} }
  });
  return n;
}"""

# Extraction of the description block: known containers (ATS/job boards) then fallback <main>/body.
_DESC_JS = r"""
(CAP) => {
  const clean = s => (s||'').replace(/\r/g,'').replace(/[ \t]+\n/g,'\n').replace(/\n{3,}/g,'\n\n').trim();
  const SEL = [
    '.jobs-description__content', '.jobs-box__html-content',        // LinkedIn
    '.jobs-description-content__text', '#job-details',
    '#jobDescriptionText', '.jobsearch-JobComponent-description',   // Indeed
    '[data-testid="jobDescriptionText"]',
    '[data-testid="job-section-description"]', '[data-testid*="description"]',  // WTJ / génériques
    '.job-description', '.jobDescription', '.description__text',
    '.offer-description', '.job-details', '[class*="jobDescription"]',
    '[class*="job-description"]', '[class*="offer-body"]', '[class*="Description"]',
    'article', 'main'
  ];
  for (const s of SEL) {
    const el = document.querySelector(s);
    const t = el ? clean(el.innerText) : '';
    if (t && t.length > 120) return { text: t.slice(0, CAP), via: s };
  }
  // fallback : plus gros bloc texte de la page
  let best = '', node = null;
  document.querySelectorAll('div,section,article,main').forEach(e => {
    const t = (e.innerText || '').trim();
    if (t.length > best.length && t.length < 40000) { best = t; node = e; }
  });
  return { text: clean(best).slice(0, CAP), via: node ? (node.tagName.toLowerCase()) : 'body' };
}"""


def _description_ld(page):
    """The description of the page's JobPosting ld+json block, "" if none."""
    from jobhunter.sources.common import _strip_html
    from jobhunter.sources.hellowork import fiche

    try:
        jp = fiche(page.content())
    except Exception:  # noqa: BLE001
        avalee()
        return ""
    txt = _strip_html(str((jp or {}).get("description") or "")).strip()
    return txt if len(txt) >= 120 else ""


def fetch_one(page, url):
    from jobhunter.navigation import dismiss_cookies, robust_goto

    g = robust_goto(page, url, tries=2)
    if not g.get("ok"):
        return {"ok": False, "note": g.get("note", "goto_fail")}
    try:
        dismiss_cookies(page)
    except Exception:  # noqa: BLE001
        avalee()
    time.sleep(1.0)
    # unfolds "voir plus" (2 passes: some toggles appear after the 1st click)
    for _ in range(2):
        try:
            if not page.evaluate(_EXPAND_JS):
                break
            time.sleep(0.8)
        except Exception:  # noqa: BLE001
            avalee()
            break
    try:
        r = page.evaluate(_DESC_JS, CAP)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "note": type(e).__name__}
    txt = (r or {}).get("text", "").strip()
    via = r.get("via", "?")
    if len(txt) < 120:
        # The JobPosting block (schema.org) the page publishes for search engines:
        # jobs.makesense.org renders its text in a way no selector reads, but writes
        # the whole posting there (measured 2026-10-24: 0 out of 2 before).
        ld = _description_ld(page)
        if ld:
            return {"ok": True, "text": ld[:CAP], "via": "ld+json"}
        return {"ok": False, "note": "description introuvable (page JS/mur login ?)"}
    # anti-bot guard: challenge page caught instead of the description (Indeed/Cloudflare)
    low = txt.lower()[:600]
    ANTI = (
        "vérifi",
        "verifie",
        "not a robot",
        "captcha",
        "cloudflare",
        "activez javascript",
        "enable javascript",
        "unusual traffic",
        "challenge",
    )
    if via in ("main", "body", "article") and any(a in low for a in ANTI):
        return {"ok": False, "note": "anti-bot (page challenge) — refus du site, on n'insiste pas"}
    return {"ok": True, "text": txt, "via": via}


# Sites whose sources read the posting with a plain request (its JobPosting ld+json
# block): jobs.makesense.org answers 403 to the automated browser and 200 to that request
# (measured 2026-10-24). Read the way their source reads them, nothing more.
_PAGES_LD = {"jobs.makesense.org", "www.hellowork.com"}


def _fetch_ld(url):
    """The posting's text from its JobPosting block, by a plain request; None if refused."""
    import httpx

    from jobhunter.sources import common as _commun
    from jobhunter.sources.hellowork import fiche
    from jobhunter.sources.makesense import UA

    try:
        with httpx.Client(follow_redirects=True) as client:
            r = _commun._get_borne(client, url, headers=UA, timeout=30)
    except Exception:  # noqa: BLE001
        avalee()
        return None
    if r.status_code != 200:
        return None
    jp = fiche(r.text)
    txt = _commun._strip_html(str((jp or {}).get("description") or "")).strip()
    return {"ok": True, "text": txt[:CAP], "via": "ld+json"} if len(txt) >= 120 else None


def fetch_api_possible(url):
    """True when `fetch_api` reads this link without a browser."""
    from urllib.parse import urlsplit

    u = urlsplit(url or "")
    return u.netloc in _PAGES_LD or (u.netloc.endswith(".myworkdayjobs.com") and "/job/" in u.path)


def fetch_api(url):
    """Description through the public API when the ATS has one, without a browser.

    Workday: the offer page is a SPA, the headless browser reads nothing there
    (2026-10-08: 0 out of ~200 BlackRock / Deutsche Bank / Citi postings). The CXS
    API that the page calls itself returns the full posting. None if the URL is not
    concerned or if the API does not answer: we fall back on the page."""
    from urllib.parse import urlsplit

    u = urlsplit(url or "")
    if u.netloc in _PAGES_LD:
        return _fetch_ld(url)
    if not u.netloc.endswith(".myworkdayjobs.com") or "/job/" not in u.path:
        return None
    tenant, hote = u.netloc.split(".")[:2]
    avant, chemin = u.path.split("/job/", 1)
    site = [p for p in avant.split("/") if p][-1:]  # "/en-US/Site" -> Site
    if not site:
        return None
    import httpx

    from jobhunter import sources as job_sources

    d = job_sources._workday_detail(httpx, f"https://{u.netloc}", tenant, site[0], "/job/" + chemin)
    txt = (d.get("description") or "").strip()
    return {"ok": True, "text": txt[:CAP], "via": "api workday"} if len(txt) >= 120 else None


# An offer whose page gave nothing is not asked again before this many days: the same
# refusing pages (login walls, anti-bot) were fetched again at every opening of the
# window, and a batch of 40 brought back 9 (the user, 2026-11-02: « accélérer »).
REPOS_ECHEC_J = 14
LOT_ECRITURE = 10  # descriptions written per locked write


def _cle(x):
    return f"{x.get('entreprise', '')}|{x.get('poste', '')}"


def ecrire_lot(textes, echecs, chemin=None):
    """Writes the texts read and the failed attempts, in ONE locked transaction.

    The run no longer holds the queue's lock from start to end (minutes): « Préparer CV
    et lettre » started meanwhile found the queue busy and did nothing (code 3). The
    queue is re-read inside the lock, so a text written meanwhile by another program
    is kept. Returns the number of descriptions written.
    """
    if not textes and not echecs:
        return 0
    from jobhunter.storage import queue as queue_io

    jour = time.strftime("%Y-%m-%d")
    n = 0
    with queue_io.transaction(chemin or QUEUE, attente=120) as rows:
        for x in rows:
            k = _cle(x)
            if k in textes and not (x.get("description") or "").strip():
                x["description"] = textes[k]
                completer_contrat(x)
                x.pop("desc_essai", None)
                n += 1
            elif k in echecs:
                x["desc_essai"] = jour
    return n


def save(q, key, text):
    """One description, written at once (kept for the callers of a single offer)."""
    for x in q:
        if _cle(x) == key:
            x["description"] = text
            break
    ecrire_lot({key: text}, set())


def _recent(x, jour):
    """Tried without success less than REPOS_ECHEC_J days ago."""
    import datetime

    try:
        d = datetime.date.fromisoformat(str(x.get("desc_essai") or ""))
    except ValueError:
        return False
    return (jour - d).days < REPOS_ECHEC_J


def main(argv=None):
    # Inter-process lock: this program rewrites the ENTIRE queue. If
    # another one does it at the same time (scheduled task vs app), the last one
    # to write erases the other's work.
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", help="Entreprise|Poste (1 offre)")
    ap.add_argument("--all", action="store_true", help="lot : offres sans description")
    ap.add_argument("--canal", default=None, choices=["auto", "manuel", "linkedin", "all"])
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument(
        "--api-seul",
        action="store_true",
        help="seulement les offres lisibles par API (Workday), sans navigateur",
    )
    ap.add_argument(
        "--source",
        default=None,
        help="prefixes de source separes par des virgules (ex. talentbrew,sitemap) : "
        "seulement ces offres — pour ne viser que des pages publiques, "
        "jamais Glassdoor/Indeed qui refusent les robots",
    )
    args = ap.parse_args(argv)
    sources = tuple(s.strip() for s in (args.source or "").split(",") if s.strip())

    from jobhunter.storage import queue as queue_io

    # Explicit QUEUE: the tests replace this constant with a throwaway
    # file. Without it, charger() would read the real queue.
    # Read without the lock: each batch is written under it, on the state re-read then.
    q = queue_io.charger(QUEUE)
    import datetime

    jour = datetime.date.today()
    targets = []
    if args.key:
        targets = [x for x in q if _cle(x) == args.key]
    elif args.all:
        # The fast ones first (Workday API, plain request), the browser after.
        q = sorted(q, key=lambda x: fetch_api_possible(x.get("url") or "") is False)
        for x in q:
            if x.get("description") or _recent(x, jour):
                continue
            if args.canal == "linkedin" and "linkedin.com" not in (x.get("url") or ""):
                continue
            if (
                args.canal
                and args.canal not in ("all", "linkedin")
                and x.get("canal") != args.canal
            ):
                continue
            if args.api_seul and ".myworkdayjobs.com/" not in (x.get("url") or ""):
                continue
            if sources and not (x.get("source") or "").startswith(sources):
                continue
            if str(x.get("url") or "").startswith("http"):
                targets.append(x)
            if len(targets) >= args.limit:
                break
    else:
        print("Rien à faire : --key ou --all requis.")
        return
    if not targets:
        print("Aucune offre ciblée.")
        return
    print(f"{len(targets)} offre(s) à récupérer…")
    textes, echecs = {}, set()

    def vider(force=False):
        """Writes the pending batch; a busy queue keeps it for the next one."""
        if not force and len(textes) + len(echecs) < LOT_ECRITURE:
            return 0
        try:
            n = ecrire_lot(textes, echecs)
        except queue_io.VerrouIndisponible as e:
            if force:
                print(f"! {len(textes)} description(s) lues mais non écrites : {e}")
            return 0
        textes.clear()
        echecs.clear()
        return n

    if args.api_seul:
        from jobhunter.sources import workday as _workday

        ok = 0
        for i, x in enumerate(targets, 1):
            if _workday.RYTHME.ferme:
                # Workday refused three times in a row: every next request would be refused too.
                print(f"Workday : refus répétés, arrêt après {i - 1}/{len(targets)} offres.")
                break
            try:
                r = fetch_api(x.get("url") or "")
            except Exception:  # noqa: BLE001
                avalee()
                r = None
            if r:
                textes[_cle(x)] = r["text"]
                ok += 1
            print(f"→ [{i}/{len(targets)}] {_cle(x)[:55]}")
            vider()
            time.sleep(0.3)
        vider(force=True)
        print(f"\n=== {ok}/{len(targets)} descriptions enregistrées (API) ===")
        return

    from playwright.sync_api import sync_playwright

    ok = 0
    with sync_playwright() as p:

        def launch():
            """Fresh (ctx, page). Called again if the browser dies during a batch."""
            b = _lancer(p.chromium, headless=True)
            pg = b.new_page()
            c = pg.context  # kept: pg.context is unusable after pg.close()
            # TURBO: no need for images/fonts to read the text → 2-5× faster
            try:
                from jobhunter.navigation import block_resources

                block_resources(c, images=False)
            except Exception:  # noqa: BLE001
                avalee()
            return c, pg

        ctx, page = launch()
        t0 = time.time()
        for i, x in enumerate(targets, 1):
            key = _cle(x)
            url = x.get("url") or ""
            print(f"→ [{i}/{len(targets)}] {key[:55]}")
            try:
                r = fetch_api(url) or fetch_one(page, url)
            except Exception as e:  # a link that blows up does not kill the batch  # noqa: BLE001
                r = {"ok": False, "note": f"erreur: {type(e).__name__}"}
                if "TargetClosed" in type(e).__name__ or "Closed" in str(e):
                    try:
                        ctx.close()
                    except Exception:  # noqa: BLE001
                        avalee()
                    try:
                        ctx, page = launch()
                        r["note"] += " (navigateur relancé)"
                    except Exception as e2:  # noqa: BLE001
                        print(f"   ✖ relance navigateur impossible : {e2}")
                        break
            if r["ok"]:
                textes[key] = r["text"]
                ok += 1
                print(f"   ✅ {len(r['text'])} car. (via {r['via']})")
            else:
                echecs.add(key)
                print(f"   ✗ {r['note']}")
            # In batches of ten: rewriting the whole queue after each description cost
            # more than reading the page.
            vider()
            if i % 25 == 0:
                rate = (time.time() - t0) / i
                print(
                    f"   ── {i}/{len(targets)} — {ok} ok — {rate:.1f}s/offre, "
                    f"reste ~{rate * (len(targets) - i) / 60:.0f} min"
                )
            # recycled tab (memory leak). New page BEFORE closing the old one:
            # closing the last page of the context stops the browser.
            if i % 40 == 0:
                try:
                    old_page = page
                    page = ctx.new_page()
                    old_page.close()
                except Exception:  # noqa: BLE001
                    avalee()
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            avalee()
    vider(force=True)
    print(f"\n=== {ok}/{len(targets)} descriptions enregistrées dans apply_queue.json ===")


if __name__ == "__main__":
    sys.exit(main())
