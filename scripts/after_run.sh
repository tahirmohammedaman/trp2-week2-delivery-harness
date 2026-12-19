#!/bin/sh
set -eu

if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
    echo "Usage: $0 RUN_ID LABEL SCENARIO [COMPOSITE]" >&2
    exit 2
fi
case "$1" in
    ''|*[!a-zA-Z0-9_-]*) echo "Invalid run ID: $1" >&2; exit 2 ;;
esac

echo "Exporting run $1"
uv run python -m harness.export --run "$1"
echo "Updating runs.json"
uv run python scripts/update_runs.py "$@"
echo "Rebuilding RELEASES.md and RESULTS.md"
uv run python scripts/records.py
echo "Verifying releases"
if uv run python scripts/verify_releases.py; then
    echo "Release verifier exited successfully"
else
    echo "Warning: release verifier exited with status $?" >&2
fi
