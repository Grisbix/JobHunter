"""Job-alert emails: offers read from Indeed, LinkedIn, Apec and BPCE alerts.

Synthetic emails only, shaped like the real alerts (tracking redirects, the same offer
linked three times, badges and salaries between the lines). No real email is stored.
"""

import mailbox
from email.message import EmailMessage
from urllib.parse import quote

import pytest
from tests.test_mail_statuses import faux_google  # noqa: F401 — fixture

from jobhunter.mail import reading as lecture
from jobhunter.mail.reading import Courriel
from jobhunter.sources import cli
from jobhunter.sources import mail_alerts as A

JK1, JK2 = "0123456789abcdef", "fedcba9876543210"


def _indeed_html() -> str:
    clic = lambda jk: (  # noqa: E731
        "https://cts.indeed.com/v3/H4sI?url="
        + quote(f"https://fr.indeed.com/rc/clk/dl?jk={jk}&from=ja&qd=x&rd=y", safe="")
    )
    return f"""<html><head><style>td {{color: red}}</style></head><body><table>
    <tr><td><a href="{clic(JK1)}"><img src="logo.png"></a></td></tr>
    <tr><td><a href="{clic(JK1)}"><b>Analyste ESG</b> H/F</a></td></tr>
    <tr><td>Nouveau</td></tr>
    <tr><td>Amundi</td></tr>
    <tr><td>Paris (75)</td></tr>
    <tr><td>45 000 € - 55 000 € par an</td></tr>
    <tr><td><a href="{clic(JK1)}">Voir l'offre</a></td></tr>
    <tr><td><a href="https://fr.indeed.com/viewjob?jk={JK2}&amp;tk=1">Chargé de mission RSE</a></td></tr>
    <tr><td>Crédit Agricole</td></tr><tr><td>Lyon</td></tr>
    <tr><td><a href="https://fr.indeed.com/q-esg-emplois.html">Voir toutes les offres</a></td></tr>
    <tr><td><a href="https://fr.indeed.com/viewjob?jk=1111111111111111">Boulanger</a></td></tr>
    <tr><td>Paul</td></tr><tr><td>Lille</td></tr>
    </table></body></html>"""


LINKEDIN = """<table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=abc%3D%3D&amp;refId=x">
Sustainability Analyst</a></td></tr>
<tr><td>BNP Paribas · Paris, Île-de-France, France</td></tr>
<tr><td>Recrute activement</td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=def">Voir l'offre</a></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/search?keywords=esg">Voir toutes les offres</a></td></tr>
</table>"""

APEC = """<div><a href="https://www.apec.fr/candidat/recherche-emploi.html/emploi/detail-offre/176543210W?xtor=EPR-1">
Responsable reporting extra-financier</a></div><div>Natixis</div><div>Paris 13e - 75</div>"""

BPCE = """<p><a href="https://recrutement.bpce.fr/job/analyste-risques-climatiques-h-f?utm_source=alerte">
Analyste risques climatiques H/F</a></p><p>Banque Populaire</p><p>Nantes</p>"""


def courriel(de: str, html: str, le: str = "2026-12-01") -> Courriel:
    return Courriel(de=de, sujet="Alerte", le=le, corps="", html=html)


@pytest.fixture(autouse=True)
def tout_titre(monkeypatch):
    monkeypatch.setattr(A, "title_ok", lambda t: "boulanger" not in t.lower())


def test_expediteur():
    assert A.expediteur(courriel("Indeed <alert@indeed.com>", "")) == "indeed"
    assert A.expediteur(courriel("jobalert@jobalert.indeed.fr", "")) == "indeed"
    assert A.expediteur(courriel("LinkedIn <jobalerts-noreply@linkedin.com>", "")) == "linkedin"
    assert A.expediteur(courriel("Amundi <rh@amundi.com>", "")) is None
    assert A.expediteur(courriel("x@notlinkedin.com", "")) is None


def test_lien_offre_indeed_redirection_encodee():
    href = "https://cts.indeed.com/v3/x?url=" + quote(
        quote(f"https://fr.indeed.com/rc/clk?jk={JK1}&from=ja", safe=""), safe=""
    )
    assert A.lien_offre("indeed", href) == (JK1, f"https://fr.indeed.com/viewjob?jk={JK1}")
    assert A.lien_offre("indeed", "https://fr.indeed.com/q-esg-emplois.html") is None


def test_indeed_titre_entreprise_lieu_et_un_seul_exemplaire():
    offres = A.offres([courriel("Indeed <alert@indeed.com>", _indeed_html())])
    assert [(o["titre"], o["entreprise"], o["location"]) for o in offres] == [
        ("Analyste ESG H/F", "Amundi", "Paris (75)"),
        ("Chargé de mission RSE", "Crédit Agricole", "Lyon"),
    ]  # Boulanger: removed by the title filter; the search link is not an offer
    assert offres[0]["url"] == f"https://fr.indeed.com/viewjob?jk={JK1}"
    assert offres[0]["source"] == "alerte-indeed" and offres[0]["date"] == "2026-12-01"


def test_linkedin_une_ligne_entreprise_lieu():
    (o,) = A.offres([courriel("LinkedIn <jobalerts-noreply@linkedin.com>", LINKEDIN)])
    assert (o["titre"], o["entreprise"], o["location"]) == (
        "Sustainability Analyst",
        "BNP Paribas",
        "Paris, Île-de-France, France",
    )
    assert o["url"] == "https://www.linkedin.com/jobs/view/4012345678/"


def test_apec_et_bpce_lien_sans_suivi():
    (a,) = A.offres([courriel("Apec <offres@apec.fr>", APEC)])
    assert a["url"].endswith("/detail-offre/176543210W") and "xtor" not in a["url"]
    assert (a["entreprise"], a["location"]) == ("Natixis", "Paris 13e - 75")
    (b,) = A.offres([courriel("Groupe BPCE <noreply@recrutement.bpce.fr>", BPCE)])
    assert b["url"] == "https://recrutement.bpce.fr/job/analyste-risques-climatiques-h-f"
    assert b["entreprise"] == "Banque Populaire" and b["source"] == "alerte-bpce"


def test_autre_expediteur_et_texte_brut_ignores():
    assert A.offres([courriel("Amundi <rh@amundi.com>", LINKEDIN)]) == []
    assert A.offres([Courriel("x@indeed.com", "s", "2026-12-01", "jk=" + JK1)]) == []


def test_meme_offre_dans_deux_alertes_une_fois():
    c = courriel("alert@indeed.com", _indeed_html())
    assert len(A.offres([c, c])) == 2


def _eml(de: str, html: str) -> EmailMessage:
    m = EmailMessage()
    m["From"], m["Subject"], m["Date"] = de, "Alerte", "Tue, 01 Dec 2026 08:00:00 +0100"
    m.set_content("Version texte sans liens.")
    m.add_alternative(html, subtype="html")
    return m


def test_html_garde_par_le_lecteur_et_mbox(tmp_path):
    boite = mailbox.mbox(str(tmp_path / "Alertes.mbox"))
    boite.add(_eml("Indeed <alert@indeed.com>", _indeed_html()))
    boite.add(_eml("Amundi <rh@amundi.com>", "<a href='https://amundi.com'>x</a>"))
    boite.close()
    (c, _autre) = list(lecture.depuis_mbox(tmp_path / "Alertes.mbox"))
    assert "jk%3D" in c.html and c.corps == "Version texte sans liens."
    offres = A.scan_alertes_email(mbox=str(tmp_path / "Alertes.mbox"))
    assert [o["entreprise"] for o in offres] == ["Amundi", "Crédit Agricole"]


def test_dossier_eml(tmp_path):
    (tmp_path / "a.eml").write_bytes(bytes(_eml("x@apec.fr", APEC)))
    (o,) = A.scan_alertes_email(mbox=str(tmp_path))
    assert o["entreprise"] == "Natixis"


def test_gmail_jamais_connecte_saute_sans_navigateur(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(A._racine, "dossier_cles", lambda: tmp_path)
    assert A.scan_alertes_email() == []  # no gmail_client.json
    assert "sautées" in capsys.readouterr().out


def test_gmail_sans_jeton_non_interactif_refuse(tmp_path, faux_google):  # noqa: F811
    (tmp_path / lecture.CLIENT).write_text("{}", encoding="utf-8")
    with pytest.raises(PermissionError, match="Statuts depuis mes courriels"):
        list(lecture.depuis_gmail(tmp_path, interactif=False))
    assert faux_google["requetes"] == []


def test_gmail_requete_limitee_aux_expediteurs(tmp_path, monkeypatch, faux_google):  # noqa: F811
    (tmp_path / lecture.CLIENT).write_text("{}", encoding="utf-8")
    (tmp_path / lecture.JETON).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(A._racine, "dossier_cles", lambda: tmp_path)
    assert A.scan_alertes_email(jours=7) == []  # the fake inbox holds one Amundi email
    (q,) = {p["q"] for u, p in faux_google["requetes"] if u.endswith("/messages")}
    assert q == f"newer_than:7d -in:sent {A.REQUETE}"


def test_collecte_drapeau(monkeypatch, tmp_path):
    vus = []
    monkeypatch.setattr(cli, "scan_alertes_email", lambda **kw: vus.append(kw) or [])
    monkeypatch.setattr(cli, "FRESH", tmp_path / "scan.json")
    monkeypatch.setattr(cli, "_fusionner", lambda uniq, dry: 0)
    assert cli.main(["--alertes-mbox", str(tmp_path / "x.mbox"), "--dry"]) == 0
    assert vus == [{"mbox": str(tmp_path / "x.mbox")}]
