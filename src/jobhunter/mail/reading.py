"""Read emails from a local export: a .mbox file or a folder of .eml files.

Part of jobhunter.mail. Each source returns `Courriel` objects: sender, subject,
date and raw text of the body (HTML reduced to text). Attachments are ignored.

**No mailbox access.** JobHunter never connects to a mail account (no Gmail API,
no IMAP, no token): the user exports or drags the emails they choose. The Gmail
API reading was removed on 2026-12-13 — a read token gave access to the whole mailbox.
"""

import email
import email.policy
import email.utils
import html
import mailbox
import re
from collections.abc import Iterator
from dataclasses import dataclass
from email.message import Message
from pathlib import Path

_LIMITE_CORPS = 20000


@dataclass(frozen=True)
class Courriel:
    """A received email, reduced to what serves to propose a status."""

    de: str  # « Nom <adresse> » tel quel
    sujet: str
    le: str  # YYYY-MM-DD; "" if the date is unreadable
    corps: str  # texte brut


def _texte_html(h: str) -> str:
    h = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", h, flags=re.S | re.I)
    h = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", h, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", h))


def _corps(m: Message) -> str:
    """The message text: the text/plain part, otherwise the HTML reduced to text."""
    simple: list[str] = []
    riche: list[str] = []
    for partie in m.walk() if m.is_multipart() else [m]:
        if partie.get_content_disposition() == "attachment":
            continue
        type_ = partie.get_content_type()
        if type_ not in ("text/plain", "text/html"):
            continue
        octets = partie.get_payload(decode=True)
        if not isinstance(octets, bytes):
            continue
        try:
            texte = octets.decode(partie.get_content_charset() or "utf-8", "replace")
        except LookupError:  # unknown character set
            texte = octets.decode("utf-8", "replace")
        (simple if type_ == "text/plain" else riche).append(texte)
    texte = "\n".join(simple) if simple else _texte_html("\n".join(riche))
    return " ".join(texte.split())[:_LIMITE_CORPS]


def _date(valeur: str | None) -> str:
    try:
        d = email.utils.parsedate_to_datetime(valeur or "")
    except (TypeError, ValueError, IndexError):
        return ""
    return d.date().isoformat() if d else ""


def depuis_message(m: Message) -> Courriel:
    """Un message `email` → `Courriel`."""
    return Courriel(
        de=str(m.get("From") or ""),
        sujet=" ".join(str(m.get("Subject") or "").split()),
        le=_date(m.get("Date")),
        corps=_corps(m),
    )


def depuis_octets(brut: bytes) -> Courriel:
    """Un courriel brut (RFC 5322) → `Courriel`."""
    return depuis_message(email.message_from_bytes(brut, policy=email.policy.default))


def depuis_mbox(chemin: Path) -> Iterator[Courriel]:
    """The emails of an .mbox file (Google Takeout export, Thunderbird…)."""
    boite = mailbox.mbox(str(chemin), create=False)
    try:
        for m in boite:
            yield depuis_message(m)
    finally:
        boite.close()


def depuis_eml(dossier: Path) -> Iterator[Courriel]:
    """The .eml files of a folder (an email dragged out of the mail client).

    One .eml file given directly is read too: it gave "0 courriel(s) lus" silently.
    """
    for p in [dossier] if dossier.is_file() else sorted(dossier.rglob("*.eml")):
        yield depuis_octets(p.read_bytes())
