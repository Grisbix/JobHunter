"""Conversion .docx -> .pdf (LibreOffice).

Partie de jobhunter.documents (ancien Scripts/tailor_application.py, phase 3.5).
"""

import os
import queue
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from jobhunter import log as _journal

_log = _journal.journal(__name__)


# ---- PDF via LibreOffice ----
# Windows, then macOS, then whatever the PATH holds (Linux: /usr/bin/soffice). The
# Windows paths alone left every macOS and Linux installation without a PDF, the CV
# and letter going out as .docx (measured 2026-10-24, LibreOffice installed).
SOFFICE = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
] + [x for x in (shutil.which("soffice"), shutil.which("libreoffice")) if x]


def soffice() -> str | None:
    """The LibreOffice program found on this computer, None if none."""
    return next((s for s in SOFFICE if Path(s).exists()), None)


def pages_png(pdf: Path, largeur: int = 1100, maximum: int = 4) -> list[bytes]:
    """The PDF's first pages as PNG, `largeur` pixels wide.

    The window shows these pictures rather than the PDF itself: the web view's PDF
    reader is not always there (the user, 2026-11-02: « prévisualiser la version pdf
    depuis l'app sans ouvrir word »). [] if the file cannot be read.
    """
    try:
        import pymupdf

        with pymupdf.open(str(pdf)) as doc:
            images = []
            for page in list(doc)[:maximum]:
                zoom = largeur / max(page.rect.width, 1)
                images.append(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png"))
            return images
    except Exception as e:  # noqa: BLE001 — a picture missing is not an error
        _log.warning(f"  ! aperçu PDF impossible : {e}")
        return []


# LibreOffice converts in BATCH. One conversion at a time costs 1.2 s, most of
# which is the program start-up: 3336 letters would take more than an hour. A
# single start-up for 150 files brings that down to a few minutes.
LOT_PDF = 150
# And SEVERAL INSTANCES AT ONCE, each with its own profile (one profile serves one
# instance only). Measured on 16 threads, 150 CVs (2026-12-16): one instance 35 s,
# two 21 s, six 10 s. A private profile also keeps clear of a LibreOffice the user has
# open, which would otherwise receive the conversion and drop it.
PARALLELES = max(1, min(6, (os.cpu_count() or 2) // 2))
# Windows refuses a command line over 32 767 characters (WinError 206): 300 long CV
# names went past it. A batch stops below this length, whatever `lot` says.
LIGNE_MAX = 24_000


def _paquets(liste: list[Path], lot: int, paralleles: int) -> list[list[Path]]:
    """`liste` cut in batches for `paralleles` instances.

    At most `lot` files each, small enough to keep every instance busy, and each under
    the command-line length.
    """
    taille = max(1, min(lot, -(-len(liste) // paralleles)))
    paquets: list[list[Path]] = []
    courant: list[Path] = []
    longueur = 0
    for f in liste:
        n = len(str(f)) + 3
        if courant and (len(courant) >= taille or longueur + n > LIGNE_MAX):
            paquets.append(courant)
            courant, longueur = [], 0
        courant.append(f)
        longueur += n
    if courant:
        paquets.append(courant)
    return paquets


def to_pdf_lot(
    fichiers: list[Path],
    dossier: Path | None = None,
    lot: int = LOT_PDF,
    paralleles: int | None = None,
) -> int:
    """Converts .docx files to PDF in batches, several LibreOffice instances at once.

    Args:
        fichiers: the Word documents.
        dossier: where the PDFs go; None = next to each file (grouped by folder).
        lot: most files per LibreOffice start.
        paralleles: instances at once (default PARALLELES), each with its own profile.

    Returns:
        The number of PDFs that exist afterwards for these files.
    """
    exe = soffice()
    if not exe or not fichiers:
        return 0
    n_par = max(1, paralleles or PARALLELES)
    groupes: dict[Path, list[Path]] = {}
    for f in fichiers:
        groupes.setdefault(dossier or f.parent, []).append(f)
    travaux = [
        (sortie, paquet)
        for sortie, liste in groupes.items()
        for paquet in _paquets(liste, lot, n_par)
    ]
    n_par = min(n_par, len(travaux))
    profils = [Path(tempfile.mkdtemp(prefix="jh_libreoffice_")) for _ in range(n_par)]
    libres: queue.SimpleQueue[Path] = queue.SimpleQueue()
    for pr in profils:
        libres.put(pr)

    def convertir(num: int, sortie: Path, paquet: list[Path]) -> int:
        profil = libres.get()  # one instance per profile, at any time
        try:
            subprocess.run(
                [exe, "--headless", "-env:UserInstallation=" + profil.as_uri()]
                + ["--convert-to", "pdf", "--outdir", str(sortie)]
                + [str(f) for f in paquet],
                check=True,
                capture_output=True,
                timeout=60 + 8 * len(paquet),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as e:  # noqa: BLE001
            _log.warning(f"  ! lot PDF {num} : {type(e).__name__}")
        finally:
            libres.put(profil)
        return sum(1 for f in paquet if (sortie / f.with_suffix(".pdf").name).exists())

    try:
        with ThreadPoolExecutor(n_par) as ex:
            return sum(ex.map(lambda a: convertir(a[0], *a[1]), enumerate(travaux, 1)))
    finally:
        for pr in profils:
            shutil.rmtree(pr, ignore_errors=True)


_PROFIL: Path | None = None


def _profil_prive() -> Path:
    """This process's own LibreOffice profile, made once, removed at exit.

    On the default profile, a LibreOffice left hanging (a step cut by its timer while
    it converted) takes every later conversion and never answers: on 16/12/2026 each
    PDF of the daily run waited its 90 s until the step was cut at 90 min. A private
    profile is the user's open LibreOffice's business no more than a stray instance's.
    """
    global _PROFIL
    if _PROFIL is None:
        import atexit

        _PROFIL = Path(tempfile.mkdtemp(prefix="jh_libreoffice_"))
        atexit.register(shutil.rmtree, _PROFIL, True)
    return _PROFIL


def to_pdf(docx_path: Path) -> Path | None:
    """Converts a .docx to PDF through LibreOffice, next to the file.

    Args:
        docx_path: the Word document.

    Returns:
        The path of the PDF, or None if LibreOffice is missing or failed.
    """
    exe = soffice()
    if not exe:
        return None
    try:
        subprocess.run(
            [
                exe,
                "--headless",
                "-env:UserInstallation=" + _profil_prive().as_uri(),
                "--convert-to",
                "pdf",
                "--outdir",
                str(docx_path.parent),
                str(docx_path),
            ],
            check=True,
            capture_output=True,
            timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # no console flash
        )
        return docx_path.with_suffix(".pdf")
    except Exception as e:  # noqa: BLE001
        _log.warning(f"  ! PDF échec: {e}")
        return None
