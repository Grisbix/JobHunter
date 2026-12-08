"""The activity panel says in words what a task does, never the program's own lines.

The user, 2026-12-07: a collection or a check showed the command it ran and module
names. The panel now folds into a pill and unfolds to an explanation and the steps.
"""

from jobhunter.web import activity, api, texts


def test_chaque_tache_est_expliquee():
    assert set(api.TACHES) <= set(activity.EXPLICATIONS)


def test_etapes_du_matin_en_mots():
    etapes = [
        "▶ 1a/5 Collecte — ATS, Workday, V.I.E, FIR",
        "▶ 1d/5 Collecte — France Travail, Adzuna (essai)",
        "▶ 4a2/5 Annonces des candidatures",
        "▶ 4b/5 Disponibilite — offres fermees",
    ]
    r = activity.resume("collecte", etapes, [])
    assert r["etapes"] == [
        "Recherche des nouvelles offres : sites carrières, Workday, V.I.E, FIR",
        "Recherche des nouvelles offres : France Travail, Adzuna",
        "Copie des annonces où tu as postulé",
        "Vérification des offres encore ouvertes",
    ]


def test_site_en_cours_sans_code():
    lignes = [
        "▶ 1e/5 Collecte — WTJ",
        "  -m jobhunter.sources --wtj --budget-source 600",
        "── Welcome to the Jungle (sitemap public, débit bridé) ──",
        "[3/40] page 3",
    ]
    r = activity.resume("collecte", [lignes[0]], lignes)
    assert r["source"] == "Welcome to the Jungle"
    assert "jobhunter" not in str(r) and "-m " not in str(r)
    # A banner that is no site, and a site of an earlier step, are not shown.
    assert activity.resume("scan", [], ["── recherche : pays du profil ──"])["source"] == ""
    assert activity.resume("x", [], ["── LinkedIn ──", "▶ 2/5  V.I.E"])["source"] == ""


def test_textes_traduits():
    for t in (*activity.EXPLICATIONS.values(), *activity.ETAPES.values()):
        assert t in texts.TEXTES, t


def test_le_panneau_n_affiche_plus_la_sortie_du_programme():
    from pathlib import Path

    js = (Path(api.__file__).parent / "static" / "app_activite.js").read_text(encoding="utf-8")
    debut = js.index("function dessinerActivite()")
    corps = js[debut : js.index("async function suivreTache()")]
    assert "e.lignes.slice" not in corps  # the raw lines
    assert "activiteReduite" in corps  # folded by default
