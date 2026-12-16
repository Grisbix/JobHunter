"""Availability audit (audit_dispo), without network.

A rate limit is waited for and resumed, a refusal of entry stops; APEC and WTJ
find the offer again through their own source; a tracked offer is never removed;
choice and order of the targets; self-stop on duration;
weekly check in the pipeline; the day's backup is never overwritten.
Converted from Scripts/test_availability_audit.py, which replaced httpx.Client and
time.sleep for the whole process.
"""

import datetime
import json

import httpx
import pytest

from jobhunter import sources as job_sources
from jobhunter.programs import availability_audit as a
from jobhunter.programs import daily_pipeline as pq
from jobhunter.programs import linkedin_desc as ld

JOUR = "2026-10-02"


@pytest.fixture(autouse=True)
def etat_isole(tmp_path, monkeypatch):
    """The state on disk goes to tmp_path: run in a real data folder,
    the par_la_source tests overwrote its _audit_dispo.json (2026-10-18)."""
    monkeypatch.setattr(a, "ETAT", tmp_path / "_audit_dispo.json")
    a.ARRET.clear()
    yield
    a.ARRET.clear()
    a._arret._etat["cooperatif"] = False


class R:
    def __init__(self, code, txt=""):
        self.status_code, self.text, self.headers = code, txt, {}


OUVERTE = R(200, "x" * 500)
FERMEE = R(200, "closed-job" + "x" * 500)


def offre(i, url=None, poste="P", **k):
    o = {
        "entreprise": f"E{i}",
        "poste": poste,
        "url": url or f"https://www.linkedin.com/jobs/view/12345{i}0",
    }
    o.update(k)
    return o


@pytest.fixture
def pauses(monkeypatch):
    p = []
    monkeypatch.setattr(a.time, "sleep", p.append)
    monkeypatch.setattr(a, "_dormir", p.append)
    monkeypatch.setattr(a, "sauver_etat", lambda e: None)
    return p


@pytest.fixture
def scenario(monkeypatch):
    """audit_dispo's httpx client returns the given responses, in order."""

    def jouer(reponses):
        it = iter(reponses)

        class Client:
            def __init__(self, **k):
                pass

            def get(self, url):
                return next(it)

        monkeypatch.setattr(httpx, "Client", Client)

    return jouer


# ── limite de debit : attendre, reprendre ; refus : s'arreter ──────────────────
@pytest.fixture
def trois_429(pauses, scenario):
    etat = {}
    scenario([OUVERTE, R(429), R(429), R(429), OUVERTE, FERMEE])
    fini = a.verifier([offre(i) for i in range(3)], etat, 4, JOUR)
    return fini, etat, pauses


def test_429_reprend_et_finit(trois_429):
    assert trois_429[0]


def test_429_pause_longue_de_15_min(trois_429):
    assert 900 in trois_429[2]


def test_429_aucune_offre_perdue(trois_429):
    assert [v[0] for v in trois_429[1].values()] == ["OK", "OK", "FERMEE"]


@pytest.fixture
def sans_fin(pauses, scenario):
    scenario([OUVERTE] + [R(429)] * 50)
    return a.verifier([offre(i) for i in range(3)], {}, 2, JOUR), pauses


def test_429_sans_fin_rend_la_main(sans_fin):
    assert not sans_fin[0]


def test_429_sans_fin_pauses_15_puis_30_min(sans_fin):
    assert [s for s in sans_fin[1] if s > 30] == [900, 1800]


@pytest.fixture
def refus(pauses, scenario):
    scenario([R(403)] * 5)
    return a.verifier([offre(i) for i in range(3)], {}, 4, JOUR), pauses


def test_403_arret_immediat(refus):
    assert not refus[0]


def test_403_aucune_pause(refus):
    assert not [s for s in refus[1] if s > 1]


# ── APEC: find the offer again through the search that found it ──────────────────
def apec(num, poste="Analyste ESG"):
    url = f"https://www.apec.fr/candidat/recherche-emploi.html/emploi/detail-offre/{num}"
    return offre(num, url=url, poste=poste)


def file_et_etat(offres):
    return offres, {a.queue_io.oid(o): [None, "HTTP 403", o["url"], JOUR] for o in offres}


@pytest.fixture
def apec_statuts(monkeypatch):
    reponses = {
        "Poste vivant": ([{"numeroOffre": "999W"}, {"numeroOffre": "111W"}], 2),
        "Poste ferme": ([{"numeroOffre": "999W"}], 1),
        "Analyste": ([{"numeroOffre": f"{i}X"} for i in range(50)], 400),
    }
    monkeypatch.setattr(job_sources, "_apec_page", lambda mot, debut: reponses[mot])
    monkeypatch.setattr(job_sources, "APEC_PAUSE", 0)
    q, etat = file_et_etat(
        [apec("111W", "Poste vivant"), apec("222W", "Poste ferme"), apec("333W", "Analyste")]
    )
    a.par_la_source(q, etat, JOUR, "2026-09-25")
    return {o["poste"]: etat[a.queue_io.oid(o)][0] for o in q}


def test_apec_revue_dans_la_recherche(apec_statuts):
    assert apec_statuts["Poste vivant"] == "OK"


def test_apec_absente_d_une_recherche_complete(apec_statuts):
    assert apec_statuts["Poste ferme"] == "FERMEE_SOURCE"


def test_apec_absente_d_une_recherche_tronquee_indecis(apec_statuts):
    assert apec_statuts["Analyste"] is None


@pytest.fixture
def apec_refus(monkeypatch):
    appels = []

    def refus(mot, debut):
        appels.append(mot)
        return None, 0

    monkeypatch.setattr(job_sources, "_apec_page", refus)
    monkeypatch.setattr(job_sources, "APEC_PAUSE", 0)
    q, etat = file_et_etat([apec(f"{i}0W", f"T{i}") for i in range(6)])
    a.par_la_source(q, etat, JOUR, "2026-09-25")
    return appels, etat


def test_apec_403_arret_au_3e_refus(apec_refus):
    assert len(apec_refus[0]) == job_sources.APEC_ABANDON


def test_apec_403_rien_tranche(apec_refus):
    assert all(v[0] is None for v in apec_refus[1].values())


# ── WTJ: the sitemap lists what is online ─────────────────────────────────
U = "https://www.welcometothejungle.com/fr/companies/x/jobs/"


@pytest.fixture
def wtj(monkeypatch):
    sitemap = {(U + "en-ligne").lower()} | {f"u{i}" for i in range(20000)}
    monkeypatch.setattr(a, "_wtj_urls", lambda: sitemap)
    q, etat = file_et_etat([offre(1, url=U + "en-ligne"), offre(2, url=U + "retiree")])
    a.par_la_source(q, etat, JOUR, "2026-09-25")
    return [etat[a.queue_io.oid(o)][0] for o in q]


def test_wtj_au_sitemap_ok(wtj):
    assert wtj[0] == "OK"


def test_wtj_absente_du_sitemap_retiree(wtj):
    assert wtj[1] == "FERMEE_SOURCE"


def test_wtj_sitemap_illisible_rien_tranche(monkeypatch):
    monkeypatch.setattr(a, "_wtj_urls", lambda: None)
    q, etat = file_et_etat([offre(1, url=U + "x")])
    a.par_la_source(q, etat, JOUR, "2026-09-25")
    assert etat[a.queue_io.oid(q[0])][0] is None


# ── no longer served by its source (Glassdoor, Indeed) ──────────────────────────────
GD = "https://www.glassdoor.fr/job-listing/x"
VIEILLE = offre(1, url=GD, vu_le="2026-08-20", source="glassdoor 2026-08-20")
REVUE = offre(2, url=GD + "2", vu_le="2026-10-01", source="glassdoor 2026-08-20")
CANAL_MORT = offre(3, url="https://fr.indeed.com/viewjob?jk=1", source="Indeed 2026-08-01")
ABSENTE = ("2026-09-02", {"glassdoor.fr": True})


@pytest.fixture
def etat_source():
    return {
        a.queue_io.oid(o): [None, "HTTP 403", o["url"], JOUR] for o in (VIEILLE, REVUE, CANAL_MORT)
    }


def test_plus_vue_depuis_30_j_retiree(etat_source):
    assert a.motif(VIEILLE, etat_source, {}, "", ABSENTE) == "plus servie par sa source"


def test_revue_recemment_gardee(etat_source):
    assert a.motif(REVUE, etat_source, {}, "", ABSENTE) is None


def test_canal_en_panne_rien_conclu(etat_source):
    assert a.motif(CANAL_MORT, etat_source, {}, "", ABSENTE) is None


def test_offre_suivie_jamais_retiree(etat_source):
    assert a.motif(VIEILLE, etat_source, {a.queue_io.oid(VIEILLE): {}}, "", ABSENTE) is None


def test_fermee_source_motif_dedie(etat_source):
    etat_source[a.queue_io.oid(VIEILLE)][0] = "FERMEE_SOURCE"
    assert a.motif(VIEILLE, etat_source, {}, "", None).startswith("retiree par sa source")


# ── choice of targets: reviewed = open, pace by age, order ──────────────
L = "https://www.linkedin.com/jobs/view/"


@pytest.fixture
def cibles():
    j = datetime.date(2026, 10, 2)
    revue = offre(1, url=L + "1000001", vu_le="2026-10-01", fit=10)
    jeune = offre(2, url=L + "1000002", source="linkedin 2026-09-28", fit=9)
    vieille = offre(3, url=L + "1000003", source="linkedin 2026-08-20", fit=9)
    basse = offre(4, url=L + "1000004", source="linkedin 2026-08-01", fit=3)
    haute = offre(5, url=L + "1000005", source="linkedin 2026-09-30", fit=10)
    q = [revue, jeune, vieille, basse, haute]
    etat = {  # seen 6 days ago
        a.queue_io.oid(jeune): ["OK", "ouverte", jeune["url"], "2026-09-26"],
        a.queue_io.oid(vieille): ["OK", "ouverte", vieille["url"], "2026-09-26"],
    }
    choisies = [o["entreprise"] for o in a.choisir_cibles(q, etat, {}, j)]
    frais = [o["entreprise"] for o in a.choisir_cibles(q, dict(etat), {}, j, frais=3)]
    return choisies, etat, revue, frais


def test_revue_par_la_collecte_pas_de_requete(cibles):
    assert "E1" not in cibles[0]


def test_revue_par_la_collecte_marquee_ok(cibles):
    assert cibles[1][a.queue_io.oid(cibles[2])][0] == "OK"


def test_offre_jeune_pas_encore(cibles):
    assert "E2" not in cibles[0]  # seen 6 d ago, pace 10 d


def test_offre_vieille_a_refaire(cibles):
    assert "E3" in cibles[0]  # seen 6 d ago, pace 5 d


def test_meilleur_fit_d_abord(cibles):
    assert cibles[0][0] == "E5"


def test_fit_faible_en_dernier(cibles):
    assert cibles[0][-1] == "E4"


def test_frais_fixe_l_emporte_sur_l_age(cibles):
    assert "E2" in cibles[3]


def test_fit_faible_revue_tous_les_20_jours():
    """3.81: under the triage's reach, checked every 20 days instead of 5."""
    j = datetime.date(2026, 10, 2)
    basse = offre(1, url=L + "1000011", source="linkedin 2026-08-01", fit=3)
    moyenne = offre(2, url=L + "1000012", source="linkedin 2026-08-01", fit=6)
    vu = lambda o, d: [a.queue_io.oid(o), ["OK", "ouverte", o["url"], d]]  # noqa: E731
    il_y_a_10 = dict([vu(basse, "2026-09-22"), vu(moyenne, "2026-09-22")])
    assert [o["entreprise"] for o in a.choisir_cibles([basse, moyenne], il_y_a_10, {}, j)] == ["E2"]
    il_y_a_25 = dict([vu(basse, "2026-09-07")])
    assert [o["entreprise"] for o in a.choisir_cibles([basse], il_y_a_25, {}, j)] == ["E1"]


def test_429_isole_ralentit_le_rythme_puis_il_revient(pauses, scenario):
    """3.81: after an isolated 429 the pause between requests doubles, then shrinks."""
    scenario([OUVERTE, R(429)] + [OUVERTE] * 11)
    assert a.verifier([offre(i) for i in range(12)], {}, 4, JOUR)
    assert pauses[:3] == [a.PAS_MIN, 30, 2 * a.PAS_MIN]
    assert pauses[-1] < 2 * a.PAS_MIN  # ten answers later: faster again


# ── linkedin_desc reports a closed posting in passing ──────────────────────────
@pytest.fixture
def fiche_fermee():
    class Rep:
        status_code, text = 200, "<div>No longer accepting applications</div>" + "x" * 500

    class Client:
        def get(self, *x, **k):
            return Rep()

    ld.FERMEES.clear()
    yield ld.description("42", Client())
    ld.FERMEES.clear()


def test_fiche_fermee_pas_de_description(fiche_fermee):
    assert fiche_fermee == ""


def test_fiche_fermee_reperee(fiche_fermee):
    assert "42" in ld.FERMEES


def test_description_lue_compte_comme_verifiee(file_temporaire):
    """3.81: the description step read the page: availability_audit skips it today."""
    from jobhunter.storage import queue as queue_io

    o = offre(1, url=L + "2000001")
    queue_io.modifier(lambda q: q.append(dict(o)))
    ld._ecrire({"2000001": "Une description " * 20}, queue_io)
    etat = a.charger_etat()
    assert etat[queue_io.oid(o)][:2] == ["OK", "description lue"]
    jour = datetime.date.today()
    assert a.choisir_cibles(queue_io.charger(), etat, {}, jour) == []


# ── the day's backup is never overwritten ─────────────────────────────────
def test_premiere_sauvegarde_du_jour_gagne(tmp_path, monkeypatch, file_temporaire):
    from jobhunter.storage import queue as queue_io

    monkeypatch.setattr(pq, "SCRIPTS", tmp_path)
    queue_io.modifier(lambda q: q.append({"entreprise": "matin"}))
    copie = pq.sauvegarder()
    queue_io.modifier(lambda q: q[0].update(entreprise="soir"))
    pq.sauvegarder()
    from jobhunter.storage import backups

    # gzip since 3.61, exported as JSON from the database since 3.77
    lu = json.loads(backups.lire_texte(copie / "apply_queue.json.gz"))
    assert lu == [{"entreprise": "matin"}]


# ── duration: stop by itself, to get to the deletion ────────────
def test_duree_ecoulee_arret_avant_tout_controle(pauses, scenario):
    scenario([OUVERTE] * 3)
    etat = {}
    fini = a.verifier([offre(i) for i in range(3)], etat, 4, JOUR, fin=0)
    assert not fini and etat == {}


def test_duree_pas_de_pause_qui_la_depasserait(pauses, scenario):
    scenario([OUVERTE] + [R(429)] * 5)
    fin = a.time.monotonic() + 600  # 10 min left, the pause would take 15
    assert not a.verifier([offre(i) for i in range(3)], {}, 4, JOUR, fin=fin)
    assert not [s for s in pauses if s > 30]


def test_duree_large_rien_ne_change(trois_429):
    assert trois_429[0]


@pytest.mark.parametrize(
    "jour, options, attendu",
    [
        (6, [], True),
        (2, [], False),
        (2, ["--dispo"], True),
        (2, ["--dispo-jour", "2"], True),
        (6, ["--sans-dispo"], False),
        (6, ["--sans-dispo", "--dispo"], False),
    ],
)
def test_pipeline_dispo_une_fois_par_semaine(jour, options, attendu):
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--sans-dispo", action="store_true")
    ap.add_argument("--dispo", action="store_true")
    ap.add_argument("--dispo-jour", type=int, default=6)
    ap.add_argument("--rapide", action="store_true")
    assert pq.dispo_aujourd_hui(ap.parse_args(options), jour) is attendu


# ── closure banners, in every language of the offers ─────────────────────────


@pytest.mark.parametrize(
    "page",
    [
        "Cette offre n’est plus disponible.",  # WTTJ, typographic apostrophe
        "Désolé, cette annonce a expiré.",
        "Le poste a été pourvu.",
        "This position has been filled.",
        "This role is closed.",
        "Diese Stelle ist bereits besetzt.",
        "Die Stellenanzeige ist leider nicht mehr verfügbar.",
        "Deze vacature is niet meer beschikbaar.",
        "Lo sentimos, esta oferta ya no está disponible.",
        "Questa offerta non è più disponibile.",
        "Esta vaga não está mais disponível.",
    ],
)
def test_page_fermee_toutes_langues(page):
    assert a.texte_ferme(f"<html><h1>Analyst</h1><p>{page}</p></html>")


@pytest.mark.parametrize(
    "page",
    [
        "This role is closed-loop control of the platform.",
        "Apply now: applications are reviewed on a rolling basis.",
        "Die Stelle ist ab sofort zu besetzen.",
        "Once the application form has been filled out, submit it.",
    ],
)
def test_page_ouverte_pas_fermee(page):
    assert a.texte_ferme(page) is None


# ── Workday: shared rhythm, a budget per pass, never its page ────────────────
WD = "https://acme.wd3.myworkdayjobs.com/fr-FR/Careers/job/Paris/Analyst_R{}"


def test_workday_borne_par_passe():
    cibles = [offre(i, url=WD.format(i)) for i in range(5)] + [offre(9, url="https://x.fr/o/9")]
    garde, reportees = a.borner_workday(cibles, n=2)
    assert [o["url"] for o in garde] == [WD.format(0), WD.format(1), "https://x.fr/o/9"]
    assert reportees == 3


def test_workday_reportees_sans_etat(pauses, monkeypatch):
    """The offers over the budget are not marked: they stay due for the next pass."""
    vrai = a.borner_workday
    monkeypatch.setattr(a, "borner_workday", lambda c: vrai(c, n=1))
    monkeypatch.setattr(a, "controle_autre", lambda url: ("OK", "200"))
    etat = {}
    a.verifier([offre(i, url=WD.format(i)) for i in range(3)], etat, 4, JOUR)
    assert len(etat) == 1


def test_workday_api_muette_pas_de_page(monkeypatch):
    """Workday's page is the same shell open or closed, behind the same limit:
    when its API proves nothing, the page is not read."""
    from jobhunter import ats_liveness

    pages = []
    monkeypatch.setattr(ats_liveness, "controle", lambda url, get: None)
    monkeypatch.setattr(job_sources, "_get_borne", lambda *a_, **k: pages.append(1) or R(200))
    st, note = a.controle_autre(WD.format(1))
    assert st is None and "workday" in note and not pages


def test_autre_site_lit_toujours_sa_page(monkeypatch):
    from jobhunter import ats_liveness

    monkeypatch.setattr(ats_liveness, "controle", lambda url, get: None)
    monkeypatch.setattr(job_sources, "_get_borne", lambda *a_, **k: R(404))
    assert a.controle_autre("https://x.fr/offre/1") == ("FERMEE", "HTTP 404")


def test_duree_compte_aussi_pour_les_autres_sites(pauses, monkeypatch):
    """With the shared Workday rhythm, the other sites alone could outlast the step."""
    appels = []
    monkeypatch.setattr(a, "controle_autre", lambda url: appels.append(url) or ("OK", "200"))
    etat = {}
    fini = a.verifier([offre(i, url=f"https://x.fr/o/{i}") for i in range(3)], etat, 4, JOUR, fin=0)
    assert not fini and etat == {} and not appels


def test_etat_oublie_les_vieilles_offres_sorties():
    etat = {
        "dans|file": ["OK", "", "u", "2026-01-01"],
        "sortie|vieille": ["FERMEE", "", "u", "2026-08-01"],
        "sortie|recente": ["FERMEE", "", "u", "2026-09-20"],
    }
    assert a.purger_etat(etat, {"dans|file"}, JOUR) == 1
    assert set(etat) == {"dans|file", "sortie|recente"}


# ── Workday: its own thread, waits and resumes, never stamps a non-answer ─────
@pytest.fixture
def rythme_neuf():
    from jobhunter.sources import workday as wd

    wd.RYTHME.reinitialiser()
    yield wd.RYTHME
    wd.RYTHME.reinitialiser()


def test_workday_sans_reponse_pas_marquee(pauses, monkeypatch, rythme_neuf):
    """A 429 (API silent) leaves the offer without a stamp: it stays due."""
    monkeypatch.setattr(a, "controle_autre", lambda url: (None, a.WORKDAY_MUETTE))
    etat = {"E0|P": [None, "HTTP 429", WD.format(0), "2026-09-01"]}
    c = a.verifier_workday([offre(0, url=WD.format(0))], etat, 0, JOUR)
    assert c["sans reponse"] == 1
    assert etat["E0|P"][3] == "2026-09-01"  # the old entry is untouched


def test_workday_ferme_attend_puis_reprend(pauses, monkeypatch, rythme_neuf):
    """Workday closed by 429s in a row: a 15 min pause, opened again, same offer."""
    rythme_neuf.ferme = True
    vus = []

    def controle(url):
        vus.append(url)
        return ("OK", "ouverte (API Workday)")

    monkeypatch.setattr(a, "controle_autre", controle)
    etat = {}
    c = a.verifier_workday([offre(i, url=WD.format(i)) for i in range(2)], etat, 1, JOUR)
    assert 15 * 60 in pauses and not rythme_neuf.ferme
    assert c["OK"] == 2 and len(etat) == 2 and vus[0] == WD.format(0)


def test_workday_ferme_sans_pause_permise_reporte(pauses, monkeypatch, rythme_neuf):
    rythme_neuf.ferme = True
    monkeypatch.setattr(a, "controle_autre", lambda url: pytest.fail("no request"))
    etat = {}
    c = a.verifier_workday([offre(i, url=WD.format(i)) for i in range(3)], etat, 0, JOUR)
    assert c["reportee"] == 3 and etat == {} and not pauses


def test_workday_pause_qui_depasserait_la_duree_pas_lancee(pauses, monkeypatch, rythme_neuf):
    rythme_neuf.ferme = True
    monkeypatch.setattr(a, "controle_autre", lambda url: pytest.fail("no request"))
    fin = a.time.monotonic() + 60  # one minute left, a pause is 15
    c = a.verifier_workday([offre(0, url=WD.format(0))], {}, 4, JOUR, fin)
    assert c["reportee"] == 1 and not pauses


def test_workday_429_isole_redemande_une_fois(pauses, monkeypatch, rythme_neuf):
    reponses = iter([(None, a.WORKDAY_MUETTE), ("FERMEE", "API Workday 404")])
    monkeypatch.setattr(a, "controle_autre", lambda url: next(reponses))
    etat = {}
    a.verifier_workday([offre(0, url=WD.format(0))], etat, 0, JOUR)
    assert etat["E0|P"][0] == "FERMEE"


def test_workday_avec_duree_pas_de_plafond_et_en_parallele(pauses, monkeypatch, scenario):
    """With --duree the duration bounds Workday, not WORKDAY_PAR_PASSE; LinkedIn runs too."""
    monkeypatch.setattr(a, "WORKDAY_PAR_PASSE", 1)
    monkeypatch.setattr(
        a, "controle_autre", lambda url: ("OK", "ouverte (API Workday)") if "workday" in url else 1
    )
    scenario([OUVERTE])
    cibles = [offre(i, url=WD.format(i)) for i in range(3)] + [offre(7)]
    etat = {}
    fini = a.verifier(cibles, etat, 4, JOUR, fin=a.time.monotonic() + 3600)
    assert fini and len(etat) == 4


def test_workday_sans_reponse_rend_la_passe_incomplete(pauses, monkeypatch, scenario, rythme_neuf):
    rythme_neuf.ferme = True
    monkeypatch.setattr(a, "controle_autre", lambda url: pytest.fail("no request"))
    scenario([])
    assert not a.verifier([offre(0, url=WD.format(0))], {}, 0, JOUR)


def test_workday_revu_tous_les_14_jours():
    j = datetime.date(2026, 10, 2)
    o = offre(1, url=WD.format(1), source="workday:acme 2026-08-01", fit=7)
    vu = lambda d: {a.queue_io.oid(o): ["OK", "ouverte", o["url"], d]}  # noqa: E731
    assert a.choisir_cibles([o], vu("2026-09-22"), {}, j) == []  # 10 days: not yet
    assert a.choisir_cibles([o], vu("2026-09-15"), {}, j) == [o]  # 17 days: due


def test_jamais_tranchee_avant_la_revue_d_une_tranchee():
    j = datetime.date(2026, 10, 2)
    ok = offre(1, url=WD.format(1), source="workday:acme 2026-08-01", fit=6)
    inv = offre(2, url=WD.format(2), source="workday:acme 2026-09-01", fit=6)
    etat = {
        a.queue_io.oid(ok): ["OK", "ouverte", ok["url"], "2026-09-01"],
        a.queue_io.oid(inv): [None, "HTTP 429", inv["url"], "2026-09-01"],
    }
    assert [o["entreprise"] for o in a.choisir_cibles([ok, inv], etat, {}, j)] == ["E2", "E1"]


# ── refused by its site and old: removed; a 429 is never a refusal ───────────
@pytest.mark.parametrize(
    "note, collecte, suivi, attendu",
    [
        ("HTTP 403", "2026-07-01", {}, "refusee par son site et ancienne"),
        ("captcha", "2026-07-01", {}, "refusee par son site et ancienne"),
        ("HTTP 403", "2026-09-20", {}, None),  # recent: kept
        ("HTTP 429", "2026-07-01", {}, None),  # a rate limit waits
        ("HTTP 403", "2026-07-01", {"E1|P": {}}, None),  # applied to: never
    ],
)
def test_refusee_et_ancienne(note, collecte, suivi, attendu):
    o = offre(1, url="https://www.apec.fr/x/1", source=f"apec {collecte}")
    etat = {"E1|P": [None, note, o["url"], "2026-09-30"]}
    assert a.motif(o, etat, suivi, "", None, "2026-08-03") == attendu


def test_refus_age_zero_ne_retire_rien():
    o = offre(1, url="https://www.apec.fr/x/1", source="apec 2026-01-01")
    assert a.motif(o, {"E1|P": [None, "HTTP 403", o["url"], JOUR]}, {}, "", None, "") is None


def test_rythme_rouvrir_garde_l_intervalle_ralenti(rythme_neuf):
    rythme_neuf.intervalle, rythme_neuf.ferme, rythme_neuf.refus_de_suite = 16.0, True, 3
    rythme_neuf.rouvrir()
    assert not rythme_neuf.ferme and rythme_neuf.refus_de_suite == 0
    assert rythme_neuf.intervalle == 16.0


def test_workday_429_d_hier_de_nouveau_due():
    """An old "HTTP 429" entry settled nothing: due again at once, not in 14 days."""
    j = datetime.date(2026, 10, 2)
    o = offre(1, url=WD.format(1), source="workday:acme 2026-09-01", fit=7)
    etat = {a.queue_io.oid(o): [None, "HTTP 429", o["url"], "2026-10-01"]}
    assert a.choisir_cibles([o], etat, {}, j) == [o]


# ── a low fit is not checked when a retention will archive it (12/12/2026) ────────
def test_fit_faible_non_controle_si_retention():
    j = datetime.date(2026, 10, 2)
    basse = offre(1, url=L + "1000021", source="linkedin 2026-08-01", fit=3)
    avec_cv = offre(2, url=L + "1000022", source="linkedin 2026-08-01", fit=3, cv="CV.pdf")
    haute = offre(3, url=L + "1000023", source="linkedin 2026-08-01", fit=9)
    q = [basse, avec_cv, haute]
    choisies = [o["entreprise"] for o in a.choisir_cibles(q, {}, {}, j, sans_faibles=True)]
    assert choisies == ["E3", "E2"]  # a low fit with a CV is still checked
    sans_retention = [o["entreprise"] for o in a.choisir_cibles(q, {}, {}, j)]
    assert "E1" in sans_retention  # no retention: it would stay forever, so checked


# ── the daily LinkedIn batch ──────────────────────────────────────────────────────
@pytest.fixture
def lot(monkeypatch):
    q = [offre(i, url=L + f"10000{i}0", fit=10 - i) for i in range(1, 6)]
    q.append(
        offre(9, url="https://acme.wd3.myworkdayjobs.com/fr-FR/Careers/job/Paris/Analyst_R1", fit=8)
    )
    q.append(offre(8, url="https://jobs.example.com/offre/1", fit=8))
    vues = []

    def faux_verifier(cibles, *_x, **_k):
        vues.append([o["entreprise"] for o in cibles])
        return True

    monkeypatch.setattr(a, "verifier", faux_verifier)
    monkeypatch.setattr(a.queue_io, "charger", lambda **k: q)
    monkeypatch.setattr(a.suivi_io, "charger", lambda: {})
    monkeypatch.setattr(a, "par_la_source", lambda *x: None)
    return vues


def test_workday_seul_plus_lot_linkedin(lot):
    assert a.main(["--workday-seul", "--linkedin", "2"]) == 0
    assert lot[0] == ["E9", "E1", "E2"]  # Workday, then the two best LinkedIn


def test_workday_seul_sans_lot_pas_de_linkedin(lot):
    a.main(["--workday-seul"])
    assert lot[0] == ["E9"]


def test_lot_linkedin_seul_garde_les_autres_sites(lot):
    a.main(["--linkedin", "1"])
    assert sorted(lot[0]) == ["E1", "E8", "E9"]


def test_pipeline_lot_linkedin_tous_les_jours():
    assert pq.DISPO_LINKEDIN_LOT > 0


# ── right before the documents ────────────────────────────────────────────────────
class FauxClient:
    def __init__(self, reponses):
        self.reponses, self.urls = reponses, []

    def get(self, url):
        self.urls.append(url)
        return self.reponses.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *x):
        return False


@pytest.fixture
def avant_docs(monkeypatch):
    def poser(reponses):
        c = FauxClient(list(reponses))
        monkeypatch.setattr(httpx, "Client", lambda **k: c)
        return c

    monkeypatch.setattr(a, "controle_autre", lambda url: ("OK", "200"))
    return poser


def test_avant_docs_fermee_remplacee_par_la_suivante(avant_docs):
    c = avant_docs([R(404), OUVERTE, OUVERTE])
    q = [offre(i, url=L + f"20000{i}0") for i in range(1, 5)]
    gardees, fermees = a.garder_ouvertes(q, 2, JOUR, pause=0)
    assert [o["entreprise"] for o in gardees] == ["E2", "E3"]
    assert [o["entreprise"] for o in fermees] == ["E1"]
    assert len(c.urls) == 3  # E4 never asked
    assert a.charger_etat()[a.queue_io.oid(q[0])][0] == "FERMEE"


def test_avant_docs_controle_recent_pas_redemande(avant_docs):
    c = avant_docs([])
    o = offre(1, url=L + "3000010")
    a.sauver_etat({a.queue_io.oid(o): ["FERMEE", "guest 404", o["url"], "2026-10-01"]})
    gardees, fermees = a.garder_ouvertes([o], 1, JOUR, pause=0)
    assert (gardees, len(fermees), c.urls) == ([], 1, [])


def test_avant_docs_429_garde_et_n_insiste_pas(avant_docs):
    c = avant_docs([R(429)])
    q = [offre(i, url=L + f"40000{i}0") for i in range(1, 4)]
    gardees, _ = a.garder_ouvertes(q, 3, JOUR, pause=0)
    assert len(gardees) == 3  # unknown = kept
    assert len(c.urls) == 1  # no second LinkedIn request after the limit
    assert a.charger_etat() == {}  # a 429 settles nothing


def test_avant_docs_workday_jamais_interroge(avant_docs, monkeypatch):
    c = avant_docs([])
    appels = []
    monkeypatch.setattr(a, "controle_autre", lambda url: appels.append(url) or ("OK", "200"))
    o = offre(1, url="https://acme.wd3.myworkdayjobs.com/fr-FR/Careers/job/Paris/Analyst_R1")
    gardees, _ = a.garder_ouvertes([o], 1, JOUR, pause=0)
    assert len(gardees) == 1 and appels == [] and c.urls == []


def test_avant_docs_etat_fusionne_a_la_relecture(avant_docs, monkeypatch):
    avant_docs([OUVERTE])
    o = offre(1, url=L + "5000010")
    lu = a.charger_etat

    def ecrit_entre_temps():
        e = lu()
        a.sauver_etat({**e, "Autre|P": ["OK", "x", "u", JOUR]})
        return lu()

    monkeypatch.setattr(a, "charger_etat", ecrit_entre_temps)
    a.garder_ouvertes([o], 1, JOUR, pause=0)
    final = lu()
    assert "Autre|P" in final and a.queue_io.oid(o) in final


# ── a clean stop: Ctrl+C, or the application closed ─────────────────────────────
def test_dormir_finit_sur_arret():
    import time

    a.ARRET.set()
    t = time.monotonic()
    a._dormir(60)
    assert time.monotonic() - t < 1


def test_workday_s_arrete_sur_demande(monkeypatch, rythme_neuf):
    """Stop asked during the first offer: the rest waits, nothing else is asked."""
    vus = []

    def controle(url):
        vus.append(url)
        a.ARRET.set()
        return ("FERMEE", "404")

    monkeypatch.setattr(a, "controle_autre", controle)
    monkeypatch.setattr(a, "sauver_etat", lambda e: None)
    etat = {}
    c = a.verifier_workday([offre(i, url=WD.format(i)) for i in range(3)], etat, 4, JOUR)
    assert len(vus) == 1 and c["reportee"] == 2
    assert [v[0] for v in etat.values()] == ["FERMEE"]  # what was found is kept


def test_workday_pause_coupee_par_arret(monkeypatch, rythme_neuf):
    """A stop during a 15 min rate-limit pause ends it: no request after it."""
    rythme_neuf.ferme = True
    monkeypatch.setattr(a, "_dormir", lambda s: a.ARRET.set())
    monkeypatch.setattr(a, "controle_autre", lambda url: pytest.fail("no request"))
    c = a.verifier_workday([offre(i, url=WD.format(i)) for i in range(2)], {}, 4, JOUR)
    assert c["reportee"] == 2


def test_linkedin_s_arrete_sur_demande(pauses, scenario):
    etat = {}

    class Ouverte(R):
        def __init__(self):
            super().__init__(200, "x" * 500)

        @property
        def text(self):
            a.ARRET.set()  # stop asked while the first answer is read
            return "x" * 500

        @text.setter
        def text(self, v):
            pass

    scenario([Ouverte(), OUVERTE, OUVERTE])
    assert not a.verifier([offre(i) for i in range(3)], etat, 4, JOUR)
    assert len(etat) == 1  # the answer in hand is noted, the next ones not asked


def test_arret_retire_quand_meme_les_fermees(lot, monkeypatch):
    """Stopped mid-way: the state is kept and the closed offers found are removed."""
    retraits, sources = [], []

    def verifier(*_x, **_k):
        a.ARRET.set()
        return False

    monkeypatch.setattr(a, "verifier", verifier)
    monkeypatch.setattr(a, "supprimer", lambda *x, **k: retraits.append(1))
    monkeypatch.setattr(a, "par_la_source", lambda *x: sources.append(1))
    assert a.main(["--supprime"]) == 4
    assert retraits == [1] and sources == []


def test_ctrl_c_demande_l_arret_puis_quitte():
    import signal

    with a._ctrl_c():
        gerer = signal.getsignal(signal.SIGINT)
        gerer(signal.SIGINT, None)
        assert a.ARRET.is_set()
        with pytest.raises(KeyboardInterrupt):
            gerer(signal.SIGINT, None)  # the second one quits at once
    assert signal.getsignal(signal.SIGINT) is not gerer


# ── Workday: only the good offers, and an anti-bot refusal is not waited (16/12/2026) ──
def test_workday_seulement_les_bonnes_offres_si_retention(monkeypatch):
    monkeypatch.setattr(a, "_seuil_bonnes", lambda: 8)
    j = datetime.date(2026, 10, 2)
    moyenne = offre(1, url=WD.format(1), source="workday 2026-08-01", fit=7)
    bonne = offre(2, url=WD.format(2), source="workday 2026-08-01", fit=8)
    avec_cv = offre(3, url=WD.format(3), source="workday 2026-08-01", fit=6, cv="CV.pdf")
    linkedin = offre(4, url=L + "1000031", source="linkedin 2026-08-01", fit=7)
    q = [moyenne, bonne, avec_cv, linkedin]
    choisies = {o["entreprise"] for o in a.choisir_cibles(q, {}, {}, j, sans_faibles=True)}
    assert choisies == {"E2", "E3", "E4"}  # LinkedIn at 7 is still checked
    assert "E1" in {o["entreprise"] for o in a.choisir_cibles(q, {}, {}, j)}  # no retention


def test_workday_refuse_aucune_pause_rien_marque(pauses, monkeypatch, rythme_neuf):
    """A Cloudflare challenge: no 15-60 min pause, the offers stay due, nothing asked."""
    rythme_neuf.ferme = rythme_neuf.refuse = True
    monkeypatch.setattr(a, "controle_autre", lambda url: pytest.fail("no request"))
    etat = {}
    c = a.verifier_workday([offre(i, url=WD.format(i)) for i in range(3)], etat, 4, JOUR)
    assert c["reportee"] == 3 and etat == {} and not pauses


def test_l_app_ne_fait_qu_une_pause():
    """Launched from the app, one pause on a 429, then the rest waits for the next check
    (the user, 2026-12-16: four pauses meant up to 2 h 45 on LinkedIn)."""
    from jobhunter.web import api

    args = api.TACHES["disponibilite"][1]
    assert args[args.index("--pauses") + 1] == "1"
