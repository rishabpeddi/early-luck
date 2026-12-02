#!/usr/bin/env bash
# One-time (and re-runnable) setup of the early-luck collector on a fresh Ubuntu/Debian server.
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/rishabpeddi/early-luck/main/deploy/setup_server.sh)
#
# It installs git + uv, clones the repo, asks for your Odds API key (hidden; stored in ~/early-luck/.env,
# readable only by you), runs the tests, and installs a systemd service that starts on boot and restarts
# on crashes. Re-running it updates the code and restarts the service.
set -euo pipefail

REPO_URL="https://github.com/rishabpeddi/early-luck.git"
DIR="$HOME/early-luck"
UV="$HOME/.local/bin/uv"

echo "== clock: UTC + NTP"
sudo timedatectl set-timezone UTC || true
sudo timedatectl set-ntp true || true

echo "== swap (small free-tier machines have ~1 GB RAM)"
if [ ! -f /swapfile ] && [ "$(free -m | awk '/Mem:/{print $2}')" -lt 2000 ]; then
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile >/dev/null && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== packages"
sudo apt-get update -y -qq && sudo apt-get install -y -qq git curl >/dev/null
[ -x "$UV" ] || curl -LsSf https://astral.sh/uv/install.sh | sh

echo "== code"
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; else git clone -q "$REPO_URL" "$DIR"; fi
cd "$DIR"
"$UV" sync -q

echo "== API key"
if ! grep -q '^THE_ODDS_API_KEY=.' .env 2>/dev/null; then
  read -rsp "Paste your The Odds API key (input hidden), then press Enter: " KEY </dev/tty; echo
  umask 077; printf 'THE_ODDS_API_KEY=%s\n' "$KEY" > .env; unset KEY
fi
chmod 600 .env

echo "== tests"
"$UV" run pytest -q

echo "== service"
sudo tee /etc/systemd/system/earlyluck.service >/dev/null <<EOF
[Unit]
Description=early-luck live prop collector
After=network-online.target time-sync.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$UV run earlyluck collect
Restart=always
RestartSec=15
TimeoutStopSec=20

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable earlyluck >/dev/null
sudo systemctl restart earlyluck
sleep 20

echo "== check"
systemctl --no-pager --lines=0 status earlyluck | head -5
"$UV" run earlyluck status | head -5
echo
echo "Done. Useful commands:"
echo "  journalctl -u earlyluck -f            # live service output"
echo "  cd ~/early-luck && ~/.local/bin/uv run earlyluck status"
echo "  tail -f ~/early-luck/data/logs/collector_log.jsonl"
