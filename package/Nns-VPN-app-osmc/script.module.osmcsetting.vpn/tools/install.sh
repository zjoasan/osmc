#!/bin/bash
# OSMC VPN module - system integration.
#
#   sudo ./install.sh            add the VPN icon to My OSMC (+ apt hook that re-adds it after OSMC updates)
#   sudo ./install.sh --remove   undo the My OSMC changes (VPN profiles are left in place)
#
# Install the two Kodi addons with "Install from zip file" first:
#   script.module.osmcsetting.vpn (the module) and script.osmc.vpntoggle (Programs menu toggle).
set -euo pipefail
[ "$(id -u)" -eq 0 ] || exec sudo "$0" "$@"

HERE="$(cd "$(dirname "$0")" && pwd)"
HOOK=/usr/local/sbin/osmc-vpn-myosmc-hook
APT_CONF=/etc/apt/apt.conf.d/99-osmc-vpn

if [ "${1:-}" = "--remove" ]; then
    if [ -x "$HOOK" ]; then "$HOOK" --remove; else python3 "$HERE/myosmc_hook.py" --remove; fi
    rm -f "$HOOK" "$APT_CONF"
    echo "Removed. Delete profiles in the addon first if you want them gone."
    exit 0
fi

install -o root -g root -m 0755 "$HERE/myosmc_hook.py" "$HOOK"
cat > "$APT_CONF" <<APT
// Re-add the VPN icon to My OSMC after OSMC updates overwrite it.
DPkg::Post-Invoke { "if [ -x $HOOK ]; then $HOOK --quiet || true; fi"; };
APT
"$HOOK"

echo
echo "Checking VPN prerequisites:"
[ -x /usr/lib/nsvpn/osmcvpn-helper ] \
    && echo "  System package: ok" || echo "  System package: missing  -> sudo apt install ./nsvpn-system-osmc_<version>_all.deb"
command -v openvpn >/dev/null 2>&1 || [ -x /usr/sbin/openvpn ] \
    && echo "  OpenVPN:        ok" || echo "  OpenVPN:        missing  -> sudo apt install openvpn"
command -v wg >/dev/null 2>&1 && command -v wg-quick >/dev/null 2>&1 \
    && echo "  WireGuard tools: ok" || echo "  WireGuard tools: missing  -> sudo apt install wireguard-tools"
if modprobe -n wireguard >/dev/null 2>&1 || [ -d /sys/module/wireguard ]; then
    echo "  WireGuard kernel support: ok"
else
    echo "  WireGuard kernel support: not found (this kernel may not support WireGuard)"
fi
command -v nft >/dev/null 2>&1 || command -v iptables-restore >/dev/null 2>&1 \
    && echo "  iptables/nft:   ok" \
    || echo "  iptables/nft:   missing  -> sudo apt install iptables  (needed for full-tunnel WireGuard)"
[ -e /dev/net/tun ] && echo "  TUN device:     ok" || echo "  TUN device:     missing  -> sudo modprobe tun"
echo
echo "Done. Restart Kodi to see the icon: sudo systemctl restart mediacenter"
