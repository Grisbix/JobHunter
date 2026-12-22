"""The queue's database gives its empty space back (storage.queue.compacter)."""

import pytest

from jobhunter.storage import lock
from jobhunter.storage import queue as Q


def _remplir(n):
    with Q.transaction() as q:
        q[:] = [
            {"entreprise": f"E{i}", "poste": "P", "url": f"u{i}", "description": "texte " * 2000}
            for i in range(n)
        ]


def test_la_place_vide_est_rendue_sans_rien_perdre(file_temporaire, monkeypatch):
    monkeypatch.setattr(Q, "COMPACTER_OCTETS", 1000)
    _remplir(60)
    assert Q.compacter() == 0  # nothing empty: left alone
    with Q.transaction() as q:
        del q[5:]
    avant, contenu = Q.base().stat().st_size, Q.charger()
    rendus = Q.compacter()
    assert rendus > avant / 2 and Q.base().stat().st_size == avant - rendus
    assert Q.charger() == contenu and len(contenu) == 5
    assert not lock.tenu(Q.CHEMIN)


def test_un_peu_de_vide_ne_vaut_pas_la_peine(file_temporaire):
    _remplir(60)
    with Q.transaction() as q:
        del q[5:]
    assert Q.compacter() == 0  # under COMPACTER_OCTETS


def test_pas_pendant_qu_un_autre_ecrit(file_temporaire, monkeypatch):
    _remplir(1)
    monkeypatch.setattr(Q.verrou, "tenu", lambda p: False)
    monkeypatch.setattr(Q.verrou, "prendre_verrou", lambda p, attente: False)
    with pytest.raises(Q.VerrouIndisponible):
        Q.compacter()
