#!/bin/bash
# Remote Storage for OSMC - system integration.
#
#   sudo ./install.sh            add the icon to My OSMC (+ apt hook that re-adds it after OSMC updates)
#   sudo ./install.sh --remove   undo all of the above
#
# The Kodi addon itself is installed with "Install from zip file" (or by copying it
# to ~/.kodi/addons). This script only touches My OSMC and the apt hook.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK=/usr/local/sbin/osmc-remotestorage-myosmc-hook
APT_CONF=/etc/apt/apt.conf.d/99-osmc-remotestorage

if [ "${1:-}" = "--remove" ]; then
    [ -x "$HOOK" ] && "$HOOK" --remove || python3 "$HERE/myosmc_hook.py" --remove
    rm -f "$HOOK" "$APT_CONF"
    echo "Removed. Managed mounts/shares are left in place; delete them in the addon first if you want them gone."
    exit 0
fi

install -o root -g root -m 0755 "$HERE/myosmc_hook.py" "$HOOK"
cat > "$APT_CONF" <<APT
// Re-add the Remote Storage icon to My OSMC after OSMC updates overwrite it.
DPkg::Post-Invoke { "if [ -x $HOOK ]; then $HOOK --quiet || true; fi"; };
APT
"$HOOK"

# Friendly hints about optional tools
for pair in "mount.cifs:cifs-utils" "mount.nfs:nfs-common" "smbclient:smbclient" "showmount:nfs-common"; do
    tool="${pair%%:*}"; pkg="${pair##*:}"
    command -v "$tool" >/dev/null 2>&1 || [ -x "/sbin/$tool" ] || echo "Optional: '$tool' not found (sudo apt install $pkg)"
done
command -v exportfs >/dev/null 2>&1 || [ -x /usr/sbin/exportfs ] || echo "Optional: NFS shares need: sudo apt install nfs-kernel-server"
echo "Done. Restart Kodi to see the icon: sudo systemctl restart mediacenter"
