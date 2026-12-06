"""JobHunter's shortcut in the Start menu (and on the desktop), for an installation from
source or with pip.

Run with pythonw.exe, the window showed Python's logo once pinned to the taskbar: the
window has its own identity (Grisbix.JobHunter), and with no shortcut carrying it,
Windows pins the program behind it, pythonw.exe (the user, 2026-10-28: « un logo qui
soit partout le même, pas un logo Python »). This shortcut has JobHunter's icon and the
window's identity, so the taskbar, the pin and the Start menu all show JobHunter.

The installer (JobHunterSetup.exe) makes its own shortcuts: nothing to do there. The
Microsoft Store package (MSIX) has its Start menu entry from Windows, but no desktop
icon (the user, 2026-10-29): it gets one at its first start, once — deleted, it stays
deleted.

    jobhunter shortcut            the Start menu
    jobhunter shortcut --bureau   the desktop too
    jobhunter shortcut --retirer  removes this installation's shortcuts (before deleting it)
"""

import argparse
import contextlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

AUMID = "Grisbix.JobHunter"
ICONE = Path(__file__).resolve().parents[1] / "assets" / "jobhunter.ico"

# The shortcut by WScript.Shell, then the window's identity (System.AppUserModel.ID)
# through its property store: WScript.Shell cannot set it. Values come by environment
# variables, never pasted into the script.
_PS = r"""
$ErrorActionPreference = "Stop"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:JH_LIEN)
$s.TargetPath = $env:JH_CIBLE
$s.Arguments = $env:JH_ARGS
$s.WorkingDirectory = $env:JH_DOSSIER
$s.IconLocation = "$env:JH_ICONE,0"
$s.Description = "JobHunter"
$s.Save()
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class JhLien {
  [StructLayout(LayoutKind.Sequential)] public struct PK { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit)] public struct PV { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPropertyStore {
    int GetCount(out uint c); int GetAt(uint i, out PK k); int GetValue(ref PK k, out PV v);
    int SetValue(ref PK k, ref PV v); int Commit();
  }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
  static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr pbc, int flags,
    ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out IPropertyStore ps);
  public static void Poser(string chemin, string id) {
    Guid iid = typeof(IPropertyStore).GUID;
    IPropertyStore ps;
    SHGetPropertyStoreFromParsingName(chemin, IntPtr.Zero, 2, ref iid, out ps);
    PK k = new PK { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
    PV v = new PV { vt = 31, p = Marshal.StringToCoTaskMemUni(id) };
    try { Marshal.ThrowExceptionForHR(ps.SetValue(ref k, ref v)); Marshal.ThrowExceptionForHR(ps.Commit()); }
    finally { Marshal.FreeCoTaskMem(v.p); Marshal.ReleaseComObject(ps); }
  }
}
"@
[JhLien]::Poser($env:JH_LIEN, $env:JH_AUMID)
"""


def cible() -> tuple[Path, str, Path]:
    """What the shortcut starts: pythonw.exe (no console), JobHunter.pyw if the data
    folder has one, else the installed package; and the folder it starts in."""
    from jobhunter import root

    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    exe = pyw if pyw.is_file() else py
    dossier = root.racine()
    lanceur = dossier / "JobHunter.pyw"
    args = f'"{lanceur}"' if lanceur.is_file() else "-m jobhunter app"
    return exe, args, dossier


# What a shortcut starts and where: WScript.Shell reads it; UTF-8 so an accented path
# comes back whole.
_PS_LIRE = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:JH_LIEN)
$s.TargetPath
$s.WorkingDirectory
"""


def lire(lien: Path) -> tuple[Path, Path | None] | None:
    """The program and the folder `lien` starts (None: no folder set), None when it
    cannot be read."""
    try:
        r = subprocess.run(  # nosec B603 B607 : fixed script, value by environment
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_LIRE],
            env=dict(os.environ, JH_LIEN=str(lien)),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lignes = [x.strip() for x in r.stdout.splitlines()] + ["", ""]
    if not lignes[0]:
        return None
    return Path(lignes[0]), Path(lignes[1]) if lignes[1] else None


def _vivant(lu: tuple[Path, Path | None]) -> bool:
    """The program and the folder a shortcut starts are both still there."""
    exe, dossier = lu
    return exe.is_file() and (dossier is None or dossier.is_dir())


def _meme(a: Path | None, b: Path) -> bool:
    """`a` and `b` are the same folder; a shortcut without a folder is nobody's."""
    if a is None:
        return False
    try:
        return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve())
    except OSError:
        return False


def _a_autrui(lu: tuple[Path, Path | None] | None, dossier: Path) -> bool:
    """The shortcut belongs to someone else: unreadable (kept, to be safe), or still
    starting another installation."""
    return lu is None or (_vivant(lu) and not _meme(lu[1], dossier))


def _jetable(dossier: Path) -> bool:
    """A data folder in the temporary directory: a test or a throwaway trial."""
    try:
        dossier.resolve().relative_to(Path(tempfile.gettempdir()).resolve())
    except (OSError, ValueError):
        return False
    return True


def dossier_bureau() -> Path:
    """The user's desktop, where Windows has it (OneDrive moves it out of the profile)."""
    if sys.platform == "win32":
        import ctypes

        tampon = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x10
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, tampon) == 0:
            return Path(tampon.value)
    return Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"


def dossiers(bureau: bool) -> list[Path]:
    """The Start menu's Programs folder, and the desktop if asked."""
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    sortie = [appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"]
    if bureau:
        sortie.append(dossier_bureau())
    return sortie


def existe() -> bool:
    """The Start menu shortcut is there (ours, or the installer's: same folder, same name)."""
    return (dossiers(False)[0] / "JobHunter.lnk").is_file()


def _temoin() -> Path:
    """Notes the icon the shortcuts were last made with."""
    from jobhunter import root

    return root.scripts() / "_raccourci_icone.txt"


def _icone_notee() -> bool:
    """The shortcuts carry the icon of this installation, and it is still there."""
    try:
        return ICONE.is_file() and _temoin().read_text(encoding="utf-8") == str(ICONE)
    except OSError:
        return False


def assurer() -> None:
    """Makes the Start menu shortcut, or remakes it when its icon moved, for a source or
    pip installation.

    Called at the window's opening, in the background: an installation from before 3.59
    gets it without running anything. 3.78 moved the icon out of app/assets: the existing
    shortcuts kept the old path and showed Python's logo (the user, 2026-11-04), so a
    shortcut made with another icon is remade, and the desktop one with it — never added
    to a desktop it is not on. Silent on failure: cosmetic only.

    The shortcuts belong to one installation per account. On 2026-11-15 a trial of the
    first start, from a throwaway folder in %TEMP% and another checkout, took the user's
    Start menu and desktop shortcuts; the checkout was then removed and both icons went
    blank, pointing at nothing (the user, 2026-12-06: « je n'ai plus l'icône »). So a
    folder in %TEMP% never takes them, a shortcut that still starts another living
    installation is left to it, and one that starts nothing any more is remade.
    """
    from jobhunter.programs import sandbox

    if sandbox.actif():
        return  # the shortcut would be remade for the sandbox's folder (3.85)
    if sys.platform != "win32":
        return
    from jobhunter import frozen

    if frozen.est_gele():
        if frozen.paquet_msix():
            bureau_msix()
        return
    try:
        exe, args, dossier = cible()
    except OSError:
        return
    if _jetable(dossier):
        return
    if existe():
        lu = lire(dossiers(False)[0] / "JobHunter.lnk")
        if lu is not None and _vivant(lu) and not _meme(lu[1], dossier):
            return  # another installation's, still working: not ours to take
        if (lu is None or _vivant(lu)) and _icone_notee():
            return  # ours (or unreadable: as before 3.90), with the right icon
    try:
        menu, *autres = dossiers(True)
        for lien in [menu / "JobHunter.lnk"] + [d / "JobHunter.lnk" for d in autres]:
            if lien.parent == menu or lien.is_file():
                creer(lien, exe, args, dossier)
        _temoin().write_text(str(ICONE), encoding="utf-8")
    except (OSError, subprocess.SubprocessError):
        pass


def bureau_msix() -> bool:
    """The desktop icon of the Store package, made once; True when made now.

    It opens the package through the Start menu's entry (shell:AppsFolder), with the
    package's identity, so a pin groups with the window. Its icon is copied into the
    data folder: the package's own folder changes name at each update.
    """
    from jobhunter import frozen, root

    famille = frozen.famille_msix()
    if not famille:
        return False
    donnees = root.scripts()
    temoin = donnees / "_raccourci_bureau.txt"
    if temoin.exists():
        return False
    lien = dossier_bureau() / "JobHunter.lnk"
    try:
        if not lien.exists():
            icone = donnees / "jobhunter.ico"
            icone.write_bytes(ICONE.read_bytes())
            creer(
                lien,
                Path(os.environ.get("WINDIR", r"C:\Windows")) / "explorer.exe",
                f"shell:AppsFolder\\{famille}!JobHunter",
                frozen.dossier_donnees(),
                icone=icone,
                aumid=f"{famille}!JobHunter",
            )
        temoin.write_text(str(lien), encoding="utf-8")
    except (OSError, subprocess.SubprocessError):
        return False  # tried again at the next start
    return True


def creer(
    lien: Path, exe: Path, args: str, dossier: Path, icone: Path = ICONE, aumid: str = AUMID
) -> None:
    """Writes `lien` (.lnk); raises CalledProcessError when PowerShell fails."""
    env = dict(
        os.environ,
        JH_LIEN=str(lien),
        JH_CIBLE=str(exe),
        JH_ARGS=args,
        JH_DOSSIER=str(dossier),
        JH_ICONE=str(icone),
        JH_AUMID=aumid,
    )
    subprocess.run(  # nosec B603 B607 : fixed script, values by environment
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def retirer() -> tuple[list[Path], list[Path]]:
    """Removes the Start menu and desktop shortcuts that start this installation, or
    nothing any more. Returns (removed, kept): a shortcut of another living
    installation is kept, and so is one that cannot be read or deleted.

    A source or pip installation has no uninstaller: deleting its folder left both
    icons behind, blank.
    """
    _exe, _args, dossier = cible()
    partis: list[Path] = []
    gardes: list[Path] = []
    for d in dossiers(True):
        lien = d / "JobHunter.lnk"
        if not lien.is_file():
            continue
        if _a_autrui(lire(lien), dossier):
            gardes.append(lien)
            continue
        try:
            lien.unlink()
        except OSError:
            gardes.append(lien)
            continue
        partis.append(lien)
    with contextlib.suppress(OSError):
        _temoin().unlink()
    return partis, gardes


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    p = argparse.ArgumentParser(prog="jobhunter shortcut", description=__doc__.split("\n\n")[0])
    p.add_argument("--bureau", action="store_true", help="aussi sur le bureau")
    p.add_argument(
        "--retirer", action="store_true", help="retire les raccourcis de cette installation"
    )
    a = p.parse_args(argv)
    if sys.platform != "win32":
        print("Raccourci : Windows seulement.")
        return 0
    from jobhunter import frozen

    if frozen.est_gele():
        print("L'installateur a déjà fait le raccourci de JobHunter.")
        return 0
    if a.retirer:
        partis, gardes = retirer()
        for lien in partis:
            print(f"Raccourci retiré : {lien}")
        for lien in gardes:
            print(f"Raccourci gardé (autre installation, ou illisible) : {lien}")
        if not partis and not gardes:
            print("Aucun raccourci de JobHunter.")
        return 0
    exe, args, dossier = cible()
    code = 0
    for d in dossiers(a.bureau):
        lien = d / "JobHunter.lnk"
        try:
            d.mkdir(parents=True, exist_ok=True)
            creer(lien, exe, args, dossier)
            print(f"Raccourci : {lien}")
        except (OSError, subprocess.SubprocessError) as e:
            detail = getattr(e, "stderr", "") or str(e)
            print(f"Raccourci impossible ({lien}) : {detail.strip()[:200]}")
            code = 1
    if code == 0:
        with contextlib.suppress(OSError):
            _temoin().write_text(str(ICONE), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
