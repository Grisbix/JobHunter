"""What a seasonal posting says besides the job: its season, and whether it houses you.

For seasonal work these two decide as much as the title does: a waiter without a flat in
Val d'Isère cannot take a post « non logé ». The wordings come from 216 real postings
(EURES, Alps and Riviera, 2026-12-22). Nothing is guessed: no wording, no answer.
"""

import re
from typing import Any

FOURNI, POSSIBLE, NON = "fourni", "possible", "non"

_LOGER = r"log[ée](?:e|s|es)?(?:\(e\))?"
_LOGEMENT = r"(?:logement|h[ée]bergement)s?"

# Read in this order: « poste non logé — possibilité de poursuivre » is a refusal, and
# « possibilité de logement » is not yet a promise.
_LOGE_NON = re.compile(
    rf"\b(?:non|pas)[\s-]+(?:nourris?\s+(?:et\s+|ni\s+)?)?{_LOGER}\b|\bni\s+{_LOGER}\b"
    rf"|\b(?:sans|aucun|pas\s+(?:de|d['’]))\s*{_LOGEMENT}\b"
    rf"|\b{_LOGEMENT}\s+(?:non\s+(?:fourni|inclus|assur[ée]|compris)|pas\s+(?:fourni|inclus))"
    r"|\b(?:no|without)\s+(?:staff\s+)?accommodation\b|\baccommodation\s+(?:is\s+)?not\s+(?:provided|included)",
    re.I,
)
_LOGE_POSSIBLE = re.compile(
    rf"\bpossibilit[ée]s?\s+(?:de\s+|d['’]\s*)(?:un\s+|[êe]tre\s+)?(?:{_LOGEMENT}|{_LOGER})\b"
    rf"|\b(?:{_LOGEMENT}|{_LOGER})\s+(?:est\s+)?possibles?\b"
    r"|\b(?:staff\s+)?accommodation\s+(?:is\s+)?(?:available|possible)\b",
    re.I,
)
_LOGE_FOURNI = re.compile(
    rf"\bpostes?\s+(?:nourris?\s*(?:et|,|/|-)?\s*)?{_LOGER}\b"
    rf"|\bnourri(?:e|s|es)?(?:\(e\))?\s*(?:et|,|/|-)?\s*{_LOGER}\b"
    rf"|\b{_LOGER}\s+(?:et\s+|,\s*)nourri|\bserez\s+{_LOGER}\b"
    rf"|\b{_LOGER}\s+(?:sur\s+place|en\s+(?:colocation|logement|chambre|studio)|gratuitement)\b"
    rf"|\b{_LOGEMENT}\s+(?:(?:est|sont|individuel|partag[ée]|collectif)\s+)?"
    r"(?:mis\s+[àa]\s+(?:ta\s+|votre\s+)?disposition|inclus|fourni|assur[ée]|offert|gratuit|compris|sur\s+place"
    r"|de\s+fonction|en\s+(?:chambre|colocation|studio))s?\b"
    rf"|\bconditions\s+de\s+{_LOGEMENT}\b"
    r"|\b(?:staff\s+)?accommodation\s+(?:is\s+)?(?:provided|included)\b|\blive-in\b",
    re.I,
)

_MOIS = {
    "janv": 1, "fevr": 2, "févr": 2, "mars": 3, "avri": 4, "mai": 5, "juin": 6, "juil": 7,
    "aout": 8, "août": 8, "sept": 9, "octo": 10, "nove": 11, "dece": 12, "déce": 12,
}  # fmt: skip
_NOM_MOIS = (
    r"(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre"
    r"|d[ée]cembre)"
)
_ANNEE = r"20\d\d|\d\d(?!\s*[h:/\d]|\s*heures?|\s*jours?|\s*couverts?|\s*[€%])"


def _date(n: str) -> str:
    """The pattern of one date, its groups suffixed with `n`: « 1er déc. 2026 », « 04/05/27 »."""
    return (
        r"(?:(?:le\s+)?(?:\d{1,2}(?:er)?\s+)?(?:(?:la\s+)?(?:mi|fin|d[ée]but)[\s-]+)?(?:de\s+|d['’])?"
        rf"(?P<m{n}>{_NOM_MOIS})\b(?:\s+(?P<a{n}>{_ANNEE}))?"
        rf"|\d{{1,2}}[/.](?P<mn{n}>0?[1-9]|1[0-2])[/.](?P<an{n}>20\d\d|\d\d)\b)"
    )


_RX_PERIODE = re.compile(
    rf"\b(?:de|du|d['’]|d[èe]s(?:\s+le)?|[àa]\s+partir\s+d[eu']|:|entre)?\s*{_date('1')}"
    rf"\s*(?:jusqu['’](?:[àa]u?|en)|[àa]|au|-|–|→)\s*{_date('2')}",
    re.I,
)
_RX_DEBUT = re.compile(
    r"\b(?:[àa]\s+(?:partir|compter)\s+(?:du?\s*|de\s+|d['’])|d[èe]s\s+(?:le\s+)?(?:mois\s+de\s+)?"
    r"|(?:date\s+de\s+)?d[ée]but\s*(?:de\s+contrat|pr[ée]vue?)?\s*:\s*|prise\s+de\s+poste\s*(?:en|:|le)\s*)"
    rf"{_date('1')}",
    re.I,
)
_RX_FIN = re.compile(rf"\bjusqu(?:['’](?:[àa]u?|en)|e)\s+{_date('2')}", re.I)
_RX_SAISON = re.compile(
    r"\bsaison\s*(?:d['’]\s*)?(?P<nom>hiver(?:nale)?|[ée]t[ée]|estivale)\b"
    r"(?:\s*(?P<a>20\d\d|\d\d(?=\s*[/-]))(?:\s*[/-]\s*(?P<b>20\d\d|\d\d))?)?",
    re.I,
)


def _an(a: str | None) -> int:
    return 0 if not a else int(a) + (2000 if len(a) == 2 else 0)


def _lire_date(m: "re.Match[str]", n: str) -> tuple[int, int]:
    """(year, month) of a match; the year is 0 when the posting does not write it."""
    g = m.groupdict()
    if g.get(f"mn{n}"):
        return _an(g[f"an{n}"]), int(g[f"mn{n}"])
    return _an(g.get(f"a{n}")), _MOIS[g[f"m{n}"].lower()[:4]]


def _iso(annee: int, mois: int) -> str:
    return f"{annee}-{mois:02d}" if annee else f"{mois:02d}"


def periode(texte: str) -> tuple[str, str]:
    """(start, end) as « 2026-12 », or « 12 » without a year, or « » when unsaid."""
    for m in _RX_PERIODE.finditer(texte):
        (a1, m1), (a2, m2) = _lire_date(m, "1"), _lire_date(m, "2")
        if (a1, m1) == (a2, m2) or (not a1 and not a2 and m1 == m2):
            continue  # an event, not a season: « du 4 mars au 6 mars »
        if a2 and not a1:  # « de décembre à fin mars 2027 »
            a1 = a2 - (m1 > m2)
        elif a1 and not a2:
            a2 = a1 + (m2 < m1)
        if a1 and a2 and not 0 <= (a2 - a1) * 12 + m2 - m1 <= 12:
            continue  # over a year: not a season (a school year, a company's history)
        return _iso(a1, m1), _iso(a2, m2)
    d, f = _RX_DEBUT.search(texte), _RX_FIN.search(texte)
    return (_iso(*_lire_date(d, "1")) if d else ""), (_iso(*_lire_date(f, "2")) if f else "")


def saison(texte: str) -> str:
    """« hiver 2026-2027 », « été 2027 », « hiver » or « »."""
    m = _RX_SAISON.search(texte)
    if not m:
        return ""
    nom = "hiver" if m["nom"].lower().startswith("hiver") else "été"
    ans = "-".join(str(_an(x)) for x in (m["a"], m["b"]) if x)
    return f"{nom} {ans}".strip()


def logement(texte: str) -> str:
    """`FOURNI`, `POSSIBLE`, `NON`, or « » when the posting does not say."""
    if _LOGE_NON.search(texte):
        return NON
    if _LOGE_POSSIBLE.search(texte):
        return POSSIBLE
    return FOURNI if _LOGE_FOURNI.search(texte) else ""


def _decoller(texte: Any) -> str:
    """The sources glue the sentences: « 2027Durée », « poste logéIntersport », « NON LOGECDD »."""
    t = re.sub(r"(?<=[a-zà-ÿ\d])(?=[A-ZÀ-Ý])", " ", str(texte or ""))
    t = re.sub(r"(?<=[A-ZÀ-Ý]{3})(?=[A-ZÀ-Ý][a-zà-ÿ])", " ", t)
    return re.sub(r"(?<=NON LOG[EÉ])(?=[A-Z])", " ", t)


def lire(o: Any) -> dict[str, str]:
    """The season of an offer and its housing; all empty for a contract that is not seasonal."""
    vide = {"logement": "", "debut": "", "fin": "", "saison": ""}
    if o.get("contrat") != "Saisonnier":
        return vide
    titre, texte = _decoller(o.get("poste")), _decoller(o.get("description"))
    texte = f"{titre}\n{texte}"
    loge = logement(texte)
    if not loge and re.search(rf"\b{_LOGER}\b", titre, re.I):
        loge = FOURNI  # « Réceptionniste * Logé * »
    debut, fin = periode(texte)
    return {"logement": loge, "debut": debut, "fin": fin, "saison": saison(texte)}
