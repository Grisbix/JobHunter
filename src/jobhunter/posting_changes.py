"""What changed in a posting since the user applied.

The copy kept the day of the application (jobhunter.postings) is the version applied
to. An employer sometimes edits the posting afterwards: the salary goes, « remote »
becomes « hybrid », two more years are asked. That is worth knowing before an
interview. The facts of both texts are read by the same functions and compared; the
wording itself is only said to have changed when most of it did.

Idea: career-ops' « Role Change Radar » (MIT), which compares the listed facts of a
role. Here both sides must come from texts that are near-identical in reach, or two
ways of reading one page would look like an edit: see `comparable`.

The caller (programs/posting_watch) does the reading.
"""

import re
from typing import Any

TEXTE_MIN = 200
# Share of words two readings of the same posting have in common. Under it, the copy
# kept came from another place (a job board's summary, a page cut short).
MEME_LECTURE = 0.8
REECRIT = 0.6

_RX_MOT = re.compile(r"[^\W\d_]{4,}")
_TT = r"t[ée]l[ée][- ]?travail"
_RX_SUR_SITE = re.compile(
    rf"\b(?:pas|aucun|sans)\s+(?:de\s+)?{_TT}|{_TT}\s*:\s*non\b|\b(?:no|not)\s+remote"
    r"|\b100\s?%\s*(?:on-?site|sur\s+site|(?:en\s+)?pr[ée]sentiel)|\bfully\s+on-?site|\bon-?site\s+only",
    re.I,
)
_RX_A_DISTANCE = re.compile(
    rf"\bfull(?:y)?[- ]remote|\bremote[- ]only|\b100\s?%\s*(?:remote|(?:en\s+)?{_TT})"
    rf"|{_TT}\s+(?:complet|total|int[ée]gral)|\bwork\s+from\s+anywhere",
    re.I,
)
_RX_PARTIEL = re.compile(rf"\bhybrid[e]?\b|{_TT}|\bremote(?:ly)?\b|\bhome\s?-?office\b", re.I)

_NOMBRE = r"\d{1,3}(?:[ .,'’\u202f\xa0]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_DEVISE = r"€|£|\$|EUR|CHF|USD|GBP|euros?"
_RX_MONTANT = re.compile(
    rf"(?:(?:{_DEVISE})\s?({_NOMBRE})\s?(k)?(?!\s?[KkMm]\w*\b)|({_NOMBRE})\s?(k)?\s?(?:{_DEVISE}))"
    r"(?!\s?(?:M\b|m(?:illions?|rd|ds)|billions?|milliards?))",
    re.I,
)
_RX_PAIE = re.compile(
    r"salaire|r[ée]mun[ée]ration|salary|compensation|\bpay\b|package|indemnit|gehalt|verg[üu]tung"
    r"|\bfixe\b|\bbrut|per\s+(?:year|annum|month)|par\s+(?:an|mois)|/\s?(?:an|mois|year|month)\b",
    re.I,
)
_RX_PERIODE = re.compile(r"\bdu\s+(\d{4}-\d{2}-\d{2})\s+au\s+(\d{4}-\d{2}-\d{2})\b")


def _mots(t: str) -> set[str]:
    return {m.casefold() for m in _RX_MOT.findall(t or "")}


def ressemblance(a: str, b: str) -> float:
    """Share of words two texts have in common, 0 to 1."""
    x, y = _mots(a), _mots(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def comparable(copie: str, lu: str) -> bool:
    """Whether the copy kept and the page just read are two readings of the same text."""
    return ressemblance(copie, lu) >= MEME_LECTURE


def _valeur(nombre: str, k: str | None) -> float:
    n = re.sub(r"[ '’\u202f\xa0]", "", nombre)
    n = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", n).replace(",", ".")
    try:
        return float(n) * (1000 if k else 1)
    except ValueError:
        return 0.0


def montants(t: str) -> list[float]:
    """The pay amounts a posting states, sorted: near a pay word, 500 at least."""
    out = set()
    for m in _RX_MONTANT.finditer(t or ""):
        autour = t[max(0, m.start() - 80) : m.end() + 25]
        v = _valeur(m.group(1) or m.group(3), m.group(2) or m.group(4))
        if 500 <= v <= 1_000_000 and _RX_PAIE.search(autour):
            out.add(v)
    return sorted(out)


def teletravail(t: str) -> str:
    """« sur site », « complet », « partiel », or "" when the posting does not say."""
    for rx, nom in (
        (_RX_SUR_SITE, "sur site"),
        (_RX_A_DISTANCE, "complet"),
        (_RX_PARTIEL, "partiel"),
    ):
        if rx.search(t or ""):
            return nom
    return ""


def faits(t: str, titre: str = "") -> dict[str, Any]:
    """The facts of a posting that matter to someone who applied."""
    from jobhunter.scoring.fit import experience_years, langue_exigee
    from jobhunter.sources.common import contrat_de_la_description

    p = _RX_PERIODE.search(t or "")
    return {
        "salaire": montants(t),
        "teletravail": teletravail(t),
        "contrat": contrat_de_la_description(t),
        "experience": experience_years(t, titre),
        "langue": langue_exigee(t),
        "dates": f"{p.group(1)} → {p.group(2)}" if p else "",
    }


def _dire_salaire(v: list[float]) -> str:
    if not v:
        return ""
    dits = [f"{x:,.0f}".replace(",", " ") for x in (v[0], v[-1])]
    return dits[0] if dits[0] == dits[1] else " – ".join(dits)


def _meme_salaire(a: list[float], b: list[float]) -> bool:
    """Same bounds within 5 %: a V.I.E allowance follows a scale revised every quarter."""
    if not a or not b:
        return a == b
    return all(abs(x - y) <= 0.05 * x for x, y in ((a[0], b[0]), (a[-1], b[-1])))


def comparer(avant: str, apres: str, titre: str = "") -> list[dict[str, str]]:
    """The changes from one text to the other: [{"quoi", "avant", "apres"}], [] if none.

    "" as a value means the posting does not say (any more). Nothing is concluded from
    a text under 200 characters, or one written in another language: the site answered
    with something else than the posting.
    """
    from jobhunter.scoring.fit import langue_redaction

    if min(len(avant or ""), len(apres or "")) < TEXTE_MIN:
        return []
    if langue_redaction(avant) != langue_redaction(apres):
        return []
    a, b = faits(avant, titre), faits(apres, titre)
    out = []
    if not _meme_salaire(a["salaire"], b["salaire"]):
        out.append(("salaire", _dire_salaire(a["salaire"]), _dire_salaire(b["salaire"])))
    for quoi in ("teletravail", "contrat", "langue", "dates"):
        if a[quoi] != b[quoi]:
            out.append((quoi, a[quoi], b[quoi]))
    if a["experience"] != b["experience"]:
        out.append(("experience", str(a["experience"] or ""), str(b["experience"] or "")))
    if ressemblance(avant, apres) < REECRIT:
        out.append(("texte", "", ""))
    return [{"quoi": q, "avant": x, "apres": y} for q, x, y in out]
