"""The employer registry of career-ops, and the tool of a company from its name."""

import json

import pytest
from tests.test_company_sites import R, registre  # noqa: F401  (fixture)
from tests.test_directory_ats_scrapers import _outil

from jobhunter import inventory
from jobhunter.sources import INCIDENTS, ats, common, directory
from jobhunter.sources import company_sites as cs
from jobhunter.storage import companies

E = directory.Entree


@pytest.fixture
def annuaire(monkeypatch):
    """A directory of a few invented companies."""
    liste = (
        E("Holvar", "sfrss", "careers.holvar.com"),
        E("Nordbank", "oracle", "abcd.fa.em2.oraclecloud.com|CX_1"),
        E("Seb", "greenhouse", "seb"),
        E("Climate Partners", "greenhouse", "climatepartners"),
        E("Rivage Energie", "workday", "rivage.wd3/External"),
    )
    monkeypatch.setattr(directory, "entrees", lambda: liste)
    directory._par_nom.cache_clear()
    yield liste
    directory._par_nom.cache_clear()


def test_depuis_registre():
    lignes = "\n".join(
        json.dumps(e)
        for e in (
            {"name": "Holvar  Ltd", "board": "careers.holvar.com"},
            {"name": "Again", "board": "careers.holvar.com"},
            {"name": "Gone", "board": "careers.gone.com", "retired": "2026-10-01"},
            {"name": "Odd", "board": "careers.odd.com/x?y"},
            {"name": "", "board": "careers.nameless.com"},
        )
    )
    assert _outil().depuis_registre("successfactors", lignes) == [
        ["Holvar Ltd", "careers.holvar.com"]
    ]
    o = json.dumps({"name": "Nordbank", "board": "abcd.fa.em2.oraclecloud.com/CX_1"})
    assert _outil().depuis_registre("oraclecloud", o + "\n\n") == [
        ["Nordbank", "abcd.fa.em2.oraclecloud.com|CX_1"]
    ]


def test_le_registre_embarque_est_lisible():
    par = {o: [e for e in directory.entrees() if e.outil == o] for o in directory.REGISTRE}
    assert all(len(v) > 300 for v in par.values())
    for outil, v in par.items():
        assert all(directory._RX_CLE_REGISTRE.fullmatch(e.jeton) for e in v), outil
        assert directory.du_registre(outil, v[0].jeton) == v[0]
    assert all("|" in e.jeton for e in par["oracle"])
    assert directory.du_registre("sfrss", "evil.example/../x") is None
    assert directory.du_registre("greenhouse", "holvar") is None


def test_outil_de(annuaire):
    assert directory.outil_de("HOLVAR LTD").jeton == "careers.holvar.com"
    assert directory.outil_de("Holvar Group").outil == "sfrss"
    assert directory.outil_de("Climate Partners").outil == "greenhouse"
    # « Groupe SEB » is not the bank SEB: a short word from an unchecked list
    assert directory.outil_de("Groupe SEB") is None and directory.outil_de("SEB") is None
    assert directory.outil_de("Holvart") is None and directory.outil_de("") is None


def test_flux_annuaire_jamais_workday(annuaire):
    """Workday's shared front refuses extra requests, and stops the followed ones too."""
    assert directory.outil_de("Rivage Energie").outil == "workday"
    assert cs.flux_annuaire("Rivage Energie") is None
    assert cs.flux_annuaire("Nordbank") == {
        "outil": "oracle",
        "cle": "abcd.fa.em2.oraclecloud.com|CX_1",
        "url": "https://abcd.fa.em2.oraclecloud.com/",
        "par": "annuaire",
    }


def test_nommees_par_annuaire(annuaire, monkeypatch):
    monkeypatch.setattr(cs, "_suivis", lambda: ({("greenhouse", "climatepartners")}, set()))
    reg = {
        "holvar": {"nom": "Holvar", "derniere_vue": "2026-10-01"},
        "nordbank": {"nom": "Nordbank", "derniere_vue": "2026-12-01"},
        "climate partners": {"nom": "Climate Partners"},  # followed already
        "inconnue": {"nom": "Inconnue"},
    }
    # given up on for 56 days: asked all the same, the directory is new to it
    etat = {"holvar": {"le": "2026-12-22", "vides": 3}}
    assert [e["_cle"] for e in cs.nommees_par_annuaire(reg, etat, {})] == ["nordbank", "holvar"]
    assert len(cs.nommees_par_annuaire(reg, etat, {}, n=1)) == 1
    monkeypatch.setitem(cs.PAR_OUTIL, "oracle", 0)
    assert [e["_cle"] for e in cs.nommees_par_annuaire(reg, etat, {})] == ["holvar"]
    etat["holvar"]["annuaire"] = "https://careers.holvar.com/"
    assert cs.nommees_par_annuaire(reg, etat, {}) == []


def _passe(registre, monkeypatch, par_flux, reg=None):  # noqa: F811
    registre.with_name("companies.json").unlink(missing_ok=True)
    reg = reg or {"holvar": {"nom": "Holvar", "derniere_vue": "2026-12-01"}}
    monkeypatch.setattr(companies, "charger", lambda q: reg)
    monkeypatch.setattr(cs, "_par_flux", par_flux)
    demandees = []

    def freehire(httpx, e, garde, ex):
        demandees.append(e["_cle"])
        return [], None

    monkeypatch.setattr(cs, "_par_freehire", freehire)
    monkeypatch.setattr(cs, "deviner", lambda *a: None)
    try:
        offres = cs.scan_company_sites()
    finally:
        etat = cs.lire_etat()
    return offres, etat, demandees


OFFRE = {"titre": "ESG analyst", "url": "https://careers.holvar.com/job/1", "source": "x"}


def test_passe_par_l_annuaire(registre, annuaire, monkeypatch):  # noqa: F811
    offres, etat, demandees = _passe(registre, monkeypatch, lambda e, fl: [dict(OFFRE)])
    assert len(offres) == 1 and demandees == []
    assert etat["flux"]["holvar"]["outil"] == "sfrss"  # remembered like a learned tool
    assert etat["demandes"]["holvar"]["annuaire"] == "https://careers.holvar.com/"


def test_un_site_partage_n_est_lu_qu_une_fois(registre, annuaire, monkeypatch):  # noqa: F811
    """« SCOR » and « SCOR SE » were read twice in one run: 49 offers, twice."""
    reg = {"holvar": {"nom": "Holvar"}, "holvar se": {"nom": "Holvar SE"}}
    offres, etat, _ = _passe(registre, monkeypatch, lambda e, fl: [dict(OFFRE)], reg)
    assert len(offres) == 1
    assert all(etat["demandes"][k]["annuaire"] for k in reg)  # neither is asked again


@pytest.mark.parametrize("panne", [False, True])
def test_annuaire_muet_les_autres_voies_puis_plus_redemande(
    registre,  # noqa: F811
    annuaire,
    monkeypatch,
    panne,
):
    """An old address must not hold its place in every run."""

    def rien(e, fl):
        if panne:
            raise OSError("hôte inconnu")
        return []

    offres, etat, demandees = _passe(registre, monkeypatch, rien)
    assert offres == [] and demandees == ["holvar"]
    assert "holvar" not in etat["flux"]
    assert etat["demandes"]["holvar"]["annuaire"]


@pytest.mark.parametrize(
    ("url", "attendu"),
    [
        (
            "https://abcd.fa.em2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/12",
            ("oracle", "abcd.fa.em2.oraclecloud.com|CX_1"),
        ),
        ("https://holvar.jobs.hr.cloud.sap/job/1", ("sfrss", "holvar.jobs.hr.cloud.sap")),
    ],
)
def test_flux_depuis_url(url, attendu):
    assert inventory.flux_depuis_url(url) == attendu


def test_lien_court_workable(tmp_path):
    """« apply.workable.com/j/… » gave 61 companies the same board, « j »."""
    court = "https://apply.workable.com/j/7B7E6EC9C9"
    assert inventory.flux_depuis_url(court) is None
    assert inventory.flux_depuis_url("https://apply.workable.com/jacobs/j/7B7E") == (
        "workable",
        "jacobs",
    )
    faux = {"outil": "workable", "cle": "j", "url": court}
    bon = {"outil": "workable", "cle": "jacobs"}
    reg = {"quantis": {"nom": "Quantis", "flux": faux}, "jacobs": {"nom": "Jacobs", "flux": bon}}
    (tmp_path / companies.NOM_FICHIER).write_text(json.dumps(reg), encoding="utf-8")
    lu = companies.charger(tmp_path / "q.json")
    assert "flux" not in lu["quantis"] and lu["jacobs"]["flux"] == bon


def test_ajouter_flux_garde_le_nom():
    cfg = {}
    cle = "abcd.fa.em2.oraclecloud.com|CX_1"
    msg = inventory.ajouter_flux(cfg, {}, ("oracle", cle), "Nordbank")
    assert ["oracle", cle, "Nordbank"] in [list(x) for x in cfg["autres_flux"]]
    assert "Nordbank" in msg
    assert "déjà suivi" in inventory.ajouter_flux(cfg, {}, ("oracle", cle), "Nordbank")


def test_phenom_base(monkeypatch):
    appels = []

    def get(_h, url, **k):
        appels.append(url)
        r = R(200)
        r.url = "https://careers.holvar.com/global/en/"
        if "ailleurs" in url:
            r.url = "https://www.holvar.com/jobs"
        return r

    monkeypatch.setattr(common, "_get_borne", get)
    monkeypatch.setattr(ats, "_PHENOM_BASES", {})
    assert ats._phenom_base(None, "careers.holvar.com") == "careers.holvar.com/global/en"
    assert ats._phenom_base(None, "careers.holvar.com") == "careers.holvar.com/global/en"
    assert len(appels) == 1
    assert ats._phenom_base(None, "ailleurs.holvar.com") == ""
    INCIDENTS.clear()
