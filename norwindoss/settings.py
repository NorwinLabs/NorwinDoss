"""Persistent user settings shared by the settings window and the agent."""

import json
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


SETTINGS_FILE = settings_dir() / "settings.json"
PID_FILE = settings_dir() / "agent.pid"


@dataclass
class Settings:
    backend: str = "llama-cpp"        # or "ollama"
    model: str = ""                   # GGUF path, or Ollama model name
    ollama_host: str = "http://127.0.0.1:11434"
    voice: bool = False
    wake_word: str = "doss"
    piper_voice: str = ""
    vosk_model: str = ""
    ctx: int = 4096
    max_tokens: int = 512
    temperature: float = 0.7
    gpu_layers: int = 0
    awake_secs: float = 8.0
    system: str = ""
    start_at_login: bool = False
    auto_start_agent: bool = False    # launch the agent when the app opens
    check_updates: bool = True        # look for a new release when the app opens

    @classmethod
    def load(cls, path: Path = None) -> "Settings":
        path = path or SETTINGS_FILE
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self, path: Path = None) -> None:
        path = path or SETTINGS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    def to_argv(self) -> list:
        """Equivalent command-line arguments for the agent (always GUI mode)."""
        a = ["--gui", "--backend", self.backend,
             "--ollama-host", self.ollama_host,
             "--ctx", str(self.ctx), "--max-tokens", str(self.max_tokens),
             "--temperature", str(self.temperature),
             "--gpu-layers", str(self.gpu_layers),
             "--awake-secs", str(self.awake_secs)]
        for flag, val in (("--model", self.model), ("--piper-voice", self.piper_voice),
                          ("--vosk-model", self.vosk_model), ("--system", self.system)):
            if val.strip():
                a += [flag, val.strip()]
        if self.voice:
            a.append("--voice")
            for w in self.wake_word.replace(",", " ").split():
                a += ["--wake-word", w.lower()]
        return a
