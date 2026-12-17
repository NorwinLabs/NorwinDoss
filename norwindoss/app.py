"""Glue between Doss's on-screen island, the assistant, voice and eye control."""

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
    from .gui import Shell
    from .voice import DEFAULT_WAKE_WORDS, Listener, Speaker

    # pythonw.exe has no console; make stray prints harmless.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    # One question at a time: typed and spoken questions share one model and one
    # conversation, and llama.cpp can't answer two at once.
    busy = threading.Lock()
    stopping = threading.Event()
    speaker, speaker_problem = None, ""
    if args.voice:
        try:
            speaker = Speaker(args.piper_voice, args.voice_speed, args.voice_pitch,
                              args.voice_volume)
        except SystemExit as e:  # no voice engine: keep going, reply in text only
            speaker_problem = str(e)
    eyes = EyeControl(args)
    def submit(text):
        threading.Thread(target=ask, args=(text,), daemon=True).start()

    ui = Shell(submit, on_reset=assistant.reset, on_quit=lambda: (stopping.set(), eyes.shutdown()),
               voice=args.voice,
               menu_items=[("Eye control on/off   (Ctrl+Alt+E)", lambda: eyes.toggle()),
                           ("Calibrate eye control", lambda: eyes.calibrate()),
                           ("Eye tracking view", lambda: eyes.show_view()),
                           ("Settings, setup & updates...", open_settings)])
    eyes.attach(ui)
    listener_box = {}

    def level():
        lst = listener_box.get("l")
        return lst.level if lst else 0.0

    def transcript():
        lst = listener_box.get("l")
        return lst.partial if lst else ""

    hello = ("Hi, I'm Doss. " + ('Say "Hey Doss" or click' if args.voice else "Click") +
             " here to type. Right-click for options.")
    problem = start_island(ui, submit, level, transcript) if not args.no_overlay else "off"
    if problem:
        ui.show_chat_window("" if problem == "off" else f"(Glass island unavailable: {problem})")
    ui.say(speaker_problem or hello)
    writer = _BubbleWriter(ui)

    def ask(text):
        if not busy.acquire(blocking=False):
            ui.say("One moment, I'm still answering.")
            return
        try:
            if ui.view:
                ui.view.set_question(text)
            ui.set_state("thinking")
            writer.begin()
            run_turn(assistant, text, out=writer, speaker=speaker,
                     on_speak=lambda: ui.set_state("speaking"))
        except Exception as e:
            ui.say(f"Sorry, something went wrong: {e}")
        finally:
            ui.set_state("sleeping" if args.voice else "idle")
            busy.release()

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
                        ui.say(str(e).splitlines()[0] + " Right-click me, then Settings, setup "
                               "& updates, to download it.")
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
                       commands={**eyes.voice_commands(), **voice_tuning_commands(speaker)},
                       turn_lock=busy)

        threading.Thread(target=voice_thread, daemon=True).start()

    if args.eye_tracking:
        ui.after(800, lambda: eyes.set(True))
    ui.mainloop()
    eyes.shutdown()
    return 0


def voice_tuning_commands(speaker) -> dict:
    """ "Hey Doss, talk faster" and friends. Changes stick (saved to settings)."""
    if speaker is None:
        return {}
    from .settings import Settings

    def change(attr, factor=None, value=None, said=""):
        def run():
            cur = getattr(speaker, attr)
            new = value if value is not None else cur * factor
            speaker.tune(**{attr: new})
            try:
                s = Settings.load()
                setattr(s, "voice_" + attr, round(getattr(speaker, attr), 2))
                s.save()
            except OSError:
                pass
            return said if getattr(speaker, attr) != cur else "That's as far as I go."
        return run

    cmds = {}
    for p in ("talk faster", "speak faster", "speed up", "talk quicker", "faster please"):
        cmds[p] = change("speed", 1.15, said="Okay, I'll talk faster.")
    for p in ("talk slower", "speak slower", "slow down", "slower please"):
        cmds[p] = change("speed", 1 / 1.15, said="Okay, I'll talk slower.")
    for p in ("talk normally", "normal speed", "normal voice", "reset your voice"):
        cmds[p] = lambda: (speaker.tune(1.0, 1.0, 1.0), _save_voice(1.0, 1.0, 1.0), "Back to normal.")[-1]
    for p in ("talk louder", "speak louder", "louder", "speak up"):
        cmds[p] = change("volume", 1.25, said="Okay, louder.")
    for p in ("talk quieter", "speak quieter", "quieter", "talk softer", "speak softer"):
        cmds[p] = change("volume", 0.8, said="Okay, quieter.")
    for p in ("deeper voice", "lower your voice", "lower voice", "talk deeper"):
        cmds[p] = change("pitch", 0.93, said="Like this?")
    for p in ("higher voice", "raise your voice pitch", "talk higher"):
        cmds[p] = change("pitch", 1.07, said="Like this?")
    return cmds


def _save_voice(speed, pitch, volume):
    from .settings import Settings
    try:
        s = Settings.load()
        s.voice_speed, s.voice_pitch, s.voice_volume = speed, pitch, volume
        s.save()
    except OSError:
        pass


def start_island(ui, submit, level, transcript) -> str:
    """Start the glass island as Doss's face. Returns "" or why it couldn't start."""
    if sys.platform != "win32":
        return "Windows only"
    try:
        from .island import Island
        isl = Island(on_submit=submit, on_menu=lambda: ui.post(ui.popup_menu),
                     level_fn=level, transcript_fn=transcript)
        isl.start()
        isl.ready.wait(5)
    except Exception as e:  # numpy/Pillow missing, ...
        return str(e) or type(e).__name__
    if isl.error is not None or not isl.ready.is_set():
        return str(isl.error or "didn't start")
    ui.view = isl
    return ""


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
        self.view = None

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

    def show_view(self) -> str:
        """Open (or bring forward) the live eye-tracking view."""
        t = self._tracker()
        if t is None:
            return "Eye tracking isn't set up yet."
        from .eyeview import EyeView
        if self.view is not None and self.view.winfo_exists():
            self.view.lift()
            return "Here's what I see."
        t.refresh_monitors()
        self.view = EyeView(self.ui, t, on_toggle=self.toggle, on_calibrate=self.calibrate)
        return "Here's what I see."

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
        view = on_ui(self.show_view)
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
        for p in ("show my eyes", "show eye tracking", "show me my eyes", "eye tracking view",
                  "show the eye tracking", "show me the eye tracking", "how are you tracking my eyes"):
            cmds[p] = view
        return cmds
