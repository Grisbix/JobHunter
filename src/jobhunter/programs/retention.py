"""`jobhunter retention`: archives the old untouched offers (storage.retention)."""

import datetime

from jobhunter.storage import applications as suivi_io
from jobhunter.storage import queue as queue_io
from jobhunter.storage.retention import DOSSIER, a_archiver, archiver


def main(argv: list[str] | None = None) -> int:
    """`jobhunter retention [--jours N] [--dry]`: archives the untouched old offers."""
    import argparse
    import sys

    from jobhunter import app_settings

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    p = argparse.ArgumentParser(prog="jobhunter retention", description=main.__doc__)
    p.add_argument("--jours", type=int, help="rétention en jours (défaut : le réglage)")
    p.add_argument("--dry", action="store_true", help="compte sans rien déplacer")
    a = p.parse_args(argv)
    jours = a.jours or app_settings.retention_jours()
    if not jours:
        print("Rétention non réglée : rien n'est archivé (--jours N, 30 au moins).")
        return 0
    if a.dry:
        seuil = (datetime.date.today() - datetime.timedelta(days=jours)).isoformat()
        try:
            suivi = suivi_io.charger(strict=True)
        except suivi_io.SuiviIllisible as e:
            print(f"! {e}")
            return 1
        n = sum(1 for o in queue_io.charger(descriptions=False) if a_archiver(o, suivi, seuil))
        print(f"{n} offre(s) à archiver (non touchées depuis {jours} jours) — rien déplacé.")
        return 0
    try:
        n = archiver(jours)
    except (OSError, ValueError, suivi_io.SuiviIllisible) as e:
        print(f"! archivage impossible : {e} — file inchangée")
        return 1
    print(f"{n} offre(s) archivée(s) dans {DOSSIER}/ (non touchées depuis {jours} jours)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
