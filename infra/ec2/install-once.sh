#!/usr/bin/env bash
# Run on the EC2 box ONCE to install Caddy, oauth2-proxy, and Python venv.
# Assumes Amazon Linux 2023 x86_64. For Ubuntu/arm64, swap dnf→apt and arch.
set -euo pipefail

dnf install -y python3.12 python3.12-pip git tar gzip
useradd -r -s /sbin/nologin user360 || true
useradd -r -s /sbin/nologin oauth2-proxy || true
mkdir -p /opt/user360 /etc/user360
chown user360:user360 /opt/user360

# Caddy
dnf install -y 'dnf-command(copr)'
dnf copr enable -y @caddy/caddy || true
dnf install -y caddy

# oauth2-proxy (latest release for linux-amd64)
ARCH=amd64
VER="v7.6.0"
curl -sL "https://github.com/oauth2-proxy/oauth2-proxy/releases/download/${VER}/oauth2-proxy-${VER}.linux-${ARCH}.tar.gz" -o /tmp/op.tgz
tar -xzf /tmp/op.tgz -C /tmp
install -m 0755 "/tmp/oauth2-proxy-${VER}.linux-${ARCH}/oauth2-proxy" /usr/local/bin/oauth2-proxy

# Python venv
sudo -u user360 python3.12 -m venv /opt/user360/venv
sudo -u user360 /opt/user360/venv/bin/pip install --upgrade pip

# Render oauth2-proxy.cfg from .env (you must populate /etc/user360/oauth2-proxy.env first)
set -a; source /etc/user360/oauth2-proxy.env; set +a
envsubst < /opt/user360/infra/ec2/oauth2-proxy.cfg.tmpl > /etc/user360/oauth2-proxy.cfg
chown oauth2-proxy:oauth2-proxy /etc/user360/oauth2-proxy.cfg
chmod 0600 /etc/user360/oauth2-proxy.cfg

# Caddyfile (envsubst supplies USER360_HOSTNAME)
envsubst < /opt/user360/infra/ec2/Caddyfile > /etc/caddy/Caddyfile

# Systemd
install -m 0644 /opt/user360/infra/ec2/streamlit.service /etc/systemd/system/streamlit.service
install -m 0644 /opt/user360/infra/ec2/oauth2-proxy.service /etc/systemd/system/oauth2-proxy.service
systemctl daemon-reload
systemctl enable --now caddy oauth2-proxy streamlit
echo "install-once complete"
