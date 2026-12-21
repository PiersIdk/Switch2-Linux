#!/usr/bin/env bash
# Make the self-contained Python the app and service run on, in the folder given:
#   bash scripts/build-runtime.sh DEST
# Used for the AppImage, and by the app's setup when run from a checkout.
# Needs curl, and a C compiler for evdev.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:?usage: build-runtime.sh DEST}"
[[ -e "$DEST" ]] && { echo "$DEST already exists" >&2; exit 1; }
mkdir -p "$(dirname "$DEST")"
DEST="$(cd "$(dirname "$DEST")" && pwd)/$(basename "$DEST")"
TMP="$(mktemp -d "$DEST.XXXXXX")"
trap 'rm -rf "${TMP:?}"' EXIT

UV="$(command -v uv || true)"
if [[ -z "$UV" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh \
    | env UV_INSTALL_DIR="$TMP/uv" UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh >&2
  UV="$TMP/uv/uv"
fi

# bleak 0.22.2 has no release for Python 3.14+, so 3.12.
UV_PYTHON_INSTALL_DIR="$TMP/python" "$UV" python install 3.12 --no-bin >&2
PYDIR="$(find "$TMP/python" -maxdepth 1 -type d -name 'cpython-3.12.*' | head -1)"
[[ -n "$PYDIR" && -x "$PYDIR/bin/python3" ]] || { echo "Python wasn't downloaded" >&2; exit 1; }
rm -f "${PYDIR:?}/lib/python3.12/EXTERNALLY-MANAGED"
# PySide6 6.8: the last series whose wheels run on glibc 2.28.
"$UV" pip install --python "$PYDIR/bin/python3" --link-mode copy \
  -r "$ROOT/requirements.txt" "PySide6-Essentials>=6.8,<6.9" >&2

# Leave out what the app never loads (Qt Quick, Designer, Tk, headers...).
cd "$PYDIR"
rm -rf ./include ./share ./lib/pkgconfig ./lib/tcl* ./lib/tk* ./lib/itcl* ./lib/thread* \
  ./lib/libtcl* ./lib/libtk*
cd "$PYDIR/lib/python3.12"
rm -rf ./test ./idlelib ./tkinter ./turtledemo ./ensurepip ./lib2to3 \
  ./site-packages/pip ./site-packages/pip-* ./lib-dynload/_tkinter*
cd "$PYDIR/lib/python3.12/site-packages/PySide6"
rm -rf ./Qt/qml ./Qt/translations ./Qt/metatypes ./Qt/libexec ./include ./typesystems ./glue \
  ./doc ./scripts ./assistant ./designer ./linguist ./lrelease ./lupdate ./qmlformat ./qmllint \
  ./qmlls ./balsam ./balsamui ./svgtoqml ./qsb \
  ./Qt/plugins/designer ./Qt/plugins/qmltooling ./Qt/plugins/sqldrivers ./Qt/plugins/qmllint \
  ./Qt/plugins/qmlls ./Qt/plugins/egldeviceintegrations ./Qt/plugins/networkinformation \
  ./Qt/plugins/tls ./Qt/plugins/printsupport ./Qt/plugins/virtualkeyboard \
  ./Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so \
  ./Qt/plugins/imageformats/libqpdf.so ./Qt/plugins/wayland-graphics-integration-server
find . -type f \( -name '*Quick*' -o -name '*Qml*' -o -name '*Designer*' -o -name '*Qt6Help*' \
  -o -name '*Qt6Sql*' -o -name '*Qt6Test*' -o -name '*ShaderTools*' -o -name '*Qt6Labs*' \
  -o -name '*WaylandCompositor*' -o -name '*WaylandEglCompositor*' -o -name '*EglFS*' \
  -o -name '*EglFs*' -o -name 'libqeglfs*' -o -name 'libqvnc*' -o -name 'libqlinuxfb*' \
  -o -name 'libqminimalegl*' -o -name 'libqvkkhr*' -o -name '*Network*' -o -name 'QtTest.*' \
  -o -name 'QtSql.*' -o -name 'QtHelp.*' -o -name '*PrintSupport*' -o -name '*.pyi' \) -delete
cd "$ROOT"

PYTHONDONTWRITEBYTECODE=1 "$PYDIR/bin/python3" \
  -c "import bleak, evdev, PySide6.QtWidgets, PySide6.QtSvg" >&2
mv "$PYDIR" "$DEST"
