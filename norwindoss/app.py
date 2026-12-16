"""Glue between the desktop companion window, the assistant, and (optionally) voice."""

import io
import os
import sys
import threading

from .assistant import Assistant


class _BubbleWriter(io.TextIOBase):
    """File-like sink that streams reply text into the speech bubble."""

    def __init__(self, ui):
        self.ui, self.started = ui, False

    def begin(self):
        self.started = False

    def write(self, text):
        if text.strip() or self.started:
            if not self.started:
                self.ui.say("")
                self.started = True
            self.ui.append(text)
        return len(text)

    def flush(self):
        pass


def run_gui(args, assistant: Assistant) -> int:
    from .cli import run_turn, voice_loop
    from .gui import Companion
    from .voice import DEFAULT_WAKE_WORDS, Listener, Speaker

    # pythonw.exe has no console; make stray prints harmless.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    busy = threading.Lock()
    stopping = threading.Event()
    speaker, speaker_problem = None, ""
    if args.voice:
        try:
            speaker = Speaker(args.piper_voice)
        except SystemExit as e:  # no voice engine: keep going, reply in text only
            speaker_problem = str(e)
    eyes = EyeControl(args)
    ui = Companion(lambda t: threading.Thread(target=ask, args=(t,), daemon=True).start(),
                   on_reset=assistant.reset, on_quit=lambda: (stopping.set(), eyes.shutdown()),
                   voice=args.voice,
                   menu_items=[("Eye control on/off   (Ctrl+Alt+E)", lambda: eyes.toggle()),
                               ("Calibrate eye control", lambda: eyes.calibrate()),
                               ("Settings, setup & updates...", open_settings)])
    eyes.attach(ui)
    if speaker_problem:
        ui.say(speaker_problem)
    writer = _BubbleWriter(ui)
    listener_box = {}

    def ask(text):
        if not busy.acquire(blocking=False):
            ui.say("One moment, I'm still answering.")
            return
        try:
            ui.set_state("thinking")
            writer.begin()
            run_turn(assistant, text, out=writer, speaker=speaker,
                     on_speak=lambda: ui.set_state("speaking"))
        except Exception as e:
            ui.say(f"Sorry, something went wrong: {e}")
        finally:
            ui.set_state("sleeping" if args.voice else "idle")
            busy.release()

    if args.voice and not args.no_overlay:
        from .overlay import ListeningOverlay

        def level():
            lst = listener_box.get("l")
            return lst.level if lst else 0.0

        def transcript():
            lst = listener_box.get("l")
            return lst.partial if lst else ""

        overlay = ListeningOverlay(ui, level=level, transcript=transcript)
        ui.state_listeners.append(overlay.show)

    if args.voice:
        def voice_thread():
            # Keep trying, so Doss starts listening as soon as the speech model is
            # downloaded or a microphone is plugged in - no restart needed.
            told = False
            while not stopping.is_set():
                try:
                    listener = Listener(_vosk_path(args.vosk_model))
                    break
                except SystemExit as e:
                    if not told:
                        ui.say(str(e).splitlines()[0] + " Right-click me -> Settings -> Setup "
                               "to download it.")
                        told = True
                    stopping.wait(10)
            else:
                return
            listener_box["l"] = listener

            def on_state(state):
                if state == "thinking":
                    writer.begin()  # next reply starts a fresh bubble
                if state == "listening":
                    listener.partial = ""
                ui.set_state(state)

            voice_loop(assistant, listener, speaker or _Silent(),
                       args.wake_word or list(DEFAULT_WAKE_WORDS),
                       args.awake_secs, on_state=on_state, out=writer, stop=stopping.is_set,
                       commands=eyes.voice_commands())

        threading.Thread(target=voice_thread, daemon=True).start()

    if args.eye_tracking:
        ui.after(800, lambda: eyes.set(True))
    ui.mainloop()
    eyes.shutdown()
    return 0


def _vosk_path(configured: str) -> str:
    """The configured Vosk folder, or one downloaded since Doss started."""
    from pathlib import Path
    from .cli import find_path
    if configured and Path(configured).is_dir():
        return configured
    return find_path("models/vosk")


class _Silent:
    """Speaker used when no voice engine is available."""

    def say(self, text):
        pass


def open_settings():
    """Open the settings window (a separate process: the agent stays offline)."""
    import subprocess
    from .launcher import settings_command
    try:
        subprocess.Popen(settings_command())
    except OSError:
        pass


class EyeControl:
    """Companion-side glue for eye tracking: menu, hotkey, voice and calibration."""

    def __init__(self, args):
        self.args = args
        self.ui = None
        self.tracker = None

    def attach(self, ui):
        self.ui = ui
        from .eyetrack import start_hotkey
        start_hotkey(lambda: ui.post(self.toggle))

    def _tracker(self):
        """The tracker, or None after telling the user what's missing."""
        if self.tracker is None:
            from .eyetrack import EyeTracker
            t = EyeTracker(self.args.face_model, self.args.camera, self.args.blink_click,
                           on_status=self._status)
            err = t.problem()
            if err:
                self.ui.say(err)
                return None
            self.tracker = t
        return self.tracker

    def _status(self, msg):  # may be called from the camera thread
        self.ui.say(msg)
        self.ui.post(self._refresh_badge)

    def _refresh_badge(self):
        on = bool(self.tracker and self.tracker.enabled)
        self.ui.set_badge("\u25c9 Eye control" if on else "")

    # ---- actions (Tk thread) -------------------------------------------------
    def set(self, on: bool) -> str:
        t = self._tracker()
        if t is None:
            return "Eye tracking isn't set up yet. Details are in my speech bubble."
        if on:
            t.refresh_monitors()  # a screen may have been plugged in or removed
        if on and t.mapper is None:
            self.calibrate()
            return "Let's calibrate first. Follow the dots with your eyes."
        t.set_enabled(on)
        self._refresh_badge()
        if on:
            self.ui.say("Eye control is on. Ctrl+Alt+E turns it off; moving the mouse "
                        "takes over for a moment.")
            return "Eye control on."
        self.ui.say("Eye control is off.")
        return "Eye control off."

    def toggle(self):
        return self.set(not (self.tracker and self.tracker.enabled))

    def calibrate(self) -> str:
        t = self._tracker()
        if t is None:
            return "Eye tracking isn't set up yet."
        from .eyetrack import run_calibration
        was_on = t.enabled
        t.set_enabled(False)

        def done(ok, msg):
            self.ui.say(msg)
            if ok or was_on:
                t.set_enabled(ok or was_on)
            self._refresh_badge()

        run_calibration(self.ui, t, done)
        return "Look at each dot as it appears."

    def shutdown(self):
        if self.tracker:
            self.tracker.shutdown()

    def voice_commands(self) -> dict:
        """Spoken phrases -> actions. Run on the Tk thread; reply text is spoken."""
        def on_ui(fn):
            def run():
                box, ev = {}, threading.Event()

                def call():
                    try:
                        box["r"] = fn()
                    finally:
                        ev.set()
                self.ui.post(call)
                ev.wait(5)
                return box.get("r", "Okay.")
            return run

        on, off, cal = on_ui(lambda: self.set(True)), on_ui(lambda: self.set(False)), \
            on_ui(self.calibrate)
        cmds = {}
        for p in ("track my eyes", "eye control", "eye control on", "start eye tracking",
                  "eye tracking on", "turn on eye tracking", "turn on eye control",
                  "follow my eyes"):
            cmds[p] = on
        for p in ("stop tracking my eyes", "eye control off", "stop eye tracking",
                  "eye tracking off", "turn off eye tracking", "turn off eye control"):
            cmds[p] = off
        for p in ("calibrate", "calibrate eyes", "calibrate my eyes", "calibrate eye tracking",
                  "calibrate eye control"):
            cmds[p] = cal
        return cmds
