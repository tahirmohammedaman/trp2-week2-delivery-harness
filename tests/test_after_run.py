import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.store import Store

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_update_runs_preserves_existing_metadata_and_order(tmp_path):
    path = tmp_path / "runs.json"
    original = {"run_id": "first", "scenario": "demo", "label": "Old", "composite": 1,
                "notes": ["keep"], "submitted": True, "repo": "https://github.com/example/demo"}
    path.write_text(json.dumps([original]))

    (tmp_path / "repos.json").write_text('{"sample-shop": "shop-app"}')
    db = Store(tmp_path / "harness.sqlite")
    db.execute("INSERT INTO orders(run_id, order_id, kind, client_name) VALUES ('second','o','new_product','Sample Shop')")

    def update(*args):
        subprocess.run([sys.executable, SCRIPTS / "update_runs.py", *args], cwd=tmp_path,
                       env={**os.environ, "HARNESS_VAR_DIR": str(tmp_path), "GITHUB_ORG": "example"}, check=True)
        return json.loads(path.read_text())

    new = {"run_id": "second", "scenario": "other", "label": "Run two", "composite": None, "repo": "https://github.com/example/shop-app"}
    assert update("second", "Run two", "other") == [original, new]
    revised = dict(original, label="Run one", scenario="revised", composite=0)
    assert update("first", "Run one", "revised", "0") == [revised, new]
    assert update("first", "Run one", "revised") == [revised, new]


@pytest.mark.parametrize("failure,steps", [("export", 1), ("update_runs", 2), ("records", 3), ("verify_releases", 4), ("", 4)])
def test_after_run_stops_on_failure_except_verification(tmp_path, failure, steps):
    # Stub uv so the wrapper cannot export data or contact GitHub.
    uv = tmp_path / "uv"
    uv.write_text("""#!/bin/sh
echo "$@" >> calls
if [ -n "$FAIL" ]; then
    case "$*" in *"$FAIL"*) exit 7 ;; esac
fi
""")
    uv.chmod(0o755)
    result = subprocess.run([SCRIPTS / "after_run.sh", "id", "Run one", "demo", "0"], cwd=tmp_path,
                            env={"PATH": str(tmp_path), "FAIL": failure}, capture_output=True, text=True)
    assert result.returncode == (0 if steps == 4 else 7)
    if failure == "verify_releases":
        assert "status 7" in result.stderr
    assert (tmp_path / "calls").read_text().splitlines() == [
        "run python -m harness.export --run id",
        "run python scripts/update_runs.py id Run one demo 0",
        "run python scripts/records.py",
        "run python scripts/verify_releases.py",
    ][:steps]
