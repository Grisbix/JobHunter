"""The keys of the official collection APIs: where each source reads them, and their entry.

Each source reads ITS file in `Scripts/` (ignored by git): France Travail
`francetravail.json`, Adzuna `adzuna.json`, Jooble `jooble.json`. Before 2.12, the
application's entry wrote France Travail into `api_keys.json`, which no source reads:
the key was lost without a word. The entry now goes through this module, which writes
the file the source really reads.

No value is displayed or logged. `presente()` only says whether the fields exist,
without returning them.

On Windows the secret fields are stored encrypted with DPAPI, for the Windows account
that wrote them: « dpapi:<base64> » in the file, never the key itself. Before 3.90 they
were in clear, readable by anything that copies the folder (a backup, a ZIP, a cloud
sync). A file still in clear is encrypted the first time a source reads it. A key
encrypted on another account or computer cannot be read here (`Illisible`): it has to
be entered again. Elsewhere than Windows, the fields stay as written.

Every reader goes through `lire()`, never `json.loads` on the file.
"""

import base64
import contextlib
import ctypes
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from jobhunter.storage import lock as _verrou
from jobhunter.storage.atomic import ecrire_json

ATTENTE = 10  # seconds of waiting for the lock of a key file


@dataclass(frozen=True)
class Cle:
    """A source's key: its file, its fields, and where to get it."""

    nom: str
    libelle: str
    fichier: str
    champs: tuple[str, ...]
    secrets: tuple[str, ...]  # fields masked during entry
    obtenir: str  # official page where the key is created
    # What the form shows: one readable label per field (the site's own name for it in
    # brackets), and the three steps to get the key. Shown in the app's language
    # (web.texts), so French here.
    etiquettes: tuple[str, ...] = ()
    etapes: tuple[str, ...] = ()

    def etiquette(self, champ: str) -> str:
        """The form's label of `champ`, its raw name when none is written."""
        i = self.champs.index(champ)
        return self.etiquettes[i] if i < len(self.etiquettes) else champ


CLES = {
    c.nom: c
    for c in (
        Cle(
            "francetravail",
            "France Travail",
            "francetravail.json",
            ("client_id", "client_secret"),
            ("client_secret",),
            "https://francetravail.io",
            ("Identifiant client (client_id)", "Clé secrète (client_secret)"),
            (
                "Crée un compte sur francetravail.io, puis « Mes applications » → « Créer une application ».",
                "Abonne l'application à l'API « Offres d'emploi v2 ».",
                "Copie ici son identifiant client et sa clé secrète.",
            ),
        ),
        Cle(
            "adzuna",
            "Adzuna",
            "adzuna.json",
            ("app_id", "app_key"),
            ("app_key",),
            "https://developer.adzuna.com",
            ("Identifiant (Application ID)", "Clé (Application Key)"),
            (
                "Crée un compte gratuit sur developer.adzuna.com (« Register »).",
                "Ouvre « Dashboard » → « API Access Details ».",
                "Copie ici l'Application ID et l'Application Key.",
            ),
        ),
        Cle(
            "jooble",
            "Jooble",
            "jooble.json",
            ("key",),
            ("key",),
            "https://jooble.org/api/about",
            ("Clé API",),
            (
                "Remplis le formulaire de la page Jooble API.",
                "La clé arrive par e-mail.",
                "Colle-la ici.",
            ),
        ),
        Cle(
            "usajobs",
            "USAJOBS",
            "usajobs.json",
            ("email", "key"),
            ("key",),
            "https://developer.usajobs.gov/apirequest/",
            ("E-mail de la demande", "Clé API"),
            (
                "Demande une clé sur developer.usajobs.gov avec ton e-mail.",
                "La clé arrive par e-mail.",
                "Saisis ici cet e-mail et la clé.",
            ),
        ),
    )
}


PREFIXE = "dpapi:"
# Ties the encryption to JobHunter: another program of the same account calling DPAPI
# without this value cannot decrypt the fields.
_ENTROPIE = b"Grisbix.JobHunter api_keys"


class Illisible(ValueError):
    """A secret encrypted by another Windows account or computer: to be entered again."""


def _dpapi(donnees: bytes, chiffrer: bool) -> bytes:
    """CryptProtectData / CryptUnprotectData for the current user, without any dialog."""
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    fonction = crypt32.CryptProtectData if chiffrer else crypt32.CryptUnprotectData
    fonction.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    fonction.restype = wintypes.BOOL

    def blob(b: bytes) -> tuple[Blob, ctypes.Array[ctypes.c_char]]:
        tampon = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(tampon, ctypes.POINTER(ctypes.c_char))), tampon

    entree, _t1 = blob(donnees)
    entropie, _t2 = blob(_ENTROPIE)
    sortie = Blob()
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if not fonction(
        ctypes.byref(entree),
        None,
        ctypes.byref(entropie),
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(sortie),
    ):
        raise OSError(ctypes.get_last_error(), "DPAPI")  # type: ignore[attr-defined,unused-ignore]
    try:
        return ctypes.string_at(sortie.pbData, sortie.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(sortie.pbData, ctypes.c_void_p))


def _chiffrable() -> bool:
    return sys.platform == "win32"


def proteger(valeur: str) -> str:
    """`valeur` as stored: encrypted on Windows (already encrypted: unchanged)."""
    if not _chiffrable() or not valeur or valeur.startswith(PREFIXE):
        return valeur
    brut = _dpapi(valeur.encode("utf-8"), chiffrer=True)
    return PREFIXE + base64.b64encode(brut).decode("ascii")


def devoiler(valeur: object) -> object:
    """A stored value in clear (in memory only); `Illisible` if it cannot be."""
    if not isinstance(valeur, str) or not valeur.startswith(PREFIXE):
        return valeur
    if not _chiffrable():
        raise Illisible("clé chiffrée sous Windows : à ressaisir ici")
    try:
        brut = base64.b64decode(valeur[len(PREFIXE) :], validate=True)
        return _dpapi(brut, chiffrer=False).decode("utf-8")
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise Illisible("clé chiffrée sur un autre compte ou ordinateur : à ressaisir") from e


def _cle_du_fichier(chemin: Path) -> Cle | None:
    return next((c for c in CLES.values() if c.fichier == chemin.name), None)


def _lire(chemin: Path) -> dict[str, object]:
    """The file as stored (secrets still encrypted); {} when absent."""
    if not chemin.exists():
        return {}
    ancien = json.loads(chemin.read_text(encoding="utf-8"))
    if not isinstance(ancien, dict):
        raise ValueError(f"{chemin.name} : contenu inattendu ; fichier conservé.")
    return ancien


def _a_chiffrer(cle: Cle | None, stocke: dict[str, object]) -> bool:
    return (
        _chiffrable()
        and cle is not None
        and any(
            isinstance(stocke.get(k), str) and stocke[k] and not str(stocke[k]).startswith(PREFIXE)
            for k in cle.secrets
        )
    )


def _chiffrer_fichier(chemin: Path, cle: Cle) -> None:
    """Encrypts in place the secret fields still in clear; under the file's lock."""
    if not _verrou.prendre_verrou(chemin, attente=ATTENTE, bavard=False):
        return  # someone writes it: encrypted at the next reading
    try:
        stocke = _lire(chemin)
        if _a_chiffrer(cle, stocke):
            for k in cle.secrets:
                if isinstance(stocke.get(k), str):
                    stocke[k] = proteger(str(stocke[k]))
            ecrire_json(chemin, stocke)
    finally:
        _verrou.rendre_verrou(chemin)


def lire(chemin: Path) -> dict[str, object]:
    """A key file with its secrets in clear, in memory; {} when absent.

    A file whose secrets are still in clear is encrypted on the way (Windows), silently
    on failure: the values read are good either way.

    Raises:
        OSError: the file cannot be read.
        ValueError: not a JSON object.
        Illisible: a secret encrypted by another account or computer.
    """
    stocke = _lire(chemin)
    valeurs = {k: devoiler(v) for k, v in stocke.items()}
    cle = _cle_du_fichier(chemin)
    if cle is not None and _a_chiffrer(cle, stocke):
        with contextlib.suppress(OSError, ValueError):
            _chiffrer_fichier(chemin, cle)
    return valeurs


def champs(chemin: Path, *noms: str) -> tuple[str, ...] | None:
    """The fields `noms` of a key file, stripped, or None if one is missing or empty.

    Raises what `lire` raises; a missing file gives None.
    """
    d = lire(chemin)
    valeurs = tuple(str(d.get(n) or "").strip() for n in noms)
    return valeurs if all(valeurs) else None


def presente(dossier: Path, nom: str) -> bool:
    """True if the source's file contains all its fields, not empty, readable here."""
    cle = CLES[nom]
    try:
        return champs(dossier / cle.fichier, *cle.champs) is not None
    except (OSError, ValueError):
        return False


def conseillee(dossier: Path, pays: str) -> str | None:
    """The free key that would bring the most offers to a profile in `pays`, if missing.

    France Travail in France: most of the offers outside executive jobs (waiters, cooks,
    nurses, drivers) are there and nowhere else open to us — Indeed refuses us. Adzuna
    elsewhere, in the countries it covers. None when the key is there or none applies.
    """
    from jobhunter.sources.aggregators import ADZUNA_COUVERTS

    pays = (pays or "fr").lower()
    nom = "francetravail" if pays == "fr" else "adzuna" if pays in ADZUNA_COUVERTS else None
    if nom is None or presente(dossier, nom):
        return None
    return nom


def a_brancher(dossier: Path, pays: str) -> list[str]:
    """The free keys that serve a profile in `pays` and are still missing, most useful first.

    Each install plugs in its own: a key is personal, tied to its owner's account and
    quota, and never shipped with the engine.
    """
    from jobhunter.sources.aggregators import ADZUNA_COUVERTS

    pays = (pays or "fr").lower()
    noms = [
        *(["francetravail"] if pays == "fr" else []),
        *(["usajobs"] if pays == "us" else []),
        *(["adzuna"] if pays in ADZUNA_COUVERTS else []),
        "jooble",
    ]
    return [n for n in noms if not presente(dossier, n)]


def enregistrer(dossier: Path, nom: str, valeurs: dict[str, str]) -> Path:
    """Writes a source's key into the file it reads.

    A field left empty keeps the value already stored: one can change the secret
    alone without retyping the identifier. The file's other options are kept.

    Args:
        dossier: the `Scripts/` folder.
        nom: `francetravail`, `adzuna` or `jooble`.
        valeurs: field → value entered.

    Returns:
        The file written.

    Raises:
        KeyError: unknown source.
        ValueError: a field is missing (neither entered nor already present), or the
            existing file is unreadable — it is then left as is.
    """
    cle = CLES[nom]
    chemin = dossier / cle.fichier
    # Read, complete, write under lock: two simultaneous entries (the app and
    # `jobhunter acces --set-key`) otherwise each kept the old file, and the
    # second erased the field changed by the first (Codex audit of 19/10).
    a_nous = not _verrou.tenu(chemin)
    if not _verrou.prendre_verrou(chemin, attente=ATTENTE, bavard=False):
        raise ValueError(f"{chemin.name} est en cours d'écriture ; réessaie dans un instant.")
    try:
        try:
            ancien = _lire(chemin)
        except json.JSONDecodeError as e:
            raise ValueError(f"{chemin.name} illisible ; fichier conservé.") from e
        for k in cle.champs:
            v = str(valeurs.get(k) or "").strip()
            if v:
                ancien[k] = v
        manquants = [k for k in cle.champs if not str(ancien.get(k) or "").strip()]
        if manquants:
            raise ValueError(f"Champ(s) obligatoire(s) : {', '.join(manquants)}.")
        for k in cle.secrets:
            ancien[k] = proteger(str(ancien[k]))
        ecrire_json(chemin, ancien)
    finally:
        if a_nous:
            _verrou.rendre_verrou(chemin)
    return chemin
