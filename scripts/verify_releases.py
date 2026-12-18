"""Check that every release commit in releases/<run>.jsonl is in its product repository on GitHub,
and that its message names an issue and the Sim Hours run. Needs `gh` logged in with read access.

  python scripts/verify_releases.py
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
bad = 0
for r in json.loads((ROOT / "runs.json").read_text()):
    f = ROOT / "releases" / f"{r['run_id']}.jsonl"
    if not f.exists() or not r.get("repo"):
        continue
    repo = r["repo"].split("github.com/")[1]
    for line in f.read_text().splitlines():
        x = json.loads(line)
        sha = x["commit_sha"]
        p = subprocess.run(["gh", "api", f"repos/{repo}/commits/{sha}", "--jq",
                            '[.sha, .commit.author.name, .commit.message] | @json'], capture_output=True, text=True)
        if p.returncode != 0:
            bad += 1
            print(f"MISSING {r['label']} {x['version']} {sha[:12]} in {repo}: {p.stderr.strip()[:120]}")
            continue
        full, author, msg = json.loads(p.stdout)
        names_run = r["run_id"] in msg
        names_issue = "#" in msg
        ok = names_run and names_issue
        bad += 0 if ok else 1
        print(f"{'ok' if ok else 'CHECK'} {r['label']} {x['version']} {sha[:12]} by {author}: "
              f"{msg.splitlines()[0][:90]} (run named: {names_run}, issue named: {names_issue})")
sys.exit(1 if bad else 0)
