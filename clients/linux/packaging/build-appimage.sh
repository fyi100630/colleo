#!/usr/bin/env bash
# Build Colleo-x86_64.AppImage: the Linux client plus the brain on a
# standalone CPython, in one file. Builds only; never uploads or publishes.
#
#   clients/linux/packaging/build-appimage.sh [--no-pipewire] [--appdir-only]
#
# --appdir-only stops before the AppImage: build-deb.sh packages the same AppDir.
#
# Linux x86_64 only. Needs: cargo (pinned toolchain), libpipewire-0.3-dev and
# clang (unless --no-pipewire), curl, sha256sum, tar, file. Every download is
# pinned and checked against its SHA-256 before use; the brain's Python
# dependencies are the exact pins in pyproject.toml, wheels only.
#
# Output: .scratch/appimage/Colleo-x86_64.AppImage
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
OUT="$ROOT/.scratch/appimage"
CACHE="$OUT/cache"
APPDIR="$OUT/Colleo.AppDir"
FEATURES="--features pipewire"
APPDIR_ONLY=""
for arg in "$@"; do
  case "$arg" in
    --no-pipewire) FEATURES="" ;;
    --appdir-only) APPDIR_ONLY=1 ;;
    *)
      echo "unknown argument $arg" >&2
      exit 2
      ;;
  esac
done

if [ "$(uname -s)-$(uname -m)" != "Linux-x86_64" ]; then
  echo "build-appimage.sh runs on Linux x86_64 only" >&2
  exit 2
fi

# name|url|sha256
PYTHON="cpython-3.12.16+20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-x86_64-unknown-linux-gnu-install_only.tar.gz|6774c7f49ee21c1723f7ac91961a5bf9f3ee3ae6e4d82ff58bd358958b546461"
TOOL="appimagetool-1.9.1-x86_64.AppImage|https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage|ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
RUNTIME="runtime-20251108-x86_64|https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64|2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"
SPA_HEADERS="libspa-0.2-dev_1.0.5-1_amd64.deb|https://launchpad.net/ubuntu/+archive/primary/+files/libspa-0.2-dev_1.0.5-1_amd64.deb|6c99d162e23e13cacf8bc3edc312c60545281078398e52e34dc5ebb4209649dc"
PIPEWIRE_HEADERS="libpipewire-0.3-dev_1.0.5-1_amd64.deb|https://launchpad.net/ubuntu/+archive/primary/+files/libpipewire-0.3-dev_1.0.5-1_amd64.deb|c0b34ed6a34391a94c0711966dbea9b6b5a98758d88813824c05d6662e0b60c9"

fetch() { # spec -> prints the verified local path
  local name url sum
  IFS='|' read -r name url sum <<<"$1"
  mkdir -p "$CACHE"
  if [ ! -f "$CACHE/$name" ]; then
    curl --fail --location --proto '=https' --silent --show-error -o "$CACHE/$name.part" "$url"
    mv "$CACHE/$name.part" "$CACHE/$name"
  fi
  if ! echo "$sum  $CACHE/$name" | sha256sum --check --status; then
    echo "checksum mismatch for $name; deleting it" >&2
    rm -f "$CACHE/$name"
    exit 1
  fi
  echo "$CACHE/$name"
}

echo "1/6 client (release$( [ -n "$FEATURES" ] && echo ', pipewire'))"
# No build machine paths in the binary (panic locations, debug strings):
# the repo, the cargo home and the home directory are remapped. Whichever
# mapping wins for a path under both, neither real prefix stays.
CARGO_HOME_DIR=${CARGO_HOME:-$HOME/.cargo}
export RUSTFLAGS="--remap-path-prefix=$HOME=/build-home --remap-path-prefix=$CARGO_HOME_DIR=/cargo --remap-path-prefix=$ROOT=/colleo"
# Its own target dir: other RUSTFLAGS would rebuild the normal one.
export CARGO_TARGET_DIR="$OUT/target"
# Ubuntu 22.04's PipeWire headers are too old for the Rust crate; its library has
# all that is used here. So those of 24.04 are read, and 22.04's own is linked.
if [ -n "$FEATURES" ] && ! pkg-config --atleast-version=1.0 libpipewire-0.3; then
  mkdir -p "$OUT/headers"
  for spec in "$SPA_HEADERS" "$PIPEWIRE_HEADERS"; do
    dpkg-deb -x "$(fetch "$spec")" "$OUT/headers"
  done
  for pc in libspa-0.2 libpipewire-0.3; do
    sed "s|^includedir=.*|includedir=$OUT/headers/usr/include|" "$(pkg-config --variable=pcfiledir $pc)/$pc.pc" >"$OUT/headers/$pc.pc"
  done
  export PKG_CONFIG_PATH="$OUT/headers"
fi
# shellcheck disable=SC2086
cargo build --locked --release --manifest-path "$ROOT/clients/Cargo.toml" -p colleo-linux $FEATURES

echo "2/6 AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
install -m 0755 "$CARGO_TARGET_DIR/release/colleo-linux" "$APPDIR/usr/bin/colleo-linux"
install -m 0755 "$ROOT/clients/linux/packaging/AppRun" "$APPDIR/AppRun"
install -m 0644 "$ROOT/clients/linux/packaging/colleo.desktop" "$APPDIR/colleo.desktop"
install -m 0644 "$ROOT/clients/linux/packaging/colleo.svg" "$APPDIR/colleo.svg"
if [ -n "$FEATURES" ]; then
  # AppRun checks for the host's libpipewire before it starts the client
  # and prints the install command when it is missing.
  mkdir -p "$APPDIR/usr/share/colleo"
  : >"$APPDIR/usr/share/colleo/needs-libpipewire"
fi

echo "3/6 standalone CPython"
tar -xzf "$(fetch "$PYTHON")" -C "$APPDIR"   # extracts python/

echo "4/6 brain and its pinned dependencies (wheels only)"
"$APPDIR/python/bin/python3" -I -m pip install --disable-pip-version-check --no-cache-dir --no-compile \
  --only-binary ':all:' --no-binary colleo "$ROOT"
# No microphone package, no tests, no caches in the image.
find "$APPDIR/python" -name '__pycache__' -type d -prune -exec rm -rf {} +
# pip records where a local project came from (direct_url.json holds the
# checkout's file:// URL). Drop it, and its line in RECORD.
for f in "$APPDIR"/python/lib/python3*/site-packages/*.dist-info/direct_url.json; do
  [ -e "$f" ] || continue
  dist=$(dirname "$f")
  rm -f "$f"
  sed -i "\#^$(basename "$dist")/direct_url.json,#d" "$dist/RECORD"
done

echo "5/6 no build machine paths in what we ship"
SITE=$(echo "$APPDIR"/python/lib/python3*/site-packages)
OURS=("$APPDIR/usr" "$APPDIR/AppRun" "$APPDIR/colleo.desktop" "$SITE/colleo" "$SITE"/colleo-*.dist-info)
LEAKS=$(grep -rlF --binary-files=text -e "$HOME" -e "$ROOT" "${OURS[@]}" || true)
if [ -n "$LEAKS" ]; then
  echo "build machine paths found in:" >&2
  echo "$LEAKS" >&2
  exit 1
fi
echo "clean: no $HOME or $ROOT in the client, the brain or its metadata"

if [ -n "$APPDIR_ONLY" ]; then
  echo "built $APPDIR (no AppImage)"
  exit 0
fi

echo "6/6 AppImage"
TOOL_PATH=$(fetch "$TOOL")
RUNTIME_PATH=$(fetch "$RUNTIME")
chmod +x "$TOOL_PATH"
# --appimage-extract-and-run: no FUSE needed on build machines.
ARCH=x86_64 "$TOOL_PATH" --appimage-extract-and-run --runtime-file "$RUNTIME_PATH" --no-appstream \
  "$APPDIR" "$OUT/Colleo-x86_64.AppImage"
sha256sum "$OUT/Colleo-x86_64.AppImage"
echo "built $OUT/Colleo-x86_64.AppImage (not published)"
