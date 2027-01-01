"""Light, dark, or whatever the desktop uses, changed while the app is open.

Which one the desktop uses comes from Qt, or else from the desktop portal's
color-scheme setting (the bundled Qt can't read KDE's own settings, for example).
"""

from __future__ import annotations

from typing import Optional

import os
from pathlib import Path

from PySide6.QtCore import SLOT, QFileSystemWatcher, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage, QDBusVariant
from PySide6.QtGui import QGuiApplication, QPalette

from . import prefs, theme

MODES = {"system": "Match system", "light": "Light", "dark": "Dark"}

_PORTAL = ("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
           "org.freedesktop.portal.Settings")
_SETTING = ("org.freedesktop.appearance", "color-scheme")

_original: Optional[QPalette] = None   # the desktop's palette, before ours replaced it


def mode() -> str:
    chosen = prefs.get("appearance")
    return chosen if chosen in MODES else "system"


def _portal_dark() -> Optional[bool]:
    iface = QDBusInterface(*_PORTAL)
    if not iface.isValid():
        return None
    iface.setTimeout(500)
    for method in ("ReadOne", "Read"):   # Read is for portals older than 2023
        reply = iface.call(method, *_SETTING)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage or not reply.arguments():
            continue
        value = reply.arguments()[0]
        while isinstance(value, QDBusVariant):
            value = value.variant()
        return {1: True, 2: False}.get(value) if isinstance(value, int) else None
    return None


def system_dark() -> Optional[bool]:
    """Whether the desktop asks for dark colours; None if it doesn't say."""
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme != Qt.ColorScheme.Unknown:
        return scheme == Qt.ColorScheme.Dark
    return _portal_dark()


class Appearance(QObject):
    """Sets the app's colours, and tells the window when they change."""

    changed = Signal(object, object)   # palette, see-through colours or None

    def __init__(self, app: QGuiApplication) -> None:
        super().__init__(app)
        global _original
        if _original is None:
            _original = QPalette(app.palette())
        self._app = app
        # Whether this desktop has see-through colours for the app at all: the
        # window has to be made see-through before it's shown.
        self.can_glass = theme.pick(_original)[1] is not None
        app.styleHints().colorSchemeChanged.connect(self._system_changed)
        QDBusConnection.sessionBus().connect(
            *_PORTAL, "SettingChanged", self, SLOT("_portal_changed(QDBusMessage)"))
        self._watch_kde()

    def _watch_kde(self) -> None:
        """Follow KDE's colour scheme and blur settings when they change: the
        portal only says whether it's light or dark."""
        if "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"):
            return
        folder = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        self._kde_files = [folder / "kdeglobals", folder / "kwinrc"]
        self._kde_seen = self._kde_stamp()
        # Saving replaces the file, which a watch on the file alone would miss.
        self._watcher = QFileSystemWatcher([str(folder)], self)
        self._settle = QTimer(self, singleShot=True, interval=400)
        self._watcher.directoryChanged.connect(self._settle.start)
        self._settle.timeout.connect(self._kde_changed)

    def _kde_stamp(self) -> list:
        stamps = []
        for path in self._kde_files:
            try:
                stamps.append(path.stat().st_mtime_ns)
            except OSError:
                stamps.append(None)
        return stamps

    def _kde_changed(self) -> None:
        stamp = self._kde_stamp()
        if stamp != self._kde_seen:
            self._kde_seen = stamp
            self._system_changed()

    def current(self) -> tuple[QPalette, Optional[theme.Glass]]:
        chosen = mode()
        return theme.pick(_original, chosen, system_dark() if chosen == "system" else None)

    def apply(self) -> None:
        palette, glass = self.current()
        self._app.setPalette(palette)
        self.changed.emit(palette, glass)

    def choose(self, chosen: str) -> None:
        """Raises OSError if the choice can't be saved; it's shown anyway."""
        try:
            prefs.put("appearance", chosen)
        finally:
            self.apply()

    def _system_changed(self, *_args) -> None:
        if mode() == "system":
            self.apply()

    @Slot(QDBusMessage)
    def _portal_changed(self, message: QDBusMessage) -> None:
        if tuple(message.arguments()[:2]) == _SETTING:
            self._system_changed()
