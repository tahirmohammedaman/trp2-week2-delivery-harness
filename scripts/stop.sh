#!/bin/sh
# Stop the harness serve process (and the toolbox wrapper) by pid.
pids=$(pgrep -f '[.]venv/bin/harness serve|[u]v run harness serve')
[ -n "$pids" ] && kill $pids && echo "stopped: $pids" || echo "not running"
