"""rome_catalog.py — every trade, from France Travail's ROME 4.0 (assets/rome_fr.json.gz).

skills_catalog.py knows 15 families written by hand (finance, data, santé…): a CV
outside them (animatrice, maçon, préparateur de commandes) gave a profile with no core
axis and no skill. The ROME names 1,900+ jobs and 14,000 titles; this module finds the
job a target title names (metier_de) and its skills a CV carries (competences_du_cv).

The hand-written families stay first (first_launch.familles_visees): the ROME only
fills what they do not know, and lends its skills to whatever family is the core.

Built by tools/build_catalogue_rome.py. Source: ROME 4.0, France Travail, Licence
Ouverte / Open Licence 2.0 (Etalab).
"""

import functools
import gzip
import json
import re
import unicodedata
from pathlib import Path

ASSET = "rome_fr.json.gz"
PREFIXE = "rome:"

# Words that say nothing of the trade in a title.
_VIDES = frozenset(
    "de d du des la le l les et en a au aux pour par sur avec ou un une h f hf fh e".split()
)
# Heads a ROME knowledge item starts with; what follows is the skill a CV writes
# ("Techniques d'animation de groupes" → "animation de groupes").
_RX_TETE = re.compile(
    r"^(?:techniques?|m[ée]thodes?|r[èe]gles?|proc[ée]dures?|principes?|normes?|outils?"
    r"|notions?|modalit[ée]s?|types?|caract[ée]ristiques?|connaissances?|utilisation"
    r"|ma[iî]trise|capacit[ée]|bases?|fondamentaux|vari[ée]t[ée]s?|pratique)"
    r"(?:\s+(?:de\s+base|et\s+\w+))?\s+(?:des|du|de\s+la|de\s+l'|de|d'|en|à|aux?)\s*",
    re.IGNORECASE,
)
# A one-word core this common would be found in any CV.
_TROP_COMMUNS = frozenset(
    """communication organisation management informatique sécurité qualité motivation
    gestion vente négociation animation planification administration bureautique
    réglementation hygiène environnement production maintenance logistique formation
    marketing comptabilité finance""".split()
)
# A diploma names itself by its acronym (BPJEPS, CACES, HACCP); a short one (CAP,
# BTS, CQP) is in too many CVs to say anything of the trade.
_RX_SIGLE = re.compile(r"\b[A-Z][A-Z0-9]{3,}\b")
_RX_DIPLOME = re.compile(
    r"^(?:titre professionnel|cap|bep|bac|bts|but|dut|licence|master|mast[èe]re|dipl[ôo]me"
    r"|certificat|cqp|ingénieur diplômé|formation complémentaire|doctorat|deust|dcg|dscg)\b",
    re.IGNORECASE,
)


def _cle(s: str) -> str:
    """Lower case, no accent, words only: « Animatrice d'enfants (H/F) » → « animatrice d enfants h f »."""
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def _singulier(m: str) -> str:
    # « activités périscolaires » and « périscolaire » are the same word to a title.
    return m[:-1] if len(m) > 3 and m[-1] in "sx" else m


def _mots(s: str) -> frozenset[str]:
    return frozenset(_singulier(m) for m in _cle(s).split() if m not in _VIDES and len(m) > 1)


def _tete(s: str) -> str:
    """The title's first meaningful word, its head noun in French (« développeur »)."""
    return next((_singulier(m) for m in _cle(s).split() if m not in _VIDES and len(m) > 1), "")


@functools.cache
def donnees() -> dict:
    f = Path(__file__).resolve().parents[1] / "assets" / ASSET
    return json.loads(gzip.decompress(f.read_bytes()).decode("utf-8"))


@functools.cache
def _par_code() -> dict[str, dict]:
    return {m["code"]: m for m in donnees()["metiers"]}


def formes(appellation: str) -> list[str]:
    """The masculine and feminine titles of a ROME title, lower case.

    « Animateur / Animatrice de loisirs » → animateur de loisirs, animatrice de loisirs ;
    « Comptable général / Comptable générale » → both sides as they are.
    """
    a = re.sub(r"\s*\(.*?\)", "", appellation).strip().lower()
    if " / " not in a:
        return [a]
    gauche, droite = a.split(" / ", 1)
    n = len(gauche.split())
    masc = " ".join(gauche.split() + droite.split()[n:])
    return list(dict.fromkeys([masc, droite]))


@functools.cache
def _index() -> list[tuple[str, frozenset[str], bool]]:
    """(code, words of a title form, principal title?) for every ROME title."""
    out = []
    for m in donnees()["metiers"]:
        for i, a in enumerate(m["appellations"] or [m["libelle"]]):
            for f in formes(a):
                mots = _mots(f)
                if mots:
                    out.append((m["code"], mots, i == 0))
    return out


def metier_de(titre: str) -> str:
    """The ROME code of a target title, or "" when no ROME title is close enough.

    A ROME title whose words are all in the target wins, the longest first
    (« Animatrice de loisirs pour enfants » is G1203, not any « Animateur »). When the
    target is shorter than every title (« Animateur »), the job with the most titles
    containing it wins. Last, a title sharing the target's head noun
    (« Développeur Python » → a « Développeur informatique »).
    """
    return next(iter(classement(titre)), "")


def classement(titre: str) -> list[str]:
    """The ROME codes close to a title, the best first (metier_de's order)."""
    meilleur = _scores(titre)
    return sorted(meilleur, key=lambda c: meilleur[c], reverse=True)


def metier_sur(titre: str) -> str:
    """The ROME code only when the title contains one of its titles whole, else "".

    « Conducteur de travaux » contains « conducteur de travaux »: sure. « Analyste ESG »
    only shares its head noun with ROME titles: a guess, which must not override a
    hand-written family.
    """
    meilleur = _scores(titre)
    if not meilleur:
        return ""
    code = max(meilleur, key=lambda c: meilleur[c])
    return code if meilleur[code][0] >= 100 else ""


def _scores(titre: str) -> dict[str, tuple[int, int]]:
    """{code: (best match strength, number of matching titles)} for a title."""
    t = _mots(titre)
    tete = _tete(titre)
    if not t:
        return {}
    meilleur: dict[str, tuple[int, int]] = {}
    for code, f, principal in _index():
        if f == t:
            s = 1000 + principal
        elif f <= t:
            s = 100 + 10 * len(f) + principal
        elif t <= f:
            s = 10
        elif tete in f:
            s = 1 + len(t & f)
        else:
            continue
        fort, voix = meilleur.get(code, (0, 0))
        meilleur[code] = (max(fort, s), voix + 1)
    return meilleur


@functools.cache
def _titres_metiers() -> list[tuple[str, int, list[str]]]:
    """(code, 0 for the job's own label else 1, the title's words) for the search."""
    return [
        (m["code"], i and 1, _cle(a).split())
        for m in donnees()["metiers"]
        for i, a in enumerate([m["libelle"], *m["appellations"]])
    ]


def chercher(q: str, n: int = 8) -> list[tuple[str, str]]:
    """Jobs for what the person types (« anim », « aide soign »): [(code, label)].

    Each typed word starts a word of a title; the job's own label before its other
    titles, then the shortest title.
    """
    k = _cle(q).split()
    if not k or len("".join(k)) < 2:
        return []
    rang: dict[str, tuple[int, int]] = {}
    for code, autre, mots in _titres_metiers():
        if all(any(m.startswith(x) for m in mots) for x in k):
            r = (autre, len(mots))
            rang[code] = min(rang.get(code, r), r)
    return [(c, libelle(c)) for c in sorted(rang, key=lambda c: rang[c])[:n]]


def existe(code: str) -> bool:
    return code in _par_code()


def metiers_de(titres: list[str]) -> list[str]:
    """The ROME codes of the target titles, in their order, without repeats."""
    return list(dict.fromkeys(c for c in map(metier_de, titres) if c))


def libelle(code: str) -> str:
    m = _par_code().get(code)
    return m["libelle"] if m else ""


def nom(code: str, genre: str = "m") -> str:
    """The job's title, lower case, in the person's gender: « animatrice jeunesse »."""
    m = _par_code().get(code)
    if not m:
        return ""
    f = formes(m["libelle"])
    return f[-1] if genre == "f" else f[0]


def mots_titre(code: str) -> list[str]:
    """The job's titles as postings write them: what a posting title is matched on."""
    m = _par_code().get(code)
    if not m:
        return []
    out = [f for a in m["appellations"] or [m["libelle"]] for f in formes(a)]
    # Titles of five words and more are descriptions; no posting is titled that way.
    return list(dict.fromkeys(f for f in out if len(f.split()) <= 4))


def intitules_courants(code: str, n: int = 2) -> list[str]:
    """The job's usual titles to search with, lower case, masculine (postings write
    « Aide-soignant H/F »): its principal title first, four words at most."""
    m = _par_code().get(code)
    if not m:
        return []
    out: list[str] = []
    # The job's own label, then its shortest titles: the long ones are specialties
    # (« aide-soignant en gériatrie »), the short ones what postings write.
    autres = sorted(m["appellations"], key=lambda a: len(formes(a)[0].split()))
    for a in [m["libelle"], *autres]:
        masc = re.sub(r"\s*\([^)]*\)", "", formes(a)[0]).strip().lower()
        if masc and len(masc.split()) <= 4 and masc not in out:
            out.append(masc)
        if len(out) == n:
            break
    return out


def _diplome(savoir: str) -> bool:
    return bool(_RX_DIPLOME.match(savoir)) or (
        bool(_RX_SIGLE.search(savoir)) and bool(re.search(r"\b(?:spécialité|mention)\b", savoir))
    )


def synonymes(savoir: str) -> list[str]:
    """What a CV writes for a ROME knowledge item, lower case; [] when nothing reliable.

    The item itself, its core without the head (« Techniques de palettisation » →
    « palettisation »), each part of an « et » list of two words or more, and a
    diploma's acronym (« BPJEPS spécialité animateur… » → « bpjeps »).
    """
    if _diplome(savoir):
        return list(dict.fromkeys(s.lower() for s in _RX_SIGLE.findall(savoir)))
    base = re.sub(r"\s*\(.*?\)", "", savoir).strip()
    out = [base.lower()]
    coeur = _RX_TETE.sub("", base).strip().lower()
    if len(coeur.split()) >= 2 or (len(coeur) >= 9 and coeur not in _TROP_COMMUNS):
        out.append(coeur)
    parties = re.split(r"\s+et\s+", coeur)
    if len(parties) > 1:
        for c in parties:
            # « … et de l'adolescent »: the article goes, a lone word says too little.
            c = re.sub(r"^(?:de\s+la|de\s+l'|des|du|de|d'|les|la|le|l')\s*", "", c.strip(" ,"))
            if len(c.split()) >= 2:
                out.append(c)
    return list(dict.fromkeys(out))


@functools.cache
def competences(code: str) -> dict[str, dict]:
    """{label: {famille, synonymes, en, rome}} for a job's knowledge items.

    The family is "rome:<code>": first_launch moves them into the core family.
    `en` is the English label (translated, tools/rome_en.json.gz); a diploma keeps its
    acronym. The English label is also searched (English CVs and postings) when it
    has two words or more.
    """
    m = _par_code().get(code)
    if not m:
        return {}
    items = donnees()["items"]
    anglais = donnees().get("items_en") or [""] * len(items)
    out = {}
    for i in m["savoirs"]:
        lab = items[i]
        syn = synonymes(lab)
        if not syn:
            continue
        en = anglais[i]
        # A diploma is said by its acronym (« BPJEPS »), not its full name.
        if _diplome(lab):
            lab = en = " / ".join(s.upper() for s in syn)
        else:
            # « Knowledge of educational games » is written « educational games » in a CV.
            cherche = re.sub(r"^knowledge of (?:the )?", "", en.lower())
            if len(cherche.split()) >= 2 and cherche not in syn:
                syn = [*syn, cherche]
        out[lab] = {"famille": PREFIXE + code, "synonymes": syn, "en": en, "rome": True}
    return out


def competences_du_cv(texte: str, code: str) -> dict[str, dict]:
    """The job's knowledge items the CV names, matched like the catalogue's."""
    t = " " + " ".join(texte.lower().split()) + " "
    trouvees = {}
    for lab, v in competences(code).items():
        for s in v["synonymes"]:
            court = len(s) <= 6
            if re.search(r"\b" + re.escape(s) + r"\b", t) if court else s in t:
                trouvees[lab] = v
                break
    return trouvees
