# (c) 2014-2026 OSMC
#
# mounts-and-shares-app-osmc: My OSMC > Mounts and Shares. Architecture all.

#!/bin/bash

. ../common.sh

set -e

PKG="mounts-and-shares-app-osmc"
DEVICES="rbp4 vero5"  # App Store entries only; the package itself installs on any device
ADDON="files/usr/share/kodi/addons/script.module.osmcsetting.remotestorage"
HELPER="files/usr/lib/mounts-and-shares/remotestorage-helper"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (make), the package needs root-owned files" >&2; exit 1; }

echo -e "Building package $PKG"

# one version everywhere
VERSION=$(sed -n 's/^Version: //p' files/DEBIAN/control)
addon_version=$(sed -n 's/.*<addon [^>]*version="\([^"]*\)".*/\1/p' "$ADDON/addon.xml")
helper_version=$(sed -n "s/^VERSION = '\([^']*\)'.*/\1/p" "$HELPER")
app_version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' app.json)
for pair in "addon.xml:$addon_version" "helper:$helper_version" "app.json:$app_version"; do
	if [ "${pair#*:}" != "$VERSION" ]; then
		echo "version mismatch: control=$VERSION ${pair%%:*}=${pair#*:}" >&2
		exit 1
	fi
done

# nothing broken gets packaged
python3 - "$HELPER" $(find "$ADDON" -name '*.py') <<'PY'
import ast, sys
for path in sys.argv[1:]:
    with open(path, encoding='utf-8') as handle:
        ast.parse(handle.read(), path)
PY
python3 -c 'import sys, xml.dom.minidom; [xml.dom.minidom.parse(f) for f in sys.argv[1:]]' \
	$(find "$ADDON" -name '*.xml')
for script in files/DEBIAN/postinst files/DEBIAN/prerm files/DEBIAN/postrm; do
	sh -n "$script"
done
if command -v visudo >/dev/null; then visudo -cqf files/etc/sudoers.d/mounts-and-shares; fi
python3 -B tests/test_helper.py >/dev/null 2>&1 || { python3 -B tests/test_helper.py; exit 1; }

# build from a copy: root-owned, with the modes the device needs; the source tree stays as it is
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/$PKG"
cp -a files "$ROOT"
find "$ROOT" -name __pycache__ -prune -exec rm -rf {} +
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT"/DEBIAN/postinst "$ROOT"/DEBIAN/prerm "$ROOT"/DEBIAN/postrm \
	"$ROOT/usr/lib/mounts-and-shares/remotestorage-helper"
chmod 0440 "$ROOT/etc/sudoers.d/mounts-and-shares"
install -d -m 0755 "$ROOT/usr/share/doc/$PKG"
install -m 0644 README.md "$ROOT/usr/share/doc/$PKG/README.md"
chown -R root:root "$ROOT"
( cd "$ROOT" && find . -path ./DEBIAN -prune -o -type f -print | sed 's|^\./||' | sort \
	| xargs -r md5sum > DEBIAN/md5sums )
dpkg_build "$ROOT" "$PKG.deb"

# the App Store entries
for device in $DEVICES; do
	echo -e "Publishing application for platform ${device}"
	cp app.json "${device}-${PKG}.json"
done
