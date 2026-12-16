"""Doss's voices: a catalog of natural Piper voices to download, the ones already on
this PC, and the voices built into Windows.

A voice choice is stored as one string (Settings.piper_voice): a path to a Piper
`.onnx` file, or `windows:<voice name>` for a built-in Windows voice.
"""

import json
import math
import subprocess
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional

from .models import HF, ModelSpec
from .settings import search_dirs

WINDOWS_PREFIX = "windows:"
PREVIEW_TEXT = "Hi, I'm Doss. This is how I'll sound when I answer you."


class VoiceSpec(NamedTuple):
    id: str          # e.g. en_GB-alan-medium (also the file name)
    label: str       # shown in the picker
    size_mb: int

    @property
    def file_name(self) -> str:
        return self.id + ".onnx"

    def model_spec(self) -> ModelSpec:
        lang, name, quality = self.id.split("-", 2)
        base = f"{HF}/rhasspy/piper-voices/resolve/main/{lang[:2]}/{lang}/{name}/{quality}/{self.id}"
        return ModelSpec("voice:" + self.id, self.label, "a voice for Doss", self.size_mb,
                         [(base + ".onnx", self.file_name), (base + ".onnx.json", self.file_name + ".json")],
                         self.file_name, "piper_voice")


CATALOG: List[VoiceSpec] = [
    VoiceSpec("en_US-lessac-medium", "Lessac (US, neutral) - default", 60),
    VoiceSpec("en_US-amy-medium", "Amy (US, female)", 60),
    VoiceSpec("en_US-kristin-medium", "Kristin (US, female)", 61),
    VoiceSpec("en_US-hfc_female-medium", "HFC (US, female)", 60),
    VoiceSpec("en_US-ryan-high", "Ryan (US, male, high quality)", 115),
    VoiceSpec("en_US-joe-medium", "Joe (US, male)", 60),
    VoiceSpec("en_US-john-medium", "John (US, male)", 61),
    VoiceSpec("en_US-norman-medium", "Norman (US, male, deep)", 61),
    VoiceSpec("en_US-hfc_male-medium", "HFC (US, male)", 60),
    VoiceSpec("en_GB-alan-medium", "Alan (British, male) - butler", 60),
    VoiceSpec("en_GB-northern_english_male-medium", "Northern English (British, male)", 60),
    VoiceSpec("en_GB-jenny_dioco-medium", "Jenny (British, female)", 60),
    VoiceSpec("en_GB-alba-medium", "Alba (Scottish, female)", 60),
    VoiceSpec("en_GB-cori-high", "Cori (British, female, high quality)", 109),
]
_BY_ID = {v.id: v for v in CATALOG}


class VoiceOption(NamedTuple):
    choice: str          # what goes in settings ("" = automatic)
    label: str           # what the picker shows
    installed: bool
    spec: Optional[VoiceSpec] = None  # set for downloadable catalog voices


def is_windows(choice: str) -> bool:
    return (choice or "").startswith(WINDOWS_PREFIX)


def windows_name(choice: str) -> str:
    return choice[len(WINDOWS_PREFIX):] if is_windows(choice) else ""


def find_piper_file(file_name: str) -> Optional[Path]:
    for d in search_dirs():
        p = d / "models" / file_name
        if p.is_file() and Path(str(p) + ".json").is_file():
            return p
    return None


def installed_piper() -> List[Path]:
    """Piper voices on this PC (an .onnx with its .onnx.json beside it)."""
    seen, out = set(), []
    for d in search_dirs():
        folder = d / "models"
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*.onnx")):
            if p.name not in seen and Path(str(p) + ".json").is_file():
                seen.add(p.name)
                out.append(p)
    return out


_win_cache: Optional[List[str]] = None


def windows_voices() -> List[str]:
    """Names of the speech voices built into Windows (cached; [] elsewhere)."""
    global _win_cache
    if _win_cache is None:
        _win_cache = []
        if sys.platform == "win32":
            script = ("Add-Type -AssemblyName System.Speech;"
                      "(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices()"
                      "|%{$_.VoiceInfo.Name}")
            try:
                out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                     capture_output=True, text=True, timeout=20,
                                     creationflags=0x08000000).stdout
                _win_cache = [ln.strip() for ln in out.splitlines() if ln.strip()]
            except (OSError, subprocess.SubprocessError):
                pass
    return _win_cache


def label_for(path: Path) -> str:
    spec = _BY_ID.get(path.stem)
    if spec:
        return spec.label
    try:  # someone else's Piper voice: use its own description
        meta = json.loads(Path(str(path) + ".json").read_text(encoding="utf-8"))
        lang = meta.get("language", {}).get("name_english", "")
        return f"{path.stem} ({lang})" if lang else path.stem
    except (OSError, ValueError):
        return path.stem


def options(include_windows: bool = True) -> List[VoiceOption]:
    """Every voice Doss can use: installed ones first, then downloadable, then Windows."""
    have = installed_piper()
    have_names = {p.name for p in have}
    opts = [VoiceOption(str(p), label_for(p), True, _BY_ID.get(p.stem)) for p in have]
    opts += [VoiceOption(v.file_name, f"{v.label}  —  download {v.size_mb} MB", False, v)
             for v in CATALOG if v.file_name not in have_names]
    if include_windows:
        opts += [VoiceOption(WINDOWS_PREFIX + n, f"Windows: {n}", True) for n in windows_voices()]
    return opts


def describe(choice: str) -> str:
    if not choice:
        return "Automatic"
    if is_windows(choice):
        return "Windows: " + windows_name(choice)
    p = Path(choice)
    return label_for(p) if p.suffix == ".onnx" else choice


def ensure_installed(choice: str, progress=lambda d, t: None, cancel=lambda: False) -> str:
    """Download a catalog voice if needed. Returns the usable choice (a full path)."""
    if not choice or is_windows(choice):
        return choice
    p = Path(choice)
    if p.is_file():
        return str(p)
    found = find_piper_file(p.name)
    if found:
        return str(found)
    spec = _BY_ID.get(p.stem)
    if spec is None:
        raise FileNotFoundError(f"Voice file not found: {choice}")
    from .models import install
    return str(install(spec.model_spec(), progress, cancel))


# ---- tuning ----------------------------------------------------------------------------

SPEED = (0.6, 1.8)
PITCH = (0.8, 1.25)
VOLUME = (0.2, 1.5)


def clamp(v: float, lo_hi) -> float:
    return max(lo_hi[0], min(lo_hi[1], float(v)))


def piper_length_scale(base: float, speed: float, pitch: float) -> float:
    """Pitch is raised by playing the audio faster (resampling), which also speeds it up,
    so synthesize it that much slower to keep the requested speed."""
    return base * pitch / speed


def sapi_rate(speed: float) -> int:
    """Windows voice rate (-10..10). Rate 10 is about 3x, -10 about 1/3x."""
    return int(max(-10, min(10, round(math.log(max(speed, 0.05)) / math.log(3) * 10))))


def resample_pitch(audio, pitch: float):
    """Raise/lower pitch (and duration) by resampling. `audio` is a float numpy array."""
    if abs(pitch - 1.0) < 1e-3 or len(audio) < 2:
        return audio
    import numpy as np
    n = max(2, int(len(audio) / pitch))
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(audio.dtype)

