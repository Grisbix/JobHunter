"""The offer as the CV and letter builders read it, from a row of the queue.

One function for every caller. Six places used to build this dict by hand and had
drifted apart: `regenerate_docs` and `add_vie` left the place out, so a New York letter
opened with « Dear Hiring Manager » the day it was made and with « Dear Sir or Madam »
once redone; `add_offer` quoted the start of the posting (the company's own
presentation) as if it were the missions.
"""

from collections.abc import Mapping
from typing import Any


def offre_document(o: Mapping[str, Any]) -> dict[str, Any]:
    """What `tailor_cv`, `cv_une_page` and `tailor_letter` need to know of an offer.

    Args:
        o: a row of the queue, with its description.

    Returns:
        The builders' own keys. `missions` is the dedicated field ONLY, never the raw
        description: the letter quotes it, and a posting nearly always opens with the
        company's presentation (EY's slogan was once sent back to EY). Without real
        missions the sentence is left out. `rh` is the recipient, when the posting
        names them.
    """
    return {
        "company": o.get("entreprise") or "",
        "role": o.get("poste") or "",
        "offer_text": f"{o.get('poste') or ''} {o.get('description') or ''}",
        "lieu": o.get("localisation") or "",
        "missions": (o.get("missions") or "")[:400],
        "profil": (o.get("profil") or "")[:300],
        "domaine": o.get("domaine") or "",
        "rh": o.get("rh"),
    }
