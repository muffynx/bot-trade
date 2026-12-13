#!/usr/bin/env bash
# One-time VPS preparation (Ubuntu 22.04/24.04 or Debian 12). Run as root:
#   bash setup-vps.sh <ssh-public-key-file-or-"skip">
# Installs Docker (official apt repo), creates user "trader", firewall (SSH only),
# time sync, automatic security updates, and disables SSH password login.
set -euo pipefail

PUBKEY_FILE="${1:-skip}"
APP_USER=trader
APP_DIR=/opt/xau-bot

[[ $EUID -eq 0 ]] || { echo "Run as root"; exit 1; }
. /etc/os-release

echo "==> Base packages"
apt-get update -y
apt-get install -y ca-certificates curl gnupg ufw chrony unattended-upgrades fail2ban

echo "==> Docker (official repository)"
install -m 0755 -d /etc/apt/keyrings
curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update -y
apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable --now docker

echo "==> User ${APP_USER}"
id "$APP_USER" &>/dev/null || adduser --disabled-password --gecos "" "$APP_USER"
usermod -aG docker "$APP_USER"
mkdir -p "$APP_DIR" && chown "$APP_USER:$APP_USER" "$APP_DIR"
if [[ "$PUBKEY_FILE" != "skip" ]]; then
  install -d -m 700 -o "$APP_USER" -g "$APP_USER" "/home/$APP_USER/.ssh"
  cat "$PUBKEY_FILE" >> "/home/$APP_USER/.ssh/authorized_keys"
  chown "$APP_USER:$APP_USER" "/home/$APP_USER/.ssh/authorized_keys"
  chmod 600 "/home/$APP_USER/.ssh/authorized_keys"
fi

echo "==> Time sync + timezone"
timedatectl set-timezone Asia/Bangkok
systemctl enable --now chrony

echo "==> Firewall: allow SSH only (bot needs no inbound ports)"
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw --force enable

echo "==> Automatic security updates"
dpkg-reconfigure -f noninteractive unattended-upgrades

if [[ -s "/home/$APP_USER/.ssh/authorized_keys" ]]; then
  echo "==> Disabling SSH password login (key for $APP_USER is installed)"
  cat > /etc/ssh/sshd_config.d/99-hardening.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
EOF
  systemctl reload ssh || systemctl reload sshd
else
  echo "!! No SSH key installed for $APP_USER: password login left enabled."
fi

echo
echo "Done. Next, from your PC:  ./deploy/deploy.sh ${APP_USER}@<vps-ip> --env .env"
