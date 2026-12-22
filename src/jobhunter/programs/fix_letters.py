#!/usr/bin/env python3
"""fix_letters.py — Restores the existing letters (Lettres/Par_offre):
  1. JUSTIFIES the body + turns on automatic HYPHENATION (justified text without gaps/rivers)
  2. regenerates the twin PDFs (LibreOffice, in batches)

The formulas of the old generator it used to soften ("Concrètement, je peux
mobiliser…") are in none of the 3,371 letters on disk (06/12/2026): that pass is gone.

Idempotent. Run: python JobHunter.pyw fix_letters [--dry] [--no-pdf]"""

import argparse
import sys

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn

from jobhunter import root as _racine
from jobhunter.log import avalee

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper

ROOT = _racine.racine()

from jobhunter import paths as chemins

LT_DIR = chemins.LT_PAR_OFFRE

# lines NOT to justify (headers, signature, subject…). Only lines over 90 characters
# are justified, so the phone and the email never are: they need no entry here.
# "06" and "07" used to be listed, as SUBSTRINGS: any body paragraph quoting a
# figure such as "2006" stayed ragged.
from jobhunter import profile as _P

_ID = _P.identite()
NO_JUST = tuple(
    x
    for x in (
        "madame, monsieur",
        "objet :",
        "à l'attention",
        _ID["nom"].lower(),
        _ID["ville"].lower(),
        "@",
    )
    if x
)


def corriger(doc) -> bool:
    """Justification and hyphenation on an open document. True if it changed."""
    changed = False
    try:
        s = doc.settings.element
        if s.find(qn("w:autoHyphenation")) is None:
            s.append(s.makeelement(qn("w:autoHyphenation"), {qn("w:val"): "true"}))
            changed = True
    except Exception:  # noqa: BLE001
        avalee()
    for p in doc.paragraphs:
        t = p.text.strip()
        if (
            len(t) > 90
            and not any(k in t.lower() for k in NO_JUST)
            and p.alignment != WD_ALIGN_PARAGRAPH.JUSTIFY
        ):
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            changed = True
    return changed


def fix_doc(path, dry=False):
    from jobhunter.programs.refresh_letters import enregistrer

    try:
        doc = Document(str(path))
    except Exception:  # noqa: BLE001
        avalee()
        return False
    changed = corriger(doc)
    if changed and not dry and not enregistrer(doc, path):
        return False
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--no-pdf", action="store_true")
    a = ap.parse_args(argv)
    docs = sorted(LT_DIR.glob("*.docx"))
    print(f"{len(docs)} lettres docx à traiter…")
    touched = []
    for i, f in enumerate(docs):
        if fix_doc(f, dry=a.dry):
            touched.append(f)
        if (i + 1) % 300 == 0:
            print(f"  … {i + 1}/{len(docs)}")
    print(f"{'[DRY] ' if a.dry else ''}{len(touched)} lettres modifiées (justif/césure)")
    if a.dry or a.no_pdf or not touched:
        return
    from jobhunter.documents.rendering import soffice, to_pdf_lot

    pdfs = [f for f in touched if f.with_suffix(".pdf").exists()]
    if not soffice():
        print(f"! LibreOffice absent — {len(pdfs)} PDF non régénérés.")
        return
    print(f"Régénération de {len(pdfs)} PDF (par lots)…")
    print(f"PDF régénérés : {to_pdf_lot(pdfs)}/{len(pdfs)}")


if __name__ == "__main__":
    main()
