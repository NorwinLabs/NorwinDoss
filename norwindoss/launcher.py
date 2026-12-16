"""Settings window: switch the agent on/off and edit its options. Pure Tkinter."""

import os
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import __version__, models, updater
from . import settings as S
from .settings import Settings


def agent_command(child: bool = False) -> list:
    """How to start the agent: the packaged exe re-runs itself.

    "--agent" is a tiny supervisor that keeps the companion ("--agent-child")
    running, so Doss is always listening even if something crashes.
    """
    flag = "--agent-child" if child else "--agent"
    if getattr(sys, "frozen", False):
        return [sys.executable, flag]
    return [sys.executable, "-m", "norwindoss.launcher", flag]


def settings_command(*extra) -> list:
    """How to open this settings window (used by the companion's menu)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *extra]
    return [sys.executable, "-m", "norwindoss.launcher", *extra]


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


class Backoff:
    """Restart delays for a crashing agent: quick at first, then slower.

    A run that lasted a while counts as healthy and resets the delay.
    """

    def __init__(self, first=2.0, limit=60.0, healthy_after=120.0):
        self.first, self.limit, self.healthy_after = first, limit, healthy_after
        self.delay = first

    def next(self, ran_for: float) -> float:
        if ran_for >= self.healthy_after:
            self.delay = self.first
        d = self.delay
        self.delay = min(self.delay * 2, self.limit)
        return d


def run_agent() -> int:
    """Supervisor: keep the companion running until the user quits it."""
    try:
        S.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        S.PID_FILE.write_text(str(os.getpid()))
    except OSError:
        pass
    kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}  # no console
    backoff = Backoff()
    try:
        while True:
            started = time.monotonic()
            code = subprocess.call(agent_command(child=True), **kw)
            if code == 0:   # the user chose Quit
                return 0
            time.sleep(backoff.next(time.monotonic() - started))
    finally:
        try:
            if S.PID_FILE.read_text().strip() == str(os.getpid()):
                S.PID_FILE.unlink()
        except OSError:
            pass


def run_agent_child() -> int:
    """The companion itself, with the saved settings."""
    from .cli import main
    return main(Settings.load().to_argv())


class SettingsWindow(tk.Tk):
    def __init__(self, check_now=False, updated_from=None):
        super().__init__()
        self.title("NorwinDoss Settings")
        self.resizable(False, False)
        first_run = not Settings.exists()
        self.s = Settings.load()
        self.v = {}
        self.update_info = None
        self.busy = None  # name of a running download, if any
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
        self.nb = nb
        self._tab_setup(nb)
        self._tab_model(nb)
        self._tab_voice(nb)
        self._tab_eyes(nb)
        self._tab_general(nb)

        bot = ttk.Frame(self)
        bot.pack(fill="x", **pad)
        ttk.Label(bot, text=f"v{__version__}", foreground="#666").pack(side="left")
        ttk.Button(bot, text="Check for updates", command=lambda: self.check_updates(True)).pack(
            side="left", padx=8)
        self.update_btn = ttk.Button(bot, text="", command=self.install_update)
        # shown only when an update is available
        ttk.Button(bot, text="Save", command=self.save).pack(side="right")
        ttk.Button(bot, text="Save & Restart agent", command=self.save_restart).pack(side="right", padx=6)

        self.refresh()
        if first_run:  # save the always-on defaults and register start at login
            self.s.save()
            self._apply_login(self.s)
        if updated_from:
            self.after(400, lambda: messagebox.showinfo(
                "Updated", f"NorwinDoss was updated from v{updated_from} to v{__version__}."))
        if self.s.auto_start_agent and not running_pid():
            self.after(300, self.on_toggle)
        if check_now:
            self.after(800, lambda: self.check_updates(True))
        elif self.s.check_updates:
            self.after(1500, lambda: self.check_updates(False))
        if any(models.find_installed(m, self.s) is None for m in models.CATALOG):
            self.nb.select(0)  # something to download: start on Setup

    # ---- form helpers ----------------------------------------------------
    def _row(self, parent, label, key, kind="str", browse=None, choices=None):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=26).pack(side="left")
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

    def _tab_setup(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Setup")
        ttk.Label(f, text="Everything Doss needs runs on this PC. Download each part once:",
                  ).pack(anchor="w", pady=(0, 6))
        self.model_rows = {}
        for spec in models.CATALOG:
            row = ttk.Frame(f)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=spec.title, width=18, font=("Segoe UI", 9, "bold")).pack(side="left")
            ttk.Label(row, text=spec.purpose, width=48, foreground="#555").pack(side="left")
            btn = ttk.Button(row, width=17, command=lambda sp=spec: self.download_models([sp]))
            btn.pack(side="right")
            state = ttk.Label(row, width=14)
            state.pack(side="right", padx=6)
            self.model_rows[spec.key] = (state, btn)
        act = ttk.Frame(f)
        act.pack(fill="x", pady=(10, 0))
        self.get_all = ttk.Button(act, text="Download everything missing",
                                  command=lambda: self.download_models(None))
        self.get_all.pack(side="left")
        self.cancel_dl = ttk.Button(act, text="Cancel", command=self._cancel_download)
        self.dl_bar = ttk.Progressbar(f, maximum=1000, length=560)
        self.dl_bar.pack(fill="x", pady=(8, 2))
        self.dl_text = ttk.Label(f, foreground="#555", text="")
        self.dl_text.pack(anchor="w")
        ttk.Label(f, foreground="#666", text=f"Saved in {S.models_dir()} (kept across updates)."
                  ).pack(anchor="w", pady=(6, 0))
        self._cancel = threading.Event()
        self._refresh_models()

    def _refresh_models(self):
        try:
            s = self.collect()
        except ValueError:
            s = self.s
        for spec in models.CATALOG:
            state, btn = self.model_rows[spec.key]
            have = models.find_installed(spec, s)
            size = f"{spec.size_mb / 1000:.1f} GB" if spec.size_mb >= 1000 else f"{spec.size_mb} MB"
            state.config(text="Installed" if have else "Not installed",
                         foreground="#1a8a3a" if have else "#a33")
            btn.config(text="Re-download" if have else f"Download {size}",
                       state="disabled" if self.busy else "normal")
        self.get_all.config(state="disabled" if self.busy else "normal")

    def download_models(self, specs):
        if self.busy:
            return
        try:
            cur = self.collect()
        except ValueError:
            cur = self.s
        specs = specs or [m for m in models.CATALOG if models.find_installed(m, cur) is None]
        if not specs:
            self.dl_text.config(text="Everything is installed.")
            return
        self._cancel.clear()
        self.busy = specs[0].title
        self.cancel_dl.pack(side="left", padx=6)
        self._refresh_models()

        def work():
            done = []
            try:
                for i, spec in enumerate(specs):
                    self.busy = spec.title
                    label = f"Downloading {spec.title} ({i + 1}/{len(specs)})"

                    def prog(d, t, label=label):
                        self.after(0, lambda: (self.dl_bar.config(value=d),
                                               self.dl_text.config(text=f"{label}... {d // 10}%")))
                    path = models.install(spec, prog, self._cancel.is_set)
                    done.append((spec, path))
                    self.after(0, lambda sp=spec, p=path: self._installed(sp, p))
                err = None
            except Exception as e:  # network, disk, cancel
                err = e
            self.after(0, lambda: self._downloads_finished(done, err))

        threading.Thread(target=work, daemon=True).start()

    def _installed(self, spec, path):
        if spec.setting and spec.setting in self.v:
            self.v[spec.setting][0].set(str(path))
            if spec.setting == "piper_voice" and hasattr(self, "voice_box"):
                self._fill_voices()
        self.save()
        self._refresh_models()

    def _cancel_download(self):
        self._cancel.set()

    def _downloads_finished(self, done, err):
        self.busy = None
        self.cancel_dl.pack_forget()
        self.dl_bar.config(value=0)
        self._refresh_models()
        if err:
            msg = "Download cancelled." if isinstance(err, InterruptedError) else f"Download failed: {err}"
            self.dl_text.config(text=msg)
        else:
            self.dl_text.config(text="All set. Doss is ready." if done else "")
        if done and running_pid():  # load the new models
            stop_agent()
            start_agent()
            self.after(500, self.refresh)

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
        from . import voices as V
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Voice")
        self._row(f, "Enable voice", "voice", "bool")
        self._row(f, "Wake name (\"Hey ...\")", "wake_word")
        self._row(f, "Glass island (top of screen)", "overlay", "bool")

        ttk.Separator(f).pack(fill="x", pady=8)
        ttk.Label(f, text="How Doss sounds", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text="Voice", width=26).pack(side="left")
        choice = tk.StringVar(value=self.s.piper_voice)
        self.v["piper_voice"] = (choice, "str")
        shown = tk.StringVar()
        self.voice_box = ttk.Combobox(row, textvariable=shown, state="readonly", width=46)
        self.voice_box.pack(side="left")
        ttk.Button(row, text="Browse...", width=9, command=self._browse_voice).pack(side="left", padx=4)
        self._voice_choice, self._voice_shown = choice, shown
        self.voice_box.bind("<<ComboboxSelected>>", lambda e: self._voice_picked())
        self._fill_voices()

        def slider(label, key, lo_hi, fmt):
            r = ttk.Frame(f)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=label, width=26).pack(side="left")
            var = tk.DoubleVar(value=V.clamp(getattr(self.s, key), lo_hi))
            text = ttk.Label(r, width=7)
            ttk.Scale(r, from_=lo_hi[0], to=lo_hi[1], variable=var, length=300,
                      command=lambda _v: text.config(text=fmt(var.get()))).pack(side="left")
            text.pack(side="left", padx=6)
            text.config(text=fmt(var.get()))
            ttk.Button(r, text="Reset", width=6,
                       command=lambda: (var.set(1.0), text.config(text=fmt(1.0)))).pack(side="left")
            self.v[key] = (var, "float")

        slider("Speed", "voice_speed", V.SPEED, lambda x: f"{x:.2f}x")
        slider("Pitch (Piper voices)", "voice_pitch", V.PITCH, lambda x: f"{x:.2f}")
        slider("Volume", "voice_volume", V.VOLUME, lambda x: f"{x * 100:.0f}%")

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(8, 2))
        self.preview_btn = ttk.Button(row, text="\u25b6  Preview", command=self.preview_voice)
        self.preview_btn.pack(side="left")
        self.voice_note = ttk.Label(row, foreground="#555")
        self.voice_note.pack(side="left", padx=10)
        ttk.Label(f, foreground="#666", justify="left", text=(
            "Voices marked 'download' are fetched once (about 60 MB) when you preview or save.\n"
            "Changes reach Doss after Save & Restart agent. You can also say \"Hey Doss, talk "
            "faster / slower / louder / quieter / deeper\".")).pack(anchor="w", pady=(6, 0))

        ttk.Separator(f).pack(fill="x", pady=8)
        self._row(f, "Vosk speech model folder", "vosk_model", browse="dir")
        self._row(f, "Sleep after (seconds)", "awake_secs", "float")

    # ---- voice picker ----------------------------------------------------
    def _fill_voices(self):
        from . import voices as V
        self._voice_opts = V.options()
        labels = [o.label for o in self._voice_opts]
        cur = self._voice_choice.get()
        match = None
        for o in self._voice_opts:
            if cur and (o.choice == cur or (not V.is_windows(cur) and o.spec and
                                             o.spec.file_name == os.path.basename(cur))):
                match = o
                break
        if match is None and cur:  # a custom file someone browsed to
            labels.insert(0, V.describe(cur))
            self._voice_opts.insert(0, V.VoiceOption(cur, V.describe(cur), True))
            match = self._voice_opts[0]
        if match is None and self._voice_opts:
            match = self._voice_opts[0]
            self._voice_choice.set(match.choice)
        self.voice_box.config(values=labels)
        if match:
            self._voice_shown.set(match.label)

    def _voice_picked(self):
        i = self.voice_box.current()
        if 0 <= i < len(self._voice_opts):
            self._voice_choice.set(self._voice_opts[i].choice)
            self.voice_note.config(text="")

    def _browse_voice(self):
        path = filedialog.askopenfilename(filetypes=[("Piper voice", "*.onnx"), ("All", "*.*")])
        if path:
            self._voice_choice.set(path)
            self._fill_voices()

    def _voice_ready(self, on_ready):
        """Download the picked voice if it isn't on this PC yet, then call on_ready()."""
        from . import voices as V
        choice = self._voice_choice.get()
        if not choice or V.is_windows(choice) or os.path.isfile(choice):
            on_ready()
            return
        found = V.find_piper_file(os.path.basename(choice))
        if found:
            self._voice_choice.set(str(found))
            on_ready()
            return
        self.preview_btn.config(state="disabled")
        cancel = threading.Event()

        def prog(d, t):
            self.after(0, lambda: self.voice_note.config(text=f"Downloading voice... {d // 10}%"))

        def work():
            try:
                p = V.ensure_installed(choice, prog, cancel.is_set)
                err = None
            except Exception as e:
                p, err = None, e

            def done():
                self.preview_btn.config(state="normal")
                if err is not None:
                    self.voice_note.config(text=f"Couldn't download the voice: {err}")
                    return
                self._voice_choice.set(p)
                self._fill_voices()
                self.voice_note.config(text="Voice downloaded.")
                on_ready()
            self.after(0, done)

        threading.Thread(target=work, daemon=True).start()

    def preview_voice(self):
        def speak():
            from .voice import Speaker
            choice = self._voice_choice.get()
            speed, pitch, volume = (float(self.v[k][0].get()) for k in
                                    ("voice_speed", "voice_pitch", "voice_volume"))
            self.preview_btn.config(state="disabled")
            self.voice_note.config(text="Speaking...")

            def work():
                from . import voices as V
                try:
                    key = choice
                    sp = self._preview_speakers.get(key)
                    if sp is None:
                        sp = self._preview_speakers[key] = Speaker(choice or None)
                    sp.tune(speed, pitch, volume)
                    sp.say(V.PREVIEW_TEXT)
                    msg = "" if sp.engine in ("piper", "windows") else f"(using {sp.engine})"
                except BaseException as e:  # SystemExit when no engine at all
                    msg = f"Couldn't speak: {e}"
                self.after(0, lambda: (self.preview_btn.config(state="normal"),
                                       self.voice_note.config(text=msg)))

            threading.Thread(target=work, daemon=True).start()

        if not hasattr(self, "_preview_speakers"):
            self._preview_speakers = {}
        self._voice_ready(speak)

    def _tab_eyes(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Eyes")
        self._row(f, "Eye control at start", "eye_tracking", "bool")
        self._row(f, "Long blink = click", "blink_click", "bool")
        self._row(f, "Webcam number", "camera", "int")
        self._row(f, "Face model (.task)", "face_model",
                  browse=[("MediaPipe model", "*.task"), ("All", "*.*")])
        ttk.Label(f, foreground="#666", justify="left", text=(
            "Ctrl+Alt+E turns eye control on/off. Or say \"Hey Doss, track my eyes\".\n"
            "First use runs a 9-dot calibration; right-click Doss to redo it.\n"
            "Leave the model blank to use models\\face_landmarker.task.")).pack(anchor="w", pady=(6, 0))

    def _tab_general(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="General")
        self._row(f, "Start with Windows", "start_at_login", "bool")
        self._row(f, "Start agent when this app opens", "auto_start_agent", "bool")
        self._row(f, "Check for updates on open", "check_updates", "bool")
        self._row(f, "Personality (system prompt)", "system")

    # ---- actions ----------------------------------------------------------
    def collect(self) -> Settings:
        from dataclasses import replace
        s = replace(self.s)  # keep anything the form doesn't show
        for key, (var, kind) in self.v.items():
            raw = var.get()
            try:
                val = {"bool": bool, "int": int, "float": float}.get(kind, str)(raw)
            except ValueError:
                raise ValueError(f"'{key}' must be a {kind} number.")
            setattr(s, key, val)
        return s

    def save(self, then=None) -> bool:
        from . import voices as V
        choice = self.v["piper_voice"][0].get() if "piper_voice" in self.v else ""
        if choice and not V.is_windows(choice) and not os.path.isfile(choice):
            found = V.find_piper_file(os.path.basename(choice))
            if not found:  # picked a voice that isn't downloaded yet: fetch it, then save
                self._voice_ready(lambda: self.save() and then and then())
                return False
            self.v["piper_voice"][0].set(str(found))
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
        if self.save(then=self._restart_agent):
            self._restart_agent()

    def _restart_agent(self):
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
            self.update_info = up
            self.update_btn.config(text=f"Install update v{up.version}")
            self.update_btn.pack(side="left")
            if updater.can_self_update():
                question = (f"NorwinDoss {up.version} is available (you have {__version__}).\n\n"
                            "Install it now? Doss restarts in a few seconds and keeps your "
                            "settings and models.")
            else:
                question = (f"NorwinDoss {up.version} is available (you have {__version__}).\n\n"
                            "Open the download page?")
            if messagebox.askyesno("Update available", question):
                self.install_update()
        elif manual:
            if err:
                messagebox.showerror("Update check failed", f"Couldn't check for updates:\n{err}")
            else:
                messagebox.showinfo("Up to date", f"You're on the latest version (v{__version__}).")

    def install_update(self):
        up = self.update_info
        if not up:
            return
        if not updater.can_self_update():
            webbrowser.open(up.url)  # running from source: update with git / pip instead
            return
        win = tk.Toplevel(self)
        win.title("Updating NorwinDoss")
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        ttk.Label(win, text=f"Downloading NorwinDoss v{up.version}...").pack(padx=16, pady=(14, 6))
        bar = ttk.Progressbar(win, length=320, maximum=1000)
        bar.pack(padx=16)
        note = ttk.Label(win, text="", foreground="#555")
        note.pack(padx=16, pady=(4, 12))
        cancel = threading.Event()
        ttk.Button(win, text="Cancel", command=cancel.set).pack(pady=(0, 12))
        win.protocol("WM_DELETE_WINDOW", cancel.set)

        def prog(d, t):
            pct = int(d * 1000 / t) if t else 0
            self.after(0, lambda: (bar.config(value=pct),
                                   note.config(text=f"{d / 1e6:.0f} of {t / 1e6:.0f} MB")))

        def work():
            try:
                new_root = updater.prepare(up, prog, cancel.is_set)
            except Exception as e:
                err = e  # `e` is unbound once this block ends; the lambda runs later
                self.after(0, lambda: (win.destroy(), messagebox.showerror(
                    "Update failed", "Update cancelled." if isinstance(err, InterruptedError)
                    else f"Couldn't install the update:\n{err}")))
                return
            self.after(0, lambda: self._finish_update(new_root))

        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, new_root):
        was_on = running_pid() is not None
        stop_agent()  # its files are about to be replaced
        args = ["--updated", __version__] + (["--start-agent"] if was_on else [])
        try:
            updater.launch_swap(new_root, args)
        except OSError as e:
            messagebox.showerror("Update failed", f"Couldn't start the installer:\n{e}")
            if was_on:
                start_agent()
            return
        self.destroy()  # the installer waits for this process to exit

    def refresh(self):
        on = running_pid() is not None
        self.status.config(text="Agent is ON" if on else "Agent is OFF",
                           foreground="#1a8a3a" if on else "#a33")
        self.toggle.config(text="Turn agent OFF" if on else "Turn agent ON")
        self.after(2000, self.refresh)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # --apply-update first: everything after its arguments belongs to the relaunch.
    if "--apply-update" in argv:  # this is the new version installing itself
        return updater.run_apply_update(argv)
    if "--self-test" in argv:
        from . import selftest
        return selftest.run(argv)
    if "--agent-child" in argv:
        return run_agent_child()
    if "--agent" in argv:
        return run_agent()
    if "--start-agent" in argv:  # e.g. right after an update
        start_agent()
    updated_from = argv[argv.index("--updated") + 1] if "--updated" in argv[:-1] else None
    if updated_from:  # the installer has finished; drop the unpacked download
        updater.cleanup()
    SettingsWindow(check_now="--check-updates" in argv, updated_from=updated_from).mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
