all:
	@echo "Specify a target:\nmake rbp1\nmake armv6l\nmake i386"

armv6l:
	sudo bash build.sh "armv6l"

armv7:
	sudo bash build.sh "armv7"

aarch64:
	sudo bash build.sh "aarch64"

i386:
	sudo setarch i686 bash build.sh "i386"

amd64:
	sudo bash build.sh "amd64"

test:
	python3 -B tests/test_transmission.py

# clean removes what "make install" of Transmission put into files/usr; the app's Kodi add-on
# (usr/share/kodi) and its osmc-actiond group (usr/lib/transmission-app-osmc, usr/lib/osmc-actiond) stay
clean:
	sudo rm -f *.deb > /dev/null 2>&1
	sudo find files/usr -mindepth 1 -maxdepth 1 ! -name share ! -name lib -exec rm -rf {} + > /dev/null 2>&1
	sudo find files/usr/share -mindepth 1 -maxdepth 1 ! -name kodi -exec rm -rf {} + > /dev/null 2>&1
	sudo find files/usr/lib -mindepth 1 -maxdepth 1 ! -name transmission-app-osmc ! -name osmc-actiond -exec rm -rf {} + > /dev/null 2>&1
	sudo rm -f files/etc/osmc/apps.d/*transmission-app-osmc >/dev/null 2>&1
	sudo rm -rf src/ >/dev/null 2>&1
