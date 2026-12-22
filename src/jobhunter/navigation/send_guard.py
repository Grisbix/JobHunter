"""The single door for the program's clicks: a button that SENDS is refused.

« No automatic submission » used to be a list of labels to avoid, copied into each function
that clicks, with the gaps one expects: on the last screen of a multi-screen form, the
search for a « careers » link clicked the only button there, « Submit application », and
the application left without the user (reproduced in Chromium, 3.103). Now every click and
every Enter of the navigation goes through this module, and tests/test_send_guard.py
refuses a direct `.click(` anywhere else.

What counts as sending is decided on the element itself, at the moment of the click:

- its label says so (« Envoyer ma candidature », « Submit application », « Send »…);
- or it submits a form that holds an application (a file, a text area, a name, a phone) or
  a password, unless the label is a plain « Next » / « Save and continue ».

When in doubt the click is refused: the user has one more click to do, which costs less
than an application they did not read.

Decision: docs/adr/0005-no-automatic-submission.md
"""

from typing import Any

from jobhunter.log import avalee, journal

log = journal("navigation.send_guard")

# Returns the reason of the refusal, "" when the click is allowed.
_REFUS_JS = r"""
(cible, touche) => {
  const N = s => (s||'').normalize('NFD').replace(/[̀-ͯ]/g,'').replace(/\s+/g,' ').trim().toLowerCase();
  const el = touche ? cible
    : (cible.closest('button,a,[role=button],input[type=submit],input[type=button],input[type=image]') || cible);
  const lab = N(el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('title'));
  const ENVOI = new RegExp('('
    + '(envoy|soumett|soumiss|transmett|finalis|submit|send|absenden|abschicken|einreichen|enviar|invia|verzend|verstuur)\\w*\\b.{0,30}\\b(candidature|dossier|application|bewerbung|solicitud|candidatura|sollicitatie|resume|cv)'
    + '|bewerbung (jetzt )?(ab)?(senden|schicken)'
    + '|(confirm|valid)\\w* (et |and |& ?)?(envoy|send|submit|soumett)'
    + '|(confirm|valid|finalis|termin)\\w* (ma |la |votre |my |your )?(candidature|application)'
    + '|envoyer definitivement'
    + ')');
  const ENVOI_NU = /^(envoyer|soumettre|transmettre|submit|send|absenden|abschicken|senden|einreichen|enviar|invia|verzenden|versturen)( now| maintenant)?\s*[>»→]*$/;
  const SUITE = /^(enregistrer et |sauvegarder et |save (and|&) |speichern und )?(suivant|continuer|etape suivante|next|continue|next step|proceed|weiter|siguiente|avanti|volgende)\b/;
  if (!touche && (ENVOI.test(lab) || ENVOI_NU.test(lab))) return 'envoi : ' + lab.slice(0, 50);

  const form = el.closest('form');
  const lien = el.tagName === 'A' && el.hasAttribute('href') && !/^(#|javascript:)/i.test(el.getAttribute('href'));
  if (lien) return '';                       // a link opens a page, it submits nothing
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const racine = form || el.getRootNode();
  const champs = [...racine.querySelectorAll('input,textarea,select')].filter(e => e.type !== 'hidden');
  const cle = e => N([e.name, e.id, e.placeholder, e.getAttribute('aria-label'), e.autocomplete,
    ...[...(e.labels||[])].map(l => l.textContent)].join(' '));
  const PERSONNE = /(prenom|first.?name|given.?name|last.?name|surname|family.?name|nom de famille|\bnom\b|vorname|nachname|telephone|phone|mobile|\btel\b|linkedin|lettre|motivation|cover)/;
  const dossier = champs.some(e => e.type === 'file' || e.type === 'tel'
    || (e.tagName === 'TEXTAREA' && vis(e)) || (vis(e) && PERSONNE.test(cle(e))));
  const secret = champs.some(e => e.type === 'password' && vis(e));
  if (touche) return (dossier || secret) ? 'entrée dans un formulaire de candidature' : '';
  if (SUITE.test(lab)) return '';
  const type = (el.getAttribute('type') || (el.tagName === 'BUTTON' ? 'submit' : '')).toLowerCase();
  if (form && (type === 'submit' || type === 'image') && (dossier || secret))
    return 'envoi du formulaire : ' + lab.slice(0, 50);
  // Pages without a <form> (React): the same button, judged on the same fields.
  const AGIR = /^(postuler|postulez|je postule|candidater|deposer|apply|bewerben|jetzt bewerben|valider|confirmer|confirm|terminer|finish|creer (un |mon )?compte|create (an )?account|s'?inscrire|sign ?up|register)\b/;
  if (!form && (dossier || secret) && AGIR.test(lab)) return 'envoi de la page : ' + lab.slice(0, 50);
  return '';
}
"""


def refus(page: Any, selecteur: str, touche: bool = False) -> str:
    """Why this element must not be activated by the program ("" = it may be).

    Args:
        page: the page or the frame.
        selecteur: CSS selector; the first match is judged.
        touche: True for the Enter key typed in this field, False for a click.

    A page that cannot be read is a refusal: the doubt goes to the user.
    """
    try:
        return str(page.locator(selecteur).first.evaluate(_REFUS_JS, touche, timeout=4000) or "")
    except Exception:  # noqa: BLE001
        avalee()
        return "élément illisible"


def cliquer(page: Any, selecteur: str, timeout: int = 4000, par_script: bool = False) -> bool:
    """Clicks the first element matching the selector, unless it sends something.

    Args:
        page: the page or the frame.
        selecteur: CSS selector.
        timeout: milliseconds left to the element to become clickable.
        par_script: click through the DOM, for an element covered by another.

    Returns:
        True if clicked, False if refused. A failed click raises, as Playwright does.
    """
    pourquoi = refus(page, selecteur)
    if pourquoi:
        log.info("clic refusé (%s)", pourquoi)
        return False
    loc = page.locator(selecteur).first
    if par_script:
        loc.evaluate("e => e.click()", timeout=timeout)
    else:
        loc.click(timeout=timeout)
    return True


def valider_au_clavier(page: Any, selecteur: str, timeout: int = 3000) -> bool:
    """Types Enter in a search field, unless its form is an application or a login."""
    if refus(page, selecteur, touche=True):
        return False
    page.locator(selecteur).first.press("Enter", timeout=timeout)
    return True
