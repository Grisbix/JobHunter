"""Automatic CV from a fact bank (cv_auto), without network or LLM.

Only VALIDATED facts are used; triggers and false positives; application
to .docx templates built on the fly; tailor-made wins over
automatic. SYNTHETIC banks. Converted from Scripts/test_cv_auto.py.
"""

import pytest
from docx import Document

from jobhunter import documents as ta
from jobhunter import paths as chemins
from jobhunter.documents import cv_auto

# ── the minimal bank: one validated fact, one NON-validated fact ────────────────────
B = {
    "faits": [
        {
            "id": "vrai",
            "valide": True,
            "declencheurs": ["solaire"],
            "priorite": 5,
            "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": "ligne vraie"}],
            "en": [],
        },
        {
            "id": "pas_relu",
            "valide": False,
            "declencheurs": ["solaire"],
            "priorite": 9,
            "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": "ligne inventee"}],
        },
    ],
    "allegements": {"fr": ["L1", "L2"], "en": ["E1"]},
}


def test_fait_valide_retenu_casse_ignoree():
    assert cv_auto.retouches("Projet SOLAIRE en Espagne", "fr", b=B)["faits"] == ["vrai"]


def test_fait_non_valide_jamais_utilise():
    r = cv_auto.retouches("Projet SOLAIRE en Espagne", "fr", b=B)
    assert all("inventee" not in x[1] for x in r["ajoute_apres"])


def test_aucun_declencheur_aucune_retouche():
    assert cv_auto.retouches("comptable", "fr", b=B)["faits"] == []


@pytest.mark.parametrize(
    ("allege", "attendu"),
    [(0, []), (1, ["L1"]), (9, ["L1", "L2"])],
    ids=["rien retire", "premiere ligne", "au-dela sans erreur"],
)
def test_allegements(allege, attendu):
    assert cv_auto.retouches("x", "fr", allege, b=B)["supprime"] == attendu


def test_fait_sans_version_anglaise():
    assert cv_auto.retouches("solaire", "en", b=B)["faits"] == []


# ── a realistic bank: a sector fact, a language fact, a disabled fact ─────
BANQUE = {
    "faits": [
        {
            "id": "renouvelables",
            "valide": True,
            "priorite": 5,
            "declencheurs": [r"photovolta", r"\bsolaire", r"\b[ée]olien"],
            "fr": [
                {
                    "op": "ajoute_apres",
                    "ancre": "Construction de modèles",
                    "texte": "Études de projets photovoltaïques, dont un parc en Andalousie",
                }
            ],
            "en": [
                {
                    "op": "ajoute_apres",
                    "ancre": "Built valuation models",
                    "texte": "Studies of solar projects, including a park in Andalusia",
                }
            ],
        },
        {
            "id": "espagnol_avance",
            "valide": True,
            "priorite": 3,
            "declencheurs": [r"espagnol", r"spanish", r"español"],
            "fr": [
                {"op": "remplace", "ancre": "Espagnol (débutant)", "texte": "Espagnol (avancé)"}
            ],
            "en": [
                {"op": "remplace", "ancre": "Spanish (beginner)", "texte": "Spanish (advanced)"}
            ],
        },
        {
            "id": "client_unique",
            "valide": False,
            "priorite": 9,
            "declencheurs": [r"photovolta"],
            "fr": [
                {
                    "op": "ajoute_apres",
                    "ancre": "Construction de modèles",
                    "texte": "Mission chez un client précis",
                }
            ],
        },
    ],
    "allegements": {"fr": ["Ligne facultative 1", "Ligne facultative 2"], "en": ["Optional line"]},
}


def ids(texte):
    return [x["id"] for x in cv_auto.faits_retenus(texte, BANQUE)]


def test_photovoltaique_declenche_renouvelables():
    assert "renouvelables" in ids("Investment analyst, centrales photovoltaïques")


def test_fait_desactive_jamais_retenu():
    assert "client_unique" not in ids("photovoltaïque")


def test_energie_ne_declenche_rien():
    assert ids("Data engineer : faire preuve d'énergie") == []


def test_espanol_declenche_espagnol_avance():
    assert "espagnol_avance" in ids("Langues : Español avanzado requis")


# ── application to .docx templates built on the fly ──────────────────────
ANNONCE = "Analyste en investissement photovoltaïque, espagnol B2/C1"


@pytest.fixture
def banque(monkeypatch):
    vrai = cv_auto.retouches
    monkeypatch.setattr(
        cv_auto,
        "retouches",
        lambda t, l="fr", allege=0, b=None: vrai(t, l, allege, BANQUE if b is None else b),
    )


def modele(dossier, lignes, nom):
    d = Document()
    for texte, gras in lignes:
        d.add_paragraph().add_run(texte).bold = gras
    chemin = dossier / nom
    d.save(str(chemin))
    return chemin


@pytest.fixture
def modele_fr(tmp_path):
    return modele(
        tmp_path,
        [
            ("Analyste Financier Junior : Acme Finance", True),
            ("Construction de modèles de valorisation par DCF", False),
            ("Ligne facultative 1", False),
            ("Ligne facultative 2", False),
            ("Espagnol (débutant)", False),
        ],
        "fr.docx",
    )


@pytest.fixture
def cv_fr(banque, modele_fr):
    d = Document(str(modele_fr))
    manquees = ta.appliquer_cv_sur_mesure(d, cv_auto.retouches(ANNONCE, "fr"))
    return d, manquees, [p.text for p in d.paragraphs]


def test_fr_ligne_du_fait_ajoutee(cv_fr):
    assert "parc en Andalousie" in "\n".join(cv_fr[2])


def test_fr_ajoutee_juste_apres_son_ancre(cv_fr):
    textes = cv_fr[2]
    i_fait = textes.index(next(x for x in textes if "Andalousie" in x))
    i_ancre = textes.index(next(x for x in textes if x.startswith("Construction de modèles")))
    assert i_fait == i_ancre + 1


def test_fr_espagnol_avance(cv_fr):
    t = "\n".join(cv_fr[2])
    assert "Espagnol (avancé)" in t and "Espagnol (débutant)" not in t


def test_fr_toutes_les_ancres_trouvees(cv_fr):
    assert cv_fr[1] == []


def test_fr_le_titre_garde_son_gras(cv_fr):
    titre = next(p for p in cv_fr[0].paragraphs if p.text.startswith("Analyste Financier Junior"))
    assert all(r.bold for r in titre.runs if r.text.strip())


@pytest.fixture
def cv_en(banque, tmp_path):
    m = modele(
        tmp_path,
        [
            ("Junior Financial Analyst: Acme Finance", True),
            ("Built valuation models using DCF", False),
            ("Spanish (beginner)", False),
        ],
        "en.docx",
    )
    d = Document(str(m))
    ta.appliquer_cv_sur_mesure(d, cv_auto.retouches(ANNONCE + " Spanish", "en"))
    return "\n".join(p.text for p in d.paragraphs)


def test_en_ligne_du_fait_en_anglais(cv_en):
    assert "park in Andalusia" in cv_en


def test_en_spanish_advanced(cv_en):
    assert "Spanish (advanced)" in cv_en and "Spanish (beginner)" not in cv_en


def test_allegements_deux_lignes_retirees(banque, modele_fr):
    d = Document(str(modele_fr))
    avant = len([p for p in d.paragraphs if p.text.strip()])
    ta.appliquer_cv_sur_mesure(d, cv_auto.retouches("comptable", "fr", allege=2))
    assert avant - len([p for p in d.paragraphs if p.text.strip()]) == 2


# ── tailor-made wins over automatic ──────────────────────────────────
@pytest.fixture
def sur_mesure(tmp_path, monkeypatch):
    monkeypatch.setattr(chemins, "CV_SUR_MESURE", tmp_path)
    (tmp_path / "SOLAIRE SA__Analyste Investissement (H-F).json").write_text(
        '{"remplace": [["DCF", "DCF et LBO"]]}', encoding="utf-8"
    )


def test_offre_avec_retouches_a_son_cv_sur_mesure(sur_mesure):
    assert ta.cv_sur_mesure(dict(company="SOLAIRE SA", role="Analyste Investissement (H/F)"))


def test_offre_quelconque_sans_cv_sur_mesure(sur_mesure):
    assert ta.cv_sur_mesure(dict(company="X", role="Y")) is None


# ── one page: drop the facts one by one, the least important first ─────────
TROIS = {
    "faits": [
        {
            "id": "haut",
            "valide": True,
            "priorite": 9,
            "declencheurs": ["x"],
            "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": "ligne haute"}],
        },
        {
            "id": "milieu",
            "valide": True,
            "priorite": 5,
            "declencheurs": ["x"],
            "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": "ligne milieu"}],
        },
        {
            "id": "bas",
            "valide": True,
            "priorite": 1,
            "declencheurs": ["x"],
            "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": "ligne basse"}],
            "en": [],
        },
    ],
    "allegements": {"fr": ["L1", "L2"]},
}


@pytest.mark.parametrize(
    ("retire", "attendu"),
    [(0, ["haut", "milieu", "bas"]), (1, ["haut", "milieu"]), (2, ["haut"]), (9, [])],
    ids=["aucun", "le moins important", "deux", "au-dela sans erreur"],
)
def test_retire_les_moins_importants_d_abord(retire, attendu):
    assert cv_auto.retouches("x", "fr", b=TROIS, retire=retire)["faits"] == attendu


def test_nb_faits_ne_compte_que_la_langue():
    assert cv_auto.nb_faits("x", "fr", b=TROIS) == 3
    assert cv_auto.nb_faits("x", "en", b=TROIS) == 0


def test_meme_ancre_le_plus_important_juste_dessous():
    d = Document()
    for t in ("ANCRE", "suite"):
        d.add_paragraph(t)
    ta.appliquer_cv_sur_mesure(d, cv_auto.retouches("x", "fr", b=TROIS))
    assert [p.text for p in d.paragraphs] == [
        "ANCRE",
        "ligne haute",
        "ligne milieu",
        "ligne basse",
        "suite",
    ]


def test_essais_une_page_retire_avant_le_generique(monkeypatch):
    from jobhunter.documents import cv as module_cv

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: None)
    monkeypatch.setattr(cv_auto, "banque", lambda: TROIS)
    essais = module_cv.essais_une_page({"offer_text": "x"}, "fr")
    assert essais == [
        (0, True, 0),
        (1, True, 0),
        (2, True, 0),  # lightenings, all facts
        (2, True, 1),
        (2, True, 2),  # then the least important facts out
        (0, False, 0),  # generic CV last
    ]


def test_essais_une_page_sur_mesure_une_seule_fois(monkeypatch):
    from jobhunter.documents import cv as module_cv

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: {"remplace": []})
    assert module_cv.essais_une_page({"offer_text": "x"}, "fr") == [(0, True, 0)]


def test_cv_une_page_garde_les_faits_importants(monkeypatch, tmp_path):
    """Overflow with every fact and every lightening: the CV keeps the most important."""
    from jobhunter.documents import cv as module_cv

    vus = []

    def faux_tailor(offer, nom=None, langue="fr", allege=0, auto=True, retire=0):
        vus.append((allege, auto, retire))
        p = tmp_path / f"cv_{len(vus)}.docx"
        p.write_text("x")
        return p

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: None)
    monkeypatch.setattr(cv_auto, "banque", lambda: TROIS)
    monkeypatch.setattr(module_cv, "tailor_cv", faux_tailor)
    monkeypatch.setattr(module_cv, "to_pdf", lambda cv: cv)
    # two pages until two facts are left out
    monkeypatch.setattr(module_cv, "_pages_pdf", lambda pdf: 1 if vus[-1][2] >= 2 else 2)
    module_cv.cv_une_page({"offer_text": "x"}, langue="fr")
    assert vus[-1] == (2, True, 2)  # the most important fact kept, not the generic CV


def test_cvs_une_page_par_lots(monkeypatch, tmp_path):
    """Many CVs: one batch conversion per round, not one per CV and attempt; each CV
    stops at its first one-page attempt, in the order of cv_une_page."""
    from jobhunter.documents import cv as module_cv

    essais_vus: dict[str, list] = {}

    def faux_tailor(offer, nom=None, langue="fr", allege=0, auto=True, retire=0):
        essais_vus.setdefault(nom, []).append((allege, auto, retire))
        p = tmp_path / f"{nom}.docx"
        p.write_text(f"{allege},{auto},{retire}")
        return p

    lots = []

    def faux_lot(fichiers, *a, **k):
        lots.append(len(fichiers))
        for f in fichiers:
            f.with_suffix(".pdf").write_text(f.read_text())
        return len(fichiers)

    def pages(pdf):
        allege, _auto, retire = pdf.read_text().split(",")
        if pdf.stem == "court":
            return 1
        return 1 if int(retire) >= 2 else 2  # "long" fits once two facts are out

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: None)
    monkeypatch.setattr(cv_auto, "banque", lambda: TROIS)
    monkeypatch.setattr(module_cv, "tailor_cv", faux_tailor)
    monkeypatch.setattr(module_cv, "to_pdf_lot", faux_lot)
    monkeypatch.setattr(module_cv, "_pages_pdf", pages)
    monkeypatch.setattr(module_cv._generes, "retouche", lambda p: False)
    res = module_cv.cvs_une_page(
        [({"offer_text": "x"}, "court", "fr"), ({"offer_text": "x"}, "long", "fr")]
    )
    assert essais_vus["court"] == [(0, True, 0)]
    assert essais_vus["long"][-1] == (2, True, 2)  # the most important fact kept
    assert lots == [2, 1, 1, 1, 1]  # one conversion per round, both CVs in the first
    assert [cv.stem for cv, _pdf in res] == ["court", "long"]
    assert all(pdf is not None for _cv, pdf in res)


def test_cvs_une_page_pdf_rate_pas_lu_comme_neuf(monkeypatch, tmp_path):
    """A failed conversion: the previous attempt's PDF is not read as this one's."""
    from jobhunter.documents import cv as module_cv

    def faux_tailor(offer, nom=None, langue="fr", allege=0, auto=True, retire=0):
        p = tmp_path / f"{nom}.docx"
        p.write_text("x")
        return p

    tours = []

    def faux_lot(fichiers, *a, **k):
        tours.append(1)
        if len(tours) == 1:  # the first round converts; the second fails
            for f in fichiers:
                f.with_suffix(".pdf").write_text("2 pages")
        return 0

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: None)
    monkeypatch.setattr(cv_auto, "banque", lambda: TROIS)
    monkeypatch.setattr(module_cv, "tailor_cv", faux_tailor)
    monkeypatch.setattr(module_cv, "to_pdf_lot", faux_lot)
    monkeypatch.setattr(module_cv, "_pages_pdf", lambda pdf: 2)
    monkeypatch.setattr(module_cv._generes, "retouche", lambda p: False)
    ((cv, pdf),) = module_cv.cvs_une_page([({"offer_text": "x"}, "a", "fr")])
    assert len(tours) == 2 and pdf is None  # stops, says no PDF, no stale page count


def test_cvs_une_page_cv_retouche_un_seul_essai(monkeypatch, tmp_path):
    """A CV retouched by hand is kept as is: no further attempt, no repeated warning."""
    from jobhunter.documents import cv as module_cv

    vus = []

    def faux_tailor(offer, nom=None, langue="fr", allege=0, auto=True, retire=0):
        vus.append(retire)
        p = tmp_path / f"{nom}.docx"
        p.write_text("x")
        return p

    def faux_lot(fichiers, *a, **k):
        for f in fichiers:
            f.with_suffix(".pdf").write_text("2 pages")
        return len(fichiers)

    monkeypatch.setattr(module_cv, "cv_sur_mesure", lambda offer: None)
    monkeypatch.setattr(cv_auto, "banque", lambda: TROIS)
    monkeypatch.setattr(module_cv, "tailor_cv", faux_tailor)
    monkeypatch.setattr(module_cv, "to_pdf_lot", faux_lot)
    monkeypatch.setattr(module_cv, "_pages_pdf", lambda pdf: 2)
    monkeypatch.setattr(module_cv._generes, "retouche", lambda p: True)
    module_cv.cvs_une_page([({"offer_text": "x"}, "a", "fr")])
    assert vus == [0]


# ── a bank written before 12/12/2026 converts itself, with the same CV ────────────
def _ancienne():
    """Old meaning: the LOWEST number came first under the anchor."""
    faits = [
        ("premier", 1, "ligne 1"),
        ("deuxieme", 2, "ligne 2"),
        ("troisieme", 3, "ligne 3"),
    ]
    return {
        "faits": [
            {
                "id": i,
                "valide": True,
                "priorite": p,
                "declencheurs": ["x"],
                "fr": [{"op": "ajoute_apres", "ancre": "ANCRE", "texte": t}],
            }
            for i, p, t in faits
        ]
    }


def test_migration_garde_le_meme_cv():
    b = _ancienne()
    assert cv_auto.migrer_priorites(b) is True
    assert [f["priorite"] for f in b["faits"]] == [3, 2, 1]
    assert b["sens_priorite"] == cv_auto.SENS_PRIORITE
    d = Document()
    for t in ("ANCRE", "suite"):
        d.add_paragraph(t)
    ta.appliquer_cv_sur_mesure(d, cv_auto.retouches("x", "fr", b=b))
    # the order the old engine gave this bank
    assert [p.text for p in d.paragraphs] == ["ANCRE", "ligne 1", "ligne 2", "ligne 3", "suite"]


def test_migration_une_seule_fois():
    b = _ancienne()
    cv_auto.migrer_priorites(b)
    assert cv_auto.migrer_priorites(b) is False
    assert [f["priorite"] for f in b["faits"]] == [3, 2, 1]


def test_migration_banque_vide_seulement_marquee():
    b = {"faits": []}
    assert cv_auto.migrer_priorites(b) is True
    assert b == {"faits": [], "sens_priorite": cv_auto.SENS_PRIORITE}


def test_migration_priorite_illisible_laissee():
    b = {"faits": [{"id": "a", "priorite": "haute"}]}
    assert cv_auto.migrer_priorites(b) is False
    assert "sens_priorite" not in b


def test_banque_reecrite_dans_son_style_avec_copie(tmp_path, monkeypatch):
    import json

    f = tmp_path / "Facts.json"
    brut = json.dumps(_ancienne(), ensure_ascii=False, indent=2).replace("\n", "\r\n")
    f.write_bytes(brut.encode("utf-8"))
    monkeypatch.setattr(cv_auto, "_chemin", lambda: f)
    cv_auto.banque.cache_clear()
    try:
        b = cv_auto.banque()
    finally:
        cv_auto.banque.cache_clear()
    assert [x["priorite"] for x in b["faits"]] == [3, 2, 1]
    ecrit = f.read_bytes().decode("utf-8")
    assert "\r\n" in ecrit and "\n" not in ecrit.replace("\r\n", "")
    assert ecrit.splitlines()[1].startswith('  "')  # indent kept
    assert json.loads(ecrit)["sens_priorite"] == cv_auto.SENS_PRIORITE
    assert (tmp_path / "Facts.json.bak_priorite").read_bytes().decode("utf-8") == brut


def test_empreinte_suit_les_faits_valides(monkeypatch):
    b = {"faits": [{"id": "a", "valide": False}], "_lisez_moi": "x"}
    monkeypatch.setattr(cv_auto, "banque", lambda: b)
    e0 = cv_auto.empreinte()
    b["_lisez_moi"] = "autre texte"
    assert cv_auto.empreinte() == e0
    b["faits"][0]["valide"] = True
    assert cv_auto.empreinte() != e0


# ── regenerate --si-faits-changes: the existing CVs follow the bank by themselves ──
@pytest.fixture
def regen(tmp_path, monkeypatch):
    from jobhunter.programs import regenerate_docs as rd

    monkeypatch.setattr(rd, "HERE", tmp_path)
    appels = []
    etat = {"code": 0, "banque": {"faits": [{"id": "a", "valide": True}]}}

    def faux_refaire(a):
        appels.append(a.cv)
        return etat["code"]

    monkeypatch.setattr(rd, "_refaire", faux_refaire)
    monkeypatch.setattr(cv_auto, "banque", lambda: etat["banque"])
    return rd, appels, etat


def test_regen_refait_puis_ne_refait_plus(regen):
    rd, appels, _ = regen
    assert rd.main(["--si-faits-changes"]) == 0
    assert appels == [True]  # CVs, never letters
    assert rd.main(["--si-faits-changes"]) == 0
    assert appels == [True]  # unchanged bank: nothing redone


def test_regen_banque_changee_refait(regen):
    rd, appels, etat = regen
    rd.main(["--si-faits-changes"])
    etat["banque"] = {"faits": [{"id": "a", "valide": True}, {"id": "b", "valide": True}]}
    rd.main(["--si-faits-changes"])
    assert len(appels) == 2


def test_regen_echec_retente_le_lendemain(regen):
    rd, appels, etat = regen
    etat["code"] = 1
    assert rd.main(["--si-faits-changes"]) == 1
    etat["code"] = 0
    rd.main(["--si-faits-changes"])
    assert len(appels) == 2


def test_regen_premiere_fois_sans_fait_rien_a_refaire(regen):
    rd, appels, etat = regen
    etat["banque"] = {"faits": []}
    assert rd.main(["--si-faits-changes"]) == 0
    assert appels == []
    assert (rd.HERE / rd.ETAT_FAITS).exists()
