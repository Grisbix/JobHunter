"""What a running task does, said in words: the activity panel shows no program output.

The user, 2026-12-07: the panel of a collection or a check showed the program's own
lines — the command it ran, Python module names, counters. It now says what the task
looks at (EXPLICATIONS), the steps done and the one running (from the « ▶ 2/5 … »
lines of the morning pipeline), and the site being read (the « ── LinkedIn ── »
lines of the collection). French here; the window translates (web.texts).
"""

from __future__ import annotations

import re
from typing import Any

EXPLICATIONS = {
    "collecte": (
        "Cherche les nouvelles offres sur chaque site, lit leur description, les trie "
        "selon ton profil, retire celles qui sont fermées, puis prépare CV et lettres."
    ),
    "scan": (
        "Interroge chaque site d'offres et les entreprises suivies, puis ajoute à ta "
        "liste les offres nouvelles."
    ),
    "disponibilite": (
        "Ouvre chaque offre de ta liste pour voir si elle est encore en ligne. Celles "
        "qui sont fermées sont retirées, jamais celles où tu as postulé."
    ),
    "sites_carrieres": (
        "Regarde les pages carrières des entreprises déjà vues pour y trouver des offres nouvelles."
    ),
    "annuaire_workday": (
        "Cherche dans un annuaire public les pages carrières Workday d'autres entreprises."
    ),
    "documents_top": "Prépare un CV et une lettre pour les 30 offres les mieux notées.",
    "documents": "Prépare le CV et la lettre de cette offre.",
    "regenerer_cv": "Refait les CV déjà préparés avec le modèle actuel.",
    "regenerer_lettres": "Refait les lettres déjà préparées avec les textes actuels.",
    "zones": "Range chaque offre selon tes lieux de recherche.",
    "rescore": "Recalcule la note de chaque offre selon ton profil.",
    "domaines": "Range chaque offre dans un domaine de ton profil.",
    "maj": "Télécharge la nouvelle version, vérifie sa signature, puis l'installe.",
    "ajout": "Lit la page de l'offre (titre, entreprise, description) et l'ajoute à ta liste.",
    "description": "Lit la description complète de l'offre sur son site.",
    "brouillons": (
        "Écrit les brouillons de relance des candidatures restées sans réponse. Rien n'est envoyé."
    ),
    "relance": "Écrit le brouillon de relance de cette candidature. Rien n'est envoyé.",
}

# The morning pipeline's steps (programs.daily_pipeline), by their number.
ETAPES = {
    "1": "Recherche des nouvelles offres",
    "2": "Détail des offres V.I.E",
    "3": "Lecture des descriptions LinkedIn",
    "3b": "Lecture des descriptions Workday",
    "3c": "Lecture des descriptions sur les sites carrières",
    "4": "Tri selon ton expérience et ton métier",
    "4a": "Repérage des offres republiées",
    "4a2": "Copie des annonces où tu as postulé",
    "4a3": "Relecture des annonces où tu as postulé",
    "4b": "Vérification des offres encore ouvertes",
    "4c": "Recherche des offres sur le site de l'employeur",
    "5": "Préparation des CV et lettres",
    "5b": "Relecture des CV et lettres",
}

_RX_ETAPE = re.compile(r"^▶\s*(\d+[a-z]?\d?)/\d+\s+(.*)$")
_RX_SOURCE = re.compile(r"^──\s*(.+?)\s*──$")


def etape_lisible(ligne: str) -> str | None:
    """« ▶ 1b/5 Collecte — LinkedIn » → « Recherche des nouvelles offres : LinkedIn »."""
    m = _RX_ETAPE.match(ligne.strip())
    if not m:
        return None
    code, nom = m.group(1), m.group(2)
    texte = ETAPES.get(code) or ETAPES.get(code.rstrip("abcdef")) or ""
    if code.startswith("1"):  # the collection passes: the sites they ask
        sites = nom.split("—", 1)[1].strip() if "—" in nom else ""
        sites = re.sub(r"\s*\(.*?\)", "", sites)
        sites = re.sub(r"\bATS(?: publics)?\b", "sites carrières", sites)
        return f"{ETAPES['1']} : {sites}" if sites else ETAPES["1"]
    return texte or None


def source_lisible(ligne: str) -> str | None:
    """« ── Welcome to the Jungle (sitemap public) ── » → « Welcome to the Jungle »."""
    m = _RX_SOURCE.match(ligne.strip())
    if not m or ":" in m.group(1):  # « ── recherche : pays du profil ── » is no site
        return None
    return re.sub(r"\s*\(.*?\)", "", m.group(1)).strip() or None


def resume(cle: str, etapes: list[str], lignes: list[str]) -> dict[str, Any]:
    """The panel's words: what the task does, its steps, the site being read."""
    vues = [t for t in (etape_lisible(x) for x in etapes) if t]
    source = ""
    for x in reversed(lignes):  # the site read in the current step only
        if x.lstrip().startswith("▶"):
            break
        source = source_lisible(x) or ""
        if source:
            break
    return {
        "explication": EXPLICATIONS.get(cle, ""),
        "etapes": vues,
        "source": source,
    }
