"""Offline voice I/O using free, open-source engines.

Speech-to-text: Vosk (Apache-2.0)  - https://alphacephei.com/vosk/
Text-to-speech: Piper (MIT/GPL)    - https://github.com/OHF-Voice/piper1-gpl
                falls back to eSpeak NG (GPL) if no Piper voice is given.
Everything runs locally from model files you download once.
"""

import re
import shutil
import subprocess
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

    def listen(self) -> str:
        import json

        rec = self._vosk.KaldiRecognizer(self._model, self.rate)
        with self._sd.RawInputStream(
            samplerate=self.rate, blocksize=4000, dtype="int16", channels=1
        ) as stream:
            while True:
                data, _ = stream.read(4000)
                if rec.AcceptWaveform(bytes(data)):
                    text = json.loads(rec.Result()).get("text", "").strip()
                    if text:
                        return text


class Speaker:
    """Text -> speech through Piper (preferred) or eSpeak NG."""

    def __init__(self, piper_voice: Optional[str] = None):
        self.piper_voice = piper_voice
        if piper_voice:
            if not shutil.which("piper"):
                raise SystemExit("Piper not found. Install it with: pip install piper-tts")
            if not Path(piper_voice).is_file():
                raise SystemExit(
                    f"Piper voice not found: {piper_voice}\n"
                    "Download a .onnx voice (+ .onnx.json) from "
                    "https://huggingface.co/rhasspy/piper-voices"
                )
        elif not (shutil.which("espeak-ng") or shutil.which("espeak")):
            raise SystemExit(
                "No TTS engine. Pass --piper-voice VOICE.onnx or install espeak-ng "
                "(sudo apt install espeak-ng)."
            )

    def say(self, text: str) -> None:
        if not text.strip():
            return
        if self.piper_voice:
            with tempfile.TemporaryDirectory() as d:
                out = Path(d) / "out.wav"
                subprocess.run(
                    ["piper", "--model", self.piper_voice, "-f", str(out)],
                    input=text.encode(), check=True, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                _play_wav(out)
        else:
            exe = shutil.which("espeak-ng") or shutil.which("espeak")
            subprocess.run([exe, text], check=False)


def _play_wav(path: Path) -> None:
    import numpy as np
    import sounddevice as sd

    with wave.open(str(path), "rb") as w:
        rate = w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    sd.play(audio, rate)
    sd.wait()
