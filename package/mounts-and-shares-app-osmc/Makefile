# test/ and deb/ are folders here: without .PHONY make would call those targets up to date
.PHONY: all test clean

all:
	sudo bash build.sh

test:
	python3 -B test/test_helper.py
	python3 -B test/test_mounts_and_shares.py

clean:
	sudo rm -f deb/*.deb deb/*-mounts-and-shares-app-osmc.json > /dev/null 2>&1
