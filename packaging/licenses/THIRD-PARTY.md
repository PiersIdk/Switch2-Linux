# Software included in the AppImage

Switch 2 Controllers itself is MIT licensed (see `LICENSE`). The AppImage also
includes the unmodified software below. The licence texts are in this folder,
unless another place is given.

| Software | Licence | Source |
| -------- | ------- | ------ |
| Qt 6.8 | LGPL 3.0 (`LGPL-3.0.txt`, which adds to `GPL-3.0.txt`) | <https://download.qt.io/archive/qt/6.8/> |
| PySide6 and Shiboken 6.8 | LGPL 3.0 | <https://download.qt.io/official_releases/QtForPython/pyside6/> |
| ICU 73 | Unicode/ICU (`ICU.txt`) | <https://github.com/unicode-org/icu> |
| GLib (only `libgthread`) | LGPL 2.1 or later (`glib2/`) | <https://download.gnome.org/sources/glib/> |
| Opus | BSD (`opus/`) | <https://opus-codec.org> |
| libxcb and the xcb-util libraries | MIT (`libxcb.txt`, `xcb-util-keysyms.txt`, `xcb-util*/`) | <https://xcb.freedesktop.org> |
| libxkbcommon | MIT (`libxkbcommon/`) | <https://xkbcommon.org> |
| Wayland (`libwayland-cursor`, `libwayland-egl`) | MIT (`libwayland-*/`) | <https://wayland.freedesktop.org> |
| Python 3.12 and the libraries built into it | PSF and others (`../lib/python3.12/LICENSE.txt`) | <https://github.com/astral-sh/python-build-standalone> |
| bleak, dbus-fast, python-evdev | MIT, MIT, BSD (in each one's `.dist-info` folder in `../lib/python3.12/site-packages/`) | <https://pypi.org> |

GLib and the Opus, xcb, xkbcommon and Wayland libraries are AlmaLinux 8's builds;
their exact source packages are at <https://repo.almalinux.org/vault/>. For the parts
of other projects inside Qt, see <https://doc.qt.io/qt-6.8/licenses-used-in-qt.html>.

Qt, PySide6 and GLib are separate shared libraries, so you can replace them with your
own builds: run the AppImage with `--appimage-extract`, change the files in
`squashfs-root/runtime/lib`, and start `squashfs-root/AppRun`.
