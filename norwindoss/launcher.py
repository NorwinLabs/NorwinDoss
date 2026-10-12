"""Settings window: switch the agent on/off and edit its options. Pure Tkinter."""

import os
import signal
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import __version__, updater
from . import settings as S
from .settings import Settings


def agent_command() -> list:
    """How to start the agent process: the packaged exe re-runs itself."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--agent"]
    return [sys.executable, "-m", "norwindoss.launcher", "--agent"]


def pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def running_pid():
    try:
        pid = int(S.PID_FILE.read_text())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


def start_agent() -> None:
    if running_pid():
        return
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    proc = subprocess.Popen(agent_command(), **kw)
    S.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    S.PID_FILE.write_text(str(proc.pid))


def stop_agent() -> None:
    pid = running_pid()
    if not pid:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=0x08000000)
    else:
        os.kill(pid, signal.SIGTERM)
    try:
        S.PID_FILE.unlink()
    except OSError:
        pass


def run_agent() -> int:
    """Entry for the agent process: run the desktop companion with saved settings."""
    from .cli import main

    try:
        S.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.PID_FILE.write_text(str(os.getpid()))
    except OSError:
        pass
    try:
        return main(Settings.load().to_argv())
    finally:
        try:
            S.PID_FILE.unlink()
        except OSError:
            pass


class SettingsWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("NorwinDoss Settings")
        self.resizable(False, False)
        self.s = Settings.load()
        self.v = {}
        pad = {"padx": 10, "pady": 4}

        # --- agent on/off -------------------------------------------------
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        self.status = ttk.Label(top, font=("Segoe UI", 11, "bold"))
        self.status.pack(side="left")
        self.toggle = ttk.Button(top, width=18, command=self.on_toggle)
        self.toggle.pack(side="right")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, **pad)
        self._tab_model(nb)
        self._tab_voice(nb)
        self._tab_general(nb)

        bot = ttk.Frame(self)
        bot.pack(fill="x", **pad)
        ttk.Label(bot, text=f"v{__version__}", foreground="#666").pack(side="left")
        ttk.Button(bot, text="Check for updates", command=lambda: self.check_updates(True)).pack(
            side="left", padx=8)
        ttk.Button(bot, text="Save", command=self.save).pack(side="right")
        ttk.Button(bot, text="Save & Restart agent", command=self.save_restart).pack(side="right", padx=6)

        self.refresh()
        if self.s.auto_start_agent and not running_pid():
            self.after(300, self.on_toggle)
        if self.s.check_updates:
            self.after(1500, lambda: self.check_updates(False))

    # ---- form helpers ----------------------------------------------------
    def _row(self, parent, label, key, kind="str", browse=None, choices=None):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=22).pack(side="left")
        val = getattr(self.s, key)
        if kind == "bool":
            var = tk.BooleanVar(value=val)
            ttk.Checkbutton(row, variable=var).pack(side="left")
        else:
            var = tk.StringVar(value=str(val))
            if choices:
                w = ttk.Combobox(row, textvariable=var, values=choices, state="readonly", width=38)
            else:
                w = ttk.Entry(row, textvariable=var, width=40)
            w.pack(side="left")
            if browse:
                ttk.Button(row, text="Browse...", width=9,
                           command=lambda: self._browse(var, browse)).pack(side="left", padx=4)
        self.v[key] = (var, kind)

    def _browse(self, var, mode):
        if mode == "dir":
            path = filedialog.askdirectory()
        else:
            path = filedialog.askopenfilename(filetypes=mode)
        if path:
            var.set(path)

    def _tab_model(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Model")
        self._row(f, "Engine", "backend", choices=["llama-cpp", "ollama"])
        self._row(f, "Model (GGUF file / name)", "model", browse=[("GGUF model", "*.gguf"), ("All", "*.*")])
        self._row(f, "Ollama address", "ollama_host")
        self._row(f, "Context size (tokens)", "ctx", "int")
        self._row(f, "Max reply tokens", "max_tokens", "int")
        self._row(f, "Creativity (0-1.5)", "temperature", "float")
        self._row(f, "GPU layers", "gpu_layers", "int")

    def _tab_voice(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Voice")
        self._row(f, "Enable voice", "voice", "bool")
        self._row(f, "Wake word(s)", "wake_word")
        self._row(f, "Vosk speech model folder", "vosk_model", browse="dir")
        self._row(f, "Piper voice (.onnx)", "piper_voice", browse=[("Piper voice", "*.onnx"), ("All", "*.*")])
        self._row(f, "Sleep after (seconds)", "awake_secs", "float")
        ttk.Label(f, text="Leave a path blank to use the models folder / eSpeak.",
                  foreground="#666").pack(anchor="w", pady=(6, 0))

    def _tab_general(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="General")
        self._row(f, "Start with Windows", "start_at_login", "bool")
        self._row(f, "Start agent when this app opens", "auto_start_agent", "bool")
        self._row(f, "Check for updates on open", "check_updates", "bool")
        self._row(f, "Personality (system prompt)", "system")

    # ---- actions ----------------------------------------------------------
    def collect(self) -> Settings:
        s = Settings()
        for key, (var, kind) in self.v.items():
            raw = var.get()
            try:
                val = {"bool": bool, "int": int, "float": float}.get(kind, str)(raw)
            except ValueError:
                raise ValueError(f"'{key}' must be a {kind} number.")
            setattr(s, key, val)
        return s

    def save(self) -> bool:
        try:
            s = self.collect()
        except ValueError as e:
            messagebox.showerror("Invalid setting", str(e))
            return False
        s.save()
        self.s = s
        self._apply_login(s)
        return True

    def _apply_login(self, s: Settings):
        if sys.platform != "win32":
            return
        from . import winstartup
        if s.start_at_login:
            winstartup.install_command(subprocess.list2cmdline(agent_command()))
        else:
            winstartup.uninstall(quiet=True)

    def save_restart(self):
        if self.save():
            stop_agent()
            start_agent()
            self.after(500, self.refresh)

    def on_toggle(self):
        if running_pid():
            stop_agent()
        else:
            if not self.save():
                return
            start_agent()
        self.after(600, self.refresh)

    def check_updates(self, manual: bool):
        """Look for a newer release in the background; only speak up if it matters."""
        def work():
            try:
                result, err = updater.check(), None
            except (OSError, ValueError) as e:
                result, err = None, e
            self.after(0, lambda: self._update_result(result, err, manual))
        threading.Thread(target=work, daemon=True).start()

    def _update_result(self, up, err, manual: bool):
        if up:
            if messagebox.askyesno("Update available",
                                   f"NorwinDoss {up.version} is available (you have {__version__}).\n\n"
                                   "Open the download page?"):
                webbrowser.open(up.url)
        elif manual:
            if err:
                messagebox.showerror("Update check failed", f"Couldn't reach GitHub:\n{err}")
            else:
                messagebox.showinfo("Up to date", f"You're on the latest version (v{__version__}).")

    def refresh(self):
        on = running_pid() is not None
        self.status.config(text="Agent is ON" if on else "Agent is OFF",
                           foreground="#1a8a3a" if on else "#a33")
        self.toggle.config(text="Turn agent OFF" if on else "Turn agent ON")
        self.after(2000, self.refresh)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--agent" in argv:
        return run_agent()
    SettingsWindow().mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
