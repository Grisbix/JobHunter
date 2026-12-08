"""The profile built from a CV for someone who is not the reference profile.

Measured on 2026-10-24 with a fictitious aerospace engineer's CV ("Ingénieure
structures aéronautiques", Toulouse): the sorting removed her own job from the
queue (the feminine evaded the "industrie" family, so it was excluded), the title
words kept their plural ("structures" did not find "structure"), the LinkedIn URL of
the header made "Réseaux sociaux" a skill, and the three years the CV states were
proposed as 0, which removed every "confirmé" posting.
"""

import pytest

from jobhunter.programs import first_launch as fl

CV = """Camille MARTIN
Ingénieure structures aéronautiques
camille.martin@exemple.fr · 06 12 34 56 78 · Toulouse · linkedin.com/in/camille-martin
PROFIL
Ingénieure diplômée, spécialisée en calcul de structures composites. Trois ans
d'expérience chez un équipementier de rang 1.
COMPÉTENCES
CATIA V5, Nastran, Patran, éléments finis, Rédaction de dossiers ATA, Python
LANGUES
Français, Anglais (C1)
"""


def test_masculin():
    assert fl.masculin("ingénieure structures") == "ingénieur structures"
    assert fl.masculin("chargée de communication") == "chargé de communication"
    assert fl.masculin("directrice financière") == "directeur financier"
    assert fl.masculin("technicienne") == "technicien"
    assert fl.masculin("conseillère clientèle") == "conseiller clientèle"


def test_mots_significatifs_radicaux():
    # Masculine and singular: the word START finds both forms. "structures" is too
    # wide alone (a "structure d'accueil"): dropped next to a more specific word.
    assert fl.mots_significatifs("Ingénieure structures aéronautiques") == [
        "ingénieur",
        "engineer",
        "ingenieur",
        "aéronautique",
    ]
    # A word ending in "ss" or "us" keeps its end; « manager » names a rank, not a trade.
    assert fl.mots_significatifs("Process manager") == ["process"]


def test_mots_de_titre_sans_tete_generique():
    # « aide », « chef », « agent » alone let in every « aide comptable », « chef de
    # projet »: dropped next to the trade's word.
    assert fl.mots_significatifs("Aide-soignant") == ["soignant"]
    assert fl.mots_significatifs("Cheffe de rayon") == ["rayon"]
    # Only generic words: the whole title, both genders.
    assert fl.mots_significatifs("Auxiliaire de vie") == ["auxiliaire de vie"]
    assert fl.mots_significatifs("Assistante de direction") == [
        "assistant de direction",
        "assistante de direction",
    ]
    # An acronym whole (« rh » would find « Rhône »); « poids » is not a plural.
    assert fl.mots_significatifs("Responsable RH") == [r"re:\brh\b"]
    assert fl.mots_significatifs("Chauffeur poids lourd") == ["chauffeur", "poids", "lourd"]


@pytest.mark.parametrize(
    "titre, famille",
    [
        ("Conducteur de travaux", "rome:F1201"),  # « ux » inside « travaux »
        ("Auxiliaire de vie", "rome:K1306"),  # « ux » inside « auxiliaire »
        ("Contrôleur de culture", "rome:A1302"),  # « contrôleur » is not finance here
        ("Night auditor", "rome:G1703"),
        ("Analyste financier", "finance"),
        ("Analyste ESG", "rse"),
        ("Data analyst", "data"),
        ("Professeur des écoles", "enseignement"),
        ("Graphiste", "design"),
    ],
)
def test_famille_d_un_intitule(titre, famille):
    assert fl.familles_visees([titre], {})[0][0] == famille


def test_un_graphiste_garde_les_offres_de_designer():
    from jobhunter.scoring import sorting

    exclues = fl.familles_tri_a_exclure(["Graphiste"])
    assert "design" not in exclues
    assert "informatique" in exclues
    # A profile written before the design family excluded those words with informatique.
    assert "design" in sorting._exclus_avec_design(["informatique"], None)
    assert "design" not in sorting._exclus_avec_design(exclues, list(sorting._METIERS_CATALOGUE))


def test_le_metier_vise_n_est_pas_exclu_au_feminin():
    exclues = fl.familles_tri_a_exclure(["Ingénieure structures aéronautiques"])
    assert "industrie" not in exclues
    assert "industrie" in fl.familles_tri_a_exclure(["Analyste ESG"])


def test_annees_du_cv():
    assert fl.annees_du_cv(CV) == 3
    assert fl.annees_du_cv("5 ans d'expérience en audit") == 5
    assert fl.annees_du_cv("10+ years of experience") == 10
    assert fl.annees_du_cv("Diplômée en 2024") == 0


def test_genre_feminin_reconnu():
    assert fl._RX_FEMININ.search("Ingénieure structures")
    assert not fl._RX_FEMININ.search("Ingénieur structures")


def test_url_linkedin_n_est_pas_une_competence():
    comps = fl.competences_du_cv(CV)
    assert "Réseaux sociaux" not in comps
    assert "Calcul de structures" in comps  # nastran, éléments finis
    assert "Conception / CAO" in comps  # catia


def test_competences_libres_de_la_section_du_cv():
    connues = fl.competences_du_cv(CV)
    libres = fl.competences_libres(CV, connues)
    # Not in the catalogue: taken as the CV writes it, its own synonym.
    assert libres["Rédaction de dossiers ATA"]["synonymes"] == ["rédaction de dossiers ata"]
    # Covered by a catalogue skill already found: not twice. Languages: another section.
    assert not {"CATIA V5", "Nastran", "Python", "Français"} & set(libres)


def test_construire_profil_d_une_autre_profession():
    comps = fl.competences_du_cv(CV)
    comps.update(fl.competences_libres(CV, comps))
    rep = {
        "identite": fl.identite_du_cv(CV),
        "competences": comps,
        "metiers": ["Ingénieure structures aéronautiques"],
        "annees": fl.annees_du_cv(CV),
        "genre": "f",
        "prioritaires": ["toulouse"],
        "secondaires": [],
    }
    p = fl.construire(CV, "CV_Camille_Martin.docx", rep)
    assert p["collecte"]["mots_cles"] == [
        "ingénieure structures aéronautiques",
        "ingénieur structures aéronautiques",
    ]
    coeur = p["scoring"]["axe_coeur"]
    assert coeur == "ingenierie"
    # The CV's own skill counts in the core axis, as a technical skill.
    assert "Rédaction de dossiers ATA" in p["scoring"]["axes"][coeur]["competences"]
    assert "technique" not in p["competences"]["Rédaction de dossiers ATA"]
    metier = p["filtre_titre"]["metier"]
    assert len(metier) == len(set(metier))
    # Three years: not the junior settings, "confirmé" stays.
    assert "confirmé" not in p["niveau"]["mots_senior"]
    assert p["tri"]["retirer_seniors"] is False


def test_diplome_et_langues_lus_dans_le_cv():
    assert fl.diplome_du_cv(CV) == ""  # no degree line in this short CV
    cv = CV + "FORMATION\n2023 Diplôme d'ingénieur ISAE-SUPAERO, mécanique\n"
    assert fl.diplome_du_cv(cv) == "titulaire d'un diplôme d'ingénieur ISAE-SUPAERO"
    assert fl.diplome_du_cv("Licence d'économie, Lyon 2") == "titulaire d'une licence d'économie"
    assert fl.diplome_du_cv("MBA - HEC Paris") == "titulaire d'un MBA"
    assert fl.langues_du_cv(CV) == ("Je parle anglais (C1).", "I speak English (C1).")
    assert fl.langues_du_cv("Langues : Français, Espagnol, Allemand (B1)") == (
        "Je parle espagnol et allemand (B1).",
        "I speak Spanish and German (B1).",
    )


def test_ton_de_la_lettre_selon_les_annees():
    rep = {
        "identite": fl.identite_du_cv(CV),
        "competences": fl.competences_du_cv(CV),
        "metiers": ["Ingénieure structures"],
        "genre": "f",
        "prioritaires": [],
        "secondaires": [],
    }
    assert fl.construire(CV, "cv.docx", {**rep, "annees": 3})["lettre"]["ton"] == "experimente"
    assert fl.construire(CV, "cv.docx", {**rep, "annees": 1})["lettre"]["ton"] == ""


def test_mots_generiques_ecartes_du_filtre():
    assert fl.mots_significatifs("Infirmière diplômée d'État") == [
        "infirmier",
        "nurse",
        "infirmière",
    ]
    assert fl.mots_significatifs("Contrôleur de gestion") == [
        "contrôleur",
        "controller",
        "controleur",
    ]
    # Nothing more specific: the whole title, so the filter is never empty and never
    # « chargé » alone (every « chargé de… »).
    assert fl.mots_significatifs("Chargé de projet") == ["chargé de projet"]


def test_mots_du_titre_aux_deux_genres():
    # "infirmier" does not find "infirmière": both forms, whichever the CV writes.
    assert fl.mots_significatifs("Conseiller") == ["conseiller", "conseillère"]
    # « Directrice » alone would match every director: only the trade word is kept.
    assert fl.mots_significatifs("Directrice financière") == ["financier", "financière"]
    assert fl.mots_significatifs("Infirmière") == ["infirmier", "nurse", "infirmière"]
    # And the other language: an English CV finds the French postings.
    assert fl.mots_significatifs("Developer") == ["developer", "développeur", "developpeur"]


def test_langues_d_un_cv_en_anglais():
    assert fl.langues_du_cv("LANGUAGES\nFrench, English (C1)") == (
        "Je parle anglais (C1).",
        "I speak English (C1).",
    )


def test_benevolat_reconnu():
    from jobhunter.sources.common import contrat_du_titre

    assert contrat_du_titre("Full-Stack Web Developer | Remote Volunteer") == "Bénévolat"
    assert contrat_du_titre("Trésorier bénévole") == "Bénévolat"
    assert contrat_du_titre("VIE - Volontariat International en Entreprise") == "V.I.E"


def test_cv_pdf_et_tableaux_lus_pour_l_ats(monkeypatch, tmp_path):
    # A PDF CV gave "" (ATS 0 % on every offer); a table-laid .docx lost its cells.
    import pymupdf as fitz
    from docx import Document

    from jobhunter.scoring import fit

    pdf = fitz.open()
    pdf.new_page().insert_text((50, 72), "Infirmière en réanimation, hygiène hospitalière")
    pdf.save(tmp_path / "cv.pdf")
    d = Document()
    d.add_table(rows=1, cols=1).cell(0, 0).text = "Nastran, Patran"
    d.save(tmp_path / "cv.docx")
    monkeypatch.setattr(fit, "CV_ATS", tmp_path)
    monkeypatch.setattr(fit, "CV_VARIANT", {"a": "cv.pdf", "b": "cv.docx"}, raising=False)
    assert "réanimation" in fit.cv_text("a")
    assert "nastran" in fit.cv_text("b")


def test_competences_sante_d_un_cv_infirmier():
    cv = (
        "Infirmière en réanimation. Prise en charge de patients lourds, travail en équipe "
        "pluridisciplinaire, hygiène hospitalière, transmissions."
    )
    comps = fl.competences_du_cv(cv)
    for c in (
        "Urgences et réanimation",
        "Prise en charge des patients",
        "Équipe pluridisciplinaire",
        "Hygiène et prévention des infections",
        "Transmissions et dossier de soins",
    ):
        assert c in comps


def test_cv_anglais_resume_en_anglais():
    cv = (
        "Lucas PETIT\nJunior Full-stack Developer\nSUMMARY\nJunior developer with one year of "
        "experience building web applications with React and the Node.js stack, for the web.\n"
        "SKILLS\nReact, Node.js\n"
    )
    rep = {
        "identite": fl.identite_du_cv(cv),
        "competences": fl.competences_du_cv(cv),
        "metiers": ["Junior Full-stack Developer"],
        "annees": 1,
        "genre": "m",
        "prioritaires": [],
        "secondaires": [],
    }
    d = fl.construire(cv, "cv.docx", rep)["domaines"][0]
    assert d["parcours_fr"] == "" and d["parcours_en"]
    # "Software Engineer" is a developer's posting too.
    assert "software" in d["mots_titre"]


def test_titre_dans_une_phrase():
    assert fl.en_phrase("Infirmière diplômée d'État") == "infirmière diplômée d'État"


def test_ats_compte_les_competences_du_metier_absentes_du_cv(monkeypatch):
    # Built from the CV alone, the profile covered 100 % of every posting.
    from jobhunter import profile as _P
    from jobhunter.scoring import fit

    lire = _P.get
    autres = {"Nastran": {"synonymes": ["nastran"]}}
    monkeypatch.setattr(
        _P, "get", lambda k, d=None: autres if k == "competences_ats" else lire(k, d)
    )
    monkeypatch.setattr(fit, "cv_text_cached", lambda k: "")
    r = fit.score_offer(dict(role="Ingénieur calcul", missions="Nastran", profil="", domaine=""))
    assert r["missing"] == {"Nastran"} and r["pct"] == 0


def test_competences_du_cv_dans_l_ordre_de_l_annonce():
    from docx import Document

    from jobhunter.documents.cv import ordonner_competences

    d = Document()
    d.add_paragraph("COMPÉTENCES")
    d.add_paragraph("CATIA V5, Nastran, Patran, Python, gestion de projet")
    assert ordonner_competences(d, "Vous maîtrisez Python et Patran. Gestion de projet appréciée.")
    # Nothing added nor removed: the cited ones first, in the CV's order.
    assert d.paragraphs[1].text == "Patran, Python, gestion de projet, CATIA V5, Nastran"
    e = Document()
    e.add_paragraph("Skills: React, Node.js, Docker, Git")
    assert ordonner_competences(e, "Docker and Git required")
    assert e.paragraphs[0].text == "Skills: Docker, Git, React, Node.js"


def test_resume_du_cv_a_la_premiere_personne():
    assert fl.a_la_premiere_personne("Ingénieure diplômée de l'ISAE") == (
        "Je suis ingénieure diplômée de l'ISAE"
    )
    assert fl.a_la_premiere_personne("Trois ans d'expérience en audit") == (
        "Trois ans d'expérience en audit"
    )
    assert fl.a_la_premiere_personne("Junior developer with one year", "en") == (
        "I am a junior developer with one year"
    )


def test_profil_refait_reclasse_les_offres(monkeypatch, tmp_path):
    from jobhunter.storage import queue as _file

    q = tmp_path / "apply_queue.json"
    _file.sauver([{"entreprise": "A", "poste": "Analyste ESG", "domaine": "Vieux_domaine"}], q)
    monkeypatch.setattr(fl, "HERE", tmp_path)
    assert fl.reclasser_domaines() == 1
    assert _file.charger(q, descriptions=False)[0]["domaine"] != "Vieux_domaine"


def test_cv_canva_nom_sur_deux_lignes_et_titres_espaces():
    txt = fl._titres_serres(
        "KARIM\nBENALI\nComptable\nC O N T A C T\nkarim@exemple.fr\n+44 7700 900123\n"
        "C O M P É T E N C E S\nSage\n"
    )
    ident = fl.identite_du_cv(txt)
    assert (ident["prenom"], ident["nom"]) == ("Karim", "Benali")
    assert ident["telephone"] == "+44 7700 900123"
    lignes = [l for l in txt.splitlines() if l]
    assert fl.titre_du_cv(lignes, ident) == "Comptable"  # not "BENALI"
    assert "COMPÉTENCES" in txt.splitlines()


def test_nom_en_capitales():
    ident = fl.identite_du_cv("JEAN-PIERRE DURAND\nComptable")
    assert (ident["prenom"], ident["nom"]) == ("Jean-Pierre", "Durand")


def test_synonymes_trop_larges():
    comps = fl.competences_du_cv("Portefeuille de 40 clients, bilans annuels et TVA.")
    assert "Gestion d'actifs" not in comps and "Analyse financière" not in comps


def test_backspace_du_json_lu_comme_frontiere_de_mot():
    # "\bsolaire" written in JSON is a backspace then "solaire": never found before.
    from jobhunter import profile as _P
    from jobhunter.documents import cv_auto

    banque = {"faits": [{"id": "s", "valide": True, "declencheurs": ["\x08solaire"]}]}
    assert cv_auto.faits_retenus("Parc solaire de 20 MW", banque)
    assert _P.motif(["re:\x08rse\x08"]).search("Chargé RSE")
    assert not _P.motif(["re:\x08rse\x08"]).search("diverse")


def test_cv_canva_langues_une_par_ligne_et_diplome_sigle():
    cv = "PROFIL\nComptable avec six ans d'expérience en cabinet.\nLANGUES\nArabe\nAnglais (B1)\n"
    assert fl.langues_du_cv(cv) == (
        "Je parle arabe et anglais (B1).",
        "I speak Arabic and English (B1).",
    )
    assert fl.langues_du_cv("LANGUES\nFrançais\nAnglais (C1)\nCENTRES D'INTÉRÊT\nVoile")[0] == (
        "Je parle anglais (C1)."
    )
    assert fl.diplome_du_cv("2019 DCG · Lycée Thiers, Marseille") == "titulaire d'un DCG"
    assert fl.a_la_premiere_personne("Comptable avec six ans") == "Je suis comptable avec six ans"


def test_offre_au_maghreb_en_francais():
    # A short "Comptable" offer in Tunis was promised an English letter.
    from jobhunter.scoring.language import langue_offre

    assert langue_offre("Comptable", "", "Ech-Charguia, Tunis, Tunisia") == "fr"
    assert langue_offre("Comptable", "", "Casablanca, Morocco") == "fr"
    assert langue_offre("Accountant", "", "London, United Kingdom") == "en"


def test_annees_lues_dans_les_dates_des_postes():
    cv = "EXPÉRIENCE\n2019-2026 Chef de rayon — Magasin\nFORMATION\n2015-2018 Licence de gestion\n"
    assert fl.annees_du_cv(cv) == 7  # not the degree's years


def test_son_propre_metier_n_est_pas_trie_comme_senior(monkeypatch):
    from jobhunter.scoring import sorting

    offre = {"entreprise": "A", "poste": "Chef de rayon H/F", "url": "https://exemple.fr/1"}
    assert sorting.motif(offre, set()) == "seniorite"  # the reference profile: junior
    from jobhunter import profile as _P

    monkeypatch.setattr(sorting, "_RX_PROPRE_METIER", _P.motif(["chef de rayon"]), raising=False)
    assert sorting.motif(offre, set()) is None


def test_nouveau_profil_finance_retrouve_les_entreprises(tmp_path):
    # A new profile copies the main one's settings; a non-finance main profile had
    # emptied the company lists, and "keep them" gave a controller no company at all.
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    from docx import Document

    ici = Path(__file__).resolve().parent.parent
    for d in ("data", "profile"):
        (tmp_path / d).mkdir()
    (tmp_path / "data" / "sources_config.json").write_text(
        json.dumps({"keywords": ["x"], "ats_slugs": {}, "workday_flux": [], "autres_flux": []}),
        encoding="utf-8",
    )
    doc = Document()
    for l in (
        "Thomas ROUX",
        "Contrôleur de gestion",
        "thomas@exemple.fr",
        "PROFIL",
        "Contrôleur de gestion, budget et reporting en entreprise industrielle.",
        "EXPÉRIENCE",
        "2020-2026 Contrôleur de gestion — Groupe industriel, Bordeaux",
        "Construction du budget, clôtures mensuelles, tableaux de bord, analyse des coûts.",
    ):
        doc.add_paragraph(l)
    doc.save(tmp_path / "cv.docx")
    env = {k: v for k, v in os.environ.items() if k != "PROFIL_JOBHUNTER"}
    env.update(JOBHUNTER_RACINE=str(tmp_path), JOBHUNTER_PRINCIPALE=str(tmp_path))
    r = subprocess.run(
        [
            sys.executable,
            str(ici / "JobHunter.pyw"),
            "profile",
            str(tmp_path / "cv.docx"),
            "--entreprises",
            "o",
        ],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = json.loads((tmp_path / "data" / "sources_config.json").read_text(encoding="utf-8"))
    assert not {"ats_slugs", "workday_flux", "autres_flux"} & set(cfg)  # the engine's lists


@pytest.mark.parametrize(
    "titres, attendu",
    [
        (["Infirmier"], ["sante"]),
        (["Développeur Python"], ["tech"]),
        (["Réceptionniste"], ["hotellerie"]),
        (["Conducteur de travaux"], ["btp"]),
        (["Analyste financier"], []),  # finance: its ~90 companies are asked about apart
    ],
)
def test_un_metier_coche_les_entreprises_de_son_secteur(titres, attendu):
    # A profile outside finance used to start with no followed company at all.
    ordre, _ = fl.familles_visees(titres, {})
    assert fl.listes_du_metier(ordre) == attendu


def test_chaque_liste_d_un_metier_existe():
    from jobhunter.sources import company_lists

    noms = {x.ident for x in company_lists.toutes()}
    cibles = {l for v in fl._LISTES_FAMILLE.values() for l in v}
    cibles |= {l for _p, l in fl._LISTES_DOMAINE}
    assert cibles <= noms
