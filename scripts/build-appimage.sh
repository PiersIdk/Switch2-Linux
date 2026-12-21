#!/usr/bin/env bash
# Build dist/Switch2-Controllers-x86_64.AppImage. Needs podman or docker.
#
# Runs in an AlmaLinux 8 container (glibc 2.28, see packaging/Containerfile), so the
# result works on distros from about 2019 on.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENGINE="$(command -v podman || command -v docker)" \
  || { echo "Install podman or docker first." >&2; exit 1; }
[[ "$(uname -m)" == x86_64 ]] || { echo "Only x86_64 is supported." >&2; exit 1; }
mkdir -p "$ROOT/dist"
"$ENGINE" build -t switch2-appimage-builder -f "$ROOT/packaging/Containerfile" "$ROOT/packaging"
"$ENGINE" run --rm --security-opt label=disable \
  -v "$ROOT:/src:ro" -v "$ROOT/dist:/dist" \
  switch2-appimage-builder bash /src/packaging/build-in-container.sh
ls -lh "$ROOT"/dist/*.AppImage
