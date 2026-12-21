#!/usr/bin/env bash
# The inside of scripts/build-appimage.sh: /src is the repo, /dist the output.
set -euo pipefail

APPIMAGETOOL=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
APPIMAGETOOL_SHA=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
RUNTIME=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d
HEADERS=https://raw.githubusercontent.com/torvalds/linux/v6.12/include/uapi/linux

# This distro's input headers predate codes the bridge uses (REL_WHEEL_HI_RES),
# and evdev takes its code tables from the headers it's built against.
mkdir -p /build/headers/linux
for name in input.h input-event-codes.h uinput.h; do
  curl -fsSL "$HEADERS/$name" | sed 's/ __user / /' > "/build/headers/linux/$name"
done
export CPATH=/build/headers

echo ">> building the bundled Python"
APP=/build/AppDir
mkdir -p "$APP"
bash /src/scripts/build-runtime.sh "$APP/runtime"

# Libraries Qt or the headset audio need that a desktop may not have. The rest
# (libxcb.so.1, libwayland-client, GL, fontconfig, glib...) has to be the system's
# own, as its graphics drivers load those too.
cp -L /usr/lib64/libopus.so.0 "$APP/runtime/lib/"
QTLIB="$APP/runtime/lib/python3.12/site-packages/PySide6/Qt/lib"
for lib in libxcb-cursor.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 \
           libxcb-render.so.0 libxcb-render-util.so.0 libxcb-shape.so.0 libxcb-util.so.1 \
           libxcb-xkb.so.1 \
           libxkbcommon.so.0 libxkbcommon-x11.so.0 \
           libwayland-cursor.so.0 libwayland-egl.so.1 libgthread-2.0.so.0; do
  cp -L "/usr/lib64/$lib" "$QTLIB/"
  # They need each other: look beside the file, not only in the system's folders.
  patchelf --set-rpath '$ORIGIN' "$QTLIB/$lib"
done
# Qt is linked to libgthread but uses nothing from it, and this distro's copy
# asks for libraries (libpcre.so.1) that newer distros have dropped.
patchelf --remove-needed libpcre.so.1 --remove-needed libgnutls.so.30 "$QTLIB/libgthread-2.0.so.0"

echo ">> licences"
# In runtime/, so they're also in the installed copy. libxcb and xcb-util-keysyms
# come without a licence file here, so packaging/licenses has theirs.
cp -r /src/packaging/licenses "$APP/runtime/licenses"
for pkg in opus glib2 libxkbcommon libwayland-cursor libwayland-egl xcb-util \
           xcb-util-cursor xcb-util-image xcb-util-renderutil xcb-util-wm; do
  files="$(rpm -qL "$pkg")"
  [[ "$files" == /* ]] || { echo "no licence file for $pkg" >&2; exit 1; }
  mkdir "$APP/runtime/licenses/$pkg"
  cp -L $files "$APP/runtime/licenses/$pkg/"
done

echo ">> assembling"
cp -r /src/ngc /src/gui "$APP/"
mkdir -p "$APP/system" "$APP/systemd"
cp /src/system/bazzite-nso-gc-watchdog.sh "$APP/system/"
cp /src/systemd/nso-gc-watchdog.timer "$APP/systemd/"
cp /src/LICENSE "$APP/"
cp /src/packaging/switch2-controllers.desktop "$APP/"
cp /src/gui/icon.svg "$APP/switch2-controllers.svg"
ln -s switch2-controllers.svg "$APP/.DirIcon"
install -m 755 /src/packaging/AppRun "$APP/AppRun"
find "$APP/ngc" "$APP/gui" -name __pycache__ -type d -prune -exec rm -r {} +
chmod -R u+rwX,go+rX "$APP"
# The AppImage is read-only, so Python can't cache its bytecode later.
"$APP/runtime/bin/python3" -m compileall -q --invalidation-mode unchecked-hash \
  "$APP/runtime/lib/python3.12" "$APP/ngc" "$APP/gui" >/dev/null || true

echo ">> checking"
cd "$APP"
runtime/bin/python3 - <<'PY'
import sys
from evdev import ecodes as e
assert e.REL_WHEEL_HI_RES == 0x0B and e.INPUT_PROP_ACCELEROMETER == 6
from ngc import bridge, headphones, headset_mic
headphones.OpusEncoder().close()
assert "libopus" in open("/proc/self/maps").read() and sys.prefix + "/lib/libopus" in open("/proc/self/maps").read()
print("evdev codes and libopus: ok")
PY
desktop-file-validate switch2-controllers.desktop
# Newest glibc symbol anything in here asks for.
find . -type f \( -name '*.so*' -o -path '*/bin/*' \) -print0 \
  | xargs -0 grep -aohE 'GLIBC_2\.[0-9]+' | sort -Vu | tail -1 | sed 's/^/needs at most /'

echo ">> packing"
cd /build
curl -fsSL -o appimagetool "$APPIMAGETOOL"
curl -fsSL -o runtime "$RUNTIME"
printf '%s  appimagetool\n%s  runtime\n' "$APPIMAGETOOL_SHA" "$RUNTIME_SHA" | sha256sum -c -
chmod +x appimagetool
ARCH=x86_64 ./appimagetool --appimage-extract-and-run --no-appstream --runtime-file runtime \
  "$APP" /dist/Switch2-Controllers-x86_64.AppImage
