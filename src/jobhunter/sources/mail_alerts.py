"""Job-alert emails: the offers Indeed, LinkedIn, Apec and BPCE send to the user's inbox.

Indeed (403), Apec (DataDome) and BPCE (robots.txt, CAPTCHA) cannot be read by a
program, and they must not be forced. But the user can subscribe to their job alerts,
and the alert emails carry each offer's title, company, place and link. This source
reads those emails — read-only, through the Gmail access the user already granted for
« Statuts depuis mes courriels » (jobhunter.mail.reading), or from an exported .mbox
file or a folder of .eml files — and turns each linked offer into a queue entry.

It never opens an offer page: the link is rebuilt to its plain public form (Indeed
`viewjob?jk=`, LinkedIn `jobs/view/<id>`, Apec `detail-offre/<id>`) and stored as is.
It never opens a browser either: in a collection, without a valid Gmail token, the
source says so and is skipped (`interactif=False`).

Measured on 2026-12-08: 50 Indeed alerts received between August and 22/10/2026, 39 of
their offers absent from the queue.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from email.utils import parseaddr
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from jobhunter import log as _journal
from jobhunter import root as _racine
from jobhunter.mail import reading as _lecture
from jobhunter.sources.common import _mk, title_ok

_log = _journal.journal(__name__)

JOURS = 14  # the alerts read on each collection; the merge drops what is already queued
MAXIMUM = 300  # emails read at most
# Gmail search: only the senders below, so that no other email is downloaded.
REQUETE = "from:(indeed OR linkedin OR apec OR bpce)"

# Sender's domain → sender name (the source is `alerte-<name>`).
EXPEDITEURS = {
    "indeed.com": "indeed",
    "indeed.fr": "indeed",
    "linkedin.com": "linkedin",
    "apec.fr": "apec",
    "bpce.fr": "bpce",
    "groupebpce.com": "bpce",
    "groupebpce.fr": "bpce",
}

# (sender, pattern on the decoded link, canonical URL from the match). The id is the
# first group; the canonical link drops every tracking parameter.
_LIENS: dict[str, tuple[re.Pattern[str], str]] = {
    "indeed": (
        re.compile(r"indeed\.[a-z.]+/[^\s\"'<>]*?[?&;]jk=([0-9a-f]{16})", re.I),
        "https://fr.indeed.com/viewjob?jk={}",
    ),
    "linkedin": (
        re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?#\s]*?-)?(\d{6,})", re.I),
        "https://www.linkedin.com/jobs/view/{}/",
    ),
    "apec": (
        re.compile(r"apec\.fr/[^\s\"'<>]*?detail-offre/([0-9]{5,}[A-Z]?)", re.I),
        "https://www.apec.fr/candidat/recherche-emploi.html/emploi/detail-offre/{}",
    ),
    "bpce": (
        re.compile(
            r"(https?://[a-z0-9.-]*bpce[a-z0-9.-]*/[^\s\"'<>?#]*?"
            r"(?:job|offre|emploi|poste)[^\s\"'<>?#]*)",
            re.I,
        ),
        "{}",
    ),
}

# Anchor texts that are a button, not a title.
_RX_GENERIQUE = re.compile(
    r"^(voir|view|postuler|apply|candidater|en savoir plus|découvrir|decouvrir|plus|"
    r"see|show|consulter|détails?|details?|offre|job|emploi|cliquez|click|here|ici)\b",
    re.I,
)
# Text pieces after a title that are not the company or the place.
_RX_BRUIT = re.compile(
    r"(nouveau|new|candidature simplifi|easy apply|il y a|ago|€|\$|£|par an|per year|"
    r"/ ?(an|mois|heure)|sponsoris|promu|promoted|urgent|actively|recrute activement|"
    r"répond|responds|\d+ (candidat|applicant))",
    re.I,
)


class _Morceaux(HTMLParser):
    """The email's HTML as a sequence: ("a", href, text) for a link, ("t", text) otherwise."""

    def __init__(self) -> None:
        """Start an empty sequence."""
        super().__init__(convert_charrefs=True)
        self.suite: list[tuple[str, ...]] = []
        self._href: str | None = None
        self._texte: list[str] = []
        self._ignore = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a link, or skip a style/script block."""
        if tag in ("style", "script", "head"):
            self._ignore += 1
        elif tag == "a":
            self._fermer()
            self._href = dict(attrs).get("href") or ""
        elif tag in ("br", "p", "div", "td", "tr", "li", "table", "span"):
            self._couper()

    def handle_endtag(self, tag: str) -> None:
        """Close a link, or a block that separates two pieces of text."""
        if tag in ("style", "script", "head"):
            self._ignore = max(0, self._ignore - 1)
        elif tag == "a":
            self._fermer()
        elif tag in ("p", "div", "td", "tr", "li", "table", "span"):
            self._couper()

    def handle_data(self, data: str) -> None:
        """Gather the text."""
        if not self._ignore:
            self._texte.append(data)

    def _couper(self) -> None:
        if self._href is None:
            self._texte_libre()
        else:
            self._texte.append(" ")

    def _texte_libre(self) -> None:
        t = " ".join("".join(self._texte).split())
        self._texte = []
        if t:
            self.suite.append(("t", t))

    def _fermer(self) -> None:
        if self._href is None:
            self._texte_libre()
            return
        self.suite.append(("a", self._href, " ".join("".join(self._texte).split())))
        self._href, self._texte = None, []

    def close(self) -> None:
        """End the sequence."""
        super().close()
        self._fermer()


def expediteur(c: _lecture.Courriel) -> str | None:
    """The alert's sender name (« indeed »…), or None for any other email."""
    adresse = parseaddr(c.de)[1].lower()
    domaine = adresse.rpartition("@")[2]
    for d, nom in EXPEDITEURS.items():
        if domaine == d or domaine.endswith("." + d):
            return nom
    return None


def lien_offre(nom: str, href: str) -> tuple[str, str] | None:
    """(id, canonical URL) of an offer link from sender `nom`, None for any other link.

    Tracking redirects carry the real link percent-encoded, sometimes twice: it is
    decoded up to three times before giving up.
    """
    rx, gabarit = _LIENS[nom]
    u = html.unescape(href or "")
    for _ in range(4):
        m = rx.search(u)
        if m:
            ident = m.group(1)
            return ident.lower() if nom == "bpce" else ident, gabarit.format(ident)
        suivant = unquote(u)
        if suivant == u:
            break
        u = suivant
    return None


def _titre_valable(t: str) -> bool:
    return len(t) >= 4 and bool(re.search(r"[^\W\d_]{3}", t)) and not _RX_GENERIQUE.match(t)


def _infos(suite: list[tuple[str, ...]], i: int) -> tuple[str, str]:
    """(company, place) from the text pieces right after the title link at `i`.

    Alerts write them as two lines (Indeed, Apec) or one « Company · Place » line
    (LinkedIn). Badges, salaries and « il y a 3 jours » are skipped.
    """
    pieces: list[str] = []
    for morceau in suite[i + 1 : i + 8]:
        if morceau[0] == "a":
            if pieces:
                break
            continue
        t = morceau[1]
        if len(t) > 120 or _RX_BRUIT.search(t):
            continue
        pieces += [p.strip() for p in re.split(r"\s[·•|]\s", t) if p.strip()]
        if len(pieces) >= 2:
            break
    return (pieces[0] if pieces else ""), (pieces[1] if len(pieces) > 1 else "")


def offres_du_courriel(c: _lecture.Courriel) -> list[dict[str, Any]]:
    """The offers linked in one alert email, deduplicated by id, in order of appearance.

    The same offer is often linked three times (logo, title, « Voir l'offre »): the
    title is the first link text that reads as one.
    """
    nom = expediteur(c)
    if not nom or not c.html:
        return []
    p = _Morceaux()
    p.feed(c.html)
    p.close()
    vues: dict[str, dict[str, Any]] = {}
    for i, morceau in enumerate(p.suite):
        if morceau[0] != "a":
            continue
        trouve = lien_offre(nom, morceau[1])
        if not trouve:
            continue
        ident, url = trouve
        texte = morceau[2]
        if vues.get(ident) or not _titre_valable(texte):
            vues.setdefault(ident, {})  # keeps the order of first appearance
            continue
        entreprise, lieu = _infos(p.suite, i)
        vues[ident] = _mk(texte, url, entreprise, lieu, c.le, f"alerte-{nom}")
    return [o for o in vues.values() if o]


def offres(courriels: Iterable[_lecture.Courriel]) -> list[dict[str, Any]]:
    """The offers of every alert email, one per URL, kept by the profile's title filter."""
    gardees: dict[str, dict[str, Any]] = {}
    for c in courriels:
        for o in offres_du_courriel(c):
            if o["entreprise"] and title_ok(o["titre"]):
                gardees.setdefault(o["url"], o)
    return list(gardees.values())


def _courriels(mbox: str, jours: int) -> Iterable[_lecture.Courriel]:
    if mbox:
        chemin = Path(mbox)
        if chemin.suffix.lower() == ".mbox":
            return _lecture.depuis_mbox(chemin)
        return _lecture.depuis_eml(chemin)
    return _lecture.depuis_gmail(
        _racine.dossier_cles(),
        jours=jours,
        maximum=MAXIMUM,
        requete=REQUETE,
        interactif=False,
    )


def scan_alertes_email(mbox: str = "", jours: int = JOURS) -> list[dict[str, Any]]:
    """The offers of the job-alert emails received over the last `jours` days.

    Args:
        mbox: an .mbox file, a folder of .eml files or one .eml file; "" = Gmail.
        jours: maximum age of the emails read from Gmail.

    Returns:
        The offers, ready for the merge. [] when Gmail access was never granted.
    """
    try:
        lus = [c for c in _courriels(mbox, jours) if expediteur(c)]
    except (FileNotFoundError, PermissionError, ImportError) as e:
        # Not a refusal: the user has not connected Gmail. Said once, then skipped.
        print(f"  alertes e-mail sautées : {e}")  # noqa: T201
        return []
    trouvees = offres(lus)
    par_expediteur: dict[str, int] = {}
    for o in trouvees:
        par_expediteur[o["source"]] = par_expediteur.get(o["source"], 0) + 1
    detail = ", ".join(
        f"{k.removeprefix('alerte-')} {v}" for k, v in sorted(par_expediteur.items())
    )
    print(  # noqa: T201
        f"  {len(lus)} alerte(s) lue(s), {len(trouvees)} offre(s)"
        + (f" ({detail})" if detail else "")
    )  # noqa: T201
    _log.info("alertes e-mail : %d courriels, %d offres", len(lus), len(trouvees))
    return trouvees
