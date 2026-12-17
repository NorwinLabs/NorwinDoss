"""Command-line chat interface."""

import argparse
import contextlib
import os
import sys
import time
from pathlib import Path
from typing import Optional

from . import offline
from .assistant import DEFAULT_SYSTEM, Assistant
from .voice import (DEFAULT_WAKE_WORDS, Listener, Speaker, command_key, split_sentences,
                    strip_wake)
from .backends import LlamaCppBackend, OllamaBackend

HELP = """Commands:
  /reset         clear the conversation
  /save FILE     save the conversation to FILE
  /load FILE     load a saved conversation
  /system TEXT   change the system prompt (also resets the conversation)
  /help          show this help
  /quit          exit"""


def build_parser():
    p = argparse.ArgumentParser(prog="norwindoss", description="Offline AI assistant.")
    p.add_argument("--backend", choices=["llama-cpp", "ollama"], default="llama-cpp")
    p.add_argument("--model", help="GGUF path (llama-cpp) or model name (ollama). "
                   "Defaults to $NORWINDOSS_MODEL, or the only .gguf in ./models.")
    p.add_argument("--ollama-host", default="http://127.0.0.1:11434")
    p.add_argument("--ctx", type=int, default=4096, help="context window in tokens")
    p.add_argument("--max-tokens", type=int, default=512)
    p.add_argument("--temperature", type=float, default=0.7)
    p.add_argument("--threads", type=int, default=None)
    p.add_argument("--gpu-layers", type=int, default=0)
    p.add_argument("--system", default=DEFAULT_SYSTEM)
    p.add_argument("--voice", action="store_true",
                   help="talk instead of type (offline Vosk speech-to-text + Piper/eSpeak TTS)")
    p.add_argument("--vosk-model", default=os.environ.get("VOSK_MODEL") or find_path("models/vosk"),
                   help="path to an unzipped Vosk model directory")
    p.add_argument("--piper-voice", default=os.environ.get("PIPER_VOICE"),
                   help="Piper .onnx voice, or windows:<name> for a built-in Windows voice")
    p.add_argument("--voice-speed", type=float, default=1.0, help="speaking speed (0.6-1.8, 1 = normal)")
    p.add_argument("--voice-pitch", type=float, default=1.0, help="voice pitch (0.8-1.25, Piper voices)")
    p.add_argument("--voice-volume", type=float, default=1.0, help="voice volume (0.2-1.5)")
    p.add_argument("--wake-word", action="append",
                   help="name that wakes the assistant, said as \"Hey <name>\" (repeatable; default: doss and near-sounds)")
    p.add_argument("--awake-secs", type=float, default=8.0,
                   help="silence before going back to sleep")
    p.add_argument("--no-overlay", action="store_true",  # glass island off: plain window
                   help="no glass island at the top of the screen; use a plain chat window")
    p.add_argument("--eye-tracking", action="store_true",
                   help="GUI: move the mouse cursor with your eyes (webcam); Ctrl+Alt+E toggles")
    p.add_argument("--camera", type=int, default=0, help="webcam index for eye tracking")
    p.add_argument("--blink-click", action="store_true",
                   help="eye tracking: a deliberate ~half-second blink clicks")
    p.add_argument("--face-model", default=os.environ.get("FACE_MODEL")
                   or find_path("models/face_landmarker.task"),
                   help="MediaPipe face_landmarker.task file for eye tracking")
    p.add_argument("--gui", action="store_true",
                   help="show the on-screen desktop companion (add --voice for hands-free)")
    p.add_argument("--install-startup", action="store_true",
                   help="Windows: launch the companion automatically at login, then exit")
    p.add_argument("--uninstall-startup", action="store_true",
                   help="Windows: remove the login launcher, then exit")
    p.add_argument("-p", "--prompt", help="answer one prompt and exit")
    return p


def find_path(rel: str) -> str:
    """Resolve a relative path: the cwd, then the app folder, then downloaded models."""
    from .settings import search_dirs
    for base in search_dirs():
        if (base / rel).exists():
            return str(base / rel)
    return rel


def resolve_model(args) -> str:
    model = args.model or os.environ.get("NORWINDOSS_MODEL")
    if model:
        return model
    if args.backend == "llama-cpp":
        from .settings import search_dirs
        found = sorted({p.resolve() for d in search_dirs() for p in (d / "models").glob("*.gguf")})
        if len(found) == 1:
            return str(found[0])
        raise SystemExit(
            "No chat model chosen yet. Open NorwinDoss Settings -> Setup and download one, "
            "or put exactly one .gguf file in the models folder."
            if not found else
            "Several .gguf models found; choose one in Settings -> Model (or --model PATH)."
        )
    raise SystemExit("Pass --model NAME for the ollama backend (e.g. --model llama3.2).")


def make_backend(args):
    model = resolve_model(args)
    if args.backend == "ollama":
        return OllamaBackend(model, args.ollama_host)
    if not Path(model).is_file():
        raise SystemExit(f"Model file not found: {model}")
    return LlamaCppBackend(model, args.ctx, args.threads, args.gpu_layers)


def run_turn(assistant: Assistant, text: str, out=sys.stdout, speaker=None, on_speak=None) -> None:
    reply = assistant.ask(text)
    for piece in reply if speaker is None else _tee(reply, speaker, on_speak):
        out.write(piece)
        out.flush()
    out.write("\n")


def _tee(reply, speaker, on_speak=None):
    """Yield text chunks unchanged, speaking each finished sentence along the way."""
    buf = ""
    for piece in reply:
        yield piece
        buf += piece
        sentences = list(split_sentences([buf]))
        # Everything but the trailing fragment is complete.
        if len(sentences) > 1:
            for s in sentences[:-1]:
                (on_speak or (lambda: None))()
                speaker.say(s)
            buf = sentences[-1]
    if buf.strip():
        (on_speak or (lambda: None))()
        speaker.say(buf.strip())


def voice_loop(assistant: Assistant, listener, speaker, wake_words=None, awake_secs=8.0,
               on_state=lambda state: None, out=None, stop=lambda: False,
               commands=None, turn_lock=None) -> None:
    """Sleep until "Hey Doss", then hold a conversation until `awake_secs` of silence.

    `commands` maps spoken phrases (lowercase) to callables returning a reply to say.
    `turn_lock` is held while the conversation changes, so typed questions (the
    companion's text box) never run on the model at the same time as spoken ones.
    """
    wake_words = wake_words or list(DEFAULT_WAKE_WORDS)
    commands = commands or {}
    turn_lock = turn_lock or contextlib.nullcontext()
    print(f"NorwinDoss voice mode (offline). Say 'Hey {wake_words[0].title()}' to wake me. "
          "Ctrl+C exits.")
    while not stop():
        try:
            print("\n[sleeping... say the wake word]")
            on_state("sleeping")
            listener.wait_for_wake(wake_words)
            on_state("speaking")
            speaker.say("Yes?")
            while not stop():
                print("[listening...]")
                on_state("listening")
                heard = listener.listen(timeout=awake_secs)
                if heard is None:
                    break  # silence: back to sleep
                # Allow "hey doss, what time is it" - drop the wake phrase itself.
                heard = strip_wake(heard, wake_words)
                if not heard:
                    continue
                print(f"you> {heard}")
                cmd = heard.lower().strip(" .")
                if cmd not in commands:
                    cmd = command_key(heard)
                if cmd in commands:
                    on_state("speaking")
                    speaker.say(commands[cmd]() or "Done.")
                    continue
                if cmd in ("quit", "exit", "goodbye", "shut down"):
                    speaker.say("Goodbye.")
                    return
                if cmd in ("sleep", "go to sleep", "stop"):
                    speaker.say("Going to sleep.")
                    break
                if cmd in ("reset", "clear conversation"):
                    with turn_lock:
                        assistant.reset()
                    speaker.say("Conversation cleared.")
                    continue
                print("bot> ", end="", flush=True)
                on_state("thinking")
                with turn_lock:  # waits if a typed question is still being answered
                    run_turn(assistant, heard, out=out or sys.stdout, speaker=speaker,
                             on_speak=lambda: on_state("speaking"))
        except KeyboardInterrupt:
            print()
            return
        except Exception as e:
            print(f"\n[error: {e}]")
            on_state("sleeping")
            for _ in range(30):  # e.g. microphone unplugged: wait, then listen again
                if stop():
                    return
                time.sleep(0.1)


def repl(assistant: Assistant) -> None:
    print("NorwinDoss (offline). Type /help for commands.")
    while True:
        try:
            line = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, rest = line.partition(" ")
            rest = rest.strip()
            if cmd in ("/quit", "/exit"):
                return
            elif cmd == "/help":
                print(HELP)
            elif cmd == "/reset":
                assistant.reset()
                print("Conversation cleared.")
            elif cmd == "/system" and rest:
                assistant.system = rest
                assistant.reset()
                print("System prompt updated.")
            elif cmd in ("/save", "/load") and rest:
                try:
                    (assistant.save if cmd == "/save" else assistant.load)(Path(rest))
                    print("Done.")
                except (OSError, ValueError) as e:
                    print(f"Error: {e}")
            else:
                print("Unknown command or missing argument. /help for help.")
            continue
        print("bot> ", end="", flush=True)
        try:
            run_turn(assistant, line)
        except KeyboardInterrupt:
            print("\n[interrupted]")
        except Exception as e:
            print(f"\n[error: {e}]")


def main(argv: Optional[list] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = build_parser().parse_args(argv)
    if args.install_startup or args.uninstall_startup:
        from . import winstartup
        if args.install_startup:
            winstartup.install([a for a in argv if a != "--install-startup"])
        else:
            winstartup.uninstall()
        return 0
    offline.install()  # nothing below can reach beyond this machine
    try:
        backend = make_backend(args)
    except (SystemExit, Exception) as e:
        if not args.gui:
            raise
        # The companion should still start (and listen) so it can say what's wrong,
        # rather than crash at login and be restarted over and over.
        from .backends import SetupBackend
        backend = SetupBackend(str(e), engine_failed=not isinstance(e, SystemExit))
    assistant = Assistant(
        backend,
        system=args.system,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        context_tokens=args.ctx,
    )
    if args.gui:
        from .app import run_gui
        return run_gui(args, assistant)
    if args.voice:
        voice_loop(assistant, Listener(args.vosk_model),
                   Speaker(args.piper_voice, args.voice_speed, args.voice_pitch, args.voice_volume),
                   args.wake_word, args.awake_secs)
    elif args.prompt:
        try:
            run_turn(assistant, args.prompt)
        except KeyboardInterrupt:
            print("\n[interrupted]")
            return 130
        except Exception as e:
            print(f"\n[error: {e}]", file=sys.stderr)
            return 1
    else:
        repl(assistant)
    return 0


if __name__ == "__main__":
    sys.exit(main())
