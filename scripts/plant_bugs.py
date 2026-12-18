"""Plant bugs in a released product's decide.py and record which holdout checks catch them.

Generic mutation operators, applied one site at a time to a COPY of the release (the product
repo is never edited): boundary flips (<= -> <, < -> <=, > -> >=, >= -> >), rounding half up
replaced by truncation, and a guard disabled (`if X:` -> `if False:`) on lines that read a policy
param, an amount, a day count or an approval. Each mutant runs through the same gate container as
a release (no network, product copy and checks read-only). A mutant is CAUGHT when at least one
check that passed on the original fails on the mutant.

  uv run python scripts/plant_bugs.py PRODUCT_ID [--max 40]

Writes <checks repo>/<product>/planted-bugs/<time>.json and .md (outside the builders' reach).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from harness.build.sandbox import run_container  # noqa: E402
from harness.config import settings  # noqa: E402

RUNNER = ROOT / "src" / "harness" / "gate" / "runner_in_container.py"
INTEREST = re.compile(r"param|days|amount|cents|limit|threshold|window|approval|fee|percent|count|confidence|paid|remaining",
                      re.I)
FLIPS = [(r"(?<![<>=!])<=(?!=)", "<", "boundary <= -> <"), (r"(?<![<>=!])>=(?!=)", ">", "boundary >= -> >"),
         (r"(?<![<>=!-])<(?![<=])", "<=", "boundary < -> <="), (r"(?<![<>=!-])>(?![>=])", ">=", "boundary > -> >=")]


def mutants(src: str) -> list[dict]:
    out = []
    lines = src.split("\n")
    for i, line in enumerate(lines):
        code = line.split("#", 1)[0]
        s = code.strip()
        if not s or s.startswith(("def ", "return f", "\"", "'")) or "->" in s or not INTEREST.search(code):
            continue
        for pat, rep, name in FLIPS:
            for m in re.finditer(pat, code):
                new = code[:m.start()] + rep + code[m.end():]
                out.append({"line": i + 1, "op": name, "before": s, "after": new.strip(),
                            "src": "\n".join(lines[:i] + [new + line[len(code):]] + lines[i + 1:])})
        if "round_half_up(" in code and not s.startswith("def "):
            new = code.replace("round_half_up(", "int(", 1)
            out.append({"line": i + 1, "op": "rounding half up -> truncation", "before": s, "after": new.strip(),
                        "src": "\n".join(lines[:i] + [new] + lines[i + 1:])})
        m = re.match(r"^(\s*)(if|elif) (.+):\s*$", code)
        if m:
            new = f"{m.group(1)}{m.group(2)} False:"
            out.append({"line": i + 1, "op": "guard disabled", "before": s, "after": new.strip(),
                        "src": "\n".join(lines[:i] + [new] + lines[i + 1:])})
    return out


async def gate(repo: Path, checks: Path) -> dict:
    code, out, line = await run_container([(repo, "/work", "ro"), (checks, "/checks", "ro"), (RUNNER.parent, "/gate", "ro")],
                                          ["python", "/gate/runner_in_container.py"], timeout_s=120)
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": out[-300:]}
    return {r["id"]: r for r in data.get("results") or []} if "results" in data else {"error": data.get("error")}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("product_id")
    ap.add_argument("--max", type=int, default=40)
    ap.add_argument("--checks-file", default="checks.json", help="which checks file of the product to run (e.g. checks-v1.json)")
    a = ap.parse_args()
    repo = settings.products_dir / a.product_id / "repo"
    checks_home = settings.checks_dir / a.product_id
    work = settings.var_dir / "planted" / a.product_id
    if work.exists():
        shutil.rmtree(work)
    checks = work / "checks"
    checks.mkdir(parents=True)
    shutil.copy(checks_home / a.checks_file, checks / "checks.json")
    base = work / "original"
    shutil.copytree(repo, base, ignore=shutil.ignore_patterns(".git", "__pycache__", "state*"))
    original = await gate(base, checks)
    if "error" in original:
        raise SystemExit(f"gate could not run the original: {original['error']}")
    passing = {k for k, v in original.items() if v["pass"]}
    src = (base / "app" / "decide.py").read_text()
    ms = mutants(src)
    # spread the sample over operators and lines
    ms.sort(key=lambda m: (m["op"], m["line"]))
    step = max(1, len(ms) // a.max)
    ms = ms[::step][: a.max]
    results = []
    for n, m in enumerate(ms, 1):
        d = work / f"m{n:02d}"
        shutil.copytree(base, d)
        (d / "app" / "decide.py").write_text(m["src"])
        res = await gate(d, checks)
        if "error" in res:
            caught_by, outcome = [], "crashed on import (caught)"
        else:
            caught_by = sorted(k for k in passing if k in res and not res[k]["pass"])
            outcome = "caught" if caught_by else "survived"
        rules = sorted({r for k in caught_by for r in (original[k].get("rules") or [])})
        results.append({"mutant": f"m{n:02d}", "line": m["line"], "op": m["op"], "before": m["before"],
                        "after": m["after"], "outcome": outcome, "caught_by": caught_by, "rules": rules})
        shutil.rmtree(d)
        print(f"m{n:02d} line {m['line']} {m['op']}: {outcome} {caught_by[:6]}", flush=True)
    caught = sum(1 for r in results if r["outcome"] != "survived")
    rec = {"product_id": a.product_id, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "checks": len(original), "checks_passing_on_release": len(passing), "mutants": len(results),
           "caught": caught, "survived": len(results) - caught, "results": results,
           "method": __doc__.strip().splitlines()[0]}
    rec["checks_file"] = a.checks_file
    outdir = checks_home / "planted-bugs"
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    (outdir / f"{stamp}.json").write_text(json.dumps(rec, indent=1))
    md = [f"# Planted bugs: {a.product_id} ({rec['at']})", "",
          f"{len(results)} mutants of `app/decide.py`; {caught} caught by the holdout checks, {len(results) - caught} survived.",
          f"Checks: {len(original)} from `{a.checks_file}` ({len(passing)} pass on the release). Method: scripts/plant_bugs.py in the harness repo.", "",
          "| mutant | line | operator | change | outcome | caught by (check ids) | rules |", "|---|---|---|---|---|---|---|"]
    for r in results:
        chg = f"`{r['before'][:60]}` -> `{r['after'][:60]}`".replace("|", "\\|")
        md.append(f"| {r['mutant']} | {r['line']} | {r['op']} | {chg} | {r['outcome']} | {', '.join(r['caught_by'][:8])} | {', '.join(r['rules'])} |")
    (outdir / f"{stamp}.md").write_text("\n".join(md) + "\n")
    print(f"{caught}/{len(results)} caught -> {outdir / stamp}.json")
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
