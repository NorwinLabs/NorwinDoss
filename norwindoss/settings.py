"""Persistent user settings shared by the settings window and the agent."""

import json
import math
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def settings_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "NorwinDoss"


def data_dir() -> Path:
    """Large per-machine files (downloaded models). Kept across updates."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "NorwinDoss"


def app_dir() -> Path:
    """Folder of NorwinDoss.exe when packaged, else the source checkout."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def models_dir() -> Path:
    """Where the Setup tab downloads models to."""
    return data_dir() / "models"


def search_dirs() -> list:
    """Places a relative path like models/vosk is looked up, in order."""
    out = []
    for d in (Path.cwd(), app_dir(), data_dir()):
        if d not in out:
            out.append(d)
    return out


SETTINGS_FILE = settings_dir() / "settings.json"
PID_FILE = settings_dir() / "agent.pid"


def _coerce(value, default):
    """`value` as the type of `default`, or None if it can't be (hand-edited file)."""
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        return None
    if isinstance(default, (int, float)):
        if isinstance(value, bool):
            return None
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(f):
            return None
        if isinstance(default, int):
            return int(f) if f.is_integer() else None
        return f
    if isinstance(default, str):
        return value if isinstance(value, str) else None
    return value


@dataclass
class Settings:
    backend: str = "llama-cpp"        # or "ollama"
    model: str = ""                   # GGUF path, or Ollama model name
    ollama_host: str = "http://127.0.0.1:11434"
    voice: bool = True                # always listening for "Hey Doss"
    wake_word: str = "doss"
    piper_voice: str = ""             # Piper .onnx path, or windows:<name>
    voice_speed: float = 1.0
    voice_pitch: float = 1.0
    voice_volume: float = 1.0
    vosk_model: str = ""
    ctx: int = 4096
    max_tokens: int = 512
    temperature: float = 0.7
    gpu_layers: int = 0
    awake_secs: float = 8.0
    overlay: bool = True              # glass island at the top (off: plain chat window)
    eye_tracking: bool = False        # move the cursor with your eyes at start
    camera: int = 0
    blink_click: bool = False
    face_model: str = ""
    system: str = ""
    start_at_login: bool = True
    auto_start_agent: bool = True     # launch the agent when the app opens
    check_updates: bool = True        # look for a new release when the app opens

    @classmethod
    def exists(cls, path: Path = None) -> bool:
        return (path or SETTINGS_FILE).is_file()

    @classmethod
    def load(cls, path: Path = None) -> "Settings":
        path = path or SETTINGS_FILE
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        defaults = cls()
        values = {}
        for f in fields(cls):
            if f.name in raw:
                v = _coerce(raw[f.name], getattr(defaults, f.name))
                if v is not None:  # a damaged value falls back to its default
                    values[f.name] = v
        return cls(**values)

    def save(self, path: Path = None) -> None:
        path = path or SETTINGS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        # Both the settings window and the agent write this file: write a temp
        # copy and swap it in, so a crash mid-save never leaves it half written.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        try:
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise

    def to_argv(self) -> list:
        """Equivalent command-line arguments for the agent (always GUI mode)."""
        a = ["--gui", "--backend", self.backend,
             "--ollama-host", self.ollama_host,
             "--ctx", str(self.ctx), "--max-tokens", str(self.max_tokens),
             "--temperature", str(self.temperature),
             "--gpu-layers", str(self.gpu_layers),
             "--awake-secs", str(self.awake_secs),
             "--voice-speed", str(self.voice_speed), "--voice-pitch", str(self.voice_pitch),
             "--voice-volume", str(self.voice_volume)]
        for flag, val in (("--model", self.model), ("--piper-voice", self.piper_voice),
                          ("--vosk-model", self.vosk_model), ("--system", self.system),
                          ("--face-model", self.face_model)):
            if val.strip():
                a += [flag, val.strip()]
        a += ["--camera", str(self.camera)]
        if not self.overlay:
            a.append("--no-overlay")
        if self.eye_tracking:
            a.append("--eye-tracking")
        if self.blink_click:
            a.append("--blink-click")
        if self.voice:
            a.append("--voice")
            for w in self.wake_word.replace(",", " ").split():
                a += ["--wake-word", w.lower()]
        return a
