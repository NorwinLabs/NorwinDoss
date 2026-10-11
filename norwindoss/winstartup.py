"""Start the companion automatically when the user logs in to Windows."""

import os
import subprocess
import sys

KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "NorwinDoss"


def _gui_python() -> str:
    """pythonw.exe runs without a console window."""
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        w = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(w):
            return w
    return exe


def build_command(args) -> str:
    args = list(args)
    if "--gui" not in args:
        args.append("--gui")
    return subprocess.list2cmdline([_gui_python(), "-m", "norwindoss", *args])


def install(args) -> None:
    if sys.platform != "win32":
        raise SystemExit("--install-startup only works on Windows.")
    import winreg

    cmd = build_command(args)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, cmd)
    print(f"NorwinDoss will start at login:\n  {cmd}")


def uninstall() -> None:
    if sys.platform != "win32":
        raise SystemExit("--uninstall-startup only works on Windows.")
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NAME)
        print("Removed NorwinDoss from startup.")
    except FileNotFoundError:
        print("NorwinDoss was not set to start at login.")
