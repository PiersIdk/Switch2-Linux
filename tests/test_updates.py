"""Looking for a newer release, with GitHub faked.

Run with: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_updates.py
"""

import io
import json
import threading
import urllib.error

import pytest

pytest.importorskip("PySide6")

from gui import updates as U
from gui.window import QDesktopServices
from ngc import __version__, config
from test_gui import _until, app, window  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "nso-gc")


def _reply(monkeypatch, body):
    def urlopen(request, **_):
        assert request.full_url == U.LATEST
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(body)
    monkeypatch.setattr(U.urllib.request, "urlopen", urlopen)


@pytest.mark.parametrize("tag, than, expected", [
    ("v0.1.3", "0.1.2", True), ("v0.1.10", "0.1.9", True), ("v1.0.0", "0.9.9", True),
    ("v0.1.2", "0.1.2", False), ("v0.1.1", "0.1.2", False),
    ("nightly", "0.1.2", False), ("v0.2.0-beta", "0.1.2", False), ("v9.9.9/../x", "0.1.2", False),
])
def test_newer(tag, than, expected):
    assert U.newer(tag, than) is expected


@pytest.mark.parametrize("body, expected", [
    (b'{"tag_name": "v99.0.0"}', "99.0.0"),
    (json.dumps({"tag_name": f"v{__version__}"}).encode(), ""),
    (b'{"message": "rate limited"}', ""), (b"[]", ""), (b"<html>", ""), (b"\xff\xfe\xff", ""),
    (urllib.error.URLError("offline"), ""), (TimeoutError(), ""),
])
def test_latest_never_fails(monkeypatch, body, expected):
    _reply(monkeypatch, body)
    assert U.latest() == expected


def test_banner(monkeypatch, app, window):  # noqa: F811
    looked = []
    monkeypatch.setattr(U, "latest", lambda: looked.append(threading.current_thread()) or "99.0.0")
    monkeypatch.setattr("gui.backend.snapshot", lambda installed: window.backend.now)
    window.backend.now.running = True
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    assert _until(app, lambda: window.backend.checked)
    window.backend.check_updates()
    assert _until(app, lambda: window.banner_button.text() == "Download")
    assert looked[0] is not threading.main_thread()
    assert "99.0.0" in window.banner_text.text() and window.banner.isVisible()
    window.banner_button.click()
    assert opened == [f"https://github.com/{U.REPO}/releases/tag/v99.0.0"]
    window.banner_later.click()
    assert not window.banner.isVisible()

    box = window.app_page.updates
    assert box.isChecked()
    box.click()
    assert not U.enabled() and window.backend.new_version == ""
    window.backend.check_updates()
    assert len(looked) == 1  # off: GitHub isn't asked
    box.click()
    assert U.enabled() and _until(app, lambda: window.backend.new_version == "99.0.0")


def test_app_settings_keep_each_other(tmp_path):
    from gui import prefs
    prefs.put("appearance", "dark")
    U.set_enabled(False)
    assert prefs.get("appearance") == "dark" and not U.enabled()
    prefs.put("appearance", "light")
    assert not U.enabled()
    (config.CONFIG_DIR / "app.json").write_text("[broken")
    assert prefs.get("appearance") is None and U.enabled()
