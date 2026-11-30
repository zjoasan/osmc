# (c) 2014-2026 OSMC
#
# fcast-app-osmc: FCast receiver for Kodi, with My OSMC > FCast. Architecture all.

#!/bin/bash

. ../common.sh

set -e

PKG="fcast-app-osmc"
DEVICES="vero5"  # App Store entries only; the package itself installs on any device
ADDONS="files/usr/share/kodi/addons"
GROUP_MODULE="files/usr/lib/fcast-app-osmc/actiond-fcast.py"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (make), the package needs root-owned files" >&2; exit 1; }

echo -e "Building package $PKG"

# up to 0.1.1 the add-on lived here; a copy left over (unzipped over an old tree) would be packaged again
if [ -d files/usr/share/fcast-app-osmc/addon ]; then
	echo "files/usr/share/fcast-app-osmc/addon is left over from 0.1.1: the add-ons are in $ADDONS now. Remove it." >&2
	exit 1
fi

# one version everywhere
VERSION=$(sed -n 's/^Version: //p' files/DEBIAN/control)
for addon in service.fcast.receiver script.module.osmcsetting.fcast; do
	addon_version=$(sed -n 's/.*<addon [^>]*version="\([^"]*\)".*/\1/p' "$ADDONS/$addon/addon.xml")
	if [ "$addon_version" != "$VERSION" ]; then
		echo "version mismatch: control=$VERSION $addon=$addon_version" >&2
		exit 1
	fi
done
app_version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' app.json)
if [ "$app_version" != "$VERSION" ]; then
	echo "version mismatch: control=$VERSION app.json=$app_version" >&2
	exit 1
fi

# nothing broken gets packaged
python3 - "$GROUP_MODULE" files/usr/bin/fcast-send $(find "$ADDONS" -name '*.py') <<'PY'
import ast, sys
for path in sys.argv[1:]:
    with open(path, encoding='utf-8') as handle:
        ast.parse(handle.read(), path)
PY
python3 -c 'import sys, xml.dom.minidom; [xml.dom.minidom.parse(f) for f in sys.argv[1:]]' \
	$(find "$ADDONS" -name '*.xml') files/usr/share/fcast-app-osmc/avahi/fcast-osmc.service
python3 -c 'import json, sys; json.load(open(sys.argv[1]))' files/usr/lib/osmc-actiond/groups.d/fcast.json
for script in files/DEBIAN/postinst files/DEBIAN/prerm files/DEBIAN/postrm; do
	sh -n "$script"
done
python3 -B tests/test_fcast.py >/dev/null 2>&1 || { python3 -B tests/test_fcast.py; exit 1; }

# build from a copy: root-owned (osmc-actiond only loads a group module root owns), with the
# modes the device needs; the source tree stays as it is
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/$PKG"
cp -a files "$ROOT"
find "$ROOT" -name __pycache__ -prune -exec rm -rf {} +
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT"/DEBIAN/postinst "$ROOT"/DEBIAN/prerm "$ROOT"/DEBIAN/postrm "$ROOT/usr/bin/fcast-send"
chown -R root:root "$ROOT"
( cd "$ROOT" && find . -path ./DEBIAN -prune -o -type f -print | sed 's|^\./||' | sort \
	| xargs -r md5sum > DEBIAN/md5sums )
dpkg_build "$ROOT" "$PKG.deb"

# the App Store entries
for device in $DEVICES; do
	echo -e "Publishing application for platform ${device}"
	cp app.json "${device}-${PKG}.json"
done
