"""3.90: the API secrets are encrypted at rest (DPAPI, Windows), read through api_keys.

Before, `francetravail.json` held `client_secret` in clear: any copy of the data folder
(a backup, a ZIP, a cloud sync) carried it. The secret fields are now stored as
« dpapi:<base64> » for the Windows account; a file in clear is encrypted the first time
a source reads it; a key encrypted elsewhere says « à ressaisir » instead of failing.
"""

import base64
import json
import sys

import pytest

from jobhunter import api_keys

windows = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI")


@pytest.fixture
def faux_dpapi(monkeypatch):
    """A reversible stand-in for DPAPI, so the logic runs on every system."""
    monkeypatch.setattr(api_keys, "_chiffrable", lambda: True)

    def dpapi(donnees, chiffrer):
        if chiffrer:
            return b"X" + donnees[::-1]
        if not donnees.startswith(b"X"):
            raise OSError(13, "DPAPI")
        return donnees[1:][::-1]

    monkeypatch.setattr(api_keys, "_dpapi", dpapi)


def _ecrire(chemin, d):
    chemin.write_text(json.dumps(d), encoding="utf-8")


def test_enregistrer_chiffre_le_secret_seulement(tmp_path, faux_dpapi):
    api_keys.enregistrer(tmp_path, "francetravail", {"client_id": "id", "client_secret": "s3"})
    brut = json.loads((tmp_path / "francetravail.json").read_text(encoding="utf-8"))
    assert brut["client_id"] == "id"
    assert brut["client_secret"].startswith(api_keys.PREFIXE) and "s3" not in brut["client_secret"]
    assert api_keys.lire(tmp_path / "francetravail.json")["client_secret"] == "s3"
    assert api_keys.presente(tmp_path, "francetravail")


def test_un_champ_vide_garde_le_secret_chiffre(tmp_path, faux_dpapi):
    api_keys.enregistrer(tmp_path, "francetravail", {"client_id": "id", "client_secret": "s3"})
    api_keys.enregistrer(tmp_path, "francetravail", {"client_id": "id2", "client_secret": ""})
    d = api_keys.lire(tmp_path / "francetravail.json")
    assert d == {"client_id": "id2", "client_secret": "s3"}  # not encrypted twice


def test_un_fichier_en_clair_est_chiffre_a_la_lecture(tmp_path, faux_dpapi):
    f = tmp_path / "adzuna.json"
    _ecrire(f, {"app_id": "a", "app_key": "k", "pays": ["fr"]})
    assert api_keys.lire(f) == {"app_id": "a", "app_key": "k", "pays": ["fr"]}
    brut = json.loads(f.read_text(encoding="utf-8"))
    assert brut["app_key"].startswith(api_keys.PREFIXE) and brut["pays"] == ["fr"]
    assert brut["app_id"] == "a"
    assert api_keys.lire(f)["app_key"] == "k"


def test_une_cle_d_un_autre_poste_est_a_ressaisir(tmp_path, faux_dpapi):
    f = tmp_path / "jooble.json"
    _ecrire(f, {"key": api_keys.PREFIXE + base64.b64encode(b"etranger").decode()})
    with pytest.raises(api_keys.Illisible):
        api_keys.lire(f)
    assert not api_keys.presente(tmp_path, "jooble")
    # entering it again replaces it
    api_keys.enregistrer(tmp_path, "jooble", {"key": "neuve"})
    assert api_keys.lire(f)["key"] == "neuve"


def test_hors_windows_rien_n_est_chiffre(tmp_path, monkeypatch):
    monkeypatch.setattr(api_keys, "_chiffrable", lambda: False)
    api_keys.enregistrer(tmp_path, "jooble", {"key": "k"})
    assert json.loads((tmp_path / "jooble.json").read_text(encoding="utf-8")) == {"key": "k"}
    with pytest.raises(api_keys.Illisible):
        api_keys.devoiler(api_keys.PREFIXE + "AAAA")


def test_un_echec_de_chiffrement_a_la_lecture_rend_quand_meme_la_cle(tmp_path, monkeypatch):
    monkeypatch.setattr(api_keys, "_chiffrable", lambda: True)

    def panne(donnees, chiffrer):
        raise OSError(5, "DPAPI")

    monkeypatch.setattr(api_keys, "_dpapi", panne)
    f = tmp_path / "jooble.json"
    _ecrire(f, {"key": "k"})
    assert api_keys.lire(f) == {"key": "k"}
    assert json.loads(f.read_text(encoding="utf-8")) == {"key": "k"}  # left as it was


def test_les_sources_lisent_par_api_keys(tmp_path, faux_dpapi, monkeypatch):
    from jobhunter import root
    from jobhunter.sources import aggregators, connexion

    api_keys.enregistrer(tmp_path, "adzuna", {"app_id": "a", "app_key": "k"})
    assert aggregators._cle(tmp_path / "adzuna.json", "app_id", "app_key") == ("a", "k")
    monkeypatch.setattr(root, "dossier_cles", lambda: tmp_path)
    assert connexion._cle("adzuna", "app_id", "app_key") == ("a", "k")
    _ecrire(tmp_path / "jooble.json", {"key": api_keys.PREFIXE + "QUJD"})
    assert aggregators._cle(tmp_path / "jooble.json", "key") is None
    assert connexion._cle("jooble", "key") is None


def test_france_travail_lit_le_secret_dechiffre(tmp_path, faux_dpapi, monkeypatch):
    from types import SimpleNamespace

    from jobhunter.sources import common
    from jobhunter.sources import francetravail as ft

    api_keys.enregistrer(tmp_path, "francetravail", {"client_id": "id", "client_secret": "s3"})
    monkeypatch.setattr(ft, "FT_CFG", tmp_path / "francetravail.json")
    vu = {}

    def poste(_httpx, url, **kw):
        vu.update(kw["data"])
        return SimpleNamespace(status_code=200, json=lambda: {"access_token": "jeton"})

    monkeypatch.setattr(common, "_post_borne", poste)
    assert ft._ft_token() == "jeton"
    assert vu["client_secret"] == "s3"


def test_aucun_lecteur_ne_lit_les_cles_en_direct():
    from pathlib import Path

    src = Path(api_keys.__file__).resolve().parent
    for f in ("sources/francetravail.py", "sources/aggregators.py", "sources/connexion.py"):
        texte = (src / f).read_text(encoding="utf-8")
        assert "api_keys.lire" in texte or "api_keys.champs" in texte, f


@windows
def test_le_vrai_dpapi_aller_retour():
    chiffre = api_keys.proteger("secret-é")
    assert chiffre.startswith(api_keys.PREFIXE) and "secret" not in chiffre
    assert api_keys.devoiler(chiffre) == "secret-é"
    assert api_keys.proteger(chiffre) == chiffre  # never twice


@windows
def test_le_vrai_dpapi_refuse_une_autre_entropie():
    brut = base64.b64decode(api_keys.proteger("x")[len(api_keys.PREFIXE) :])
    altere = api_keys.PREFIXE + base64.b64encode(brut[:-4] + b"abcd").decode()
    with pytest.raises(api_keys.Illisible):
        api_keys.devoiler(altere)
