#!/bin/sh
# Start the harness front door (relay) and pipeline in its own terminal, keeping the laptop awake.
#   ./scripts/serve.sh            full pipeline (default)
#   MODE=explore ./scripts/serve.sh
# Stop with Ctrl-C or ./scripts/stop.sh. After a restart, wait ~30 s before Check health:
# long-polls of the previous process stay open on the relay until they time out.
cd "$(dirname "$0")/.." || exit 1
mkdir -p var
exec systemd-inhibit --what=sleep:idle --who=delivery-harness --why="Sim Hours run in progress" \
  toolbox run env HARNESS_PIPELINE_MODE="${MODE:-full}" uv run harness serve 2>&1 | tee -a var/serve.out
