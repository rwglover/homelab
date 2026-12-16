#!/usr/bin/env bash
# Installs restic's rest-server on gw01 as an append-only backup target for DC01.
# Run as root on gw01 (bash), from this folder, after the WireGuard tunnel works
# and the block storage volume is mounted at /srv/backup:
#   ./setup-rest-server.sh
# Safe to re-run: each step skips what is already done.
set -euo pipefail

VERSION="0.15.0"
SHA256="822e3d7211077305ec358a8c6548ef46307ae53f71bc6a4a6da72ac53e35e007"
URL="https://github.com/restic/rest-server/releases/download/v${VERSION}/rest-server_${VERSION}_linux_amd64.tar.gz"
DATA="/srv/backup"
LISTEN_IP="172.20.98.2"
REPO_USER="dc01"
HERE="$(cd "$(dirname "$0")" && pwd)"

step() { printf '\n=== %s ===\n' "$1"; }
die()  { printf '[FAIL] %s\n' "$1" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "Run as root."
[[ -f "$HERE/rest-server.service" ]] || die "rest-server.service must sit next to this script."
mountpoint -q "$DATA" || die "$DATA is not a mount point. Mount the block storage volume there first."
grep -q "inet ${LISTEN_IP}/" <<<"$(ip -4 addr show wg0 2>/dev/null)" || die "wg0 does not have ${LISTEN_IP}. Bring the tunnel up first."

step "Packages"
apt-get update -qq
apt-get install -y -qq apache2-utils curl ca-certificates >/dev/null

step "Service account"
if id rest-server >/dev/null 2>&1; then
  echo "rest-server user exists"
else
  useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin rest-server
  echo "created rest-server user"
fi
chown rest-server:rest-server "$DATA"
chmod 700 "$DATA"

step "rest-server ${VERSION}"
if [[ -x /usr/local/bin/rest-server ]] && grep -q "${VERSION}" <<<"$(/usr/local/bin/rest-server --version 2>&1)"; then
  echo "already installed"
else
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  curl -fsSL -o "$tmp/rs.tar.gz" "$URL"
  echo "${SHA256}  $tmp/rs.tar.gz" | sha256sum -c --quiet - || die "SHA-256 mismatch; not installed."
  tar -xzf "$tmp/rs.tar.gz" -C "$tmp"
  install -m 0755 "$tmp/rest-server_${VERSION}_linux_amd64/rest-server" /usr/local/bin/rest-server
  echo "installed (SHA-256 verified)"
fi

step "Login for ${REPO_USER}"
HT="$DATA/.htpasswd"
if [[ -f "$HT" ]] && grep -q "^${REPO_USER}:" "$HT"; then
  echo "${REPO_USER} already in .htpasswd (to change it: htpasswd -B $HT ${REPO_USER})"
else
  echo "Choose the password DC01 will use. You will type it again in Install-OffsiteBackup.ps1."
  if [[ -f "$HT" ]]; then htpasswd -B "$HT" "$REPO_USER"; else htpasswd -B -c "$HT" "$REPO_USER"; fi
fi
chown rest-server:rest-server "$HT"
chmod 600 "$HT"

step "systemd unit"
install -m 0644 "$HERE/rest-server.service" /etc/systemd/system/rest-server.service
systemctl daemon-reload
systemctl enable --now rest-server
systemctl restart rest-server
sleep 2
systemctl is-active --quiet rest-server || die "rest-server did not start: journalctl -u rest-server -n 30"

step "Check"
code="$(curl -s -o /dev/null -w '%{http_code}' "http://${LISTEN_IP}:8000/")"
echo "Unauthenticated request returned HTTP ${code} (401 is correct: login required)."
echo
echo "Done. Next: on DC01, run scripts/Install-OffsiteBackup.ps1 (dry run first, then -Commit)."
