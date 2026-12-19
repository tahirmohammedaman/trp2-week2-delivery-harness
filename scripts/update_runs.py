"""Add or refresh one entry in runs.json after export."""

import argparse
import json
import sys
from pathlib import Path

from harness.config import settings
from harness.github_app.app import slug


def product_repo(run_id: str) -> str | None:
    # Read the builder's saved mapping without allocating a new repository name.
    path = settings.var_dir / "repos.json"
    if not settings.github_org or not path.exists():
        return None
    from harness.store import store

    order = store.one("SELECT client_name, product_id FROM orders WHERE run_id=? AND kind='new_product' "
                      "ORDER BY created_ms LIMIT 1", (run_id,))
    if order:
        name = json.loads(path.read_text()).get(slug(order["client_name"] or order["product_id"]))
        if name:
            return f"https://github.com/{settings.github_org}/{name}"
    return None


def update_run(path: Path, run_id: str, label: str, scenario: str, composite: int | float | None = None) -> None:
    runs = json.loads(path.read_text())
    entry = next((r for r in runs if r["run_id"] == run_id), None)
    if entry is None:
        entry = {"run_id": run_id}
        runs.append(entry)
    entry.update(scenario=scenario, label=label)
    if composite is not None or "composite" not in entry:
        entry["composite"] = composite
    if not entry.get("repo"):
        entry["repo"] = product_repo(run_id)
    if not entry["repo"]:
        print(f"Warning: no repo for {run_id}, release verification will skip this run", file=sys.stderr)
    path.write_text(json.dumps(runs, indent=1, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("label")
    parser.add_argument("scenario")
    parser.add_argument("composite", nargs="?", type=float)
    args = parser.parse_args()
    score = args.composite
    if score is not None and score.is_integer():
        score = int(score)
    update_run(Path("runs.json"), args.run_id, args.label, args.scenario, score)
