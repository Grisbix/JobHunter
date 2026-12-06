"""`jobhunter offsite`: the daily off-disk copy's command line (storage.offsite)."""

from pathlib import Path

from jobhunter.storage.offsite import GARDER, copier, dossier_conseille


def main(argv: list[str] | None = None) -> int:
    """`jobhunter offsite`: sets the off-disk backup folder, or copies now."""
    import argparse
    import datetime
    import sys

    from jobhunter import app_settings, root

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    p = argparse.ArgumentParser(prog="jobhunter offsite", description=main.__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dossier", help="dossier de la copie quotidienne (OneDrive, clé, NAS)")
    g.add_argument("--onedrive", action="store_true", help="le dossier OneDrive de ce compte")
    g.add_argument("--retirer", action="store_true", help="arrête la copie hors disque")
    a = p.parse_args(argv)
    try:
        if a.retirer:
            app_settings.poser("sauvegarde_externe", None)
            print("Copie hors disque arrêtée (les copies déjà faites restent).")
            return 0
        if a.onedrive or a.dossier:
            dest = dossier_conseille() if a.onedrive else Path(a.dossier).expanduser()
            if dest is None:
                print("Pas de dossier OneDrive sur ce compte : --dossier <chemin>.")
                return 1
            app_settings.poser("sauvegarde_externe", str(dest))
            print(f"Copie hors disque : {dest} (chaque collecte, {GARDER} jours gardés)")
        dest = app_settings.sauvegarde_externe()
        if dest is None:
            print("Copie hors disque non réglée : --onedrive ou --dossier <chemin>.")
            return 0
        cible = copier(dest, root.racine(), datetime.date.today().isoformat())
    except OSError as e:
        print(f"! copie hors disque impossible : {e}")
        return 1
    print(f"Copié : {cible}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
