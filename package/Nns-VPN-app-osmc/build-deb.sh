#!/bin/bash
# build-deb.sh - build the nsvpn-system-osmc package from ./package
#
#   ./build-deb.sh [version]        e.g. ./build-deb.sh 0.1.0
#
# Runs on any Debian/Ubuntu machine (or the Vero itself); needs dpkg-deb only.
# The maintainer comes from $MAINTAINER, else from git config, else a placeholder.
# Output: ./dist/nsvpn-system-osmc_<version>_all.deb
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/package"
PKG=nsvpn-system-osmc
VERSION="${1:-$(sed -n "s/^VERSION = '\(.*\)'/\1/p" "$SRC/usr/lib/nsvpn/nsvpnctl")}"
if [ -z "${MAINTAINER:-}" ]; then
    name=$(git config user.name 2>/dev/null || true)
    mail=$(git config user.email 2>/dev/null || true)
    if [ -n "$name" ] && [ -n "$mail" ]; then MAINTAINER="$name <$mail>"
    else MAINTAINER="nsvpn developers <nsvpn@localhost>"; fi
fi

[[ "$VERSION" =~ ^[0-9][A-Za-z0-9.+~-]*$ ]] || { echo "invalid version: $VERSION" >&2; exit 1; }
command -v dpkg-deb >/dev/null || { echo "dpkg-deb is needed (apt install dpkg)" >&2; exit 1; }

BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
ROOT="$BUILD/$PKG"
cp -a "$SRC" "$ROOT"

# permissions: everything root-owned (--root-owner-group), scripts executable
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT/usr/lib/nsvpn/nsvpnctl" "$ROOT/usr/lib/nsvpn/osmcvpn-helper" "$ROOT/usr/lib/nsvpn/openvpn-dns" "$ROOT/usr/sbin/nsvpn-exec"
chmod 0440 "$ROOT/etc/sudoers.d/nsvpn"
chmod 0755 "$ROOT"/DEBIAN/{preinst,postinst,prerm,postrm}
ln -s ../lib/nsvpn/nsvpnctl "$ROOT/usr/sbin/nsvpnctl"

# syntax checks before packaging anything broken
python3 -m py_compile "$ROOT/usr/lib/nsvpn/nsvpnctl" "$ROOT/usr/lib/nsvpn/osmcvpn-helper" && rm -rf "$ROOT/usr/lib/nsvpn/__pycache__"
if command -v visudo >/dev/null; then visudo -cqf "$ROOT/etc/sudoers.d/nsvpn"; fi
for script in "$ROOT/usr/sbin/nsvpn-exec" "$ROOT/usr/lib/nsvpn/openvpn-dns" "$ROOT"/DEBIAN/{preinst,postinst,prerm,postrm}; do
    sh -n "$script"
done

# md5sums and the control fields filled in at build time
( cd "$ROOT" && find . -path ./DEBIAN -prune -o -type f -print | sed 's|^\./||' | sort \
    | xargs -r md5sum > DEBIAN/md5sums )
SIZE=$(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
sed -i -e "s|@VERSION@|$VERSION|" -e "s|@MAINTAINER@|$MAINTAINER|" -e "s|@SIZE@|$SIZE|" \
    "$ROOT/DEBIAN/control"

mkdir -p "$HERE/dist"
OUT="$HERE/dist/${PKG}_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$OUT" >/dev/null
echo "built $OUT"
dpkg-deb --info "$OUT" | sed -n '/Package:/,/Description:/p'
