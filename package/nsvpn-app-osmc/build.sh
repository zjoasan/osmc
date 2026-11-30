# (c) 2014-2026 OSMC
#
# nsvpn-app-osmc: VPN for OSMC (Vero V). Architecture all, App Store entry for vero5 only.

#!/bin/bash

. ../common.sh

set -e

PKG="nsvpn-app-osmc"
DEVICES="vero5"  # kernel 4.9 with legacy iptables; other kernels get the nftables variant
ADDONS="files/usr/share/kodi/addons"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (make), the package needs root-owned files" >&2; exit 1; }

echo -e "Building package $PKG"

# one version everywhere
VERSION=$(sed -n 's/^Version: //p' files/DEBIAN/control)
for addon in script.module.osmcsetting.vpn script.osmc.vpntoggle; do
	addon_version=$(sed -n 's/.*<addon [^>]*version="\([^"]*\)".*/\1/p' "$ADDONS/$addon/addon.xml")
	if [ "$addon_version" != "$VERSION" ]; then
		echo "version mismatch: control=$VERSION $addon=$addon_version" >&2
		exit 1
	fi
done
helper_version=$(sed -n "s/^VERSION = '\([^']*\)'.*/\1/p" files/usr/lib/nsvpn/osmcvpn-helper)
if [ "$helper_version" != "$VERSION" ]; then
	echo "version mismatch: control=$VERSION osmcvpn-helper=$helper_version" >&2
	exit 1
fi
app_version=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' app.json)
if [ "$app_version" != "$VERSION" ]; then
	echo "version mismatch: control=$VERSION app.json=$app_version" >&2
	exit 1
fi

# nothing broken gets packaged
python3 - files/usr/lib/nsvpn/nsvpnctl files/usr/lib/nsvpn/osmcvpn-helper files/usr/lib/nsvpn/nsvpn-monitor \
	$(find "$ADDONS" -name '*.py') <<'PY'
import ast, sys
for path in sys.argv[1:]:
    with open(path, encoding='utf-8') as handle:
        ast.parse(handle.read(), path)
PY
python3 -c 'import sys, xml.dom.minidom; [xml.dom.minidom.parse(f) for f in sys.argv[1:]]' \
	$(find "$ADDONS" -name '*.xml')
for script in files/DEBIAN/preinst files/DEBIAN/postinst files/DEBIAN/prerm files/DEBIAN/postrm \
	files/usr/sbin/nsvpn-exec files/usr/lib/nsvpn/openvpn-dns; do
	sh -n "$script"
done
python3 -c 'import json, sys; json.load(open(sys.argv[1]))' files/usr/lib/osmc-actiond/groups.d/vpn.json
python3 -B tests/test_vpn_myosmc.py >/dev/null 2>&1 || { python3 -B tests/test_vpn_myosmc.py; exit 1; }

# build from a copy: root-owned, with the modes the device needs; the source tree stays as it is
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/$PKG"
cp -a files "$ROOT"
find "$ROOT" -name __pycache__ -prune -exec rm -rf {} +
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT"/DEBIAN/preinst "$ROOT"/DEBIAN/postinst "$ROOT"/DEBIAN/prerm "$ROOT"/DEBIAN/postrm \
	"$ROOT"/usr/lib/nsvpn/nsvpnctl "$ROOT"/usr/lib/nsvpn/osmcvpn-helper "$ROOT"/usr/lib/nsvpn/openvpn-dns \
	"$ROOT"/usr/lib/nsvpn/nsvpn-monitor "$ROOT"/usr/sbin/nsvpn-exec
ln -s ../lib/nsvpn/nsvpnctl "$ROOT/usr/sbin/nsvpnctl"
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
