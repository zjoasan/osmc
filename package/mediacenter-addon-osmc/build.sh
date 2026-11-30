#!/bin/bash
# (c) 2014-2015 Sam Nazarko
# email@samnazarko.co.uk

. ../common.sh

echo -e "Building package mediacenter-addon-osmc"

# Refuse to package an incomplete tree: dpkg removes from the device every file the new
# package lacks, so a .deb built from a partial src/ uninstalls most of My OSMC.
for addon in service.osmc.settings script.osmc.setup script.module.osmccommon script.module.xmltodict \
	$(sed -n 's/.*<import addon="\(script\.module\.osmc[^"]*\)".*/\1/p' src/service.osmc.settings/addon.xml); do
	if [ ! -f "src/$addon/addon.xml" ]; then
		echo "src/$addon/addon.xml is missing: build from a complete checkout" >&2
		exit 1
	fi
done

# the shared module kit in osmccommon (osmc_ui, osmc_actions, osmc_folder, osmc_watcher,
# osmc_editor) is what the app modules build on: it is tested before it is packaged
if command -v python3 >/dev/null; then
	python3 -B tests/test_osmccommon_kit.py >/dev/null 2>&1 || { python3 -B tests/test_osmccommon_kit.py; exit 1; }
fi

make clean
mkdir -p files/usr/share/kodi/addons
cp -ar src/* files/usr/share/kodi/addons

dpkg_build files/ mediacenter-addon-osmc.deb
