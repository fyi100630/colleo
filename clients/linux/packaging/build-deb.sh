#!/usr/bin/env bash
# Build colleo_<version>_amd64.deb for Ubuntu: the AppImage's own content (the
# Linux client plus the brain on a standalone CPython), with the Ubuntu app
# (clients/linux/app) and its menu entry. Builds only; never installs, uploads or publishes.
#
#   clients/linux/packaging/build-deb.sh
#
# What the package adds over the AppImage: ai.colleo.app.desktop is installed,
# so GNOME accepts Colleo's app id and binds the Wayland stop shortcut that
# Background mode needs (src/monitor.rs), apt installs PipeWire's library, and
# AppArmor profiles let colleagues and the browser run in their sandboxes.
#
# Ubuntu x86_64 only. Needs what build-appimage.sh needs, plus dpkg-dev. The
# package runs on the Ubuntu release it was built on and later ones: its C
# library dependency comes from the build machine (dpkg-shlibdeps).
# Built on 22.04, one package is for 22.04 and all that came after it.
#
# Output: .scratch/deb/colleo_<version>_amd64.deb
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
PACKAGING="$ROOT/clients/linux/packaging"
APPDIR="$ROOT/.scratch/appimage/Colleo.AppDir"
OUT="$ROOT/.scratch/deb"
STAGE="$OUT/stage"
LIB="$STAGE/usr/lib/colleo"
BUN_VERSION=1.4.5
BUN_SHA256=dcb23a18a1c2fff12d57bcef696dbbb42eb67fde29f43816ecb595459a24c463

command -v dpkg-shlibdeps >/dev/null || {
  echo "dpkg-shlibdeps not found: sudo apt install dpkg-dev" >&2
  exit 2
}

"$PACKAGING/build-appimage.sh" --appdir-only

echo "deb 1/3 files"
rm -rf "$STAGE"
mkdir -p "$LIB" "$STAGE/usr/bin" "$STAGE/DEBIAN"
cp -a "$APPDIR/AppRun" "$APPDIR/python" "$APPDIR/usr" "$LIB/"
# pip's console scripts start with the build folder's Python, which exists on
# no other machine: they cannot run, and AppRun never uses them.
grep -rlIF "#!$APPDIR/" "$LIB/python/bin" | xargs -r rm -f
cp -a "$ROOT/clients/linux/app" "$LIB/app"
rm -rf "$LIB/app/__pycache__"
mkdir "$LIB/app/lang"
cp "$ROOT"/src/colleo/lang/*.json "$LIB/app/lang/"
# What the light browser runs in its pages is the Mac program's, out of its Swift file.
sed -n '/##"""$/,/^"""##$/p' "$ROOT/app/Sources/colleo-webkit/PageScript.swift" | sed '1d;$d' >"$LIB/app/webkit-page.js"
grep -q 'globalThis.colleo = ' "$LIB/app/webkit-page.js"
install -m 0755 "$PACKAGING/deb/lock" "$PACKAGING/deb/update" "$LIB/"
install -D -m 0644 "$PACKAGING/deb/ai.colleo.app.policy" "$STAGE/usr/share/polkit-1/actions/ai.colleo.app.policy"
install -m 0755 "$PACKAGING/deb/colleo-app" "$STAGE/usr/bin/colleo-app"
for profile in colleo-lock colleo-browser colleo-webkit; do
  install -D -m 0644 "$PACKAGING/deb/$profile" "$STAGE/etc/apparmor.d/$profile"
  echo "/etc/apparmor.d/$profile"
done >"$STAGE/DEBIAN/conffiles"
# The program that controls Colleo's browser; the browser itself is downloaded
# when the user asks for it. Built once (browser/build.sh: git, bun, a C compiler).
KIT=$(ls -t "$ROOT"/.scratch/browse/colleo-browse-*-linux-x64.tar.gz 2>/dev/null | head -n 1 || true)
if [ -z "$KIT" ]; then
  if ! command -v bun >/dev/null; then
    echo "bun $BUN_VERSION, for this build only"
    mkdir -p "$OUT/bun"
    curl --fail --location --proto '=https' --silent --show-error -o "$OUT/bun/bun.zip" \
      "https://github.com/oven-sh/bun/releases/download/bun-v$BUN_VERSION/bun-linux-x64-baseline.zip"
    echo "$BUN_SHA256  $OUT/bun/bun.zip" | sha256sum --check --status || {
      echo "checksum mismatch for bun" >&2
      exit 1
    }
    python3 -I -m zipfile -e "$OUT/bun/bun.zip" "$OUT/bun"
    chmod +x "$OUT/bun/bun-linux-x64-baseline/bun"
    export PATH="$OUT/bun/bun-linux-x64-baseline:$PATH"
  fi
  sh "$ROOT/browser/build.sh" "$ROOT/.scratch/browse"
  KIT=$(ls -t "$ROOT"/.scratch/browse/colleo-browse-*-linux-x64.tar.gz | head -n 1)
fi
mkdir "$LIB/browse"
tar -xzf "$KIT" -C "$LIB/browse" --no-same-owner
[ -x "$LIB/browse/bin/colleo-browse" ] || {
  echo "no colleo-browse in $KIT" >&2
  exit 1
}
install -m 0755 "$PACKAGING/deb/postinst" "$PACKAGING/deb/prerm" "$STAGE/DEBIAN/"
ln -s ../lib/colleo/AppRun "$STAGE/usr/bin/colleo"
install -D -m 0644 "$PACKAGING/deb/ai.colleo.app.desktop" "$STAGE/usr/share/applications/ai.colleo.app.desktop"
install -D -m 0644 "$PACKAGING/colleo.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/ai.colleo.app.svg"
install -D -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/colleo/copyright"
# The installed folder is read-only for users, so Python could never cache its
# bytecode there: ship it, or every start compiles the brain again.
# unchecked-hash: valid whatever file times dpkg sets. -B: the interpreter doing
# this must not cache its own imports first, with this machine's paths in them.
"$LIB/python/bin/python3" -I -B -m compileall -q -j 0 --invalidation-mode unchecked-hash \
  -s "$STAGE" "$LIB/python/lib" >"$OUT/compile.log" || {
  # The standard library's own test files hold deliberate syntax errors.
  if grep '^\*\*\*' "$OUT/compile.log" | grep -vE '/(test|tests|lib2to3)/'; then
    echo "bytecode did not compile" >&2
    exit 1
  fi
}
# It can also end before it began, without a word about any file.
if ! ls "$LIB"/python/lib/python3.*/site-packages/colleo/__pycache__/*.pyc >/dev/null 2>&1; then
  echo "bytecode is missing: compiling it did not run" >&2
  exit 1
fi
LEAKS=$(grep -rlF --binary-files=text -e "$ROOT" "$STAGE" || true)
if [ -n "$LEAKS" ]; then
  echo "build machine paths found in:" >&2
  echo "$LEAKS" | head >&2
  exit 1
fi

echo "deb 2/3 control"
VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml" | head -n 1)
# apt leaves a package alone that has the version it already installed. To try a
# newer build of the same version: COLLEO_DEB_REVISION=2 makes it 0.4.1-2.
VERSION=$VERSION${COLLEO_DEB_REVISION:+-$COLLEO_DEB_REVISION}
# The client's libraries (C library, PipeWire) with the versions it needs.
# dpkg-shlibdeps wants a debian/control beside it.
mkdir -p "$OUT/shlibs/debian"
printf 'Source: colleo\n\nPackage: colleo\nArchitecture: amd64\n' >"$OUT/shlibs/debian/control"
LIBS=$(cd "$OUT/shlibs" && dpkg-shlibdeps -O "$LIB/usr/bin/colleo-linux" | sed -n 's/^shlibs:Depends=//p')
[ -n "$LIBS" ] || {
  echo "dpkg-shlibdeps found no dependencies" >&2
  exit 1
}
cat >"$STAGE/DEBIAN/control" <<CONTROL
Package: colleo
Version: $VERSION
Architecture: amd64
Maintainer: Colleo contributors <https://github.com/chengmatt416/colleo/issues>
Installed-Size: $(du -sk --exclude=DEBIAN "$STAGE" | cut -f 1)
Depends: $LIBS, fonts-inter, fonts-jetbrains-mono, fonts-noto-cjk, fonts-rufscript, python3 (>= 3.10), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, gir1.2-soup-3.0, gir1.2-ayatanaappindicator3-0.1, gir1.2-secret-1, gir1.2-atspi-2.0, at-spi2-core, bubblewrap, curl, git, dbus, libglib2.0-bin, poppler-utils, libxss1, pkexec, sound-theme-freedesktop, pulseaudio-utils, qrencode, unzip, x11-utils, xdg-utils, xvfb
Recommends: crun, fonts-lxgw-wenkai, podman, speech-dispatcher, uidmap, xdg-desktop-portal, xwayland
Section: utils
Priority: optional
Homepage: https://github.com/chengmatt416/colleo
Description: Computer-use agent for your screen (preview)
 Colleo plans and does chores in your apps with the model you choose. Dry run
 is the default: it plans every step and touches nothing. It names who gets
 your screen and sends nothing before you agree.
CONTROL

echo "deb 3/3 package"
DEB="$OUT/colleo_${VERSION}_amd64.deb"
rm -f "$DEB"
# Readable by everyone whatever the builder's umask, owned by root.
chmod -R u=rwX,go=rX "$STAGE"
dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$DEB"
sha256sum "$DEB"
echo "built $DEB (not installed, not published)"
