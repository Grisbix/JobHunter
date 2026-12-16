"""Find a LinkedIn offer on the employer's site (site_final), without network.

Strict title, employer identity in whole words, when to probe a feed again,
Workday reading, demo ATS accounts ("shells").
Converted from Scripts/test_final_site.py.
"""

import datetime

import pytest

from jobhunter.programs import final_site as S

J = datetime.date(2026, 10, 7)


# ── titles: same words, order and gender/contract vary ────────────────
@pytest.mark.parametrize(
    ("a", "b", "attendu"),
    [
        ("Analyste ESG (H/F)", "Analyste ESG", True),
        ("ESG Analyst", "Analyst ESG", True),
        ("Junior Energy Consultant", "Energy Consultant", False),
        ("(H/F)", "(H/F)", False),
    ],
    ids=["genre", "ordre", "junior", "vide"],
)
def test_meme_titre(a, b, attendu):
    assert S.meme_titre(a, b) is attendu


@pytest.mark.parametrize(
    ("nom", "tenant", "attendu"),
    [
        ("Accenture in India", "accenture", ["accenture"]),
        ("Lombard Odier", "lombardodier", ["lombard", "odier"]),
        ("Lombard Odier", "lombard-odier", ["lombard", "odier"]),
        ("ERM", "accenture", []),
    ],
    ids=["1 mot", "2 mots", "tiret", "etranger"],
)
def test_mots_du_tenant(nom, tenant, attendu):
    assert S.mots_du_tenant(nom, tenant) == attendu


# ── identity: the shop window must name the company in whole words ─────────────
@pytest.mark.parametrize(
    ("nom", "tenant", "texte", "attendu"),
    [
        ("ERM", "erm", "at erm, sustainability is", True),
        ("ERM", "erm", "long term growth", False),  # "erm" in "term"
        ("Lombard Odier", "lombardodier", "about lombard odier", True),
        ("Lombard Odier", "lombardodier", "lombardodier group", False),
        ("Accenture", "accenture", "8140 asol - gurugram non stpi company", False),
    ],
    ids=["nomme", "dans un mot", "deux mots", "deux mots colles", "entite juridique"],
)
def test_meme_employeur(nom, tenant, texte, attendu):
    assert S.meme_employeur(nom, tenant, texte) is attendu


# ── when to probe again: a found feed is not probed again, an absence after 30 d ──
@pytest.mark.parametrize(
    ("etat", "attendu"),
    [
        (None, (True, True)),
        ({"date": "2026-10-05", "flux": [["lever", "x"]]}, (False, True)),
        ({"date": "2026-10-05", "flux": [], "wd_date": "2026-10-05"}, (False, False)),
        ({"date": "2026-09-01", "flux": [], "wd_date": "2026-09-01"}, (True, True)),
        (
            {"date": "2026-09-01", "flux": [["workday", "a.wd3/b"]], "wd_date": "2026-09-01"},
            (True, False),
        ),
        ({"date": "?", "flux": []}, (True, True)),
    ],
    ids=[
        "jamais vu",
        "ATS trouve, Workday jamais",
        "rien recent",
        "rien perime",
        "Workday trouve",
        "date illisible",
    ],
)
def test_a_resonder(etat, attendu):
    assert S.a_resonder(etat, J) == attendu


@pytest.mark.parametrize(
    ("etat", "attendu"),
    [
        ({"date": "2026-08-20", "flux": [], "wd_date": "2026-08-20", "vides": 2}, (False, True)),
        ({"date": "2026-07-01", "flux": [], "wd_date": "2026-07-01", "wd_vides": 3}, (True, False)),
        ({"date": "2026-05-01", "flux": [], "wd_date": "2026-05-01", "vides": 9}, (True, True)),
    ],
    ids=["2e vide: 60 j", "3e vide: 120 j", "plafond 120 j"],
)
def test_a_resonder_delai_croissant(etat, attendu):
    assert S.a_resonder(etat, J) == attendu


@pytest.mark.parametrize(
    ("avant", "vides"),
    [(None, 1), ({"date": "2026-09-01", "flux": [], "wd_date": "2026-09-01"}, 2)],
    ids=["neuve", "ancienne sans compteur"],
)
def test_sonder_compte_les_vides(monkeypatch, avant, vides):
    monkeypatch.setattr(S, "flux_de", lambda e, c: [])
    monkeypatch.setattr(S, "flux_workday", lambda e: [])
    x = S.sonder("D", avant, [], J)
    assert (x["vides"], x["wd_vides"]) == (vides, vides)


def test_sonder_flux_trouve_remet_a_zero(appels):
    x = S.sonder("E", {"date": "2026-07-01", "flux": [], "vides": 2, "wd_vides": 2}, [], J)
    assert (x["vides"], x["wd_vides"]) == (0, 0)


# ── fewer probes: first confirmed feed wins, a dead address is asked once ─────
@pytest.fixture
def sondes(monkeypatch):
    vues = []
    monkeypatch.setattr(S, "_MORTS", set())
    monkeypatch.setattr(S, "variantes", lambda e: ["acme", "acmegroup"])
    monkeypatch.setattr(
        S.probe_ats, "probe", lambda k, s: vues.append((k, s)) or (k in ("lever", "ashby"))
    )
    monkeypatch.setattr(S, "nom_du_flux", lambda k, s: "Acme")
    monkeypatch.setattr(S, "verdict", lambda e, n: ("CONFIRME", ""))
    monkeypatch.setattr(S, "lire_flux", lambda *a: [("Analyst", "u", "")])
    return vues


def test_flux_de_premier_confirme(sondes):
    assert S.flux_de("Acme", []) == [["lever", "acme"]]
    assert sondes == [("greenhouse", "acme"), ("lever", "acme")]


def test_flux_de_connus_tous_gardes(sondes):
    connus = [("lever", "acme"), ("ashby", "acme")]
    assert S.flux_de("Acme", connus) == [list(c) for c in connus]


def test_sonde_morte_une_fois(sondes):
    S.flux_de("Acme", [])
    S.flux_de("Acme Group", [])
    assert sondes.count(("greenhouse", "acme")) == 1


def test_workday_un_hote_par_tenant(monkeypatch):
    hotes = []
    monkeypatch.setattr(S, "_MORTS", set())
    monkeypatch.setattr(S, "variantes", lambda e: [])
    monkeypatch.setattr(S, "tenant_workday", lambda t, h: hotes.append(h) or h == "wd3")
    monkeypatch.setattr(S, "_wd_jobs", lambda *a, **k: None)
    assert S.flux_workday("Acme") == []
    assert hotes == ["wd1", "wd3"]


# ── probe: keeps what is found, only probes again what is due ─────────────
@pytest.fixture
def appels(monkeypatch):
    vus = []
    monkeypatch.setattr(S, "flux_de", lambda e, c: vus.append(("ats", e)) or [["greenhouse", "g"]])
    monkeypatch.setattr(
        S, "flux_workday", lambda e: vus.append(("wd", e)) or [["workday", "t.wd3/Site"]]
    )
    return vus


def test_sonder_neuf(appels):
    x = S.sonder("A", None, [], J)
    assert (x["flux"], x["date"], x["wd_date"], len(appels)) == (
        [["greenhouse", "g"], ["workday", "t.wd3/Site"]],
        "2026-10-07",
        "2026-10-07",
        2,
    )


def test_sonder_workday_seul(appels):
    x = S.sonder("B", {"date": "2026-10-01", "flux": [["lever", "l"]]}, [], J)
    assert (x["flux"], x["date"], appels) == (
        [["lever", "l"], ["workday", "t.wd3/Site"]],
        "2026-10-01",
        [("wd", "B")],
    )


def test_sonder_workday_cure(appels):
    x = S.sonder("C", None, [("workday", "c.wd1/C_Careers")], J)
    assert (x["flux"][-1], appels) == (["workday", "c.wd1/C_Careers"], [("ats", "C")])


def test_flux_cure_ajoute_sans_resonder(appels):
    cures = [
        ("workday", "pwc.wd3/Global_Experienced_Careers"),
        ("workday", "pwc.wd3/Global_Campus_Careers"),
    ]
    x = S.sonder(
        "PwC France", {"date": "2026-10-07", "flux": [], "wd_date": "2026-10-07"}, cures, J
    )
    assert (x["flux"], appels) == ([list(c) for c in cures], [])


# ── lire_workday : URL publique = hote/site + externalPath ─────────────────────
class _R:
    status_code = 200

    def json(self):
        return {
            "jobPostings": [
                {
                    "title": "ESG Analyst",
                    "externalPath": "/job/Paris/ESG_R1",
                    "locationsText": "Paris",
                },
                {"title": "", "externalPath": "/x"},
            ]
        }


@pytest.fixture
def workday(monkeypatch):
    monkeypatch.setattr(S, "_wd_jobs", lambda *a, **k: _R())


def test_lire_workday(workday):
    assert S.lire_workday("erm.wd3/erm_Careers", "esg") == [
        ("ESG Analyst", "https://erm.wd3.myworkdayjobs.com/erm_Careers/job/Paris/ESG_R1", "Paris")
    ]


def test_lire_flux_workday(workday):
    assert S.lire_flux("workday", "erm.wd3/erm_Careers", "esg")[0][0] == "ESG Analyst"


def test_reseau_en_panne(monkeypatch):
    monkeypatch.setattr(S, "_wd_jobs", lambda *a, **k: None)
    assert S.lire_workday("erm.wd3/erm_Careers", "esg") is None


# ── coquille : compte ATS de demonstration (google.recruitee.com, 2026-10-07) ──
@pytest.mark.parametrize(
    ("offres", "attendu"),
    [
        ([("Senior Marketer (Sample)", "u", "London")], True),
        ([("Senior Marketer (Sample)", "u", ""), ("sales executive", "v", "")], True),
        ([("ESG Analyst", "v", "")], False),
        ([], False),
    ],
    ids=["que des modeles", "modele a cote d'une offre saisie", "vraies offres", "flux vide"],
)
def test_coquille(offres, attendu):
    assert S.coquille(offres) is attendu


@pytest.mark.parametrize(
    ("marque", "attendu"),
    [
        (None, True),
        ("absente du flux 2026-12-16", False),  # noted today
        ("absente du flux 2026-12-10", False),  # 6 days ago
        ("absente du flux 2026-12-09", True),  # 7 days: searched again
        ("absente du flux ?", True),  # unreadable date: searched
    ],
)
def test_a_chercher(marque, attendu):
    """An offer missing from its employer's feed is not searched again every morning:
    each search costs a request per offer, at Workday's pace (step 4c, 22 min for 0
    found on 2026-12-16)."""
    o = {"site_final": marque} if marque else {}
    assert S.a_chercher(o, datetime.date(2026, 12, 16)) is attendu
