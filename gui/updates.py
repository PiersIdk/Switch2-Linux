"""Is there a newer release on GitHub? Only looks; downloading is up to the user.

No Qt in here; latest() blocks for up to TIMEOUT_S.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.request
from pathlib import Path
from typing import Optional

from ngc import __version__, config

REPO = "PiersIdk/Switch2-Linux"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"   # never a pre-release
TIMEOUT_S = 10.0

# The bundled Python only looks where some distros keep their certificates.
_CERTIFICATES = (
    "/etc/ssl/certs/ca-certificates.crt",                  # Debian, Ubuntu, Arch
    "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",   # Fedora, RHEL
    "/etc/ssl/ca-bundle.pem",                              # openSUSE
)


def _parts(version: str) -> Optional[tuple[int, ...]]:
    match = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", version)
    return tuple(map(int, match.groups())) if match else None


def newer(tag: str, than: str = __version__) -> bool:
    theirs, ours = _parts(tag), _parts(than)
    return bool(theirs and ours and theirs > ours)


def page(version: str) -> str:
    return f"https://github.com/{REPO}/releases/tag/v{version}"


def _context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    for path in _CERTIFICATES:
        if Path(path).is_file():
            context.load_verify_locations(path)
            break
    return context


def latest() -> str:
    """The newest release's version if it's newer than this app, else "".
    Offline or refused counts as nothing new."""
    request = urllib.request.Request(LATEST, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "switch2-controllers"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=_context()) as reply:
            tag = json.loads(reply.read(1_000_000)).get("tag_name")
    except (OSError, ValueError, AttributeError):
        return ""
    return tag.lstrip("v") if isinstance(tag, str) and newer(tag) else ""


# Whether to look at all, in its own file: config.json is the service's.

def _file() -> Path:
    return config.CONFIG_DIR / "app.json"


def enabled() -> bool:
    try:
        return json.loads(_file().read_text()).get("check_for_updates") is not False
    except (OSError, ValueError, AttributeError):
        return True


def set_enabled(on: bool) -> None:
    _file().parent.mkdir(parents=True, exist_ok=True)
    _file().write_text(json.dumps({"check_for_updates": on}) + "\n")
