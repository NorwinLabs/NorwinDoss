"""Offline voice I/O using free, open-source engines.

Speech-to-text: Vosk (Apache-2.0)  - https://alphacephei.com/vosk/
Text-to-speech: Piper (MIT/GPL)    - https://github.com/OHF-Voice/piper1-gpl
                falls back to eSpeak NG (GPL) if no Piper voice is given.
Everything runs locally from model files you download once.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


def split_sentences(pieces: Iterable[str]) -> Iterator[str]:
    """Turn a stream of text chunks into complete sentences as they form."""
    buf = ""
    for piece in pieces:
        buf += piece
        parts = _SENTENCE_END.split(buf)
        buf = parts.pop()
        for s in parts:
            if s.strip():
                yield s.strip()
    if buf.strip():
        yield buf.strip()


# Speech recognizers often mishear short names, so accept near-sounds too.
DEFAULT_WAKE_WORDS = ("doss", "dos", "dose", "boss", "toss", "dawn's")
# Greetings said before the name ("Hey Doss"); dropped from what follows.
WAKE_PREFIXES = ("hey", "hi", "okay", "ok")


def heard_wake(text: str, words: Iterable[str] = DEFAULT_WAKE_WORDS) -> bool:
    """True if any wake word appears as a whole word in recognized text."""
    heard = re.findall(r"[\w']+", text.lower())
    return any(w in heard for w in words)


def wake_grammar(words: Iterable[str]) -> List[str]:
    """Vosk phrase list for the wake detector: "hey doss", "doss", ... and [unk]."""
    words = list(words)
    return [f"{p} {w}" for p in WAKE_PREFIXES for w in words] + words + ["[unk]"]


# How free-form recognition tends to spell the greeting ("hay dos what time is it").
_GREETING_SOUNDS = set(WAKE_PREFIXES) | {"hay", "hei", "a", "he", "say"}


def strip_wake(text: str, words: Iterable[str] = DEFAULT_WAKE_WORDS) -> str:
    """Remove a leading "hey doss" / "doss" so only the request remains.

    Greeting-like words are dropped only when a wake word comes right after them,
    so "a quick question" or "hey, what's up" stay as they are.
    """
    words = set(words)
    toks = text.split()
    cut = 0
    for i, tok in enumerate(toks):
        t = tok.lower().strip(",.!?")
        if t in words:
            cut = i + 1
        elif t not in _GREETING_SOUNDS:
            break
    return " ".join(toks[cut:])


def _rms(data) -> float:
    """Loudness of a block of 16-bit audio, 0..1."""
    try:
        import numpy as np
        a = np.frombuffer(bytes(data), dtype=np.int16).astype(np.float32)
        return float(np.sqrt(np.mean(a * a))) / 32768.0 if a.size else 0.0
    except ImportError:
        return 0.0


class Listener:
    """Microphone -> text with Vosk. Returns one utterance per call."""

    def __init__(self, model_dir: str, sample_rate: int = 16000):
        try:
            import sounddevice
            import vosk
        except ImportError as e:
            raise SystemExit(
                "Voice input needs: pip install vosk sounddevice\n"
                "(and PortAudio: sudo apt install libportaudio2)"
            ) from e
        if not Path(model_dir).is_dir():
            raise SystemExit(
                f"Vosk model not found: {model_dir}\n"
                "Download e.g. vosk-model-small-en-us-0.15 from "
                "https://alphacephei.com/vosk/models and unzip it."
            )
        vosk.SetLogLevel(-1)
        self._sd = sounddevice
        self._model = vosk.Model(model_dir)
        self._vosk = vosk
        self.rate = sample_rate
        # Live values the on-screen overlay reads (written by the audio thread).
        self.level = 0.0     # mic loudness 0..1
        self.partial = ""    # words recognised so far in the current utterance

    def wait_for_wake(self, words: Iterable[str] = DEFAULT_WAKE_WORDS) -> None:
        """Block (using almost no CPU) until a wake word is heard."""
        import json

        words = list(words)
        # A tiny grammar makes detection fast and cuts false triggers from speech.
        rec = self._vosk.KaldiRecognizer(self._model, self.rate, json.dumps(wake_grammar(words)))
        with self._sd.RawInputStream(
            samplerate=self.rate, blocksize=2000, dtype="int16", channels=1
        ) as stream:
            while True:
                data, _ = stream.read(2000)
                self.level = _rms(data)
                if rec.AcceptWaveform(bytes(data)):
                    text = json.loads(rec.Result()).get("text", "")
                else:
                    text = json.loads(rec.PartialResult()).get("partial", "")
                if heard_wake(text, words):
                    return

    def listen(self, timeout: Optional[float] = None) -> Optional[str]:
        """Return one spoken utterance, or None if nothing is said within `timeout` seconds."""
        import json
        import time

        rec = self._vosk.KaldiRecognizer(self._model, self.rate)
        start = time.monotonic()
        self.partial = ""
        # Small blocks (0.1 s) keep the on-screen sound meter lively.
        with self._sd.RawInputStream(
            samplerate=self.rate, blocksize=1600, dtype="int16", channels=1
        ) as stream:
            while True:
                data, _ = stream.read(1600)
                self.level = _rms(data)
                if rec.AcceptWaveform(bytes(data)):
                    text = json.loads(rec.Result()).get("text", "").strip()
                    if text:
                        self.partial, self.level = text, 0.0
                        return text
                else:
                    partial = json.loads(rec.PartialResult()).get("partial", "")
                    if partial:
                        self.partial = partial
                        start = time.monotonic()  # still mid-sentence; don't time out
                if timeout is not None and time.monotonic() - start > timeout:
                    self.level = 0.0
                    return None


_POLITE_START = ("can you ", "could you ", "would you ", "will you ", "please ", "can you please ",
                 "could you please ", "i want you to ", "i'd like you to ")
_POLITE_END = (" please", " a little bit", " a little", " a bit", " for me", " now")


def command_key(heard: str) -> str:
    """A spoken request reduced to its command phrase: "could you talk a bit faster
    please" -> "talk faster". Only trims politeness around the edges."""
    cmd = " ".join(heard.lower().replace(",", " ").split()).strip(" .!?")
    changed = True
    while changed:
        changed = False
        for p in sorted(_POLITE_START, key=len, reverse=True):
            if cmd.startswith(p):
                cmd, changed = cmd[len(p):], True
        for p in sorted(_POLITE_END, key=len, reverse=True):
            if cmd.endswith(p):
                cmd, changed = cmd[:-len(p)], True
    return cmd.replace(" a bit ", " ").replace(" a little ", " ").strip()


class Speaker:
    """Text -> speech. Tries, in order:

    1. Piper in-process (natural neural voice; works inside the packaged exe),
    2. the `piper` command line,
    3. eSpeak NG,
    4. Windows' built-in voice (always there on Windows, so Doss can always talk).

    `voice` is a Piper .onnx path or "windows:<name>" for a built-in Windows voice.
    speed (1 = normal), pitch (1 = natural; Piper voices only) and volume (1 = normal)
    can be changed at any time with `tune`.
    """

    def __init__(self, voice: Optional[str] = None, speed: float = 1.0, pitch: float = 1.0,
                 volume: float = 1.0):
        from . import voices as V
        self.piper_voice = voice
        self._voice = None   # in-process PiperVoice
        self._sapi = None    # Windows speech process
        self.engine = ""
        self.speed, self.pitch, self.volume = 1.0, 1.0, 1.0
        if V.is_windows(voice or "") and sys.platform == "win32":
            self._sapi = _WindowsVoice(V.windows_name(voice))
            self.engine = "windows"
            voice = None
        if voice and not Path(voice).is_file():
            voice = None  # a stale path shouldn't stop Doss from talking
        if voice:
            try:
                self._voice = _load_piper(voice)
                self.engine = "piper"
            except Exception:
                if shutil.which("piper"):
                    self.engine = "piper-cli"
        if not self.engine and (shutil.which("espeak-ng") or shutil.which("espeak")):
            self.engine = "espeak"
        if not self.engine and sys.platform == "win32":
            self._sapi = _WindowsVoice()
            self.engine = "windows"
        if not self.engine:
            raise SystemExit(
                "No text-to-speech voice. Download one in Settings -> Setup, pass "
                "--piper-voice VOICE.onnx, or install espeak-ng."
            )
        self.tune(speed, pitch, volume)

    def tune(self, speed: Optional[float] = None, pitch: Optional[float] = None,
             volume: Optional[float] = None) -> None:
        from . import voices as V
        if speed is not None:
            self.speed = V.clamp(speed, V.SPEED)
        if pitch is not None:
            self.pitch = V.clamp(pitch, V.PITCH)
        if volume is not None:
            self.volume = V.clamp(volume, V.VOLUME)
        if self._sapi:
            self._sapi.configure(rate=V.sapi_rate(self.speed),
                                 volume=int(min(100, self.volume * 100)))

    def say(self, text: str) -> None:
        if not text.strip():
            return
        if self.engine == "piper":
            import numpy as np
            import sounddevice as sd
            from . import voices as V
            try:
                from piper_tts import SynthesisConfig
            except ImportError:
                from piper import SynthesisConfig
            base = getattr(getattr(self._voice, "config", None), "length_scale", None) or 1.0
            cfg = SynthesisConfig(length_scale=V.piper_length_scale(base, self.speed, self.pitch),
                                  volume=self.volume)
            chunks = list(self._voice.synthesize(text, syn_config=cfg))
            if chunks:
                audio = np.concatenate([c.audio_float_array for c in chunks])
                audio = np.clip(V.resample_pitch(audio, self.pitch), -1, 1).astype(np.float32)
                play_blocking(sd, audio, chunks[0].sample_rate)
        elif self.engine == "piper-cli":
            with tempfile.TemporaryDirectory() as d:
                out = Path(d) / "out.wav"
                subprocess.run(
                    ["piper", "--model", self.piper_voice, "-f", str(out),
                     "--length_scale", f"{1 / self.speed:.3f}"],
                    input=text.encode(), check=True, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                _play_wav(out)
        elif self.engine == "espeak":
            exe = shutil.which("espeak-ng") or shutil.which("espeak")
            subprocess.run([exe, "-s", str(int(175 * self.speed)),
                            "-p", str(int(50 * self.pitch)), text], check=False)
        else:
            self._sapi.say(text)


def play_blocking(sd, audio, rate: int) -> None:
    """Play and return only once the output stream is fully closed, in this thread.

    sd.play() closes its stream later on a PortAudio thread; opening the microphone
    right after (as Doss does after speaking) could then hit a half-closed stream:
    "Invalid stream pointer" errors or an access-violation crash.
    """
    with sd.OutputStream(samplerate=rate, channels=1, dtype="float32") as out:
        out.write(audio.reshape(-1, 1))


def _load_piper(model: str):
    try:
        from piper_tts import PiperVoice
    except ImportError:
        from piper import PiperVoice
    return PiperVoice.load(model)


class _WindowsVoice:
    """Windows' built-in speech (System.Speech) in one long-lived, hidden PowerShell."""

    SCRIPT = (
        "[Console]::InputEncoding=[Text.Encoding]::UTF8;"
        "Add-Type -AssemblyName System.Speech;"
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "while(($l=[Console]::In.ReadLine()) -ne $null){"
        "if($l.StartsWith('#VOICE ')){try{$s.SelectVoice($l.Substring(7))}catch{}}"
        "elseif($l.StartsWith('#RATE ')){$s.Rate=[int]$l.Substring(6)}"
        "elseif($l.StartsWith('#VOL ')){$s.Volume=[int]$l.Substring(5)}"
        "elseif($l.Length){$s.Speak($l)};"
        "[Console]::Out.WriteLine('ok');[Console]::Out.Flush()}"
    )

    def __init__(self, name: str = ""):
        self._p = None
        self._config = {"VOICE": name} if name else {}
        try:
            self._proc()  # start now, so the first reply isn't delayed
        except OSError:
            pass

    def configure(self, rate: Optional[int] = None, volume: Optional[int] = None) -> None:
        if rate is not None:
            self._config["RATE"] = str(int(rate))
        if volume is not None:
            self._config["VOL"] = str(int(volume))
        for k in ("RATE", "VOL"):
            if k in self._config:
                self._line(f"#{k} {self._config[k]}")

    def _proc(self):
        if self._p is None or self._p.poll() is not None:
            self._p = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", self.SCRIPT],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=0x08000000,  # no console window
            )
            for k, v in self._config.items():  # a new process: re-apply voice/rate/volume
                self._p.stdin.write(f"#{k} {v}\n".encode("utf-8"))
                self._p.stdin.flush()
                self._p.stdout.readline()
        return self._p

    def _line(self, line: str) -> None:
        p = self._proc()
        try:
            p.stdin.write((line + "\n").encode("utf-8"))
            p.stdin.flush()
            p.stdout.readline()  # 'ok' once done (speaking waits until finished)
        except OSError:
            self._p = None

    def say(self, text: str) -> None:
        # Lines starting with '#' are settings commands to the speech process.
        self._line(" ".join(text.split()).lstrip("#").strip())


def _play_wav(path: Path) -> None:
    import numpy as np
    import sounddevice as sd

    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    play_blocking(sd, audio.astype(np.float32) / 32768, rate)
