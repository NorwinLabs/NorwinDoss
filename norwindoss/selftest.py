"""NorwinDoss.exe --self-test [REPORT]: check that every engine loads on this PC.

Useful after a build (PyInstaller can miss data files) and for diagnosing a
user's machine. Writes one line per check; exit code 0 only if all passed.
"""

import sys
import time
import traceback
from pathlib import Path


class Warn(Exception):
    """Worth reporting, but not a broken install (e.g. no microphone on a build server)."""


def _checks():
    from . import __version__, models
    from .settings import Settings

    s = Settings.load()
    found = {m.key: models.find_installed(m, s) for m in models.CATALOG}

    def chat():
        import llama_cpp
        if not found["brain"]:
            return f"llama-cpp {llama_cpp.__version__} (no chat model downloaded)"
        # Load the real model and have it answer, so we know Doss can think here.
        from .backends import LlamaCppBackend
        t = time.monotonic()
        b = LlamaCppBackend(str(found["brain"]), n_ctx=512)
        loaded = time.monotonic() - t
        t = time.monotonic()
        reply = "".join(b.stream([{"role": "user", "content": "Reply with just the word: ready"}],
                                 0.0, 8)).strip()
        return (f"{Path(found['brain']).name} loads in {loaded:.1f}s, "
                f"answered {reply!r} in {time.monotonic() - t:.1f}s")

    def speech():
        import vosk
        if not found["speech"]:
            return "vosk importable (no speech model downloaded)"
        vosk.SetLogLevel(-1)
        vosk.Model(str(found["speech"]))
        return f"vosk model loads: {found['speech']}"

    def voice():
        from .voice import Speaker
        sp = Speaker(str(found["voice"]) if found["voice"] else None)
        return f"engine: {sp.engine}"

    def microphone():
        import sounddevice as sd
        try:
            dev = sd.query_devices(kind="input")
        except Exception as e:
            raise Warn(f"no microphone found ({e})")
        return f"default input: {dev['name']}"

    def eyes():
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        if not found["eyes"]:
            return f"mediapipe {mp.__version__}, opencv {cv2.__version__} (no face model downloaded)"
        opts = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(found["eyes"])),
                                            running_mode=vision.RunningMode.IMAGE)
        with vision.FaceLandmarker.create_from_options(opts):
            pass
        return f"face landmarker loads (mediapipe {mp.__version__}, opencv {cv2.__version__})"

    def monitors():
        from .monitors import list_monitors
        return ", ".join(f"{m.phys[2]}x{m.phys[3]}" + (" (primary)" if m.primary else "")
                         for m in list_monitors())

    def gui():
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        r.destroy()
        return f"tk {tk.TkVersion}"

    yield "version", lambda: __version__
    for name, fn in [("gui", gui), ("chat", chat), ("speech", speech), ("voice", voice),
                     ("microphone", microphone), ("eyes", eyes), ("monitors", monitors)]:
        yield name, fn


def run(argv) -> int:
    i = argv.index("--self-test")
    report = Path(argv[i + 1]) if len(argv) > i + 1 else Path.cwd() / "NorwinDoss-selftest.txt"
    lines, ok = [], True
    for name, fn in _checks():
        t = time.monotonic()
        try:
            res = f"OK    {name:<11} {fn()}  ({time.monotonic() - t:.1f}s)"
        except Warn as e:
            res = f"WARN  {name:<11} {e}"
        except BaseException as e:  # SystemExit from missing engines counts as a failure too
            ok = False
            res = f"FAIL  {name:<11} {e!r}\n" + "".join(
                "        " + l for l in traceback.format_exc().splitlines(True)[-4:])
        lines.append(res)
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv))
