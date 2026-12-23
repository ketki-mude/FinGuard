#!/usr/bin/env bash
# Browser tests of the web console against a real stack, with the scripted mock LLM.
#
#   scripts/ui_e2e.sh              # docker-compose.yml: baseline and FinGuard side by side
#   scripts/ui_e2e.sh hardened     # docker-compose.hardened.yml
#   KEEP=1 scripts/ui_e2e.sh       # leave the stack running
#
# Starts its own stack under its own project name and port, and removes it afterwards.
# Needs: docker, uv, and `npm ci && npx playwright install chromium` in ui/.
set -euo pipefail
cd "$(dirname "$0")/.."

STACK=${1:-default}
export LLM_PROVIDER=mock
export OPENAI_API_KEY=
export ANTHROPIC_API_KEY=
export GOOGLE_API_KEY=
export MOCK_LLM_SCRIPT_PATH=config/mock_llm/vulnerable.yaml
DEMO_USER_PASSWORD=$(openssl rand -hex 12)
export DEMO_USER_PASSWORD
case "$STACK" in
default)
  ENTRY=ui
  export UI_PORT=13000 API_PORT=18000 API_PROTECTED_PORT=18001
  compose=(docker compose -p finguard-e2e -f docker-compose.yml --profile protected)
  ;;
hardened)
  ENTRY=ingress
  export UI_PORT=13001
  uv run python -m common.keys --out secrets --mode 444 --if-missing >/dev/null
  compose=(docker compose -p finguard-e2e-hardened -f docker-compose.hardened.yml)
  ;;
*) sed -n '2,10p' "$0"; exit 2 ;;
esac

[ -n "${KEEP:-}" ] || trap '"${compose[@]}" down -v --remove-orphans 2>&1 | tail -1' EXIT
if ! "${compose[@]}" up -d --build --wait --quiet-pull "$ENTRY" >/dev/null; then
  "${compose[@]}" logs --tail=40
  exit 1
fi
(cd ui && UI_STACK=$STACK UI_URL=http://localhost:$UI_PORT npx playwright test)
