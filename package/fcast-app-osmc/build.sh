# (c) 2014-2015 Sam Nazarko
# email@samnazarko.co.uk

#!/bin/bash

. ../common.sh
paknam="fcast-app-osmc"
VERSION="1.1"
ADDON_DIR=files/usr/share/fcast-app-osmc/addon/service.fcast.receiver
ADDON_VERSION=$(sed -n 's/.*<addon [^>]*version="\([^"]*\)".*/\1/p' "$ADDON_DIR/addon.xml")
if [ "$VERSION" != "$ADDON_VERSION" ]; then
	echo "version mismatch: control=$VERSION addon.xml=$ADDON_VERSION" >&2
	exit 1
fi
build_in_env "${1}" $(pwd) "$paknam"
build_return=$?
if [ $build_return == 99 ]
then
	echo -e "Building Fcast listner for OSMC."
	out=$(pwd)/files
	sed '/Package/d' -i files/DEBIAN/control
	echo "Package: ${1}-$paknam" >> files/DEBIAN/control
	fix_arch_ctl "files/DEBIAN/control"
	publish_applications_targeted "$(pwd)" "$1" "$paknam"
	dpkg_build files/ ${1}-$paknam.deb
	build_return=$?
fi
teardown_env "${1}"
exit $build_return
