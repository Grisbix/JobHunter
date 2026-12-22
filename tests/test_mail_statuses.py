"""Statuses from emails (G4): the right application, the right status, nothing without consent."""

import json
import mailbox
from email.message import EmailMessage

import pytest

from jobhunter.mail import reading as lecture
from jobhunter.mail import statuses as statuts
from jobhunter.mail.reading import Courriel
from jobhunter.programs import mail_statuses as statuts_mail

SUIVI = {
    "Amundi|Analyste ESG": {"s": "postulé", "d": "2026-10-01", "n": "relancer lundi"},
    "BNP Paribas SA|Chargé de projets RSE": {"s": "postulé", "d": "2026-10-02"},
    "BNP Paribas SA|Analyste climat": {"s": "postulé", "d": "2026-10-03"},
    "Mirova|Stage ISR": {"s": "à postuler"},
    "Sycomore|Analyste": {"s": "entretien", "d": "2026-10-05"},
    "Natixis|Analyste": {"s": "refus", "d": "2026-10-06"},
}


def c(de="", sujet="", corps="", le="2026-10-15"):
    return Courriel(de=de, sujet=sujet, le=le, corps=corps)


@pytest.mark.parametrize(
    ("courriel", "attendu"),
    [
        (c("Amundi Recrutement <jobs@amundi.com>", "Votre candidature",
           "Nous regrettons de ne pas pouvoir donner suite."), "refus"),
        (c("Amundi <no-reply@amundi.com>", "Your application",
           "Unfortunately we decided to move forward with other candidates."), "refus"),
        (c("talent@amundi.com", "Bewerbung", "Leider müssen wir Ihnen eine Absage erteilen."),
         "refus"),
        (c("Amundi <rh@amundi.com>", "Entretien",
           "Nous souhaitons vous rencontrer, pouvez-vous indiquer vos disponibilités ?"),
         "entretien"),
        (c("Amundi <rh@amundi.com>", "Next steps",
           "We would like to invite you to an interview."), "entretien"),
    ],
    ids=["refus fr", "refus en", "refus de", "entretien fr", "entretien en"],
)  # fmt: skip
def test_statut_et_candidature(courriel, attendu):
    p = statuts.propositions([courriel], SUIVI)
    assert [(x.oid, x.propose) for x in p] == [("Amundi|Analyste ESG", attendu)]


def test_refus_l_emporte_sur_le_remerciement():
    m = c("Amundi <rh@amundi.com>", "Votre candidature",
          "Merci pour votre candidature. Malheureusement, elle n'a pas été retenue.")  # fmt: skip
    assert statuts.propositions([m], SUIVI)[0].propose == "refus"


def test_accuse_de_reception_seulement_avant_l_envoi():
    accuse = "Nous avons bien reçu votre candidature."
    p = statuts.propositions([c("Mirova <rh@mirova.com>", "Candidature", accuse)], SUIVI)
    assert [(x.oid, x.propose) for x in p] == [("Mirova|Stage ISR", "postulé")]
    # already "postulé": an acknowledgement brings nothing
    assert statuts.propositions([c("Amundi <rh@amundi.com>", "Candidature", accuse)], SUIVI) == []


def test_jamais_en_arriere():
    entretien = c("Sycomore <rh@sycomore.fr>", "", "Thank you for applying to Sycomore.")
    assert statuts.propositions([entretien], SUIVI) == []
    refus_puis_entretien = c("Natixis <rh@natixis.com>", "Interview", "Schedule a call")
    assert statuts.propositions([refus_puis_entretien], SUIVI) == []


def test_domaine_de_l_expediteur():
    m = c("Recruiting <noreply@bnpparibas.com>", "Chargé de projets RSE",
          "Unfortunately, your application was not successful.")  # fmt: skip
    assert statuts.propositions([m], SUIVI)[0].oid == "BNP Paribas SA|Chargé de projets RSE"


def test_deux_postes_meme_entreprise_sans_intitule_rien():
    m = c("BNP Paribas <rh@bnpparibas.com>", "Votre candidature", "Pas retenue.")
    assert statuts.propositions([m], SUIVI) == []


def test_entreprise_seulement_dans_le_corps_ne_suffit_pas():
    lettre_info = c("Newsletter <info@media.fr>", "La semaine ESG",
                    "Amundi annonce un fonds. Unfortunately markets fell.")  # fmt: skip
    assert statuts.propositions([lettre_info], SUIVI) == []
    precis = c("Workday <noreply@myworkday.com>", "Mise à jour",
               "Votre candidature Analyste ESG chez Amundi n'a pas été retenue.")  # fmt: skip
    assert statuts.propositions([precis], SUIVI)[0].oid == "Amundi|Analyste ESG"


def test_le_plus_avance_garde():
    a = c("Amundi <rh@amundi.com>", "Interview", "We invite you to an interview.", "2026-10-10")
    b = c("Amundi <rh@amundi.com>", "Suite", "Pas retenue, désolés.", "2026-10-20")
    assert [p.propose for p in statuts.propositions([b, a], SUIVI)] == ["refus"]


# ── reading the exports ──────────────────────────────────────────────────────


def message(de, sujet, corps, html=False):
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = de, sujet, "Thu, 15 Oct 2026 10:00:00 +0200"
    if html:
        m.set_content("<p>Nous <b>regrettons</b> de ne pas donner suite.</p>", subtype="html")
    else:
        m.set_content(corps)
    m.add_attachment(b"%PDF piege", maintype="application", subtype="pdf", filename="x.pdf")
    return m


def test_mbox_et_html(tmp_path):
    boite = mailbox.mbox(str(tmp_path / "Tous.mbox"))
    boite.add(message("Amundi <rh@amundi.com>", "Candidature", "", html=True))
    boite.close()
    (c1,) = list(lecture.depuis_mbox(tmp_path / "Tous.mbox"))
    assert c1.le == "2026-10-15"
    assert "regrettons" in c1.corps and "<b>" not in c1.corps and "PDF" not in c1.corps


def test_dossier_eml(tmp_path):
    (tmp_path / "a.eml").write_bytes(
        bytes(message("Amundi <rh@amundi.com>", "Hello", "Pas retenue."))
    )
    (c1,) = list(lecture.depuis_eml(tmp_path))
    assert c1.sujet == "Hello" and "Pas retenue." in c1.corps


def test_aucune_lecture_de_boite_mail():
    """The project's rule: no program reads a mailbox. Only exports the user chooses."""
    assert not hasattr(lecture, "depuis_gmail")
    with pytest.raises(SystemExit):
        statuts_mail.main(["--gmail"])


@pytest.fixture
def suivi_jetable(tmp_path):
    f = tmp_path / "suivi.json"
    f.write_text(json.dumps(SUIVI, ensure_ascii=False), encoding="utf-8")
    return f


def test_valider_ecrit_seulement_oui(suivi_jetable):
    refus = c("Amundi <rh@amundi.com>", "Candidature", "Pas retenue.", "2026-10-15")
    accuse = c("Mirova <rh@mirova.com>", "Candidature", "Avons bien reçu", "2026-10-14")
    props = statuts.propositions([refus, accuse], SUIVI)
    reponses = iter(["o", "n"])
    assert statuts_mail.valider(props, lambda q: next(reponses), suivi_jetable) == 1
    s = json.loads(suivi_jetable.read_text(encoding="utf-8"))
    assert s["Amundi|Analyste ESG"]["s"] == "refus"
    assert s["Amundi|Analyste ESG"]["d"] == "2026-10-15"
    assert s["Amundi|Analyste ESG"]["n"] == "relancer lundi"  # the note stays
    assert s["Amundi|Analyste ESG"]["courriel"]["sujet"] == "Candidature"
    assert s["Mirova|Stage ISR"] == {"s": "à postuler"}  # refused: untouched


def test_quitter_arrete_tout(suivi_jetable):
    props = statuts.propositions([c("Amundi <rh@amundi.com>", "x", "Pas retenue.")], SUIVI)
    assert statuts_mail.valider(props, lambda q: "q", suivi_jetable) == 0
    assert json.loads(suivi_jetable.read_text(encoding="utf-8")) == SUIVI


def test_suivi_change_entre_temps_rien_ecrit(suivi_jetable):
    props = statuts.propositions([c("Amundi <rh@amundi.com>", "x", "Interview invite you")], SUIVI)
    s = json.loads(suivi_jetable.read_text(encoding="utf-8"))
    s["Amundi|Analyste ESG"]["s"] = "refus"  # the user changed it in the app
    suivi_jetable.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
    assert statuts_mail.valider(props, lambda q: "o", suivi_jetable) == 0
    assert (
        json.loads(suivi_jetable.read_text(encoding="utf-8"))["Amundi|Analyste ESG"]["s"] == "refus"
    )


# ── strong and weak phrases (career-ops invite-match tiers) ──────────────────


@pytest.mark.parametrize(
    ("corps", "attendu"),
    [
        ("Unfortunately we need to reschedule your interview to Friday.", "entretien"),
        ("Unfortunately a candidate has not been selected yet, we will update you.", None),
        ("Thank you for your application. We will contact you about next steps.", "postulé"),
        ("Thank you for your application. We would like to invite you to an interview.",
         "entretien"),
        ("Unfortunately, your application was not successful.", "refus"),
        ("We regret to inform you that we went with other candidates.", "refus"),
    ],
    ids=["report", "retard", "accuse next steps", "invitation", "deux faibles", "regret+autres"],
)  # fmt: skip
def test_phrases_fortes_et_faibles(corps, attendu):
    trouve = statuts.statut_suggere(c("rh@acme.com", "Votre candidature", corps))
    assert (trouve[0] if trouve else None) == attendu


def test_noms_courts_reconnus_en_mot_entier():
    suivi = {"EY|Consultant ESG": {"s": "postulé"}, "HP Inc|Analyst": {"s": "postulé"}}
    refus = "We have decided not to move forward."
    assert statuts.mots_entreprise("EY") == ["ey"]
    assert statuts.candidature(c("Talent <talent@ey.com>", "Your application", refus), suivi) == (
        "EY|Consultant ESG"
    )
    # "ey" inside keyrecruit, "hp" inside php: not those companies
    assert statuts.candidature(c("Jobs <jobs@keyrecruit.com>", "Hello", refus), suivi) is None
    assert statuts.candidature(c("HR <hr@php-jobs.io>", "PHP role", refus), suivi) is None


def test_un_fichier_eml_donne_directement(tmp_path):
    # "--eml refus.eml" read nothing, silently: only a folder was walked.
    f = tmp_path / "refus.eml"
    f.write_bytes(b"From: a@b.fr\nSubject: Votre candidature\n\nNon retenue.\n")
    assert len(list(lecture.depuis_eml(f))) == 1
