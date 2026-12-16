"""One-click model downloads for the Setup tab (the agent itself never downloads).

Everything goes to %LOCALAPPDATA%\\NorwinDoss\\models, which updates don't touch.
"""

import shutil
import zipfile
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional

from .settings import Settings, models_dir, search_dirs
from .updater import download

HF = "https://huggingface.co"


class ModelSpec(NamedTuple):
    key: str
    title: str
    purpose: str
    size_mb: int
    files: List[tuple]          # (url, file name in the models folder)
    target: str                 # what must exist afterwards (relative to models/)
    setting: Optional[str] = None   # Settings field to point at `target`
    unzip_to: Optional[str] = None  # for zips: folder name to unpack into


CATALOG = [
    ModelSpec("speech", "Speech recognition", 'hears "Hey Doss" and what you say (Vosk, English)',
              41, [("https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
                    "vosk-small-en-us.zip")], "vosk", "vosk_model", unzip_to="vosk"),
    ModelSpec("voice", "Voice", "how Doss sounds (Piper, natural US English)", 63,
              [(f"{HF}/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/"
                "en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx"),
               (f"{HF}/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/"
                "en_US-lessac-medium.onnx.json", "en_US-lessac-medium.onnx.json")],
              "en_US-lessac-medium.onnx", "piper_voice"),
    ModelSpec("eyes", "Eye tracking", "lets you move the cursor with your eyes (MediaPipe)", 4,
              [("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                "face_landmarker/float16/1/face_landmarker.task", "face_landmarker.task")],
              "face_landmarker.task", "face_model"),
    ModelSpec("brain", "Chat model", "Doss's brain: Qwen2.5 3B Instruct, runs on your PC", 2105,
              [(f"{HF}/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
                "qwen2.5-3b-instruct-q4_k_m.gguf")],
              "qwen2.5-3b-instruct-q4_k_m.gguf", "model"),
]


def find_installed(spec: ModelSpec, settings: Optional[Settings] = None) -> Optional[Path]:
    """Where this model already is: the configured path, or any models folder."""
    if settings and spec.setting:
        val = getattr(settings, spec.setting, "")
        if val and Path(val).exists():
            return Path(val)
    for d in search_dirs():
        p = d / "models" / spec.target
        if p.exists() and (p.is_file() or any(p.iterdir())):
            return p
    if spec.key == "brain":  # any chat model counts
        for d in search_dirs():
            found = sorted((d / "models").glob("*.gguf"))
            if found:
                return found[0]
    return None


def install(spec: ModelSpec, progress: Callable[[int, int], None] = lambda d, t: None,
            cancel: Callable[[], bool] = lambda: False) -> Path:
    """Download one model into the user models folder; returns the installed path."""
    root = models_dir()
    root.mkdir(parents=True, exist_ok=True)
    total_files = len(spec.files)
    for i, (url, name) in enumerate(spec.files):
        dest = root / name
        # Spread progress over all files of this model.
        def prog(d, t, i=i):
            progress(int((i + (d / t if t else 0)) / total_files * 1000), 1000)
        download(url, dest, prog, cancel)
        if spec.unzip_to:
            _unzip_single_folder(dest, root / spec.unzip_to)
            dest.unlink(missing_ok=True)
    return root / spec.target


def _unzip_single_folder(zpath: Path, target: Path) -> None:
    """Unpack a zip whose contents sit in one top folder into `target`."""
    tmp = target.with_name(target.name + ".unpack")
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():
            if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                raise ValueError(f"unsafe path in download: {name}")
        z.extractall(tmp)
    entries = list(tmp.iterdir())
    inner = entries[0] if len(entries) == 1 and entries[0].is_dir() else tmp
    shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(inner), str(target))
    shutil.rmtree(tmp, ignore_errors=True)
