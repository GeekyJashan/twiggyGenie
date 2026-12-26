#!/usr/bin/env bash
# Local fallback for the GitHub Action: keeps the free Render instance awake
# during a demo or a judging window.
#
#   ./scripts/keep-warm.sh                      # default API
#   ./scripts/keep-warm.sh https://other.url    # a different one
set -euo pipefail
API="${1:-https://twiggy-api-7sma.onrender.com}"
echo "Pinging $API/health every 10 minutes. Ctrl-C to stop."
while true; do
  printf '%s  %s\n' "$(date +%H:%M:%S)" \
    "$(curl -s -o /dev/null -w '%{http_code} in %{time_total}s' --max-time 90 "$API/health")"
  sleep 600
done
