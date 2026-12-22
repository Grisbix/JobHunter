"""
apply_runner.py — semi-auto job-application runner.

Loops over offers in apply_queue.json, opens each apply page in YOUR Chrome
(persistent profile = your LinkedIn/ATS logins stay), best-effort autofills the
form (name / email / phone / uploads CV + cover letter), then STOPS.
You verify and click "Envoyer" yourself. Status logged to apply_runner_done.json, resumable.

NO form is ever auto-submitted. Submit = you.

Usage (run in a real terminal, NOT inside an IDE output pane):
    cd Scripts
    py apply_runner.py --canal auto           # direct offers (default)
    py apply_runner.py --canal linkedin       # semi-automatic Easy Apply
    py apply_runner.py --selection sel.json   # offers ticked in the app
    py apply_runner.py --canal auto --start 5 # resume at the 5th

First run: a fresh Chrome window opens. Log into LinkedIn / WTJ / the ATS once;
the profile dir remembers you for next runs.

Per offer, console asks:
    [s] = marked SENT   [k] = SKIPPED   [r] = refill (after manual navigation)
    [o] = reopen the URL  [enter] = refill   [q] = quit (saved)

`--pilote` : the same loop driven by the desktop app instead of the keyboard. Events go
to stdout as `@JH {json}` lines (offre, pret, bloque, attente, resultat, fin); commands
come on stdin, one per line (envoye, saute, reremplir, rouvrir, quitter). It adds no
click: the submit button is still the user's.

After "envoyé" (both modes) the page is OBSERVED, never clicked: suivi.json gets
"postulé" with `envoi` = confirmé | incertain and a `preuve` (excerpt, address,
screenshot in Scripts/_preuves/). See docs/adr/0009-proof-distinct-from-declaration.md

Decision: docs/adr/0005-no-automatic-submission.md
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from jobhunter import links as _liens
from jobhunter import profile as _profil
from jobhunter import root as _racine
from jobhunter.log import avalee
from jobhunter.programs import util as _jutil_m

# Windows console = cp1252 → the emoji/accent prints (describe_page, fill…) raised
# UnicodeEncodeError and broke the filling. Forces UTF-8 (replaces if impossible).
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper
except Exception:  # noqa: BLE001
    avalee()


def _unquote_path(u):
    """file:///…/Soci%C3%A9tal.pdf -> decoded disk path (accents). '' if empty."""
    from jobhunter.programs.util import chemin_de

    p = chemin_de(u)
    return str(p) if p else ""


ROOT = _racine.racine()
# Profil de formulaire : profil/profil.json (identite + section « formulaire »),
# without any password. See profil.formulaire().
PROFILE = _profil.formulaire()
# persistent login store — MUST be off OneDrive (sync breaks Chrome's profile lock -> exit 21)
PW_USER_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "apply_runner_chrome"

# This program's own log: which offers were opened, and what became of them.
FAITS = "apply_runner_done.json"
_ENVOYEES = {"ENVOYÉ", "ENVOYE"}
_SAUTEES = {"SAUTÉ", "SAUTE"}
# LinkedIn answers that need the user in Chrome, and what the application tells them.
_LINKEDIN_A_TOI = {
    "need_login": "connexion LinkedIn",
    "stuck": "formulaire LinkedIn à finir à la main",
    "max_screens": "formulaire LinkedIn à finir à la main",
}


def _piece(u):
    """Path of the document to attach: the up-to-date PDF rather than its source .docx."""
    from jobhunter.documents.checks import piece_finale

    brut = _unquote_path(u)
    finale = piece_finale(Path(brut)) if brut else None
    return str(finale) if finale else brut


SUBMIT_RX = r"(envoyer|soumettre|submit|valider|confirmer|envoyer ma candidature|send application|créer le compte|create account|s'inscrire maintenant)"


def highlight_submit(page):
    """Outline the submit button red + scroll to it. Does NOT click."""
    js = r"""
    (submitRx) => {
      const s = new RegExp(submitRx, 'i');
      const NEVER = /(annuler|cancel|retour|back|effacer|reset|pr[eé]c[eé]dent|fermer|close)/i;
      const vis = el => { const r=el.getBoundingClientRect(); return r.width>4 && r.height>4; };
      const mark = el => { el.style.outline='4px solid red'; el.style.outlineOffset='2px';
                           el.setAttribute('data-pw-apply','submit'); el.scrollIntoView({block:'center'}); };
      const els = [...document.querySelectorAll('button,input[type=submit],a,[role=button]')].filter(vis);
      // 1) match par texte (postuler/envoyer/soumettre…)
      for (const el of els) {
        const t = (el.innerText||el.value||el.getAttribute('aria-label')||'').trim();
        if (t && s.test(t) && !NEVER.test(t)) { mark(el); return t; }
      }
      // 2) fallback SPA : bouton submit d'un form à >=2 champs, même sans texte reconnu
      const subs = [...document.querySelectorAll('button[type=submit],input[type=submit],button:not([type])')]
        .filter(el => vis(el) && !NEVER.test((el.innerText||el.value||'').trim()));
      for (const el of subs) {
        const f = el.closest('form');
        if (f && f.querySelectorAll('input,textarea,select').length >= 2) {
          mark(el); return (el.innerText||el.value||'submit').trim() || 'submit';
        }
      }
      // 3) dernier recours : dernier bouton submit visible
      if (subs.length) { const el = subs[subs.length-1]; mark(el); return (el.innerText||el.value||'submit').trim() || 'submit'; }
      return '';
    }"""
    try:
        return page.evaluate(js, SUBMIT_RX)
    except Exception:  # noqa: BLE001
        avalee()
        return ""


# ── Who answers "envoyé ?": the keyboard (terminal) or the application (pilote) ──
class _Terminal:
    """Historic behaviour: prompts and keys in a console."""

    pilote = False

    def evenement(self, type_, **champs):
        pass  # the program's prints are enough in a console

    def commande(self, invite):
        return input(invite).strip().lower()

    def fin(self):
        try:
            input(
                "\n✅ Chrome reste OUVERT. Vérifie et clique ENVOYER sur chaque onglet.\n"
                "   Quand tu as fini → [Entrée] pour fermer Chrome > "
            )
        except Exception:  # noqa: BLE001
            time.sleep(120)  # no keyboard (stdin closed) → keep open for 2 min


# Application commands → historic keys of the loop.
_COMMANDES = {"envoye": "s", "saute": "k", "reremplir": "r", "rouvrir": "o", "quitter": "q"}


class _Pilote:
    """The application pilots: `@JH {json}` events on stdout, commands on stdin."""

    pilote = True

    def evenement(self, type_, **champs):
        print("@JH " + json.dumps({"type": type_, **champs}, ensure_ascii=False), flush=True)

    def commande(self, invite):
        self.evenement("attente")
        ligne = sys.stdin.readline()
        if not ligne:  # the application closed the pipe: we stop cleanly
            return "q"
        return _COMMANDES.get(ligne.strip().lower(), "")

    def fin(self):
        self.evenement("fin")
        sys.stdin.readline()  # Chrome stays open until "quitter" (or closing)


def _chemin_preuve(d):
    import datetime as _dt

    nom = re.sub(r"[^A-Za-z0-9]+", "_", f"{d['comp']}_{d['role']}").strip("_")[:80]
    return _racine.dans(_racine.scripts(), "_preuves") / f"{_dt.date.today().isoformat()}_{nom}.png"


def declarer_envoi(page, d):
    """The user says they clicked Send: the page is OBSERVED (nothing is clicked),
    the proof kept, the tracking written in one go. Returns the state and the proof.

    Decision: docs/adr/0009-proof-distinct-from-declaration.md"""
    import datetime as _dt

    from jobhunter.navigation.confirmation import capturer_preuve, observer_confirmation
    from jobhunter.storage import applications as suivi_io

    obs = observer_confirmation(page)
    preuve = {
        "texte": str(obs.get("texte") or "")[:300],
        "url": str(obs.get("url") or ""),
        "capture": capturer_preuve(page, _chemin_preuve(d)) or "",
        "le": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    oid = f"{(d['comp'] or '').strip()}|{(d['role'] or '').strip()}"
    suivi_io.declarer_envoi(oid, obs["etat"], preuve)
    return {"etat": obs["etat"], **preuve}


def _conclure(ui, page, d, cmd, marquer):
    """« s »: sent, says the user, the page is observed; « k »: skipped."""
    if cmd == "k":
        marquer("SAUTÉ")
        ui.evenement("resultat", etat="sauté")
        return
    marquer("ENVOYÉ")
    try:
        res = declarer_envoi(page, d)
        print(f"  📮 envoi {res['etat']} — {res['texte'][:90]}")
        ui.evenement("resultat", **res)
    except Exception as e:  # noqa: BLE001
        print(f"  ! suivi non écrit ({type(e).__name__}) — confirme dans l'app")
        ui.evenement("resultat", etat="erreur", texte=type(e).__name__)


def _decision_pilote(ui, page, d, marquer):
    """Waits for the application's decision on a LinkedIn offer.

    Returns the final key: s (sent), k (skipped), r (start this offer again) or q (quit).
    """
    while True:
        cmd = ui.commande("")
        if cmd in ("s", "k"):
            _conclure(ui, page, d, cmd, marquer)
        if cmd in ("s", "k", "r", "q"):
            return cmd
        if cmd == "o":
            try:
                page.goto(d["url"], timeout=45000)
            except Exception:  # noqa: BLE001
                avalee()


def _arguments(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--canal",
        default=None,
        choices=["auto", "manuel", "linkedin", "all"],
        help="auto=portails directs (défaut), manuel=linkedin/indeed, linkedin=Easy Apply semi-auto (session réutilisée, stop Envoyer), all=tout.",
    )
    ap.add_argument("--start", type=int, default=1, help="reprendre à la Nième offre affichée")
    ap.add_argument(
        "--selection",
        default=None,
        help="chemin JSON [{entreprise,poste},...] : ne postule QUE ces offres (coche depuis l'app). Prioritaire sur --canal.",
    )
    ap.add_argument(
        "--no-turbo",
        action="store_true",
        help="désactive le blocage images/polices/pubs (TURBO actif par défaut).",
    )
    ap.add_argument(
        "--images",
        action="store_true",
        help="TURBO mais garde les images (utile si un site casse sans images).",
    )
    ap.add_argument(
        "--auto",
        action="store_true",
        help="enchaîne : ouvre le form, remplit, surligne Envoyer, stop. Tu cliques Envoyer + Entrée.",
    )
    ap.add_argument(
        "--chrome",
        action="store_true",
        help="Réutilise le profil dédié partagé avec acces.py, sans recopier ni effacer les sessions.",
    )
    ap.add_argument(
        "--no-input", action="store_true", help="Pas de question après le remplissage : Chrome 30 s"
    )
    ap.add_argument(
        "--fast",
        action="store_true",
        help="Batch ÉCLAIR : pauses réduites + prompt 1-touche (Entrée=envoyé+suivant). Toi = juste Entrée par offre.",
    )
    ap.add_argument(
        "--auth",
        default="auto",
        choices=["auto", "register", "login"],
        help="Sur écran login : register=création de compte, laissée à toi ; sinon l'e-mail seul est rempli.",
    )
    ap.add_argument(
        "--wizard",
        action="store_true",
        help="Formulaires MULTI-ÉCRANS (Workday/iCIMS) : remplit+Suivant en boucle jusqu'au submit final (que tu cliques).",
    )
    ap.add_argument(
        "--agent",
        action="store_true",
        help="Agent LLM (Ollama) en dernier recours si bloqué : lit la page, décide l'action. Nécessite un modèle Ollama.",
    )
    ap.add_argument(
        "--pilote",
        action="store_true",
        help="piloté par l'application (événements sur stdout, commandes sur stdin) — aucun clic d'envoi",
    )
    return ap.parse_args(argv)


def _lire_selection(chemin):
    """The offers ticked in the application, as « company|job » keys; None = unreadable."""
    try:
        choix = json.loads(Path(chemin).read_text(encoding="utf-8"))
        cles = {f"{s.get('entreprise', '')}|{s.get('poste', '')}" for s in choix}
    except Exception as e:  # noqa: BLE001
        print(f"! lecture --selection KO: {e}")
        return None
    print(f"Sélection : {len(cles)} offre(s) cochée(s) depuis l'app.")
    return cles


def _retenue(x, canal, cles):
    """Is this offer of the queue part of the session?"""
    if cles is not None:  # explicit choice: channel and priority no longer matter
        return f"{x['entreprise']}|{x['poste']}" in cles
    if canal == "linkedin":  # by HOST: the canal field stays "manuel"
        return _liens.sur_site(x.get("url") or "", "linkedin.com")
    return x.get("priorite") == "prio" and canal in ("all", x.get("canal"))


def offres_a_traiter(file, canal, cles, faits, suivies=frozenset()):
    """The offers to open, best score first: the ones already sent are left out.

    Args:
        file: the queue.
        canal: auto, manuel, linkedin or all; ignored with an explicit choice.
        cles: « company|job » keys ticked in the application, or None.
        faits: this program's own log (key → status).
        suivies: keys that already have an application in the tracker.

    An offer SKIPPED earlier comes back when the user ticks it again: it used to be
    passed over without a word, and the session ended at once.
    """
    passees = _ENVOYEES if cles is not None else _ENVOYEES | _SAUTEES
    rows = []
    for x in file:
        cle = f"{x['entreprise']}|{x['poste']}"
        if not _retenue(x, canal, cles):
            continue
        if str(faits.get(cle, "")).strip().upper() in passees:
            continue
        if cles is None and cle in suivies:  # applied by hand or from the application
            continue
        if not str(x.get("url") or "").startswith("http"):  # nothing to open
            continue
        rows.append(
            {
                "comp": x["entreprise"],
                "role": x["poste"],
                "url": x["url"],
                "cv": _piece(x.get("cv")),
                "lt": _piece(x.get("lettre")),
                "score": x.get("skills_match", 0) or 0,
            }
        )
    return sorted(rows, key=lambda d: -d["score"])


class _Seance:
    """One guided session: a Chrome, the offers one after the other, the user's answers.

    Each step of an offer is a method, in the order `traiter` calls them. None of them
    clicks a send button (navigation.send_guard refuses it).
    """

    def __init__(self, ui, args, page, total, faits):
        self.ui, self.args, self.page, self.total = ui, args, page, total
        self.faits = faits  # « company|job » → status (apply_runner_done.json)

    def marquer(self, d, statut):
        """Writes the status, atomically: this file says what was already applied to, and
        a Chrome closed abruptly must not leave it half written."""
        self.faits[f"{d['comp']}|{d['role']}"] = statut
        _jutil_m.jwrite(_racine.scripts() / FAITS, self.faits)

    def pause(self, normal, rapide):
        time.sleep(rapide if self.args.fast else normal)

    # ── before the page: the letter's date, the documents ─────────────────────
    def preparer_dossier(self, d):
        # The letter that leaves carries today's date: it was written when the offer came
        # in, weeks ago for most (1,032 letters still said September on 06/12/2026).
        try:
            from jobhunter.links import chemin_de
            from jobhunter.programs.refresh_letters import dater

            lettre = chemin_de(d["lt"]) if d["lt"] else None
            if lettre is not None and dater(lettre):
                print("  📅 lettre datée du jour")
        except Exception as e:  # noqa: BLE001
            print(f"  ! date de la lettre non mise à jour ({type(e).__name__})")
        try:
            from jobhunter.documents.checks import controler_dossier

            problemes = controler_dossier({"cv": d["cv"], "lettre": d["lt"]})
        except Exception as e:  # noqa: BLE001
            problemes = [f"contrôle impossible ({type(e).__name__})"]
        print(
            "  ⚠ dossier à revoir : " + " ; ".join(problemes) if problemes else "  🗂 dossier : prêt"
        )
        self.ui.evenement("dossier", problemes=problemes)
        noms = [Path(d[k]).name if d[k] else "—" for k in ("cv", "lt")]
        print(f"  URL : {d['url']}\n  CV  : {noms[0]} | Lettre: {noms[1]}")

    # ── reaching the form ─────────────────────────────────────────────────────
    def ouvrir(self, d):
        """Opens the posting; a dead address goes through the company's own site."""
        from jobhunter.navigation import robust_goto

        try:
            g = robust_goto(self.page, d["url"], tries=3)
            if not g["ok"]:
                print("  ! navigation:", g["note"])
                if not self.par_le_site(d):
                    self.noter_lien(d["url"], link_status="MORT")
        except Exception as e:  # noqa: BLE001
            print("  ! navigation:", type(e).__name__)
        self.pause(1.5, 0.5)

    def par_le_site(self, d):
        """Company's site → careers → offer. True when it leads somewhere."""
        from jobhunter.navigation import homepage_fallback

        hf = homepage_fallback(self.page, d["comp"], d["role"])
        if not hf.get("ok"):
            print(f"  ✗ fallback homepage: {hf.get('note', '?')}")
            return False
        print(
            f"  🏠 fallback: {hf['homepage']} → carrières={hf.get('careers')} → {hf.get('kind', '?')}"
        )
        self.noter_lien(d["url"], hf.get("homepage"), "HOMEPAGE_FALLBACK")
        return True

    @staticmethod
    def noter_lien(*args, **champs):
        from jobhunter.programs.queue_tools import writeback

        try:
            writeback(*args, **champs)
        except Exception:  # noqa: BLE001
            avalee()

    def atteindre_formulaire(self, d):
        """Moves from the posting to the form. Returns what stops the program ("" = nothing)."""
        from jobhunter.navigation import describe_page, dismiss_cookies

        try:
            ck = dismiss_cookies(self.page)
            self.pause(1, 0.3)
            if ck.get("done") not in ("none", "err"):
                print(f"  🍪 cookies: {ck.get('done')}")
            if not self.args.fast:
                try:
                    print("  🗺️ " + describe_page(self.page).replace("\n", "\n  "))
                except Exception:  # noqa: BLE001
                    avalee()
            r = self.naviguer(d)
            if r["status"] == "blocked":
                print(f"  ⚠️  {r['kind'].upper()} détecté — À TOI (je ne contourne pas).")
                return str(r["kind"])
            if r["status"] == "ok":
                print(f"  ✅ nav: {r['kind']} ({r['note']})")
                self.compte(r["kind"])
            else:
                print(f"  🔁 nav: {r['note']} (kind={r['kind']})")
        except Exception as e:  # noqa: BLE001
            print("  ! web_nav:", type(e).__name__)
        return ""

    def naviguer(self, d):
        """The strategies in order, each one only while the form is not reached."""
        from jobhunter.navigation import (
            dismiss_cookies,
            find_offer,
            goto_careers,
            llm_agent,
            retry,
            smart_step,
        )

        page = self.page
        r = smart_step(page, task="apply", max_tries=5)
        # dead page (404, offer filled) → the company's own site
        if r["status"] == "stuck" and r.get("kind") == "dead" and self.par_le_site(d):
            r = smart_step(page, task="apply", max_tries=4)
        # corporate home → its Careers section
        if r["status"] == "stuck" and r["kind"] in ("other", "offer_list"):
            gc = retry(page, lambda: goto_careers(page), lambda x: x.get("clicked"), 3)
            if gc and gc.get("clicked"):
                print(f"  🧭 carrières: '{gc.get('label', '')}' → {gc.get('kind', '?')}")
                dismiss_cookies(page)
                r = smart_step(page, task="apply", max_tries=4)
        # list of offers → the right one (ATS pattern, search by job title)
        if r["status"] == "stuck" and r["kind"] in ("offer_list", "apply_cta", "other"):
            fo = find_offer(page, d["role"])
            print(
                f"  🔎 find_offer [{fo.get('ats', '?')}] via {fo.get('via', '?')} → {fo.get('kind', '?')}"
            )
            if fo.get("reached"):
                r = smart_step(page, task="apply", max_tries=3)
        # last resort, on request: the local model reads the page and decides
        if self.args.agent and r["status"] == "stuck":
            but = "atteindre le formulaire de candidature et le remplir"
            ag = llm_agent(page, but, max_steps=6, profile=PROFILE)
            print(f"  🤖 agent LLM: {ag.get('note', '?')} ({ag.get('steps', 0)} étapes)")
            if ag.get("ok"):
                r = smart_step(page, task="apply", max_tries=2)
        return r

    def compte(self, kind):
        """Login or sign-up page: the e-mail at most, never a password nor an account."""
        from jobhunter.navigation import login_flow

        if kind == "login" and self.args.auth != "register":
            lg = login_flow(self.page, PROFILE.get("email", ""), "")
            print(f"     🔑 e-mail rempli ({len(lg['steps'])} étape(s)), mot de passe : à toi")
        elif kind in ("login", "register"):
            print("     ⚠️  création de compte : à toi, à la main")

    # ── LinkedIn Easy Apply: fills, stops before Send ─────────────────────────
    def linkedin(self, d):
        """Returns None when the common path must take over, else True (next offer) or
        False (quit)."""
        from jobhunter.navigation import dismiss_cookies, linkedin_easy_apply

        while True:
            try:
                dismiss_cookies(self.page)
                la = linkedin_easy_apply(
                    self.page, PROFILE, cv=d["cv"], letter=d["lt"], fast=self.args.fast
                )
            except Exception as e:  # noqa: BLE001
                print("  ! linkedin:", type(e).__name__)
                return None
            kind = la.get("kind")
            print(f"  🔗 LinkedIn: {kind} — {la.get('note', '')}")
            if kind == "external":  # the ATS behind: common path
                return None
            if kind == "ready_to_submit":
                self.marquer(d, "À VÉRIFIER LinkedIn")
                bouton = la.get("submit_label", "")
                print(f"     ⬛ ENVOYER surligné rouge: «{bouton}» — clique TOI-MÊME.")
                self.ui.evenement("pret", couverture=None, documents="", bouton=bouton)
            elif kind in _LINKEDIN_A_TOI:
                self.marquer(d, "LOGIN LinkedIn" if kind == "need_login" else f"LinkedIn {kind}")
                self.ui.evenement("bloque", raison=_LINKEDIN_A_TOI[kind])
            else:  # offer closed, no button: nothing to do here
                self.marquer(d, f"LinkedIn {kind}")
                return True
            if not self.ui.pilote:  # at the keyboard, the tabs are reviewed at the end
                self.pause(3, 0.5)
                return True
            # The application waits: it used to leave for the next offer at once, before
            # the user could log in or finish the form by hand.
            touche = _decision_pilote(self.ui, self.page, d, lambda v: self.marquer(d, v))
            if touche != "r":
                return touche != "q"

    # ── the form ──────────────────────────────────────────────────────────────
    def remplir(self, d):
        """Fills every field and attaches the documents. Returns the filler's report."""
        from jobhunter.navigation import fill_application, run_wizard, wait_for_form

        def une_page(pg):
            return fill_application(pg, PROFILE, cv=d["cv"], letter=d["lt"])

        try:
            # fields drawn late (React/Vue)
            if wait_for_form(self.page, min_inputs=1, timeout_ms=7000) == 0:
                print("  ⏳ aucun champ visible — vérifie à la main")
            fa = une_page(self.page)
            print(
                f"  📝 couverture {fa['cover_pct']}% ({fa['filled']}/{fa['total']} champs)"
                f" | 📎 {fa['docs'] or 'aucun fichier'}"
                + (f" | ☑️ CGU {fa['consent']}" if fa["consent"] else "")
                + (f" | ⚠️ non-mappés: {fa['unmatched']}" if fa["unmatched"] else "")
            )
            if self.args.wizard:
                wz = run_wizard(self.page, fill_fn=lambda p: une_page(p)["filled"], max_screens=6)
                print(f"  🧩 wizard: {wz['screens']} écran(s), stop={wz['stopped']}")
            return fa
        except Exception as e:  # noqa: BLE001
            print(f"  ! remplissage: {type(e).__name__} — à la main")
            return {}

    def presenter(self, d, bloque=""):
        """Fills the form then tells the user it is their turn (or what blocks)."""
        from jobhunter.navigation import otp_present

        fa = self.remplir(d)
        bouton = highlight_submit(self.page) if self.args.auto else ""
        if self.args.auto:
            print(f"  ⬛ bouton à cliquer surligné rouge: «{bouton or 'non trouvé'}»")
        # A code received by e-mail is read and typed by the user: no mailbox is opened.
        if not bloque and otp_present(self.page):
            bloque = "code reçu par courriel"
        if bloque:
            print(f"  📨 à toi : {bloque}")
            self.ui.evenement("bloque", raison=bloque)
        else:
            self.ui.evenement(
                "pret",
                couverture=fa.get("cover_pct"),
                documents=str(fa.get("docs") or ""),
                bouton=bouton,
            )

    def invite(self, i, d):
        if self.args.fast:
            return f"  ⚡[{i}/{self.total}] {d['comp'][:24]} → clique ENVOYER puis [Entrée]=✅suivant  [k]saut [q]quit > "
        if self.args.auto:
            return "  → vérifie, clique ENVOYER sur le site, puis [Entrée]=envoyé  [k]sauté  [r]re-remplir  [q]quitter > "
        return "  [s]envoyé [k]sauté [r]re-remplir [o]ouvrir-url [q]quitter > "

    def attendre(self, i, d, bloque=""):
        """The user's answers, until the offer is settled. False = quit."""
        while True:
            cmd = self.ui.commande(self.invite(i, d))
            if cmd == "" and not self.ui.pilote:
                cmd = "s" if self.args.auto else "r"
            if cmd in ("s", "k"):
                self.conclure(d, cmd)
                return True
            if cmd == "q":
                print("Sauvegardé. Relance la même commande : les offres envoyées sont passées.")
                return False
            if cmd == "r":
                # What blocked is solved: the posting is behind it, the form further on.
                bloque = self.atteindre_formulaire(d) if bloque else ""
                self.presenter(d, bloque)
            elif cmd == "o":
                self.rouvrir(d)

    def rouvrir(self, d):
        try:
            self.page.goto(d["url"], timeout=45000)
            time.sleep(1.5)
        except Exception as e:  # noqa: BLE001
            print("  ! navigation:", type(e).__name__)

    def conclure(self, d, cmd):
        """Records « sent » (with what the page shows) or « skipped »."""
        _conclure(self.ui, self.page, d, cmd, lambda v: self.marquer(d, v))

    # ── one offer, all the offers ─────────────────────────────────────────────
    def traiter(self, i, d):
        """One offer from its page to the user's answer. False = quit."""
        print("=" * 70)
        print(f"[{i}/{self.total}] {d['comp']} — {d['role']}")
        self.ui.evenement(
            "offre", i=i, total=self.total, entreprise=d["comp"], poste=d["role"], url=d["url"]
        )
        self.preparer_dossier(d)
        self.ouvrir(d)
        if _liens.sur_site(d["url"], "linkedin.com"):
            suite = self.linkedin(d)
            if suite is not None:
                return suite
        bloque = self.atteindre_formulaire(d)
        self.presenter(d, bloque)
        if self.args.no_input:
            print("  ⏳ Chrome reste ouvert 30s — vérifie et clique Envoyer")
            time.sleep(30)
            self.marquer(d, "À VÉRIFIER")
            return True
        return self.attendre(i, d, bloque)

    def derouler(self, rows):
        """Every offer; one that breaks does not stop the next. False = the user quit."""
        for i, d in enumerate(rows, 1):
            if i < self.args.start:
                continue
            try:
                if not self.traiter(i, d):
                    return False
            except Exception as e:  # noqa: BLE001
                print(f"  ! ERREUR offre: {type(e).__name__}: {str(e)[:80]} — skip")
                self.marquer(d, "ERREUR SKIP")
        print("\nFini. Toutes les offres parcourues.")
        return True


def _ouvrir_chrome(p, args):
    """Chrome on the profile DEDICATED to JobHunter, never the user's own Chrome: that one
    carries their sessions and passwords. None if it does not start."""
    from jobhunter.navigation import block_resources
    from jobhunter.navigation.browser import contexte_persistant

    print(f"Profil persistant dédié: {PW_USER_DIR} (connecte-toi 1 fois, à la main, ça reste)")
    try:
        ctx = contexte_persistant(
            p.chromium,
            user_data_dir=str(PW_USER_DIR),
            headless=False,
            args=["--start-maximized"],
            no_viewport=True,
        )
    except Exception as e:  # noqa: BLE001
        print(f"\n! Échec lancement Chrome: {type(e).__name__}: {e}")
        return None
    if not args.no_turbo:  # images, fonts and ads blocked: pages 2 to 5 times faster
        block_resources(ctx, images=args.images)
        print("🚀 TURBO : images/polices/pubs bloquées. --no-turbo pour désactiver.")
    return ctx


def main(argv=None):
    args = _arguments(argv)
    ui = _Pilote() if args.pilote else _Terminal()
    if args.pilote:
        args.auto = True  # surligne Envoyer ; « envoye » vient de l'application
    if args.chrome:
        print("--chrome : réutilisation du profil dédié partagé avec acces.py")
    if not (args.selection or args.canal):
        args.canal = "auto"
        print("(pas de --canal/--selection → défaut : --canal auto)")

    # The queue and the tracker go through their access contracts (ADR 0002).
    from jobhunter.storage import applications as suivi_io
    from jobhunter.storage import queue as queue_io

    file = queue_io.charger(descriptions=False)
    faits_f = _racine.scripts() / FAITS
    faits = json.loads(faits_f.read_text(encoding="utf-8")) if faits_f.exists() else {}
    cles = None
    if args.selection:
        cles = _lire_selection(args.selection)
        if cles is None:
            return
    suivies = {oid for oid, c in suivi_io.charger().items() if suivi_io.retient(c)}
    rows = offres_a_traiter(file, args.canal, cles, faits, suivies)
    print(f"Offres à ouvrir: {len(rows)}")
    print("Profil:", PROFILE["full"], "|", PROFILE["email"])
    print("AUCUN envoi auto. Tu vérifies + cliques Envoyer toi-même.\n")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = _ouvrir_chrome(p, args)
        if ctx is None:
            return
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # Chrome closes only once the user has checked and clicked Send.
        if _Seance(ui, args, page, len(rows), faits).derouler(rows):
            ui.fin()
        ctx.close()


if __name__ == "__main__":
    main()
