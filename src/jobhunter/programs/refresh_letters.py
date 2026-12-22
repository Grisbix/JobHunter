#!/usr/bin/env python3
"""refresh_letters.py — Refreshes ALL the letters (Lettres/Par_offre):
  1. DATE: replaces the date with today's, in French and in English
     (adds a right-aligned "Le …" to a French letter that has none)
  2. ORDER: "Objet : …" BEFORE "Madame, Monsieur," (French standard)
  3. RECIPIENT: no known recruiter name → removes the company block
     ("<Entreprise>" + "À l'attention du service Recrutement")

`dater()` does step 1 alone for ONE letter, with its PDF: the assisted application
calls it before showing the letter, so the one that leaves carries the day's date.

Idempotent. Run: python JobHunter.pyw refresh_letters [--dry] [--no-pdf]"""

import argparse
import re
import sys
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

from jobhunter import root as _racine
from jobhunter.documents import generated as _generes
from jobhunter.log import avalee

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper

ROOT = _racine.racine()

from jobhunter import paths as chemins
from jobhunter.programs import util as jutil
from jobhunter.storage import queue as queue_io

LT_DIR = chemins.LT_PAR_OFFRE
QUEUE = _racine.scripts() / "apply_queue.json"

MOIS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_FR = (
    r"\d{1,2}(?:er)?\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet"
    r"|ao[ûu]t|septembre|octobre|novembre|d[ée]cembre)\s+\d{4}"
)
_EN = "(?:" + "|".join(MONTHS) + ")"
DATE_RX = re.compile(r"^\s*(le\s+)?" + _FR + r"\s*[.,]?\s*$", re.I)
_FR_RX = re.compile(_FR, re.I)
# The English letter writes "6 December 2026", or "December 6, 2026" for North
# America (tailor_letter). Only the French one was refreshed: the 1,801 English
# letters kept the date they were generated on (06/12/2026).
_EN_JOUR_MOIS = re.compile(r"^\s*\d{1,2}\s+" + _EN + r"\s+\d{4}\s*$")
_EN_MOIS_JOUR = re.compile(r"^\s*" + _EN + r"\s+\d{1,2},\s+\d{4}\s*$")
ATTN_RX = re.compile(r"^\s*(à\s+l'attention|a\s+l'attention|attn)", re.I)


def date_du_jour(langue: str = "fr", mois_d_abord: bool = False, jour: date | None = None) -> str:
    """Today's date as the letter writes it: "Le 6 décembre 2026", "6 December 2026",
    "December 6, 2026". Computed at each call: the application stays open for days."""
    j = jour or date.today()
    if langue == "en":
        m = MONTHS[j.month - 1]
        return f"{m} {j.day}, {j.year}" if mois_d_abord else f"{j.day} {m} {j.year}"
    return f"Le {j.day} {MOIS[j.month - 1]} {j.year}"


def _entreprises_by_letter():
    """letter stem -> company (from the queue) to remove the recipient line."""
    out = {}
    try:
        q = queue_io.charger(QUEUE, descriptions=False)
        for x in q:
            u = x.get("lettre") or ""
            if u:
                p = jutil.chemin_de(u)
                out[p.stem] = (x.get("entreprise") or "").strip()
    except Exception:  # noqa: BLE001
        avalee()
    return out


def _set_text(p, txt):
    for r in p.runs:
        r.text = ""
    (p.runs[0] if p.runs else p.add_run("")).text = txt


# ── Cleaning the job title in letters ALREADY written ────────────────────────
from jobhunter.documents.common import _de, titre_poste  # single source of the cleaning

# The two phrasings produced over time by the generator.
# We capture the title up to a FIXED anchor, not up to the end of the line:
# " … a retenu" and "… au sein de" bound the capture without swallowing the rest.
# re.S mandatory: some posting titles contain a line break
# ("… G4\nJob ID : 279556"). Without it, the pattern does not match at all and the
# paragraph stays as is. titre_poste() then reduces the blanks.
_OBJ_RX = re.compile(r"^(\s*Objet\s*:\s*Candidature au poste )(?:de |d')(.+?)\s*$", re.S)
_INTRO_RX = re.compile(r"^(.*?Votre annonce pour le poste )(?:de |d')(.+?)( a retenu.*)$", re.S)
_INTRO2_RX = re.compile(r"^(.*?Le poste )(?:de |d')(.+?)( au sein de .*)$", re.S)


def _nettoie_titre_dans(txt, ent=""):
    """Returns the corrected paragraph, or None if it does not contain a job title."""
    for rx in (_OBJ_RX, _INTRO_RX, _INTRO2_RX):
        m = rx.match(txt)
        if not m:
            continue
        brut = m.group(2)
        # old format: "… au poste de <role>, <COMPANY>". The current
        # generator no longer puts the company in the subject — we remove it here too.
        if ent:
            brut = re.sub(r"[,\s]+" + re.escape(ent) + r"\s*$", "", brut, flags=re.I)
        propre = titre_poste(brut)
        if not propre:
            # unusable title (postal address…): we do not make up an absurd sentence
            return "Objet : Candidature spontanée" if rx is _OBJ_RX else None
        reste = m.group(3) if rx.groups >= 3 else ""
        return m.group(1) + _de(propre) + reste
    return None


def _dater(doc, jour: date | None = None) -> bool:
    """Step 1 on an open document. True if it changed."""
    paras = doc.paragraphs
    for p in paras[:10]:
        t = p.text.strip()
        neuf = None
        if DATE_RX.match(t):
            neuf = date_du_jour("fr", jour=jour)
        elif _EN_JOUR_MOIS.match(t):
            neuf = date_du_jour("en", False, jour)
        elif _EN_MOIS_JOUR.match(t):
            neuf = date_du_jour("en", True, jour)
        if neuf is not None:
            if t == neuf:
                return False
            _set_text(p, neuf)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            return True
        # old format: date buried in the multi-line header → replaces in the text
        m = _FR_RX.search(p.text)
        if m and len(p.text) < 200:
            new = p.text[: m.start()] + date_du_jour("fr", jour=jour)[3:] + p.text[m.end() :]
            if new == p.text:
                return False
            _set_text(p, new)
            return True
    # no date: a French letter receives one before Objet / Madame
    anchor = next(
        (p for p in paras[:14] if p.text.strip().lower().startswith(("objet", "madame, monsieur"))),
        None,
    )
    if anchor is None:
        return False
    np = anchor.insert_paragraph_before(date_du_jour("fr", jour=jour))
    np.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    return True


def corriger(doc, ent="", jour: date | None = None) -> bool:
    """Steps 1 to 3 on an open document (nothing saved). True if it changed."""
    changed = _dater(doc, jour)
    paras = doc.paragraphs

    # 2) RECIPIENT: removes "À l'attention…" + the adjacent company-only line
    kill = []
    for i, p in enumerate(paras[:14]):
        t = p.text.strip()
        if ATTN_RX.match(t):
            kill.append(p)
            prev = paras[i - 1].text.strip() if i else ""
            if prev and len(prev) < 60 and (not ent or prev.lower().startswith(ent.lower()[:12])):
                kill.append(paras[i - 1])
        elif ent and t and t.lower() == ent.lower() and len(t) < 60:
            # company-only line (old format, after "Madame, Monsieur,")
            kill.append(p)
    for p in set(kill):
        p._element.getparent().remove(p._element)
        changed = True

    # 4) SUBJECT + INTRO: the raw title of the posting ("… (H/F) CDI - Paris") is
    #    not a job title. See tailor_application.titre_poste().
    for p in doc.paragraphs[:16]:
        neuf = _nettoie_titre_dans(p.text, ent)
        if neuf is not None and neuf != p.text:
            _set_text(p, neuf)
            changed = True

    # 3) ORDER: Objet BEFORE Madame, Monsieur
    paras = doc.paragraphs
    obj = next((p for p in paras[:14] if p.text.strip().lower().startswith("objet")), None)
    sal = next(
        (p for p in paras[:14] if p.text.strip().lower().startswith("madame, monsieur")), None
    )
    if obj is not None and sal is not None:
        oi = paras.index(obj)
        si = paras.index(sal)
        if si < oi:  # salutation before the subject → moves the subject just before it
            sal._element.addprevious(obj._element)
            changed = True
    return changed


def enregistrer(doc, path: Path) -> bool:
    """Saves an in-place edit. False if the file is locked (OneDrive, Word).

    A letter the user retouched by hand stays marked as retouched: `noter()` after our
    edit used to record the user's text as generated, and the next regeneration then
    overwrote it (generated.enregistrer protects only what is marked).
    """
    retouchee = _generes.retouche(path)
    try:
        doc.save(str(path))
    except OSError:
        return False
    if not retouchee:
        _generes.noter(path)  # our own edit, not a retouch
    return True


def fix_doc(path, ent="", dry=False):
    try:
        doc = Document(str(path))
    except Exception:  # noqa: BLE001
        avalee()
        return False
    changed = corriger(doc, ent)
    if changed and not dry and not enregistrer(doc, path):
        return False  # locked file → we skip, can be rerun
    return changed


def dater(chemin: Path) -> bool:
    """Puts today's date on ONE letter and remakes its PDF. True if the date changed.

    `chemin`: the letter, .docx or .pdf (its .docx next to it is the source).
    """
    from jobhunter.documents.rendering import to_pdf

    docx = Path(chemin).with_suffix(".docx")
    if not docx.is_file():
        return False
    try:
        doc = Document(str(docx))
    except Exception:  # noqa: BLE001
        avalee()
        return False
    if not _dater(doc) or not enregistrer(doc, docx):
        return False
    to_pdf(docx)
    return True


def main(argv=None):
    # Inter-process lock on the queue: this program reads the companies from it and
    # rewrites the letters it points to, which a regeneration may write at the same time.
    if not jutil.garder(QUEUE):
        return 3
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args(argv)
    ents = _entreprises_by_letter()
    docs = sorted(LT_DIR.glob("*.docx"))
    print(f"{len(docs)} lettres — date du jour : {date_du_jour()}")
    touches = []
    for i, f in enumerate(docs):
        if fix_doc(f, ents.get(f.stem, ""), dry=a.dry):
            touches.append(f)
        if (i + 1) % 300 == 0:
            print(f"  … {i + 1}")
    print(
        f"{'[DRY] ' if a.dry else ''}{len(touches)} lettres mises à jour (date/ordre/destinataire)"
    )
    if a.dry or a.no_pdf:
        return 0
    from jobhunter.documents.rendering import soffice, to_pdf_lot

    # stale PDFs (mtime) regenerated, ours and any older ones
    todo = [
        f
        for f in docs
        if f.with_suffix(".pdf").exists()
        and f.with_suffix(".pdf").stat().st_mtime < f.stat().st_mtime
    ]
    if not soffice():
        print(f"! LibreOffice absent — {len(todo)} PDF non resynchronisés")
        return 0
    print(f"Resynchronisation de {len(todo)} PDF (par lots)…")
    print(f"PDF resynchronisés : {to_pdf_lot(todo)}/{len(todo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
