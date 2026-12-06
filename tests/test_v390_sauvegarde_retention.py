"""3.90: the daily off-disk copy and the archiving of old untouched offers.

applications.json is the least replaceable file (an application sent is never collected
again) and its only copies lived on the same disk. The queue kept every offer ever
collected (23,334 on 2026-12-06). The user chose a OneDrive copy and a 90-day retention.
"""

import gzip
import json
import types

import pytest

from jobhunter import app_settings
from jobhunter.programs import daily_pipeline as dp
from jobhunter.storage import offsite, retention
from jobhunter.storage import queue as queue_io


@pytest.fixture
def reglages(tmp_path, monkeypatch):
    f = tmp_path / "Scripts" / "_interface.json"
    monkeypatch.setattr(app_settings, "fichier", lambda: f)
    return f


def test_poser_garde_les_autres_cles(reglages):
    reglages.parent.mkdir(parents=True)
    reglages.write_text('{"langue": "de"}', encoding="utf-8")
    app_settings.poser("retention_jours", 90)
    assert json.loads(reglages.read_text(encoding="utf-8")) == {
        "langue": "de",
        "retention_jours": 90,
    }
    app_settings.poser("retention_jours", None)
    assert json.loads(reglages.read_text(encoding="utf-8")) == {"langue": "de"}


def test_un_fichier_illisible_n_est_jamais_ecrase(reglages):
    reglages.parent.mkdir(parents=True)
    reglages.write_text("{abîmé", encoding="utf-8")
    with pytest.raises(OSError):
        app_settings.poser("retention_jours", 90)
    assert reglages.read_text(encoding="utf-8") == "{abîmé"


@pytest.mark.parametrize(
    ("valeur", "attendu"), [(90, 90), (29, None), (True, None), ("90", None), (None, None)]
)
def test_retention_valide(reglages, valeur, attendu):
    reglages.parent.mkdir(parents=True)
    reglages.write_text(json.dumps({"retention_jours": valeur}), encoding="utf-8")
    assert app_settings.retention_jours() == attendu


# --- the off-disk copy ---


@pytest.fixture
def donnees(tmp_path):
    racine = tmp_path / "Recherche"
    (racine / "Scripts").mkdir(parents=True)
    (racine / "profil").mkdir()
    (racine / "Scripts" / "suivi.json").write_text('{"a|b": {"s": "Envoyée"}}', encoding="utf-8")
    (racine / "profil" / "profil.json").write_text("{}", encoding="utf-8")
    return racine


def _lu(f):
    with gzip.open(f, "rt", encoding="utf-8") as g:
        return g.read()


def test_copie_les_fichiers_irremplacables(donnees, tmp_path):
    cible = offsite.copier(tmp_path / "OneDrive", donnees, "2026-12-06")
    assert cible == tmp_path / "OneDrive" / "Recherche" / "2026-12-06"
    assert sorted(p.name for p in cible.iterdir()) == ["profil.json.gz", "suivi.json.gz"]
    assert "Envoyée" in _lu(cible / "suivi.json.gz")


def test_la_premiere_copie_du_jour_gagne(donnees, tmp_path):
    offsite.copier(tmp_path / "od", donnees, "2026-12-06")
    (donnees / "Scripts" / "suivi.json").write_text("{}", encoding="utf-8")
    cible = offsite.copier(tmp_path / "od", donnees, "2026-12-06")
    assert "Envoyée" in _lu(cible / "suivi.json.gz")


def test_trente_jours_gardes_et_rien_d_autre_supprime(donnees, tmp_path):
    base = tmp_path / "od" / "Recherche"
    autre = base / "mes notes"
    autre.mkdir(parents=True)
    for j in range(1, 6):
        offsite.copier(tmp_path / "od", donnees, f"2026-11-0{j}", garder=3)
    restants = sorted(p.name for p in base.iterdir())
    assert restants == ["2026-11-03", "2026-11-04", "2026-11-05", "mes notes"]


def test_un_dossier_inaccessible_leve(donnees, tmp_path):
    bloque = tmp_path / "fichier"
    bloque.write_text("x", encoding="utf-8")
    with pytest.raises(OSError):
        offsite.copier(bloque, donnees, "2026-12-06")


def test_le_pipeline_signale_sans_echouer(monkeypatch, tmp_path):
    monkeypatch.setattr(app_settings, "sauvegarde_externe", lambda: tmp_path / "absent")

    def casse(*a, **k):
        raise OSError("OneDrive arrêté")

    monkeypatch.setattr(offsite, "copier", casse)
    assert "copie hors disque impossible" in dp.copie_hors_disque()
    monkeypatch.setattr(app_settings, "sauvegarde_externe", lambda: None)
    assert dp.copie_hors_disque() is None


# --- the retention ---


def _offre(e, p, vu, **k):
    return {"entreprise": e, "poste": p, "url": f"https://x/{e}", "vu_le": vu, **k}


@pytest.fixture
def file(file_temporaire, suivi_temporaire, tmp_path):
    offres = [
        _offre("Vieille", "Analyste", "2026-08-01", statut="Scan 2026-08-01"),
        _offre("Postulee", "Analyste", "2026-08-01"),
        _offre("Lettre", "Analyste", "2026-08-01", lettre="l.docx"),
        _offre("Statut", "Analyste", "2026-08-01", statut="A postuler"),
        _offre("Recente", "Analyste", "2026-11-30"),
        _offre("Recherche", "ESG", "2026-08-01", url_type="RECHERCHE"),
        _offre("SansDate", "Analyste", ""),
    ]
    with queue_io.transaction() as q:
        q.extend(offres)
    suivi_temporaire.write_text(
        json.dumps({"Postulee|Analyste": {"s": "Envoyée"}}), encoding="utf-8"
    )
    return tmp_path / "_archives"


def test_seule_la_vieille_offre_intacte_part(file):
    n = retention.archiver(90, aujourd_hui="2026-12-06", dossier=file)
    assert n == 1
    restes = {o["entreprise"] for o in queue_io.charger()}
    assert restes == {"Postulee", "Lettre", "Statut", "Recente", "Recherche", "SansDate"}
    with gzip.open(file / "offres_2026-12.json.gz", "rt", encoding="utf-8") as g:
        assert [o["entreprise"] for o in json.load(g)] == ["Vieille"]


def test_l_archive_s_allonge(file):
    retention.archiver(90, aujourd_hui="2026-12-06", dossier=file)
    with queue_io.transaction() as q:
        q.append(_offre("Autre", "Analyste", "2026-07-01"))
    assert retention.archiver(90, aujourd_hui="2026-12-20", dossier=file) == 1
    with gzip.open(file / "offres_2026-12.json.gz", "rt", encoding="utf-8") as g:
        assert [o["entreprise"] for o in json.load(g)] == ["Vieille", "Autre"]


def test_archive_impossible_file_intacte(file, monkeypatch):
    def casse(*a, **k):
        raise OSError("disque plein")

    monkeypatch.setattr(retention, "_ajouter", casse)
    with pytest.raises(OSError):
        retention.archiver(90, aujourd_hui="2026-12-06", dossier=file)
    assert len(queue_io.charger()) == 7


def test_suivi_illisible_rien_ne_part(file, suivi_temporaire):
    suivi_temporaire.write_text("{abîmé", encoding="utf-8")
    with pytest.raises(retention.suivi_io.SuiviIllisible):
        retention.archiver(90, aujourd_hui="2026-12-06", dossier=file)
    assert len(queue_io.charger()) == 7


def test_le_pipeline_survit_a_un_suivi_illisible(monkeypatch):
    def casse(j):
        raise retention.suivi_io.SuiviIllisible("illisible")

    monkeypatch.setattr(app_settings, "retention_jours", lambda: 90)
    monkeypatch.setattr(retention, "archiver", casse)
    code, n, pb = dp.archiver_vieilles(types.SimpleNamespace(rapide=False))
    assert (code, n) == (1, 0) and "impossible" in pb


def test_moins_de_trente_jours_refuse(file):
    with pytest.raises(ValueError):
        retention.archiver(10, aujourd_hui="2026-12-06", dossier=file)


def test_la_date_la_plus_recente_compte():
    o = _offre("A", "B", "2026-08-01", process="2026-11-01", statut="Scan 2026-09-01")
    assert retention._date(o) == "2026-11-01"


def test_le_pipeline_rapide_n_archive_rien(monkeypatch):
    monkeypatch.setattr(app_settings, "retention_jours", lambda: 90)
    appels = []
    monkeypatch.setattr(retention, "archiver", lambda j: appels.append(j) or 3)
    assert dp.archiver_vieilles(types.SimpleNamespace(rapide=True)) == (0, 0, None)
    assert dp.archiver_vieilles(types.SimpleNamespace(rapide=False)) == (0, 3, None)
    assert appels == [90]
    monkeypatch.setattr(app_settings, "retention_jours", lambda: None)
    assert dp.archiver_vieilles(types.SimpleNamespace(rapide=False)) == (0, 0, None)


# --- the window's settings ---


def test_api_retention(reglages):
    from jobhunter.web import api

    a = api.Api.__new__(api.Api)
    assert a.regler_retention(10)["ok"] is False
    assert a.regler_retention(90) == {"ok": True, "retention": 90}
    assert app_settings.retention_jours() == 90
    assert a.regler_retention(0) == {"ok": True, "retention": None}
    assert app_settings.retention_jours() is None


def test_api_sauvegarde_refuse_un_mode_inconnu(reglages):
    from jobhunter.web import api

    a = api.Api.__new__(api.Api)
    assert a.regler_sauvegarde("nimporte")["ok"] is False
    assert a.regler_sauvegarde("maintenant")["ok"] is False  # nothing set yet
