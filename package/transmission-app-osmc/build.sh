# (c) 2014-2015 Sam Nazarko
# email@samnazarko.co.uk

#!/bin/bash

. ../common.sh
VERSION="3.00"
ADDON_ID="script.module.osmcsetting.transmission"

ADDON="files/usr/share/kodi/addons/$ADDON_ID"
GROUP_MODULE="files/usr/lib/transmission-app-osmc/actiond-transmission.py"
GROUP_FILE="files/usr/lib/osmc-actiond/groups.d/transmission.json"

check_app_files()
{
        # the app's Kodi add-on and its osmc-actiond group: nothing broken gets packaged
        command -v /usr/bin/python3 >/dev/null || { echo "python3 missing: app files not checked"; return 0; }
        /usr/bin/python3 - "$GROUP_MODULE" $(find "$ADDON" -name '*.py') <<'PY' || return 1
import ast, sys
for path in sys.argv[1:]:
    with open(path, encoding='utf-8') as handle:
        ast.parse(handle.read(), path)
PY
        /usr/bin/python3 -c 'import sys, xml.dom.minidom; [xml.dom.minidom.parse(f) for f in sys.argv[1:]]' \
                $(find "$ADDON" -name '*.xml') || return 1
        /usr/bin/python3 -c 'import json, sys; json.load(open(sys.argv[1]))' "$GROUP_FILE" || return 1
        /usr/bin/python3 -B tests/test_transmission.py >/dev/null 2>&1 || { /usr/bin/python3 -B tests/test_transmission.py; return 1; }
}

package_from_copy()
{
	# build from a copy: root-owned, as osmc-actiond only loads a group module that root owns
	# and others cannot write; the source tree keeps its owner
	local stage
	stage=$(mktemp -d)
	cp -a files "$stage/pkg"
	find "$stage/pkg" -name __pycache__ -prune -exec rm -rf {} +
	for dir in "usr/share/kodi/addons/$ADDON_ID" usr/lib/transmission-app-osmc usr/lib/osmc-actiond; do
		find "$stage/pkg/$dir" -type d -exec chmod 0755 {} +
		find "$stage/pkg/$dir" -type f -exec chmod 0644 {} +
	done
	chown -R root:root "$stage/pkg"
	dpkg_build "$stage/pkg" "$1"
	local result=$?
	rm -rf "$stage"
	return $result
}

pull_source "https://github.com/transmission/transmission-releases/raw/master/transmission-${VERSION}.tar.xz" "$(pwd)/src"
if [ $? != 0 ]; then echo -e "Error downloading" && exit 1; fi
# Until Trixie: the fixed toolchains (11.0.0-6) are only in OSMC's bullseye-devel.
# Pinned so only *-toolchain-osmc comes from devel; nothing else on the device is upgraded from it.
ischroot
if [ $? -eq 1 ] && [ ! -f /etc/apt/sources.list.d/osmc-bullseye-devel.list ]
then
	echo -e "Adding OSMC bullseye-devel to apt (toolchains only)"
	echo "deb https://apt.osmc.tv bullseye-devel main" > /etc/apt/sources.list.d/osmc-bullseye-devel.list
	printf '%s\n' \
		'Package: *' 'Pin: release n=bullseye-devel' 'Pin-Priority: 50' '' \
		'Package: *-toolchain-osmc' 'Pin: release n=bullseye-devel' 'Pin-Priority: 990' \
		> /etc/apt/preferences.d/osmc-bullseye-devel
fi
# Build in native environment
build_in_env "${1}" $(pwd) "transmission-app-osmc"
build_return=$?
if [ $build_return == 99 ]
then
	echo -e "Building Transmission"
	out=$(pwd)/files
	sed '/Package/d' -i files/DEBIAN/control
	rm -f files/etc/osmc/apps.d/*transmission-app-osmc
	update_sources
	handle_dep "python3"
	check_app_files || exit 1
	handle_dep "autoconf"
	handle_dep "libtool"
	handle_dep "pkg-config"
	handle_dep "intltool"
	handle_dep "libssl-dev"
	handle_dep "zlib1g-dev"
	handle_dep "libcurl4-openssl-dev"
	handle_dep "libnatpmp-dev"
	handle_dep "libglib2.0-dev"
	handle_dep "libevent-dev"
	handle_dep "libminiupnpc-dev"
	handle_dep "libsystemd-dev"
	mkdir -p files/etc/osmc/apps.d
	echo "Package: ${1}-transmission-app-osmc" >> files/DEBIAN/control && APP_FILE="files/etc/osmc/apps.d/${1}-transmission-app-osmc"
    echo -e "Transmission Client\ntransmission.service" > $APP_FILE
    pushd src/transmission*
    rm m4/glib-gettext.m4 # Fix m4_copy error
    autoreconf -vif .
    ./configure --prefix=/usr --without-inotify --without-gtk --with-systemd-daemon --enable-lightweight CFLAGS="-O3 -fomit-frame-pointer"
    $BUILD
    make install DESTDIR=${out}
	if [ $? != 0 ]; then echo "Error occured during build" && exit 1; fi
	strip_files "${out}"
	strip -s "${out}"/usr/bin/*
	popd
	fix_arch_ctl "files/DEBIAN/control"
	publish_applications_targeted "$(pwd)" "$1" "transmission-app-osmc"
	package_from_copy ${1}-transmission-app-osmc.deb
	build_return=$?
fi
teardown_env "${1}"
exit $build_return
