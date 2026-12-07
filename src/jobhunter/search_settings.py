"""The search, edited in the application: keywords, titles kept, titles set aside, places.

Four sections of the active profile's `profile.json`, the ones a user changes most:

- `collecte.mots_cles`: the searches run on LinkedIn, Welcome to the Jungle…;
- `filtre_titre.metier`: a title must contain one of these to be collected;
- `filtre_titre.exclus`: a title containing one of these is set aside;
- `zones.prioritaires` / `zones.secondaires`: where the user wants to work. An entry is a
  key of `scoring.zones.CATALOGUE` ("idf", "bordeaux"…) or, for any other place in the
  world, a sector {"cle", "libelle", "lieux"} (`lieu_libre`). `chercher_lieux` finds
  both from what the user types. They never touch the fit: they fill the Zone column.

An entry is a word or phrase (found anywhere in the title, case ignored) or, starting
with `re:`, a regular expression — the profile's own syntax, unchanged. `valider()` says
what is wrong before anything is written; `ecrire()` keeps the previous profile as `.bak`
and writes atomically, keeping the file's indentation and every other section as is.
"""

import functools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobhunter.text import sans_accent


@dataclass
class Reglages:
    """The editable part of the search."""

    mots_cles: list[str] = field(default_factory=list)
    garder: list[str] = field(default_factory=list)
    ecarter: list[str] = field(default_factory=list)
    # None = left as they are in the profile (a caller that does not edit the places).
    # An entry: a catalogue key (str) or a sector declared in full (dict).
    prioritaires: list[Any] | None = None
    secondaires: list[Any] | None = None


def _liste(v: object) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in (v or []) if str(x).strip()] if isinstance(v, list) else []


def lire(profil: dict[str, Any]) -> Reglages:
    """The search settings of a loaded profile."""
    ft = profil.get("filtre_titre") or {}
    z = profil.get("zones") or {}
    return Reglages(
        mots_cles=_liste((profil.get("collecte") or {}).get("mots_cles")),
        garder=_liste(ft.get("metier")),
        ecarter=_liste(ft.get("exclus")),
        prioritaires=_lieux(z.get("prioritaires")),
        secondaires=_lieux(z.get("secondaires")),
    )


def _lieux(v: object) -> list[Any]:
    """The entries of a zone list: catalogue keys lowered, declared sectors as they are."""
    return [
        x.lower() if isinstance(x, str) else x
        for x in (v if isinstance(v, list) else [])
        if isinstance(x, dict) or (isinstance(x, str) and x.strip())
    ]


def _norme(t: object) -> str:
    return " ".join(sans_accent(t).replace("-", " ").split())


def libelle_lieu(entree: Any) -> str:
    """What the app shows for a zone entry: "Paris", "Londres"."""
    from jobhunter.scoring.zones import CATALOGUE

    if isinstance(entree, dict):
        return str(entree.get("libelle") or entree.get("cle") or "?")
    return str(CATALOGUE.get(str(entree), {}).get("libelle") or entree)


def genre_lieu(entree: Any) -> str:
    """What kind of zone an entry is.

    "region", "ville" (a city and its towns, from the catalogue), "departement",
    "commune" (one French commune, from INSEE), "pays" (a country abroad, typed) or
    "libre" (any other place typed by the user).
    """
    from jobhunter.scoring.zones import CATALOGUE, genre_secteur

    if isinstance(entree, str) and entree in CATALOGUE:
        return genre_secteur(entree)
    if isinstance(entree, dict):
        cle = str(entree.get("cle") or "")
        if cle.startswith(DEPARTEMENT):
            return "departement"
        if cle.startswith(COMMUNE):
            return "commune"
        if code_pays(str(entree.get("libelle") or "")):
            return "pays"
    return "libre"  # a place typed by the user, or a sector declared in the profile


# FRANCE AS A TREE (3.91). The profile's places used to be this catalogue's 30 sectors,
# written for one user (his cities, « Montagne (stations) ») and shown as one flat list
# at the first start; anything else was typed as free text. Any region, department or
# commune of INSEE's code is now an entry, and a department works as a target even
# when an offer names only one of its communes (zones.departement_de_commune).
DEPARTEMENT = "dep-"
COMMUNE = "commune-"
# INSEE region code → the catalogue's region sector (same departments, plus the names
# job sites write, which the catalogue knows).
REGION_CATALOGUE = {
    "11": "idf", "24": "centre-val-de-loire", "27": "bourgogne-franche-comte",
    "28": "normandie", "32": "hauts-de-france", "44": "grand-est",
    "52": "pays-de-la-loire", "53": "bretagne", "75": "nouvelle-aquitaine",
    "76": "occitanie", "84": "auvergne-rhone-alpes", "93": "paca", "94": "corse",
    "01": "guadeloupe", "02": "martinique", "03": "guyane", "04": "reunion", "06": "mayotte",
}  # fmt: skip


def _variantes(nom: str) -> list[str]:
    """A name as postings write it: as is, and without hyphens nor « Saint » spelt out."""
    from jobhunter.scoring.zones import _cle_lieu

    return list(dict.fromkeys(x for x in (nom.lower(), _cle_lieu(nom)) if x))


# A French department number: 01–95, 2A/2B, 971–976.
_RX_DEPARTEMENT = re.compile(r"(?:0[1-9]|[1-8]\d|9[0-5]|2[ab]|97[1-6])", re.IGNORECASE)


def _textes(v: object) -> list[str]:
    return [str(x).strip() for x in (v if isinstance(v, list) else []) if str(x).strip()]


def entree_lieu(e: object) -> Any:
    """A zone entry received from outside (the page, the first-start form), checked.

    A catalogue key (lowered), or a declared sector {"cle", "libelle", "lieux"
    [, "departements"]}; None for anything else. A sector with departments needs no
    words; without either, its label is its word.
    """
    if isinstance(e, str) and e.strip():
        return e.strip().lower()
    if isinstance(e, dict) and str(e.get("cle") or "").strip():
        deps = [d.lower() for d in _textes(e.get("departements"))]
        deps = [d for d in deps if _RX_DEPARTEMENT.fullmatch(d)]
        libelle = str(e.get("libelle") or e["cle"]).strip()
        lieu: dict[str, Any] = {
            "cle": str(e["cle"]).strip(),
            "libelle": libelle,
            "lieux": _textes(e.get("lieux")) or ([] if deps else [libelle]),
        }
        if deps:
            lieu["departements"] = deps
        return lieu
    return None


def lieu_departement(code: str, nom: str) -> dict[str, Any]:
    """A department as a zone entry: its number, no words.

    zones reads the department of a place from its number, its department name (the
    names that are not also a city or a piece of a region) or its commune. The name as
    a word would be wrong: « Loire » is in « Pays de la Loire », « Vienne » in Austria.
    """
    return {
        "cle": f"{DEPARTEMENT}{code.lower()}",
        "libelle": f"{nom} ({code})",
        "lieux": [],
        "departements": [code.lower()],
    }


def lieu_commune(nom: str, dep: str) -> dict[str, Any]:
    """One French commune as a zone entry: its name only, not its department."""
    from jobhunter.scoring.zones import _cle_lieu

    return {
        "cle": f"{COMMUNE}{_cle_lieu(nom).replace(' ', '-')}-{dep.lower()}",
        "libelle": f"{nom} ({dep})",
        "lieux": _variantes(nom),
    }


def arbre_france() -> list[dict[str, Any]]:
    """The regions, each with its departments, for the place picker.

    [{"id", "entree", "libelle", "outre_mer", "departements": [{"id", "entree", "libelle"}]}]:
    mainland regions in alphabetical order, then the overseas ones. The ids are those of
    position_lieu(): the page puts each chosen place under its department.
    """
    from jobhunter.scoring import zones

    geo = zones.geo_fr()
    deps: dict[str, list[dict[str, Any]]] = {}
    for code, nom, region in geo["departements"]:
        e = lieu_departement(code, nom)
        deps.setdefault(region, []).append(
            {"id": code.lower(), "entree": e, "libelle": e["libelle"]}
        )
    sortie = []
    for code, nom in geo["regions"]:
        cle = REGION_CATALOGUE.get(code)
        sortie.append(
            {
                "id": _id_region(code, nom),
                "entree": cle
                or {"cle": f"region-{code}", "libelle": nom, "lieux": _variantes(nom)},
                "libelle": nom,
                "outre_mer": cle in zones.OUTRE_MER,
                "departements": deps.get(code, []),
            }
        )
    return sorted(sortie, key=lambda r: (r["outre_mer"], _norme(r["libelle"])))


def cle_lieu(entree: Any) -> str:
    """The identity of a zone entry, to avoid choosing a place twice."""
    return str(entree.get("cle") if isinstance(entree, dict) else entree).lower()


def lieu_libre(nom: str) -> dict[str, Any]:
    """A place outside the catalogue (Londres, Genève, Montréal…), declared as a sector."""
    nom = " ".join(nom.split())
    if nom.islower():
        nom = nom.title()  # "londres" -> "Londres": the name as the app shows it
    return {"cle": _norme(nom).replace(" ", "-"), "libelle": nom, "lieux": [nom]}


def code_pays(nom: str) -> str:
    """The ISO code of a country abroad named `nom` (« Suisse », « Belgium »), else ""."""
    from jobhunter.sources import countries

    iso = countries.code(nom) if nom.strip() else ""
    return "" if iso == "fr" else iso


def _region_de_departement() -> dict[str, str]:
    """Department code (lowered) → identity of its region in arbre_france()."""
    from jobhunter.scoring import zones

    geo = zones.geo_fr()
    regions = {code: _id_region(code, nom) for code, nom in geo["regions"]}
    return {c.lower(): regions.get(r, "") for c, _n, r in geo["departements"]}


def _id_region(code: str, nom: str) -> str:
    cle = REGION_CATALOGUE.get(code)
    return cle or f"region-{code}"


def position_lieu(entree: Any) -> dict[str, str]:
    """Where an entry sits in the place picker's tree: {"region", "departement"}.

    A region is its own region; a department, a commune or a catalogue city sits in its
    department. "" where the tree has no place for it: a sector over several regions
    (« Montagne »), a place abroad.
    """
    from jobhunter.scoring.zones import CATALOGUE, OUTRE_MER

    regions = _region_de_departement()
    if isinstance(entree, str) and entree in CATALOGUE:
        if entree in REGION_CATALOGUE.values():
            return {"region": entree, "departement": ""}
        deps = [d for d in CATALOGUE[entree].get("departements", ()) if d in regions]
        if entree in OUTRE_MER or len(deps) != 1:
            return {"region": "", "departement": ""}
        return {"region": regions[deps[0]], "departement": deps[0]}
    if isinstance(entree, dict):
        cle = str(entree.get("cle") or "")
        dep = ""
        if cle.startswith(DEPARTEMENT):
            dep = cle[len(DEPARTEMENT) :]
        elif cle.startswith(COMMUNE):
            dep = cle.rsplit("-", 1)[-1]
        if dep in regions:
            return {"region": regions[dep], "departement": dep}
    return {"region": "", "departement": ""}


def vue_lieu(entree: Any, libelle: str | None = None) -> dict[str, Any]:
    """An entry as the page shows it: its label, its kind, its place in the tree.

    "pays_nom": the country of a place abroad (« London » → Royaume-Uni), which the
    first start adds to the countries searched; "" at home or when unknown.
    """
    from jobhunter.scoring import zones

    genre = genre_lieu(entree)
    pays = ""
    if genre in ("pays", "libre") and isinstance(entree, dict):
        nom = str(entree.get("libelle") or "")
        pays = nom if genre == "pays" else zones.pays_lieu(nom)
        if pays in ("?", zones._ISO_PAYS.get(zones.PAYS_MAISON, "France")) or (
            genre == "libre" and zones.PAYS_MAISON == "fr" and pays == "France"
        ):
            pays = ""
    return {
        "entree": entree,
        "libelle": libelle or libelle_lieu(entree),
        "genre": genre,
        **position_lieu(entree),
        "pays_nom": pays,
    }


# A place with its department number: « Mérignac (33) », « 33 ».
_RX_NUMERO = re.compile(r"(.*?)\s*\(?\b(\d[\dab]|97\d)\)?", re.IGNORECASE)


def lieu_exact(nom: str, communes: bool = True) -> Any:
    """The entry a name designates for sure, else None: what a CV's « Mobilité » reads.

    A catalogue sector (« Île-de-France », « Lyon »), a French region, a department by
    name or number (« Gironde », « 33 »), a commune whose name is unique or dominant
    (« Mérignac »), unless `communes` is False: « Suisse » is a country before it is a
    commune of Moselle. A country abroad is not an entry here: code_pays().
    """
    from jobhunter.scoring import zones

    brut = " ".join(str(nom or "").split())
    # « Mérignac (33) », « Gironde (33) »: the number says which one.
    m = _RX_NUMERO.fullmatch(brut)
    if m and _RX_DEPARTEMENT.fullmatch(m.group(2)):
        brut, dit = m.group(1).strip(), m.group(2).lower()
    else:
        dit = ""
    q = _norme(brut)
    if not q and dit:
        q = dit
    if len(q) < 2:
        return None
    for cle, s in zones.CATALOGUE.items():
        if q in (_norme(cle), _norme(s["libelle"])):
            return cle
    geo = zones.geo_fr()
    for code, nom_region in geo["regions"]:
        if q == _norme(nom_region):
            return REGION_CATALOGUE.get(code) or {
                "cle": f"region-{code}",
                "libelle": nom_region,
                "lieux": _variantes(nom_region),
            }
    for code, nom_dep, _r in geo["departements"]:
        if q in (code.lower(), _norme(nom_dep)) and dit in ("", code.lower()):
            return lieu_departement(code, nom_dep)
    dep = dit or zones.departement_de_commune(brut)
    if communes and dep:
        for n, vrai_nom, d, _pop in _communes_normees(id(zones._GEO)):
            if n == q and d.lower() == dep:
                return lieu_commune(vrai_nom, d)
    return None


def _ville_etrangere(nom: str) -> str:
    """The country of `nom` when it is a known city abroad (« Montréal » → Canada), else ""."""
    from jobhunter.scoring import zones

    pays = zones.pays_lieu(nom)
    return "" if pays in ("?", "France", zones._ISO_PAYS.get(zones.PAYS_MAISON, "")) else pays


COMMUNES_MAX = 5  # communes offered for one search, the most populated first


def _departements_trouves(q: str) -> list[tuple[Any, str]]:
    from jobhunter.scoring import zones

    sortie = []
    for code, nom, _region in zones.geo_fr()["departements"]:
        # An overseas department is its region: the catalogue offers it already.
        if code.startswith("97"):
            continue
        if q == code.lower() or q in _norme(nom):
            e = lieu_departement(code, nom)
            sortie.append((e, e["libelle"]))
    return sortie


@functools.lru_cache(maxsize=1)
def _communes_normees(_version: int) -> list[tuple[str, str, str, int]]:
    """(searchable name, name, department, population) of every commune.

    Computed once per loaded tree (`_version`: a new tree after lazy.oublier() is read again).
    """
    from jobhunter.scoring import zones

    return [(_norme(nom), nom, dep, int(pop or 0)) for nom, dep, pop in zones.geo_fr()["communes"]]


def _communes_trouvees(q: str) -> list[tuple[Any, str]]:
    """The communes whose name starts with what is typed (or contains it), largest first."""
    from jobhunter.scoring import zones

    debut, dedans = [], []
    for n, nom, dep, pop in _communes_normees(id(zones._GEO)):
        if n.startswith(q):
            debut.append((-int(pop or 0), nom, dep))
        elif len(q) >= 4 and q in n:
            dedans.append((-int(pop or 0), nom, dep))
    choisies = sorted(debut)[:COMMUNES_MAX]
    choisies += sorted(dedans)[: COMMUNES_MAX - len(choisies)]
    return [(e, e["libelle"]) for e in (lieu_commune(nom, dep) for _p, nom, dep in choisies)]


def chercher_lieux(texte: str, limite: int = 12) -> list[tuple[Any, str]]:
    """The places matching what the user typed: [(entry, label shown)].

    The catalogue's regions and cities by name, then the French departments (by name
    or number) and communes (largest first), then the catalogue sectors that contain a
    typed town, then the typed text itself as a free place, so that any city of the
    world can be chosen.
    """
    from jobhunter.scoring.zones import CATALOGUE

    q = _norme(texte)
    if len(q) < 2:
        return []
    par_nom: list[tuple[Any, str]] = []
    par_ville: list[tuple[Any, str]] = []
    autour: list[tuple[int, Any, str]] = []  # (size, key, label): sectors naming the town
    exact = False
    for cle, s in CATALOGUE.items():
        if q in _norme(s["libelle"]) or q in _norme(cle):
            par_nom.append((cle, str(s["libelle"])))
            continue
        villes = [*s.get("lieux", ()), *s.get("communes", ())]
        trouve = next((v for v in villes if q in _norme(v)), None)
        if trouve:
            # The town as typed when it is the whole name (« Mérignac », accent kept).
            ville = texte.strip() if _norme(trouve) == q else trouve
            libelle = f"{s['libelle']} (comprend {ville.title()})"
            par_ville.append((cle, libelle))
            if _norme(trouve) == q:
                exact = True
                autour.append((len(villes), cle, libelle))

    def nom(lib: str) -> str:
        return _norme(lib.rsplit(" (", 1)[0])

    departements = _departements_trouves(q)
    toutes = _communes_trouvees(q)
    # Paris is a department and a commune: one line, the department.
    deja = {lib for _e, lib in departements}
    francais = departements + [(e, lib) for e, lib in toutes if lib not in deja]
    exact = exact or any(nom(lib) == q for _e, lib in francais)
    if francais:
        # « Mérignac »: the city and its suburbs first (Bordeaux), then the commune
        # alone. Only the most precise sector: « Nouvelle-Aquitaine (comprend
        # Mérignac) » is noise next to the French places.
        par_ville = [(c, lib) for _n, c, lib in sorted(autour, key=lambda x: x[0])[:1]]
        # « Gironde » is a department, not a town of the Bordeaux sector.
        une_ville = any(nom(lib) == q for _e, lib in toutes)
        if par_nom or (not une_ville and any(nom(lib) == q for _e, lib in departements)):
            par_ville = []
    sortie = (par_nom + par_ville + francais)[: limite - 1]
    # The typed text as a place of its own, unless the catalogue already names it
    # (« réunion » is La Réunion), or it is a number (« 33 » is a department, never a
    # city of the world).
    if code_pays(texte):
        # A country abroad first: « Suisse » before Suisse (57), a commune of Moselle.
        libre = lieu_libre(texte)
        sortie = [(libre, f"{libre['libelle']} (pays)"), *sortie[: limite - 2]]
    elif pays := _ville_etrangere(texte):
        # « Montréal » is a commune of Aude, and first the city of Canada.
        libre = lieu_libre(texte)
        sortie = [(libre, f"{libre['libelle']} ({pays})"), *sortie[: limite - 2]]
    elif not (exact or par_nom or q.isdigit()):
        libre = lieu_libre(texte)
        sortie.append((libre, f"{libre['libelle']} (ville ou pays)"))
    return sortie


def _groupe(corps: str) -> list[str] | None:
    """The alternatives of "(a|b|c)" wrapping the whole pattern, split at its top level."""
    if not (corps.startswith("(") and corps.endswith(")")):
        return None
    morceaux, courant, prof, classe, i = [], "", 0, False, 1
    while i < len(corps) - 1:
        c = corps[i]
        if c == "\\":
            courant += corps[i : i + 2]
            i += 2
            continue
        if classe:
            classe = c != "]"
        elif c == "[":
            classe = True
        elif c == "(":
            prof += 1
        elif c == ")":
            prof -= 1
            if prof < 0:
                return None  # "(a)|(b)": the first group closes before the end
        elif c == "|" and prof == 0:
            morceaux.append(courant)
            courant = ""
            i += 1
            continue
        courant += c
        i += 1
    return morceaux + [courant] if prof == 0 and not classe else None


_RX_LITTERAL = re.compile(r"[\w &'-]", re.U)
_RX_CLASSE = re.compile(r"\[([^\]\\^-]+)\]")


def _mots(alternative: str) -> list[str] | None:
    r"""The plain words an alternative means: "d[ée]carbon" -> décarbon, decarbon.

    None when it uses anything else (\b, ?, a nested group…): it then stays a re: line.
    """
    variantes = [""]
    i = 0
    while i < len(alternative):
        m = _RX_CLASSE.match(alternative, i)
        if m:
            choix = list(dict.fromkeys(m.group(1)))
            if not all(_RX_LITTERAL.fullmatch(c) for c in choix):
                return None
            variantes = [v + c for v in variantes for c in choix]
            i = m.end()
        elif _RX_LITTERAL.fullmatch(alternative[i]):
            variantes = [v + alternative[i] for v in variantes]
            i += 1
        else:
            return None
        if len(variantes) > 4:
            return None
    return [v.strip() for v in variantes if v.strip()]


def eclater(entrees: list[str]) -> list[str]:
    r"""One readable entry per line: a "re:(a|b|c)" list becomes its words.

    Each alternative that is only letters (and [ée]-style choices) becomes a plain
    word; the others ("csr\b", "account (executive|manager)") stay as `re:` lines.
    A word finds what STARTS with it ("financ": finance, financier); a "*" in front
    lets it start inside a word too (profile.motif).
    """
    sortie: list[str] = []
    for e in entrees:
        alternatives = _groupe(e[3:]) if e.startswith("re:") else None
        if alternatives is None:
            sortie.append(e)
            continue
        for alt in alternatives:
            mots = _mots(alt)
            if mots is None:
                sortie.append("re:" + alt)
                continue
            # In the regex they had no left boundary. A short word (an acronym: esg,
            # rse, ux) gets one — "rse" no longer finds "diveRSE"; a longer single word
            # keeps finding a compound: "*analyst" still finds "Nachhaltigkeitsanalyst".
            sortie += [m if len(m) <= 4 or " " in m else "*" + m for m in mots]
    return list(dict.fromkeys(sortie))


def depuis_texte(texte: str) -> list[str]:
    """One entry per line, empty lines and duplicates removed, order kept."""
    vus: dict[str, None] = {}
    for ligne in texte.splitlines():
        ligne = ligne.strip()
        if ligne and ligne.lower() not in {v.lower() for v in vus}:
            vus[ligne] = None
    return list(vus)


def valider(r: Reglages) -> list[str]:
    """What prevents saving, in plain words; [] if nothing."""
    erreurs = []
    if not r.mots_cles:
        erreurs.append("au moins un mot-clé de recherche")
    if not r.garder:
        erreurs.append("au moins un mot d'intitulé à garder (sinon aucune offre ne passe)")
    for nom, liste in (("à garder", r.garder), ("à écarter", r.ecarter)):
        for e in liste:
            if e.startswith("re:"):
                try:
                    re.compile(e[3:], re.I)
                except re.error as x:
                    erreurs.append(f"intitulés {nom} : motif invalide « {e[:40]} » ({x.msg})")
    return erreurs


def appliquer(profil: dict[str, Any], r: Reglages) -> dict[str, Any]:
    """A copy of `profil` with the settings in; every other key and its order kept."""
    nouveau = json.loads(json.dumps(profil))
    nouveau.setdefault("collecte", {})["mots_cles"] = list(r.mots_cles)
    ft = nouveau.setdefault("filtre_titre", {})
    ft["metier"] = list(r.garder)
    ft["exclus"] = list(r.ecarter)
    zones = nouveau.setdefault("zones", {})
    for cle, choix in (("prioritaires", r.prioritaires), ("secondaires", r.secondaires)):
        if choix is not None:
            zones[cle] = json.loads(json.dumps(list(choix)))
    return nouveau


def _indentation(texte: str) -> int:
    for ligne in texte.splitlines()[1:]:
        if ligne.strip():
            return len(ligne) - len(ligne.lstrip(" "))
    return 1


# ── The collection's keywords live in two files ──────────────────────────────
# The collection reads `sources_config.json` ("keywords") before the profile's
# `collecte.mots_cles` (sources.common._load_cfg), and first_launch writes both. A
# keyword added or removed in "Ma recherche" only reached the profile: the collection
# went on with the old list, silently. Both are now read and written together.
def _fichier_sources() -> Path:
    from jobhunter import root as _racine

    return _racine.dans(_racine.scripts(), "sources_config.json")


def mots_cles_collecte(profil: dict[str, Any]) -> list[str]:
    """The keywords the collection really uses: sources_config's, else the profile's."""
    try:
        cfg = json.loads(_fichier_sources().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return _liste(cfg.get("keywords")) or _liste((profil.get("collecte") or {}).get("mots_cles"))


def ecrire_mots_cles(mots: list[str]) -> None:
    """Writes the collection's keywords into sources_config.json (other keys kept)."""
    f = _fichier_sources()
    try:
        cfg = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg["keywords"] = list(mots)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def ecrire(fichier: Path, profil: dict[str, Any]) -> Path:
    """Writes the profile: the previous one kept as `<name>.bak`, atomic replace.

    Returns:
        The backup's path.
    """
    ancien = fichier.read_text(encoding="utf-8")
    sauvegarde = fichier.with_name(fichier.name + ".bak")
    sauvegarde.write_text(ancien, encoding="utf-8")
    tmp = fichier.with_name(fichier.name + ".tmp")
    tmp.write_text(
        json.dumps(profil, ensure_ascii=False, indent=_indentation(ancien)) + "\n",
        encoding="utf-8",
    )
    tmp.replace(fichier)
    return sauvegarde
