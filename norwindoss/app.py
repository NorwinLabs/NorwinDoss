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
    speaker = Speaker(args.piper_voice) if args.voice else None
    ui = Companion(lambda t: threading.Thread(target=ask, args=(t,), daemon=True).start(),
                   on_reset=assistant.reset, on_quit=stopping.set, voice=args.voice)
    writer = _BubbleWriter(ui)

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

    if args.voice:
        def voice_thread():
            try:
                listener = Listener(args.vosk_model)
            except SystemExit as e:
                ui.say(str(e))
                return

            def on_state(state):
                if state == "thinking":
                    writer.begin()  # next reply starts a fresh bubble
                ui.set_state(state)

            voice_loop(assistant, listener, speaker, args.wake_word or list(DEFAULT_WAKE_WORDS),
                       args.awake_secs, on_state=on_state, out=writer, stop=stopping.is_set)

        threading.Thread(target=voice_thread, daemon=True).start()

    ui.mainloop()
    return 0
