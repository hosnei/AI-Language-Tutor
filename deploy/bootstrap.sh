#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu 24.04 VM (Oracle Cloud Always Free) for Sprechstunde.
# From your laptop:
#   scp -r deploy ubuntu@<VM_IP>:~
#   ssh ubuntu@<VM_IP> 'sudo bash ~/deploy/bootstrap.sh "ssh-ed25519 AAAA... github-deploy"'
# The argument is the PUBLIC half of the key GitHub Actions deploys with.
# Safe to run again: every step checks what is already there.
set -euo pipefail

DEPLOY_KEY=${1:?usage: sudo bash bootstrap.sh "<public key GitHub Actions deploys with>"}
APP_DIR=/opt/sprechstunde
SRC_DIR=$(cd "$(dirname "$0")" && pwd)
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }

echo "== packages and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -yq
apt-get install -yq ca-certificates curl unattended-upgrades netfilter-persistent iptables-persistent
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "== Docker Engine and the compose plugin"
if ! command -v docker >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck disable=SC1091
  codename=$(. /etc/os-release && echo "$VERSION_CODENAME")
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc]" \
    "https://download.docker.com/linux/ubuntu $codename stable" >/etc/apt/sources.list.d/docker.list
  apt-get update -q
  apt-get install -yq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker

echo "== firewall: open 80 and 443 (Oracle's Ubuntu image rejects them by default)"
for proto in tcp udp; do
  iptables -C INPUT -p "$proto" -m multiport --dports 80,443 -j ACCEPT 2>/dev/null ||
    iptables -I INPUT -p "$proto" -m multiport --dports 80,443 -j ACCEPT
done
netfilter-persistent save

echo "== 2 GB swap"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

echo "== deploy user (SSH key only; in the docker group)"
id deploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash deploy
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
touch /home/deploy/.ssh/authorized_keys
grep -qF "$DEPLOY_KEY" /home/deploy/.ssh/authorized_keys ||
  echo "$DEPLOY_KEY" >>/home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys
chmod 600 /home/deploy/.ssh/authorized_keys

echo "== $APP_DIR"
install -d -m 750 -o deploy -g deploy "$APP_DIR" "$APP_DIR/caddy"
install -m 644 -o deploy -g deploy "$SRC_DIR/compose.yml" "$SRC_DIR/deploy.sh" "$APP_DIR/"
install -m 644 -o deploy -g deploy "$SRC_DIR/Caddyfile" "$APP_DIR/caddy/Caddyfile"
for pair in stack.env.example:.env prod.env.example:prod.env staging.env.example:staging.env; do
  src=${pair%%:*} dst=${pair##*:}
  [[ -f "$APP_DIR/$dst" ]] || install -m 600 -o deploy -g deploy "$SRC_DIR/$src" "$APP_DIR/$dst"
done

echo "== cron: nightly backup, weekly image clean-up"
cat >/etc/cron.d/sprechstunde <<'CRON'
SHELL=/bin/bash
15 3 * * * deploy bash /opt/sprechstunde/deploy.sh backup >>/opt/sprechstunde/backup.log 2>&1
30 4 * * 0 deploy docker image prune -af --filter until=336h >/dev/null 2>&1
CRON
chmod 644 /etc/cron.d/sprechstunde

cat <<DONE

Done. Next:
  1. sudo -u deploy nano $APP_DIR/.env          (image, domains, email, staging password)
  2. sudo -u deploy nano $APP_DIR/prod.env      (GROQ_API_KEY)
  3. sudo -u deploy nano $APP_DIR/staging.env   (GROQ_API_KEY, ideally a second key)
  4. Push to main on GitHub: CI builds the image and deploys staging.
See docs/DEPLOYMENT.md.
DONE
