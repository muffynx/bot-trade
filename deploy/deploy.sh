#!/usr/bin/env bash
# Deploy/update the bot on the VPS. Runs from your PC (Git Bash, WSL, Linux, macOS).
#   ./deploy/deploy.sh trader@1.2.3.4            # update code + rebuild + restart
#   ./deploy/deploy.sh trader@1.2.3.4 --env .env # also upload .env (first time / after changes)
# Needs only ssh and tar. Data (journal, CSVs) lives in a Docker volume and is kept.
set -euo pipefail

HOST="${1:?usage: deploy.sh user@host [--env path/to/.env]}"
shift
ENV_FILE=""
if [[ "${1:-}" == "--env" ]]; then ENV_FILE="${2:?--env needs a file}"; fi

REMOTE_DIR=/opt/xau-bot
cd "$(dirname "$0")/.."

echo "==> Uploading code to $HOST:$REMOTE_DIR"
tar czf - --exclude=.env --exclude=data --exclude=.git --exclude=__pycache__ \
    --exclude='*.csv' --exclude='*.sqlite' --exclude=.pytest_cache . \
  | ssh "$HOST" "mkdir -p $REMOTE_DIR && tar xzf - -C $REMOTE_DIR"

if [[ -n "$ENV_FILE" ]]; then
  echo "==> Uploading $ENV_FILE (mode 600)"
  ssh "$HOST" "umask 077 && cat > $REMOTE_DIR/.env" < "$ENV_FILE"
fi

echo "==> Build + restart"
ssh "$HOST" "cd $REMOTE_DIR && test -f .env || { echo 'No .env on server: rerun with --env .env'; exit 1; } \
  && docker compose build bot && docker compose up -d && docker image prune -f >/dev/null && docker compose ps"

echo
echo "Dashboard: ssh -N -L 8080:127.0.0.1:8080 $HOST   then open http://localhost:8080"
echo "Logs:   ssh $HOST 'cd $REMOTE_DIR && docker compose logs -f --tail 100'"
echo "Status: ssh $HOST 'cd $REMOTE_DIR && docker compose exec bot python -m bot.status'"
