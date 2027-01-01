"""The app's own settings (not the service's, which are in config.json).

Kept in app.json beside config.json, as {name: value}.
"""

from __future__ import annotations

import json
from typing import Any

from ngc import config


def _file():
    return config.CONFIG_DIR / "app.json"


def _all() -> dict:
    try:
        data = json.loads(_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get(name: str, default: Any = None) -> Any:
    return _all().get(name, default)


def put(name: str, value: Any) -> None:
    """Change one setting, keeping the others. Raises OSError if it can't be saved."""
    data = _all()
    data[name] = value
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)
