#!/usr/bin/env bash
# Локальный + LAN просмотр пособия RdnScalp.
# Запуск: ./serve.sh
# URL: http://192.168.1.139:8765/rdnscalp_strategies_beginner.html#entry-animations

set -euo pipefail
cd "$(dirname "$0")"
PORT="${1:-8765}"

# Убить все старые серверы на этом порту (и 127.0.0.1, и 0.0.0.0)
pkill -f "http.server ${PORT}" 2>/dev/null || true
if command -v fuser >/dev/null 2>&1; then
  fuser -k "${PORT}/tcp" 2>/dev/null || true
fi
sleep 0.3

HOST_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
HOST_IP="${HOST_IP:-192.168.1.139}"

echo "Serving $(pwd) on 0.0.0.0:${PORT}"
echo "Local:  http://127.0.0.1:${PORT}/rdnscalp_strategies_beginner.html#entry-animations"
echo "LAN:    http://${HOST_IP}:${PORT}/rdnscalp_strategies_beginner.html#entry-animations"
exec python3 -m http.server "$PORT" --bind 0.0.0.0
