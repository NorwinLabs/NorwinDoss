"""Updates from GitHub releases, installed from the settings window.

Network use lives only here and in models.py (the settings window). The agent
itself stays offline. Installing an update:
  1. download the release zip and check it against the published SHA-256
     (a release without one is refused),
  2. unpack it next to the download,
  3. start the NEW exe from the temp folder with --apply-update: it waits for the
     old NorwinDoss to close, copies itself over the install folder (downloaded
     models live elsewhere and are untouched), and starts NorwinDoss again,
     turning the agent back on if it was on. No batch scripts involved.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from . import __version__

REPO = "NorwinLabs/NorwinDoss"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
EXE_NAME = "NorwinDoss.exe"
UA = {"User-Agent": f"NorwinDoss/{__version__}"}

Progress = Callable[[int, int], None]  # (bytes done, total bytes or 0 if unknown)


class Update(NamedTuple):
    version: str
    url: str        # release page
    download: str   # direct asset link (falls back to the release page)
    sha256_url: str = ""
    notes: str = ""


def parse_version(text: str) -> tuple:
    """'v1.2.3' -> (1, 2, 3); non-numeric parts are ignored."""
    return tuple(int(n) for n in re.findall(r"\d+", text.split("-")[0])) or (0,)


def is_newer(latest: str, current: str = __version__) -> bool:
    return parse_version(latest) > parse_version(current)


def check(timeout: float = 8.0) -> Optional[Update]:
    """Return the newer release, or None if up to date. Raises OSError/ValueError on failure."""
    req = urllib.request.Request(API_URL, headers={"Accept": "application/vnd.github+json", **UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            # No public release: none published yet, or the repository is private
            # (then installed copies can't see releases without a GitHub login).
            raise OSError(f"no public release found at github.com/{REPO}") from e
        raise
    tag = data.get("tag_name", "")
    if not tag or not is_newer(tag):
        return None
    return release_from_api(data)


def release_from_api(data: dict) -> Update:
    page = data.get("html_url") or RELEASES_URL
    assets = {a.get("name", ""): a.get("browser_download_url", "") for a in data.get("assets", [])}
    zips = [n for n in assets if n.endswith(".zip")]
    zip_name = zips[0] if zips else ""
    sha = assets.get(zip_name + ".sha256", "")
    return Update(data.get("tag_name", "").lstrip("v"), page, assets.get(zip_name, page), sha,
                  (data.get("body") or "").strip())


def can_self_update() -> bool:
    """Only the packaged Windows exe replaces itself; a source checkout uses git."""
    return sys.platform == "win32" and getattr(sys, "frozen", False)


# ---- downloading ---------------------------------------------------------------

def download(url: str, dest: Path, progress: Progress = lambda d, t: None,
             cancel: Callable[[], bool] = lambda: False, timeout: float = 30) -> Path:
    """Stream `url` to `dest` (via a .part file so a broken download never looks done)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel():
                raise InterruptedError("download cancelled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            progress(done, total)
    if total and done != total:
        part.unlink(missing_ok=True)
        raise OSError(f"download incomplete ({done} of {total} bytes)")
    os.replace(part, dest)
    return dest


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def expected_sha(text: str) -> str:
    """First 64-hex-digit word of a .sha256 file (sha256sum and PowerShell formats)."""
    m = re.search(r"\b[0-9a-fA-F]{64}\b", text)
    if not m:
        raise ValueError("checksum file has no SHA-256")
    return m.group(0).lower()


def find_app_root(folder: Path) -> Path:
    """The folder inside an unpacked release that holds NorwinDoss.exe."""
    for p in sorted(Path(folder).rglob(EXE_NAME), key=lambda p: len(p.parts)):
        return p.parent
    raise ValueError(f"the update doesn't contain {EXE_NAME}")


def prepare(up: Update, progress: Progress = lambda d, t: None,
            cancel: Callable[[], bool] = lambda: False) -> Path:
    """Download, verify and unpack an update. Returns the new app folder."""
    if not up.download.endswith(".zip"):
        raise ValueError("this release has no downloadable zip")
    if not up.sha256_url:
        # Every release publishes one; never install a download we can't verify.
        raise ValueError("this release has no checksum, so it can't be verified; "
                         "download it from the release page instead")
    work = Path(tempfile.gettempdir()) / "NorwinDoss-update"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    zpath = download(up.download, work / "update.zip", progress, cancel)
    req = urllib.request.Request(up.sha256_url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        want = expected_sha(r.read(4096).decode("utf-8", "replace"))
    if sha256_of(zpath) != want:
        raise ValueError("the download is damaged (checksum mismatch); try again")
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():  # refuse paths that would escape the folder
            if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                raise ValueError(f"unsafe path in update: {name}")
        z.extractall(work / "new")
    return find_app_root(work / "new")


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _retry(fn, *args, tries: int = 20, wait: float = 0.5):
    """File operations can fail briefly while Windows releases a closing program."""
    for i in range(tries):
        try:
            return fn(*args)
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


def apply_update(new_root: Path, app: Path, wait_pid: Optional[int] = None,
                 timeout: float = 60) -> None:
    """Install the unpacked release `new_root` over the install folder `app`.

    Run by the NEW version's exe from the temp folder, after the old one exits.
    The program folder (_internal) is mirrored so stale files from the old
    version go away; other top-level files are overwritten; anything else in
    the install folder (a models folder, for example) is left alone.
    """
    new_root, app = Path(new_root), Path(app)
    if not (new_root / EXE_NAME).is_file() or not (app / EXE_NAME).is_file():
        raise ValueError("not a NorwinDoss install folder")  # never touch anything else
    end = time.monotonic() + timeout
    while wait_pid and _pid_alive(wait_pid) and time.monotonic() < end:
        time.sleep(0.25)
    src_int, dst_int = new_root / "_internal", app / "_internal"
    if src_int.is_dir():
        keep = {p.relative_to(src_int) for p in src_int.rglob("*")}
        if dst_int.is_dir():  # remove files the new version no longer has
            for p in sorted(dst_int.rglob("*"), key=lambda p: -len(p.parts)):
                if p.relative_to(dst_int) not in keep:
                    _retry(shutil.rmtree if p.is_dir() else os.remove, p)
        _copy_tree(src_int, dst_int)
    for p in new_root.iterdir():
        if p.name == "_internal":
            continue
        if p.is_dir():
            _copy_tree(p, app / p.name)
        else:
            _retry(shutil.copy2, p, app / p.name)


def _copy_tree(src: Path, dst: Path) -> None:
    for p in src.rglob("*"):
        target = dst / p.relative_to(src)
        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _retry(shutil.copy2, p, target)


def run_apply_update(argv: list) -> int:
    """Entry point: NorwinDoss.exe --apply-update APP_DIR PID [args to relaunch with...]."""
    i = argv.index("--apply-update")
    app, pid, relaunch = Path(argv[i + 1]), int(argv[i + 2]), argv[i + 3:]
    new_root = Path(sys.executable).resolve().parent
    log = Path(tempfile.gettempdir()) / "NorwinDoss-update" / "install.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    try:
        apply_update(new_root, app, pid)
        log.write_text("ok\n", encoding="utf-8")
    except Exception as e:  # leave a trace; still restart the (old or partly new) app
        log.write_text(f"failed: {e!r}\n", encoding="utf-8")
    subprocess.Popen([str(app / EXE_NAME), *relaunch], close_fds=True,
                     creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_PROCESS_GROUP
    return 0


def cleanup() -> None:
    """Remove the downloaded and unpacked update (a few hundred MB) after installing."""
    shutil.rmtree(Path(tempfile.gettempdir()) / "NorwinDoss-update", ignore_errors=True)


def launch_swap(new_root: Path, relaunch_args: list) -> None:
    """Start the new version's installer; the caller must then exit promptly."""
    app = Path(sys.executable).resolve().parent
    cmd = [str(Path(new_root) / EXE_NAME), "--apply-update", str(app), str(os.getpid()),
           *relaunch_args]
    subprocess.Popen(cmd, close_fds=True, cwd=str(new_root),
                     creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_PROCESS_GROUP
