#!/usr/bin/env bash
# Installs or updates the rack console. Run on console01 (Raspberry Pi OS Lite, 64-bit):
#   sudo bash console/deploy/install.sh
# Safe to run again. It never touches an existing /etc/console/console.env.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "Run it with sudo."; exit 1; }
src=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

apt-get update
apt-get install -y --no-install-recommends cage chromium python3-cryptography unattended-upgrades

id kiosk >/dev/null 2>&1 ||
  useradd --system --create-home --home-dir /var/lib/kiosk --shell /usr/sbin/nologin kiosk
usermod -aG video,render kiosk  # touch comes through the login session, not the input group

# Chromium and the kernel come from Raspberry Pi's own archive, which is off by default here.
cat > /etc/apt/apt.conf.d/52console-upgrades <<'APT'
Unattended-Upgrade::Origins-Pattern { "origin=Raspberry Pi Foundation,codename=${distro_codename}"; };
APT

install -d -m 755 /opt/console /etc/console /etc/chromium/policies/managed
rm -rf /opt/console/static
cp -r "$src/static" /opt/console/
install -m 644 "$src"/{server,sources,state,reports,drill}.py "$src/network.toml" /opt/console/
chmod -R u=rwX,go=rX /opt/console

install -m 644 "$src/deploy/console.service" "$src/deploy/kiosk.service" /etc/systemd/system/
install -m 644 "$src/deploy/kiosk.pam" /etc/pam.d/kiosk
install -m 644 "$src/deploy/chromium-policy.json" /etc/chromium/policies/managed/console.json
[[ -e /etc/console/console.env ]] ||
  install -m 600 "$src/deploy/console.env.example" /etc/console/console.env

systemctl daemon-reload
systemctl set-default graphical.target
systemctl enable console.service kiosk.service
systemctl restart console.service kiosk.service
echo "Done. Token file: /etc/console/console.env"
