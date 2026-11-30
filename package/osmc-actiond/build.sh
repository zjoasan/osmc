# (c) 2014-2026 OSMC
#
# osmc-actiond: the shared action backend of the OSMC apps. Architecture all.

#!/bin/bash

. ../common.sh

set -e

PKG="osmc-actiond"
LIBDIR="files/usr/lib/osmc-actiond"
DAEMON="$LIBDIR/osmc-actiond"

[ "$(id -u)" -eq 0 ] || { echo "Run as root (make), the package needs root-owned files" >&2; exit 1; }

echo -e "Building package $PKG"

# one version everywhere
VERSION=$(sed -n 's/^Version: //p' files/DEBIAN/control)
daemon_version=$(sed -n "s/^VERSION = '\([^']*\)'.*/\1/p" "$DAEMON")
if [ "$daemon_version" != "$VERSION" ]; then
	echo "version mismatch: control=$VERSION osmc-actiond=$daemon_version" >&2
	exit 1
fi

# nothing broken gets packaged
python3 - "$DAEMON" files/usr/bin/osmc-action $(find files -name '*.py') <<'PY'
import ast, sys
for path in sys.argv[1:]:
    with open(path, encoding='utf-8') as handle:
        ast.parse(handle.read(), path)
PY
python3 -c 'import json, sys; [json.load(open(f)) for f in sys.argv[1:]]' "$LIBDIR"/groups.d/*.json
for script in files/DEBIAN/postinst files/DEBIAN/prerm files/DEBIAN/postrm; do
	sh -n "$script"
done
python3 -B tests/test_actiond.py >/dev/null 2>&1 || { python3 -B tests/test_actiond.py; exit 1; }

# build from a copy: root-owned, with the modes the device needs; the source tree stays as it is
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ROOT="$STAGE/$PKG"
cp -a files "$ROOT"
find "$ROOT" -name __pycache__ -prune -exec rm -rf {} +
find "$ROOT" -type d -exec chmod 0755 {} +
find "$ROOT" -type f -exec chmod 0644 {} +
chmod 0755 "$ROOT"/DEBIAN/postinst "$ROOT"/DEBIAN/prerm "$ROOT"/DEBIAN/postrm \
	"$ROOT/usr/lib/osmc-actiond/osmc-actiond" "$ROOT/usr/bin/osmc-action"
install -d -m 0755 "$ROOT/usr/share/doc/$PKG"
install -m 0644 README.md "$ROOT/usr/share/doc/$PKG/README.md"
chown -R root:root "$ROOT"
# the daemon refuses group files that are not root-owned: check the built ones as it will
OSMC_ACTIOND_GROUP_DIRS="$ROOT/usr/lib/osmc-actiond/groups.d" python3 - "$ROOT" <<'PY'
import json, os, sys
root = sys.argv[1]
for name in sorted(os.listdir(os.path.join(root, 'usr/lib/osmc-actiond/groups.d'))):
    data = json.load(open(os.path.join(root, 'usr/lib/osmc-actiond/groups.d', name)))
    target = root + data.get('module', data.get('exec', ''))
    assert os.path.isfile(target), '%s: %s is not in the package' % (name, target)
PY
( cd "$ROOT" && find . -path ./DEBIAN -prune -o -type f -print | sed 's|^\./||' | sort \
	| xargs -r md5sum > DEBIAN/md5sums )
dpkg_build "$ROOT" "$PKG.deb"
