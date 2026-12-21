#!/usr/bin/env bash
# Open the built AppImage on several distros (in containers, on a virtual X
# display) and check it stays open:  bash packaging/test-distros.sh
# Containers have no systemd, Bluetooth or FUSE, so this covers starting up only.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENGINE="$(command -v podman || command -v docker)"

# What any desktop on that distro has; nothing the AppImage should bring itself.
declare -A SETUP=(
  [ubuntu:22.04]="apt-get update && apt-get install -y --no-install-recommends xvfb libegl1 libgl1 libfontconfig1 libdbus-1-3 libglib2.0-0 fonts-dejavu-core"
  [debian:12]="apt-get update && apt-get install -y --no-install-recommends xvfb libegl1 libgl1 libfontconfig1 libdbus-1-3 libglib2.0-0 fonts-dejavu-core"
  [fedora:latest]="dnf -y install xorg-x11-server-Xvfb mesa-libEGL mesa-libGL fontconfig dejavu-sans-fonts glib2 dbus-libs"
  [archlinux:latest]="pacman -Syu --noconfirm xorg-server-xvfb mesa libglvnd fontconfig ttf-dejavu glib2 dbus"
  [opensuse/leap:latest]="zypper -n install findutils xorg-x11-server-Xvfb Mesa-libEGL1 Mesa-libGL1 fontconfig dejavu-fonts libglib-2_0-0 libdbus-1-3"
)

CHECK='
export HOME=/tmp/home APPIMAGE_EXTRACT_AND_RUN=1 QT_QPA_PLATFORM=xcb DISPLAY=:9; mkdir -p $HOME
Xvfb :9 -screen 0 1280x800x24 >/dev/null 2>&1 & sleep 2
A=/dist/Switch2-Controllers-x86_64.AppImage
$A cli settings get stick_deadzone_left | grep -qx 0 || { echo "command line failed"; exit 1; }
timeout 12 $A >/tmp/out 2>&1; code=$?
[ $code = 124 ] || { echo "exited with $code"; tail -5 /tmp/out; exit 1; }
unset APPIMAGE_EXTRACT_AND_RUN; cd /tmp && $A --appimage-extract >/dev/null
files=$(find squashfs-root/runtime -name "libqxcb.so" -o -name "libqwayland-generic.so" -o -name "libopus.so.0" -o -path "*evdev*" -name "*.so")
[ -n "$files" ] || { echo "nothing to check"; exit 1; }
for f in $files; do
  # libwayland-client comes with any Wayland desktop, which these are not.
  ldd $f | grep "not found" | grep -v libwayland-client && exit 1
done
echo "opened and stayed open; $(ldd --version 2>&1 | head -1)"'

one() {
  local distro="$1" name="switch2-test-${1//[:\/]/-}" repo="docker.io/library/$1"
  [[ "$distro" == */* ]] && repo="docker.io/$distro"
  printf 'FROM %s\nRUN %s\n' "$repo" "${SETUP[$distro]}" \
    | "$ENGINE" build -q -t "$name" - >"$LOGS/$name" 2>&1 \
    || { echo "FAIL $distro: couldn't prepare the container"; tail -3 "$LOGS/$name"; return 1; }
  [[ "${1:-}" && "${PREPARE_ONLY:-}" ]] && return 0
  if out="$("$ENGINE" run --rm --security-opt label=disable -v "$ROOT/dist:/dist:ro" "$name" \
      bash -c "$CHECK" 2>&1)"; then echo "ok   $distro: $out"; else echo "FAIL $distro: $out"; return 1; fi
}

LOGS="$(mktemp -d)"
trap 'rm -rf "${LOGS:?}"' EXIT
pids=()
for distro in "${!SETUP[@]}"; do one "$distro" & pids+=($!); done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
exit "$failed"
