#!/bin/bash

. ../common.sh

set -e

echo "Building package osmc-addon-ctl"
install -Dm0644 README.md files/usr/share/doc/osmc-addon-ctl/README.md
chmod 0755 files/usr/bin/osmc-addon-ctl
chmod 0755 files/DEBIAN/postinst files/DEBIAN/postrm
dpkg_build files/ osmc-addon-ctl.deb
