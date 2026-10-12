"""Update checker: asks GitHub for the latest release. The only network access in the app."""

import json
import re
import urllib.error
import urllib.request
from typing import NamedTuple, Optional

from . import __version__

REPO = "NorwinLabs/NorwinDoss"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"


class Update(NamedTuple):
    version: str
    url: str        # release page
    download: str   # direct asset link (falls back to the release page)


def parse_version(text: str) -> tuple:
    """'v1.2.3' -> (1, 2, 3); non-numeric parts are ignored."""
    return tuple(int(n) for n in re.findall(r"\d+", text.split("-")[0])) or (0,)


def is_newer(latest: str, current: str = __version__) -> bool:
    return parse_version(latest) > parse_version(current)


def check(timeout: float = 8.0) -> Optional[Update]:
    """Return the newer release, or None if up to date. Raises OSError/ValueError on failure."""
    req = urllib.request.Request(API_URL, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"NorwinDoss/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # no release published yet
            return None
        raise
    tag = data.get("tag_name", "")
    if not tag or not is_newer(tag):
        return None
    page = data.get("html_url") or RELEASES_URL
    asset = next((a["browser_download_url"] for a in data.get("assets", [])
                  if a.get("name", "").endswith(".zip")), page)
    return Update(tag.lstrip("v"), page, asset)
