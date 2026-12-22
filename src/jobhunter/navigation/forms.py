"""Application forms: multi-screen wizard, document upload, filling in.

Part of jobhunter.navigation (formerly Scripts/web_nav.py, phase 3.6).

Decision: docs/adr/0005-no-automatic-submission.md
"""

import random as _rnd
import re as _re_lex
from typing import Any

from jobhunter.log import avalee
from jobhunter.navigation.browser import human_click
from jobhunter.navigation.page import (
    _COUNT_VISIBLE_INPUTS_JS,
    dismiss_cookies,
    wait_for_form,
)

# ── #3 MULTI-SCREEN WIZARD (Workday/iCIMS: apply = 4-6 pages) ─────────────────
# Marks the "next step" button (NOT the final submit). Refuses send/submit.
_WIZARD_NEXT_JS = r"""
() => {
  const _deep=(root,acc)=>{root.querySelectorAll('button,input[type=submit],[role=button],a').forEach(e=>acc.push(e));root.querySelectorAll('*').forEach(e=>{if(e.shadowRoot)_deep(e.shadowRoot,acc);});return acc;};
  const NEXT=/(suivant|continuer|next|[eé]tape suivante|enregistrer et continuer|save (and|&) continue|continue to|passer a|proceed|weiter)/i;
  const FINAL=/(envoyer ma candidature|soumettre|submit application|submit your application|postuler maintenant|confirmer et envoyer|valider (et )?envoyer|finaliser (ma |la )?candidature|envoyer definitivement)/i;
  const els=_deep(document,[]).filter(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0;});
  document.querySelectorAll('[data-wn-wnext]').forEach(e=>e.removeAttribute('data-wn-wnext'));
  let final=false;
  for(const el of els){
    const t=(el.innerText||el.value||el.getAttribute('aria-label')||'').trim();
    if(!t||t.length>50) continue;
    if(FINAL.test(t.normalize('NFD').replace(/[̀-ͯ]/g,''))){ final=true; continue; }
    if(NEXT.test(t.normalize('NFD').replace(/[̀-ͯ]/g,''))){ el.setAttribute('data-wn-wnext','1'); el.scrollIntoView({block:'center'}); return {next:t.slice(0,40), final}; }
  }
  return {next:'', final};
}
"""


def _empreinte(page: Any) -> str:
    """What tells one screen of a form from the next: address, visible fields, titles."""
    try:
        return str(
            page.evaluate(
                """() => location.href + '|' + [...document.querySelectorAll(
                  'input,select,textarea,h1,h2,h3,legend,button')].filter(e => e.getClientRects().length)
                  .map(e => /^(H|L|B)/.test(e.tagName) ? e.innerText
                    : [e.name, e.id, e.type, e.placeholder, e.ariaLabel].join('.'))
                  .join('|')"""
            )
        )
    except Exception:  # noqa: BLE001
        avalee()
        return ""


def run_wizard(page: Any, fill_fn: Any = None, max_screens: int = 6) -> dict[str, Any]:
    """#3 Goes through a MULTI-SCREEN application form (Workday/iCIMS/SmartRecruiters).

    Loop: fills the screen (fill_fn) + ticks the T&Cs + clicks "Next/Continue" (never
    the final submit) → next screen → repeats. Stops when only the final submit
    remains (up to you to click Send) or there is no more progress. fill_fn(page)->int:
    filling callback (the runner's autofill). Returns {screens, filled_total, stopped}.
    """
    filled_total, screens = 0, 0
    for _ in range(max(1, max_screens)):
        screens += 1
        dismiss_cookies(page)
        wait_for_form(page, min_inputs=1, timeout_ms=4000)
        if fill_fn:
            try:
                filled_total += int(fill_fn(page) or 0)
            except Exception:  # noqa: BLE001
                avalee()
        try:
            accept_consent(page)
        except Exception:  # noqa: BLE001
            avalee()
        try:
            nav = page.evaluate(_WIZARD_NEXT_JS)
        except Exception:  # noqa: BLE001
            avalee()
            nav = {"next": "", "final": False}
        # only the final submit present -> stop (the human clicks Send)
        if not nav.get("next"):
            return {
                "screens": screens,
                "filled_total": filled_total,
                "stopped": "final_submit" if nav.get("final") else "no_next",
            }
        avant = _empreinte(page)
        if not human_click(page, '[data-wn-wnext="1"]'):
            return {"screens": screens, "filled_total": filled_total, "stopped": "click_fail"}
        page.wait_for_timeout(_rnd.randint(1200, 2200))
        # Same address and same fields: a required field is missing, the site stays there.
        # The address alone said « no progress » on the second screen of every site that
        # keeps one address for the whole form (Workday).
        if avant and _empreinte(page) == avant:
            return {"screens": screens, "filled_total": filled_total, "stopped": "no_progress"}
    return {"screens": screens, "filled_total": filled_total, "stopped": "max_screens"}


# ── Robust UPLOAD: matches CV vs Letter by label, handles hidden inputs ───────
_FILEINPUT_JS = r"""
() => {
  const norm=s=>(s||'').toLowerCase();
  const lab=el=>{let t='';if(el.id){const l=document.querySelector(`label[for="${el.id}"]`);if(l)t+=' '+l.textContent;}let p=el.closest('label,[class*=upload i],[class*=file i],[class*=dropzone i]');if(p)t+=' '+(p.innerText||'');t+=' '+(el.name||'')+' '+(el.getAttribute('aria-label')||'');return norm(t);};
  const out=[];
  document.querySelectorAll('input[type=file]').forEach((el,i)=>{
    el.setAttribute('data-wn-file', i);
    const t=lab(el);
    let kind='cv';
    if(/lettre|motivation|cover|recommand/.test(t)) kind='letter';
    else if(/cv|resume|résumé|curriculum/.test(t)) kind='cv';
    out.push({i, kind});
  });
  return out;
}
"""


def accept_consent(page: Any) -> Any:
    """Ticks the MANDATORY consent boxes (T&Cs, terms, privacy policy, data processing) needed to apply.

    Does NOT tick marketing opt-ins (newsletter, commercial offers) nor a box that hands
    the data to third parties; the decision is `consentement_a_cocher`, shared with
    fill_application (apply_runner had its own copy of the old rule).
    """
    lire = r"""
    () => [...document.querySelectorAll('input[type=checkbox]')].map((b, i) => {
      if (b.checked || b.disabled) return null;
      // texte associé : label[for], parent, aria-label, texte voisin
      let t = '';
      if (b.id) { const l = document.querySelector(`label[for="${CSS.escape(b.id)}"]`); if (l) t += ' ' + l.innerText; }
      t += ' ' + (b.getAttribute('aria-label')||'');
      const p = b.closest('label') || b.parentElement;
      if (p) t += ' ' + (p.innerText||'');
      const N = s => s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
      return {i, t: N(t).slice(0, 300), req: b.required || b.getAttribute('aria-required') === 'true'};
    }).filter(Boolean)"""
    cocher = r"""
    (idx) => { const boxes = [...document.querySelectorAll('input[type=checkbox]')]; let n = 0;
      for (const i of idx) { try { boxes[i].click(); n++; } catch(e){} } return n; }"""
    try:
        boites = page.evaluate(lire)
        idx = [b["i"] for b in boites if consentement_a_cocher(b["t"], bool(b["req"]))]
        return page.evaluate(cocher, idx) if idx else 0
    except Exception:  # noqa: BLE001
        avalee()
        return 0


def smart_upload(page: Any, cv: Any, letter: Any) -> Any:
    """Uploads CV + letter by matching each input[type=file] by label (cv/letter).

    Hidden inputs are handled (set_input_files works even when not visible).
    """
    from pathlib import Path as _P

    done = []
    try:
        metas = page.evaluate(_FILEINPUT_JS)
    except Exception:  # noqa: BLE001
        avalee()
        metas = []
    files: dict[str, Any] = {
        "cv": cv if cv and _P(cv).exists() else None,
        "letter": letter if letter and _P(letter).exists() else None,
    }
    used = set()
    # 1) match by label
    for m in metas:
        f = files.get(m["kind"])
        if f and m["kind"] not in used:
            try:
                page.locator(f'[data-wn-file="{m["i"]}"]').set_input_files(f, timeout=3000)
                done.append(f"{m['kind']}:{_P(f).name}")
                used.add(m["kind"])
            except Exception:  # noqa: BLE001
                avalee()
    # 2) fallback: remaining inputs -> cv then letter in order of appearance
    order = [x for x in ("cv", "letter") if x not in used and files.get(x)]
    for m in metas:
        if not order:
            break
        k = order[0]
        try:
            page.locator(f'[data-wn-file="{m["i"]}"]').set_input_files(files[k], timeout=2500)
            done.append(f"{k}:{_P(files[k]).name}")
            used.add(k)
            order.pop(0)
        except Exception:  # noqa: BLE001
            avalee()
    return done


# ── UNIVERSAL APPLICATION FILLING: all the fields + all the documents ─────────
# Scans EVERY editable element (shadow DOM), classifies it, fills it. Coverage report.
_FILL_SCAN_JS = r"""
() => {
  const N=s=>(s||'').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'');
  const deep=(root,acc,sel)=>{root.querySelectorAll(sel).forEach(e=>acc.push(e));root.querySelectorAll('*').forEach(e=>{if(e.shadowRoot)deep(e.shadowRoot,acc,sel);});return acc;};
  const lab=el=>{let t='';if(el.id){const l=document.querySelector(`label[for="${CSS.escape(el.id)}"]`);if(l)t+=' '+l.textContent;}const p=el.closest('label,.form-group,.field,.form-field,.input-group,[class*=field i],[class*=form-row i]');if(p)t+=' '+(p.textContent||'').slice(0,120);const pr=el.previousElementSibling;if(pr&&['LABEL','SPAN','DIV','P'].includes(pr.tagName))t+=' '+pr.textContent;return t;};
  const vis=el=>{const r=el.getBoundingClientRect();return r.width>0&&r.height>0;};
  let k=0; const out=[];
  deep(document,[],'input,textarea,select').forEach(el=>{
    const type=(el.type||el.tagName).toLowerCase();
    // password: never filled (no password handled by the programs, AGENTS.md); it
    // received the e-mail through « identifiant » (audit 2026-11-03).
    if(['hidden','submit','button','image','reset','search','password'].includes(type))return;
    const key=N([el.name,el.id,el.placeholder,el.getAttribute('aria-label'),el.autocomplete,lab(el)].join(' '));
    // bug5 : ne PAS remplir les champs recherche d'offre / newsletter / filtre (pas le formulaire de candidature)
    const SKIP=/(recherch|\bsearch\b|\bquery\b|keyword|mot.?cle|filtre|\bfilter\b|newsletter|s'?abonn|subscribe|alerte.?(email|emploi|job))/;
    const inSearchForm=(()=>{const f=el.closest('form');if(!f)return false;const fa=N((f.id||'')+(f.className||'')+(f.getAttribute('role')||'')+(f.getAttribute('action')||''));return /search|recherch|newsletter|subscribe|abonn/.test(fa);})();
    if((SKIP.test(key)||inSearchForm) && type!=='file'){return;}
    el.setAttribute('data-wn-fa',k);
    const o={i:k,tag:el.tagName,type,key:key.slice(0,140),
      required:el.required||el.getAttribute('aria-required')==='true',
      filled:!!(el.value&&String(el.value).trim() && type!=='radio' && type!=='checkbox'),
      vis:vis(el)};
    if(el.tagName==='SELECT') o.options=[...el.options].map(x=>({t:(x.text||'').trim(),v:x.value}));
    if(type==='radio') o.rvalue=N(el.value+' '+lab(el));
    if(type==='checkbox') o.checked=el.checked;
    out.push(o); k++;
  });
  return out;
}
"""


# rich lexicon: (regex on the field's context) -> profile key. Order = priority.
_PROFILE_LEX = [
    (r"(e-?mail|courriel|identifiant|username|login|user_?mail)", "email"),
    (r"(first.?name|f.?name|fname|pr[eé]nom|given.?name|vorname|nome)", "prenom"),
    (r"(last.?name|l.?name|lname|surname|family.?name|nom de famille|nachname|\bnom\b)", "nom"),
    # The DATE only: « Ville / lieu de naissance » received the birth date.
    (
        r"(date.?(de.?)?naissance|birth.?date|date.?of.?birth|\bd\.?o\.?b\b|geburtsdatum|data.?di.?nascita)",
        "date_naissance",
    ),
    (r"(nationalit|nationality|staatsang)", "nationalite"),
    (r"(linked ?in)", "linkedin"),
    (r"(github)", "github"),
    # no bare « book »: it is in « Facebook »
    (r"(portfolio|site ?web|website|url perso|personal (site|web))", "site_web"),
    # no bare « numéro »: social security, passport and street numbers got the phone
    (r"(mobile|portable|handy|t[eé]l[eé]?(phone)?|phone|tel\b)", "tel"),
    (r"(code postal|zip|postal|\bcp\b|plz|postcode)", "cp"),
    (r"(city|ville|localit|commune|stadt|citt)", "ville"),
    (r"(country|pays|land|nation)", "pays"),
    (r"(adresse|address|rue|street|stra[sß]e|via\b|voie)", "adresse"),
    (
        r"(disponibilit|availability|date.*(d[eé]but|entr[eé]e)|start date|preavis|pr[eé]avis|notice)",
        "disponibilite",
    ),
    (
        r"(salaire|salary|r[eé]mun[eé]ration|pr[eé]tention|expected.*(salary|comp)|gehalt|package)",
        "salaire_souhaite",
    ),
    (r"(mobilit|mobility|relocation|d[eé]m[eé]nag|willing to move)", "mobilite"),
    (r"(permis|driver|driving licen|f[üu]hrerschein)", "permis"),
    (
        r"(niveau.?(d')?[eé]tude|degree|dipl[oô]me|education level|study level|abschluss|qualification)",
        "niveau_etudes",
    ),
    (
        r"(poste actuel|dernier poste|current (position|job|role|title)|current employer|employeur actuel|titre du poste)",
        "dernier_poste",
    ),
    (r"(langue|language|sprach|lingua)", "langues"),
    (r"(comp[eé]tence|skills|comp[eé]tences cl[eé]|kenntnisse)", "competences"),
    (
        # no bare « comment »: « Comment avez-vous connu… » received the letter
        r"(message|motivation|lettre|cover|pourquoi|presentation|about you|tell us|parlez|why|motiv|commentaires?\b)",
        "message",
    ),
    (
        r"(full.?name|nom complet|votre nom|\bname\b|vollst[aä]ndiger name)",
        "full",
    ),  # generic last
]

# Fields never filled: identity numbers, bank and card details, passwords, and the
# sensitive questions (disability, health, religion…). They stay for the user, listed
# in `unmatched` when required. The keys come accent-free and lower case from the scan.
_SENSIBLE = (
    r"(securite sociale|social security|\bssn\b|\bnir\b|national insurance|passeport|passport"
    r"|carte d.?identite|identity card|id number|\biban\b|\bbic\b|swift|carte bancaire|credit card"
    r"|card number|\bcvv\b|mot de passe|password|kennwort|passwort|handicap|rqth|disabilit"
    r"|sante|health|religio|ethni|orientation|casier|criminal)"
)
# The field is about SOMEONE ELSE (employer, manager, referee, school): the person's
# own name, e-mail or phone has nothing to do there. « Nom de l'employeur » and « Nom
# du manager » received the user's own name (audit 2026-11-03).
_AUTRUI = (
    r"(employeur|employer|entreprise|company|societe|manager|superieur|responsable|referent"
    r"|referee|reference|contact d.?urgence|emergency|ecole|school|universit|parrain|recruteur)"
)
_PERSONNE = {"nom", "prenom", "full", "email", "tel"}
# A street or house number is not the address; a birthplace is not the current city.
_NUMERO_VOIE = (
    r"(numero de (rue|voie)|n.? de (rue|voie)|street number|house number|hausnummer"
    r"|(lieu|ville|pays|commune|departement) de naissance|birth.?place|place of birth"
    r"|(country|city) of birth|geburtsort)"
)


def _match_profile_key(key: str) -> str | None:
    if _re_lex.search(_SENSIBLE, key) or _re_lex.search(_NUMERO_VOIE, key):
        return None
    for rx, pk in _PROFILE_LEX:
        if _re_lex.search(rx, key):
            if pk in _PERSONNE and _re_lex.search(_AUTRUI, key):
                return None
            return pk
    return None


# Consent boxes. A box that hands the data to THIRD PARTIES is never ticked, nor a
# marketing one; the others only when required or worded as the site's terms.
# « J'accepte que mes données soient transmises à des tiers » was ticked (audit 2026-11-03).
_CONSENT_OUI = (
    r"(cgu|cgv|condition|politique|traitement.*donn|j'?ai lu|termes|terms|privacy|consent|rgpd"
    r"|mentions|accept)"
)
_CONSENT_FORT = (
    r"(cgu|conditions? generales|terms (of|and)|privacy|politique de confidentialit|j'?ai lu)"
)
_CONSENT_NON = (
    r"(newsletter|marketing|commercial|actualit|offres|promo|partenaires|partners?|tiers|third.?part"
    r"|transmi|transf[eé]r|partag|\bshar(e|ing)|cession|\bsell|\bvend|alerte?s?\b)"
)


def consentement_a_cocher(cle: str, requis: bool) -> bool:
    """Should this unticked consent checkbox be ticked? `cle`: its label context."""
    if not _re_lex.search(_CONSENT_OUI, cle, _re_lex.I) or _re_lex.search(
        _CONSENT_NON, cle, _re_lex.I
    ):
        return False
    return requis or bool(_re_lex.search(_CONSENT_FORT, cle, _re_lex.I))


_CONSENT_DIALOG_JS = r"""
() => {
  const vis = el => { const r=el.getBoundingClientRect(); return r.width>4 && r.height>4; };
  // dialogue de consentement obligatoire : bouton Proceed/Continuer/Accepter (PAS Decline/Refuser)
  const OK = /^(proceed|continuer|continue|accept|accepter|j'?accepte|i agree|agree|allow|ok|confirmer|confirm|valider|weiter|akzeptieren)$/i;
  const NO = /(decline|refuser|cancel|annuler|reject|ablehnen)/i;
  const dialogs = [...document.querySelectorAll('[role=dialog],[aria-modal="true"],.modal,.dialog,[class*="dialog" i],[class*="modal" i]')].filter(vis);
  for (const dg of dialogs) {
    const txt = (dg.innerText||'').toLowerCase();
    if (!/(consent|privacy|confidentialit|données|data|conditions|terms|traitement|rgpd|gdpr)/.test(txt)) continue;
    const btn = [...dg.querySelectorAll('button,a,[role=button]')].filter(vis)
      .find(b => { const t=(b.innerText||b.value||'').trim(); return t && t.length<20 && OK.test(t) && !NO.test(t); });
    if (btn) { btn.click(); return {clicked: (btn.innerText||'').trim()}; }
  }
  return {clicked: ''};
}
"""


def accept_consent_dialog(page: Any) -> Any:
    """Clique Proceed/Continuer d'un dialogue de consentement obligatoire (≠ submit, ≠ Decline)."""
    try:
        return page.evaluate(_CONSENT_DIALOG_JS)
    except Exception:  # noqa: BLE001
        avalee()
        return {"clicked": ""}


_HOMME = ("monsieur", "m", "mr", "male", "homme", "herr")
_FEMME = ("madame", "mme", "mrs", "ms", "female", "femme", "frau")
_RX_TITRES = r"\b(monsieur|madame|mme|mrs?|ms|m|male|female|homme|femme|herr|frau)\b"


def _civilite(valeur: Any) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(words of the user's title, words of the other), or nothing when the profile is silent."""
    v = _fold(valeur or "").rstrip(".")
    if v in _HOMME:
        return _HOMME, _FEMME
    if v in _FEMME:
        return _FEMME, _HOMME
    return (), ()


def _best_form_target(page: Any) -> Any:
    """Returns the context (page OR iframe) that contains the real form.

    SmartRecruiters/Taleo/SuccessFactors load the form in an iframe: we choose the
    frame with the most visible input fields.
    """
    try:
        best_n = page.evaluate(_COUNT_VISIBLE_INPUTS_JS)
    except Exception:  # noqa: BLE001
        avalee()
        best_n = 0
    best = page
    try:
        main = page.main_frame
    except Exception:  # noqa: BLE001
        avalee()
        main = None
    for fr in getattr(page, "frames", []):
        if fr is main:
            continue
        try:
            if fr.is_detached():  # dead frame (page changed) → never a target
                continue
        except Exception:  # noqa: BLE001
            avalee()
            continue
        try:
            n = fr.evaluate(_COUNT_VISIBLE_INPUTS_JS)
        except Exception:  # noqa: BLE001
            avalee()
            continue
        if n > best_n + 1:  # margin: does not switch for 1 isolated field
            best, best_n = fr, n
    return best


def fill_application(
    page: Any, profile: dict[str, Any], cv: Any = None, letter: Any = None, docs: Any = None
) -> dict[str, Any]:
    """UNIVERSAL APPLY: recognises ALL the field patterns and fills everything — text/email/tel/date/select(dropdown)/radio(title)/checkbox(T&Cs)/textarea + upload of ALL the documents (CV, letter, + extra docs by label).

    Looks for the form in the iframes (SmartRecruiters/Taleo) if the page is empty.
    Returns {total, filled, uploaded, consent, cover_pct, unmatched:[…]}.
    """
    from pathlib import Path as _P

    page = _best_form_target(page)  # switches to the form's iframe if needed
    try:
        fields = page.evaluate(_FILL_SCAN_JS)
    except Exception:  # noqa: BLE001
        avalee()
        return {
            "total": 0,
            "filled": 0,
            "uploaded": 0,
            "docs": [],
            "consent": 0,
            "cover_pct": 0,
            "unmatched": [],
        }
    filled = 0
    unmatched = []
    text_fields = [f for f in fields if f["type"] not in ("radio", "checkbox", "file")]
    for f in text_fields:
        if f["filled"]:
            filled += 1
            continue  # already filled
        pk = _match_profile_key(f["key"])
        val = profile.get(pk) if pk else None
        if not val:
            if f["vis"] and f.get("required"):
                unmatched.append(f["key"][:40])
            continue
        loc = page.locator(f'[data-wn-fa="{f["i"]}"]').first
        try:
            if f["tag"] == "SELECT":
                iso = pk in ("pays", "nationalite")
                if _pick_option(loc, f.get("options", []), str(val), iso=iso):
                    filled += 1
            else:
                loc.fill(str(val), timeout=2500)
                filled += 1
        except Exception:  # noqa: BLE001
            avalee()
    # Title of address: the profile's (`formulaire.civilite`), never a guess. It used to
    # tick « Monsieur » and pick « France » for every user of the program.
    oui, non = _civilite(profile.get("civilite"))
    if oui:
        for f in [x for x in fields if x["tag"] == "SELECT" and not x["filled"]]:
            if _re_lex.search(r"(civilit|title|anrede|salutation)", f["key"]) and _pick_option(
                page.locator(f'[data-wn-fa="{f["i"]}"]').first,
                f.get("options", []),
                oui[0],
                oui[1:],
            ):
                filled += 1
        radios = [f for f in fields if f["type"] == "radio"]
        titres = [f for f in radios if _re_lex.search(_RX_TITRES, f.get("rvalue", ""))]
        if not any(f.get("checked") for f in titres):
            for f in titres:
                mots = set(_re_lex.findall(r"[a-z]+", f.get("rvalue", "")))
                if mots & set(oui) and not mots & set(non):
                    try:
                        page.locator(f'[data-wn-fa="{f["i"]}"]').first.check(timeout=1500)
                        filled += 1
                        break
                    except Exception:  # noqa: BLE001
                        avalee()
    # mandatory consent CHECKBOX (T&Cs/GDPR) — not marketing
    consent = 0
    for f in [x for x in fields if x["type"] == "checkbox" and not x.get("checked")]:
        if consentement_a_cocher(f["key"], bool(f.get("required"))):
            try:
                page.locator(f'[data-wn-fa="{f["i"]}"]').first.check(timeout=1500)
                consent += 1
            except Exception:  # noqa: BLE001
                avalee()
    # bug7: after ticking the T&Cs, a consent dialog (Proceed/Continuer) may open
    # (SuccessFactors #dataPrivacyId). Clicking Proceed = validating the mandatory box, NOT submitting.
    if consent:
        try:
            page.evaluate(_CONSENT_DIALOG_JS)
        except Exception:  # noqa: BLE001
            avalee()
    # UPLOAD all documents: CV + letter by label + extra docs
    uploaded = smart_upload(page, cv, letter)
    if docs:  # docs = liste de chemins additionnels -> file inputs restants
        try:
            metas = page.evaluate(_FILEINPUT_JS)
            free = [m for m in metas]
            for path in docs:
                if not (path and _P(path).exists()):
                    continue
                for m in free:
                    try:
                        page.locator(f'[data-wn-file="{m["i"]}"]').set_input_files(
                            path, timeout=2500
                        )
                        uploaded.append("doc:" + _P(path).name)
                        free.remove(m)
                        break
                    except Exception:  # noqa: BLE001
                        avalee()
        except Exception:  # noqa: BLE001
            avalee()
    total = len([f for f in fields if f["vis"] and f["type"] not in ("radio", "checkbox")])
    cover = round(100 * filled / total) if total else 0
    return {
        "total": total,
        "filled": filled,
        "uploaded": len(uploaded),
        "docs": uploaded,
        "consent": consent,
        "cover_pct": cover,
        "unmatched": unmatched[:8],
    }


def _fold(s: str) -> str:
    """Lowercase + no accents (Française→francaise) to match the <option>s."""
    import unicodedata as _ud

    return "".join(
        c for c in _ud.normalize("NFD", str(s).lower()) if _ud.category(c) != "Mn"
    ).strip()


def _pick_option(loc: Any, options: Any, val: Any, extra: Any = (), iso: bool = False) -> bool:
    """Selects the option of a <select> matching val (label/value), + extra variants.

    Accent-insensitive. The BEST option wins, not the first that loosely matches:
    exact label or value, then the option containing the value, then the longest
    option label contained in the value (« Bac+5 » for « Bac+5 (Master) », not « Bac »).
    `iso`: also the two-letter code (option value='FR' for 'Française') — countries
    only: on any list, « ba » (Bachelor) was picked for « Bac+5 » (audit 2026-11-03).
    """
    cands = [c for c in [_fold(val)] + [_fold(e) for e in extra] if c]
    meilleur, rang = None, (0, 0)
    try:
        for i, o in enumerate(options):
            t = _fold(o.get("t") or "")
            ov = _fold(o.get("v") or "")
            if not t and not ov:
                continue
            for c in cands:
                if c == t or c == ov:
                    note = 4
                elif t and c in t:
                    note = 3
                elif len(t) >= 3 and t in c:
                    note = 2
                elif iso and len(c) >= 4 and len(ov) == 2 and ov == c[:2]:
                    note = 1
                else:
                    continue
                if (note, len(t)) > rang:
                    meilleur, rang = i, (note, len(t))
        if meilleur is not None:
            loc.select_option(index=meilleur, timeout=2000)
            return True
    except Exception:  # noqa: BLE001
        avalee()
    return False
