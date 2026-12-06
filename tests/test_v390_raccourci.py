"""3.90: the Start menu and desktop shortcuts belong to the living installation.

The user, 2026-12-06: « je n'ai plus l'icône JobHunter sur mon bureau ». On 2026-11-15 a
trial of the first start, from a folder in %TEMP% and another checkout, had remade both
shortcuts for itself; the checkout was removed, both icons went blank. assurer() did not
see it: the icon noted in the real data folder was still the right one.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from jobhunter.programs import shortcut


@pytest.fixture
def poste(monkeypatch, tmp_path):
    """A Start menu and a desktop, each with a shortcut, and this installation's folder."""
    menu, bureau, ici = tmp_path / "menu", tmp_path / "bureau", tmp_path / "ici"
    for d in (menu, bureau, ici):
        d.mkdir()
    for d in (menu, bureau):
        (d / "JobHunter.lnk").write_bytes(b"x")
    exe = tmp_path / "pythonw.exe"
    exe.write_bytes(b"")
    temoin = ici / "_raccourci_icone.txt"
    temoin.write_text(str(shortcut.ICONE), encoding="utf-8")
    monkeypatch.setattr(shortcut.sys, "platform", "win32")
    monkeypatch.setattr(shortcut, "dossiers", lambda b: [menu, bureau] if b else [menu])
    monkeypatch.setattr(shortcut, "_temoin", lambda: temoin)
    monkeypatch.setattr(shortcut, "cible", lambda: (exe, "", ici))
    monkeypatch.setattr(shortcut, "_jetable", lambda d: False)
    faits = []
    monkeypatch.setattr(shortcut, "creer", lambda lien, *a: faits.append(lien.parent))
    return {"menu": menu, "bureau": bureau, "ici": ici, "exe": exe, "faits": faits}


def test_un_raccourci_qui_ne_lance_plus_rien_est_refait(poste, monkeypatch, tmp_path):
    mort = (tmp_path / "JobHunter_store" / "pythonw.exe", tmp_path / "jh_sans_profil")
    monkeypatch.setattr(shortcut, "lire", lambda lien: mort)
    shortcut.assurer()
    assert poste["faits"] == [poste["menu"], poste["bureau"]]


def test_le_raccourci_d_une_autre_installation_vivante_est_laisse(poste, monkeypatch, tmp_path):
    autre = tmp_path / "autre"
    autre.mkdir()
    monkeypatch.setattr(shortcut, "lire", lambda lien: (poste["exe"], autre))
    shortcut._temoin().write_text("ancienne icône", encoding="utf-8")
    shortcut.assurer()
    assert poste["faits"] == []


def test_le_sien_en_bon_etat_n_est_pas_refait(poste, monkeypatch):
    monkeypatch.setattr(shortcut, "lire", lambda lien: (poste["exe"], poste["ici"]))
    shortcut.assurer()
    assert poste["faits"] == []


def test_un_dossier_jetable_ne_prend_jamais_les_raccourcis(poste, monkeypatch, tmp_path):
    monkeypatch.setattr(shortcut, "_jetable", lambda d: True)
    monkeypatch.setattr(shortcut, "lire", lambda lien: (tmp_path / "mort.exe", tmp_path))
    shortcut.assurer()
    assert poste["faits"] == []


def test_jetable_reconnait_le_dossier_temporaire(tmp_path, monkeypatch):
    monkeypatch.setattr(shortcut.tempfile, "gettempdir", lambda: str(tmp_path))
    assert shortcut._jetable(tmp_path / "jh_sans_profil_9536")
    assert not shortcut._jetable(Path(os.path.abspath(os.sep)) / "Projets" / "Recherche")


def test_retirer_ne_prend_que_les_siens(poste, monkeypatch, tmp_path):
    autre = tmp_path / "autre"
    autre.mkdir()
    lus = {
        poste["menu"] / "JobHunter.lnk": (poste["exe"], poste["ici"]),
        poste["bureau"] / "JobHunter.lnk": (poste["exe"], autre),
    }
    monkeypatch.setattr(shortcut, "lire", lambda lien: lus[lien])
    partis, gardes = shortcut.retirer()
    assert partis == [poste["menu"] / "JobHunter.lnk"]
    assert gardes == [poste["bureau"] / "JobHunter.lnk"]
    assert (poste["bureau"] / "JobHunter.lnk").is_file()
    assert not shortcut._temoin().exists()


def test_retirer_prend_un_raccourci_mort(poste, monkeypatch, tmp_path):
    monkeypatch.setattr(shortcut, "lire", lambda lien: (tmp_path / "x.exe", tmp_path / "x"))
    assert len(shortcut.retirer()[0]) == 2


def test_retirer_garde_un_raccourci_illisible(poste, monkeypatch):
    monkeypatch.setattr(shortcut, "lire", lambda lien: None)
    assert shortcut.retirer() == (
        [],
        [poste["menu"] / "JobHunter.lnk", poste["bureau"] / "JobHunter.lnk"],
    )
    assert (poste["menu"] / "JobHunter.lnk").is_file()


def test_retirer_survit_a_un_fichier_verrouille(poste, monkeypatch):
    monkeypatch.setattr(shortcut, "lire", lambda lien: (poste["exe"], poste["ici"]))

    def verrou(self, *a, **k):
        raise PermissionError("utilisé")

    monkeypatch.setattr(Path, "unlink", verrou)
    partis, gardes = shortcut.retirer()
    assert partis == [] and len(gardes) == 2


def test_un_raccourci_sans_dossier_n_appartient_a_personne(poste, monkeypatch):
    # WorkingDirectory empty: Path("") would be « . », the current folder — never ours
    assert not shortcut._meme(None, poste["ici"])
    monkeypatch.setattr(shortcut, "lire", lambda lien: (poste["exe"], None))
    shortcut.assurer()
    assert poste["faits"] == []  # another one's, alive


def test_lire_un_raccourci_sans_dossier(monkeypatch, tmp_path):
    sortie = subprocess.CompletedProcess([], 0, stdout="C:\\x\\pythonw.exe\n\n")
    monkeypatch.setattr(shortcut.subprocess, "run", lambda *a, **k: sortie)
    assert shortcut.lire(tmp_path / "x.lnk") == (Path("C:\\x\\pythonw.exe"), None)


def test_la_commande_retirer(poste, monkeypatch, capsys):
    monkeypatch.setattr(shortcut, "lire", lambda lien: (poste["exe"], poste["ici"]))
    assert shortcut.main(["--retirer"]) == 0
    assert "Raccourci retiré" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="WScript.Shell")
def test_lire_un_vrai_raccourci(tmp_path):
    lien = tmp_path / "Jöb.lnk"
    exe = Path(sys.executable)
    try:
        shortcut.creer(lien, exe, "", tmp_path)
    except (OSError, subprocess.SubprocessError) as e:
        pytest.skip(f"PowerShell indisponible : {e}")
    assert shortcut.lire(lien) == (exe, tmp_path)


def test_lire_un_fichier_illisible_rend_none(monkeypatch, tmp_path):
    def echec(*a, **k):
        raise subprocess.CalledProcessError(1, "powershell")

    monkeypatch.setattr(shortcut.subprocess, "run", echec)
    assert shortcut.lire(tmp_path / "x.lnk") is None


def test_les_readme_disent_comment_desinstaller_le_code_source():
    racine = Path(__file__).resolve().parent.parent
    for nom in ("README.md", "README.fr.md"):
        assert "shortcut --retirer" in (racine / nom).read_text(encoding="utf-8")
