#!/usr/bin/env python3
"""sync_docs.py — CONSISTENCY KEEPER for CVs/letters. The .docx is the SOURCE, the .pdf is
DERIVED. When a docx changes somewhere, its pdf (and the app's links) follow.

Passes (default = all except --format):
  1. PAIRS     : docx without pdf → pdf generated; orphan pdf (without docx) → reported
  2. FRESHNESS : pdf older than its docx → regenerated (LibreOffice)
  3. LINKS     : broken cv/lettre of apply_queue.json → re-matched by file name;
                 a link to the .docx → its pdf, once there is one
  4. --format  : homogenises the letters (justified+hyphenation, today's date,
                 Objet before the salutation, recipient removed, AI dashes)

Run: python JobHunter.pyw sync_docs            # 1+2+3
     python JobHunter.pyw sync_docs --format   # 1+2+3+4
     python JobHunter.pyw sync_docs --dry      # shows without touching"""

import argparse
import sys

from jobhunter import root as _racine
from jobhunter.log import avalee

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # console : TextIOWrapper

HERE = _racine.scripts()
ROOT = HERE.parent
QUEUE = HERE / "apply_queue.json"

from jobhunter import links as liens
from jobhunter import paths as chemins
from jobhunter.documents import rendering as _rendu
from jobhunter.programs import util as jutil
from jobhunter.storage import queue as queue_io

DIRS = [chemins.CV_PAR_OFFRE, chemins.LT_PAR_OFFRE]
LT_DIR = chemins.LT_PAR_OFFRE
SOFFICE = _rendu.soffice()  # Windows, macOS or the PATH (documents.rendering)


def pass_pairs_freshness(dry=False):
    """PDFs missing or older than their .docx, converted in BATCHES.

    One LibreOffice start per file cost 1.2 s each: after a format pass, 1,558
    letters took about half an hour, the queue lock held all along (06/12/2026).
    """
    made = regen = orphans = 0
    for d in DIRS:
        if not d.exists():
            continue
        manquants, perimes = [], []
        for f in sorted(d.glob("*.docx")):
            pdf = f.with_suffix(".pdf")
            if not pdf.exists():
                manquants.append(f)
            elif pdf.stat().st_mtime < f.stat().st_mtime:
                perimes.append(f)
        if dry:
            made += len(manquants)
            regen += len(perimes)
        elif SOFFICE and (manquants or perimes):
            _rendu.to_pdf_lot(manquants + perimes, d)
            made += sum(1 for f in manquants if f.with_suffix(".pdf").exists())
            regen += sum(
                1
                for f in perimes
                if f.with_suffix(".pdf").exists()
                and f.with_suffix(".pdf").stat().st_mtime >= f.stat().st_mtime
            )
        stems = {f.stem for f in d.glob("*.docx")}
        orphans += sum(1 for f in d.glob("*.pdf") if f.stem not in stems)
    return made, regen, orphans


def sans_pdf():
    """The Word files that still have no PDF: what gets sent is missing."""
    return sum(
        1
        for d in DIRS
        if d.exists()
        for f in d.glob("*.docx")
        if not f.with_suffix(".pdf").exists()
    )


def pass_links(dry=False):
    """Broken cv/letter links in the queue → re-match by stem in the right folder."""
    try:
        q = queue_io.charger(QUEUE, descriptions=False)
    except Exception:  # noqa: BLE001
        avalee()
        return 0, 0
    fixed = broken = 0
    for x in q:
        for key, d in (("cv", DIRS[0]), ("lettre", DIRS[1])):
            u = x.get(key)
            if not u:
                continue
            p = jutil.chemin_de(u)
            if p.exists():
                # The Word file was linked for want of a PDF; now that there is one, it
                # is what gets sent (262 folders were left on their .docx, 12/2026).
                pdf = p.with_suffix(".pdf")
                if p.suffix.lower() == ".docx" and pdf.exists():
                    if not dry:
                        x[key] = liens.url_de(pdf)
                    fixed += 1
                continue
            # re-match: same stem, other extension or expected folder
            cand = None
            for ext in (p.suffix, ".pdf", ".docx"):
                c = d / (p.stem + ext)
                if c.exists():
                    cand = c
                    break
            if cand is not None:
                if not dry:
                    x[key] = liens.url_de(cand)
                fixed += 1
            else:
                broken += 1
    if fixed and not dry:
        jutil.jwrite(QUEUE, q)
    return fixed, broken


def _fix_dashes():
    """The user's own `fix_dashes.py`, in the data folder; None if there is none.

    It used to be a plain `import fix_dashes`: the data folder is never on sys.path,
    so the pass was skipped in silence every time (audit 2026-11-03)."""
    import importlib.util

    f = _racine.scripts() / "fix_dashes.py"
    if not f.is_file():
        print("  dashes: skipped (no fix_dashes.py in the data folder)")
        return None
    try:
        spec = importlib.util.spec_from_file_location("fix_dashes", f)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m if callable(getattr(m, "fix_doc", None)) else None
    except Exception as e:  # noqa: BLE001
        print(f"  dashes: skipped ({f.name} does not load: {type(e).__name__}: {e})")
        return None


def pass_format(dry=False):
    """Homogeneous format of the letters: justified+hyphenation+formulas (fix_letters),
    dashes (fix_dashes), date/order/recipient (refresh_letters)."""
    from docx import Document

    from jobhunter.programs import fix_letters, refresh_letters

    fix_dashes = _fix_dashes()
    ents = refresh_letters._entreprises_by_letter()
    n = 0
    docs = sorted(LT_DIR.glob("*.docx"))
    for i, f in enumerate(docs):
        c = False
        try:
            # ONE opening and at most one save for our two passes; they used to
            # open and save each file on their own. fix_dashes is the user's own
            # script, called with the path as before.
            doc = Document(str(f))
            ours = fix_letters.corriger(doc)
            ours |= refresh_letters.corriger(doc, ents.get(f.stem, ""))
            if ours and not dry:
                ours = refresh_letters.enregistrer(doc, f)
            c |= ours
            if fix_dashes:
                c |= bool(fix_dashes.fix_doc(f, dry=dry))
        except Exception:  # noqa: BLE001
            avalee()
            continue
        n += bool(c)
        if (i + 1) % 300 == 0:
            print(f"  … format {i + 1}/{len(docs)}")
    return n


def main(argv=None):
    # Inter-process lock: this program rewrites the ENTIRE queue. If
    # another one does it at the same time (scheduled task vs app), the last one
    # to write erases the other's work.
    if not jutil.garder(QUEUE):
        return 3
    ap = argparse.ArgumentParser()
    ap.add_argument("--format", action="store_true", help="homogénéise aussi le format des lettres")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    tag = "[DRY] " if a.dry else ""
    if a.format:
        n = pass_format(dry=a.dry)
        print(f"{tag}format homogénéisé : {n} lettres touchées")
    made, regen, orphans = pass_pairs_freshness(dry=a.dry)
    fixed, broken = pass_links(dry=a.dry)
    print(f"{tag}pdf créés: {made} · pdf resynchronisés: {regen} · pdf orphelins: {orphans}")
    print(f"{tag}liens queue réparés: {fixed} · liens toujours cassés: {broken}")
    if not a.dry and (n := sans_pdf()):
        # It said « tout est aligné » here with 262 letters and CVs left in Word format.
        print(f"! {n} sans PDF — LibreOffice absent ou en échec.")
    elif not (regen or made or fixed) or not a.dry:
        print("✅ docx = source, pdf = dérivé — tout est aligné.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
