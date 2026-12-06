"""3.90: the reposts step (5.7 min a day) computes the same signals, faster.

Profiled on 23,334 offers: 78 s of fingerprints recomputed for unchanged texts, 27 s of
accent stripping one character at a time. Both outputs were compared with the old code
on the real queue: identical for every offer.
"""

import hashlib

from hypothesis import given, settings
from hypothesis import strategies as st

from jobhunter.programs import reposts as rp
from jobhunter.scoring import knockouts as ko


def _reference(texte: str) -> str:
    """The SimHash as it was written before 3.90: 64 steps per shingle."""
    import re

    t = re.sub(r"<[^>]*>|&[a-z#0-9]+;|https?://\S+", " ", (texte or "").casefold())
    mots = re.sub(r"[^\w]+", " ", t).split()
    if len(" ".join(mots)) < rp.TEXTE_MIN or len(mots) < 3:
        return ""
    poids = [0] * 64
    for i in range(len(mots) - 2):
        h = int.from_bytes(
            hashlib.sha1(" ".join(mots[i : i + 3]).encode(), usedforsecurity=False).digest()[:8],
            "big",
        )
        for b in range(64):
            poids[b] += 1 if (h >> (63 - b)) & 1 else -1
    v = 0
    for b in range(64):
        if poids[b] > 0:
            v |= 1 << (63 - b)
    return f"{v:016x}"


MOTS = st.lists(st.sampled_from("esg csrd analyst paris risk climat data bank h/f é".split()))


@settings(max_examples=200, deadline=None)
@given(MOTS.map(" ".join).map(lambda t: (t + " ") * 12))
def test_empreinte_identique_a_l_ancienne(texte):
    assert rp.empreinte(texte) == _reference(texte)


def test_egalite_des_poids_ne_pose_pas_le_bit():
    # Four shingles where a bit is set twice: weight 0, bit off, as before.
    texte = "a b c d e f " * 60
    assert rp.empreinte(texte) == _reference(texte)


def test_le_cache_sert_et_oublie_les_textes_partis():
    long_ = "analyste esg risque climat banque paris " * 10
    offres = [{"description": long_}, {"description": long_ + " suite"}]
    cache: dict[str, str] = {}
    premieres = rp.empreintes(offres, cache)
    assert premieres == [rp.empreinte(o["description"]) for o in offres]
    assert len(cache) == 2
    # A cached value is used as is: no recomputation.
    k = rp._cle_texte(long_)
    cache[k] = "ffffffffffffffff"
    assert rp.empreintes(offres[:1], cache) == ["ffffffffffffffff"]
    assert list(cache) == [k]  # the other text left the queue: forgotten


def test_sans_cache_rien_ne_change():
    offres = [{"description": "x " * 300}]
    assert rp.empreintes(offres) == [rp.empreinte(offres[0]["description"])]


def test_plat_retire_les_accents_comme_avant():
    import unicodedata

    texte = "Économie, CRÉDIT à Zürich — ñ ç ő ą ﬁ ’permis’ Ⅳ"
    t = unicodedata.normalize("NFKD", texte.replace("’", "'").casefold())
    attendu = "".join(c for c in t if not unicodedata.combining(c))
    assert ko._plat(texte) == attendu


def test_le_cache_des_knockouts_suit_les_reglages():
    o = {"entreprise": "Acme", "poste": "Analyst", "description": "Driving licence required. " * 5}
    cache: dict[str, list[str]] = {}
    assert rp.signaux({}, [o], "2026-12-06", {}, cache_ko=cache) == {
        "Acme|Analyst": "⚠ permis exigé"
    }
    assert len(cache) == 1
    # Another setting: another key, recomputed; the old one is forgotten.
    assert rp.signaux({}, [o], "2026-12-06", {"permis": True}, cache_ko=cache) == {
        "Acme|Analyst": ""
    }
    assert len(cache) == 1 and list(cache.values()) == [[]]
