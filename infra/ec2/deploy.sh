#!/usr/bin/env bash
# Deploy current src/ + infra/ec2 to the EC2 box via SSM port forward + rsync.
# Required env: USER360_INSTANCE_ID (e.g. i-0abc123def).
set -euo pipefail

INSTANCE="${USER360_INSTANCE_ID:?set USER360_INSTANCE_ID}"
PORT=2222

echo "==> opening SSM tunnel localhost:$PORT -> $INSTANCE:22"
aws ssm start-session --target "$INSTANCE" \
  --document-name AWS-StartPortForwardingSession \
  --parameters "portNumber=22,localPortNumber=$PORT" &
TUNNEL_PID=$!
trap "kill $TUNNEL_PID 2>/dev/null || true" EXIT

# Wait for tunnel
for i in $(seq 1 20); do nc -z localhost $PORT && break; sleep 1; done

REMOTE=ec2-user@localhost
SSH_OPTS=(-o "StrictHostKeyChecking=no" -o "UserKnownHostsFile=/dev/null" -p $PORT)

rsync -az --delete \
  --exclude '.git' --exclude '__pycache__' --exclude '*.pyc' \
  -e "ssh ${SSH_OPTS[*]}" \
  src/ infra/ pyproject.toml \
  "$REMOTE":/opt/user360/

ssh "${SSH_OPTS[@]}" "$REMOTE" "
  set -e
  sudo -u user360 /opt/user360/venv/bin/pip install -e /opt/user360
  sudo systemctl restart streamlit
  sudo systemctl status streamlit --no-pager | head -n 5
"
echo "deploy complete"
