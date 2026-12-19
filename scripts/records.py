"""Write RELEASES.md and the measured tables of RESULTS.md from the exported records.

Every figure in those tables is computed here from files in the repository:
  ledger/<run>.jsonl, releases/<run>.jsonl, deliveries/<run>.jsonl, events/<run>.jsonl,
  readings/<run>.jsonl (the product's own model reads of customer text, exported from its state db).
Re-run after each export:  uv run python scripts/records.py
The hand-written parts of RESULTS.md (routing changes and their reasons) live outside the
<!-- generated --> markers and are kept.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = json.loads((ROOT / "runs.json").read_text())  # [{run_id, scenario, label, submitted, repo, composite}]
BEGIN, END = "<!-- generated: scripts/records.py -->", "<!-- end generated -->"


def jl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def fmt_s(x: float | None) -> str:
    if x is None:
        return "-"
    return f"{x:.0f} s" if x < 600 else f"{x / 60:.1f} min"


def money(x: float) -> str:
    return f"${x:.4f}"


def release_row(x: dict) -> str:
    return (f"| {x['product_id']} | {x['version']} | `{(x.get('commit_sha') or '')[:12]}` | {x.get('live') or x.get('created')}"
            f" | {x.get('order_id') or ''} | {x.get('state')} |")


def releases_md() -> str:
    out = ["# Releases", "",
           "Generated from `releases/<run>.jsonl`. Times are UTC traffic switches. The ledger records",
           "the corresponding full commit under `release` or `change` with outcome `live`.",
           "`scripts/verify_releases.py` checks GitHub commits for runs with a repository in `runs.json`.", ""]
    for r in RUNS:
        rows = jl(ROOT / "releases" / f"{r['run_id']}.jsonl")
        if not rows:
            continue
        out += [f"## {r['label']} (`{r['run_id']}`)", "", f"Product repository: {r.get('repo') or 'unrecorded (GitHub verification skipped)'}", ""]
        out += [f"Note: {n}" for n in r.get("notes") or []] + ([""] if r.get("notes") else [])
        out += [
                "| product | version | commit | live at (UTC) | order | state |", "|---|---|---|---|---|---|"]
        out.extend(release_row(x) for x in rows)
        out.append("")
    return "\n".join(out) + "\n"


def stage_table(runs: list[dict]) -> list[str]:
    out = ["| run | stage | model calls | wall time (sum of calls) | tokens in | tokens out | cost |",
           "|---|---|---|---|---|---|---|"]
    failed = defaultdict(list)
    for r in runs:
        rows = jl(ROOT / "ledger" / f"{r['run_id']}.jsonl")
        agg = defaultdict(lambda: [0, 0.0, 0, 0, 0.0])
        for x in rows:
            if x.get("model") == "none" and x.get("outcome") == "error":
                failed[r["label"], x["stage"]].append(x)
            if x.get("model") in (None, "-", "none"):
                continue
            a = agg[x["stage"]]
            a[0] += 1
            a[1] += x.get("seconds") or 0
            a[2] += x.get("tokens_in") or 0
            a[3] += x.get("tokens_out") or 0
            a[4] += x.get("cost_usd") or 0.0
        for st in ("discover", "analyse", "plan", "implement", "examine", "audit", "change"):
            if st in agg:
                a = agg[st]
                out.append(f"| {r['label']} | {st} | {a[0]} | {fmt_s(a[1])} | {a[2]} | {a[3]} | {money(a[4])} |")
    if failed:
        out += ["", "### Failed stage calls without a model response (from ledger/)", "",
                "| run | stage | failed calls | sum of call times | recorded cost |", "|---|---|---|---|---|"]
        for (label, stage), failures in failed.items():
            duration = sum(x.get("seconds") or 0 for x in failures)
            cost = sum(x.get("cost_usd") or 0 for x in failures)
            out.append(f"| {label} | {stage} | {len(failures)} | {fmt_s(duration)} | {money(cost)} |")
    return out


def build_times(runs: list[dict]) -> list[str]:
    out = ["| run | order to release.marked | change to release.change_live | initial gate rounds |",
           "|---|---|---|---|"]
    from datetime import datetime
    for r in runs:
        ev = jl(ROOT / "events" / f"{r['run_id']}.jsonl")
        led = jl(ROOT / "ledger" / f"{r['run_id']}.jsonl")
        t_order = next((e["at"] for e in ev if e["kind"] == "new_product"), None)
        t_live = next((e["at"] for e in ev if e["kind"] == "release.marked"), None)
        t_change = next((e["at"] for e in ev if e["kind"] == "change"), None)
        t_change_live = next((e["at"] for e in ev if e["kind"] == "release.change_live"), None)
        d = lambda a, b: (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() if a and b else None  # noqa: E731
        gates = sum(1 for x in led if x["stage"] == "evaluate" and (x.get("notes") or "").startswith("round "))
        out.append(f"| {r['label']} | {fmt_s(d(t_order, t_live))} | {fmt_s(d(t_change, t_change_live))} | {gates} |")
    return out


def delivery_table(runs: list[dict]) -> list[str]:
    out = ["| run | deliveries | handled | deferred | missing status | by version | median answer | p95 answer | held for change (count, max) |"
           " reader calls | reader cost | cost per delivery |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        d = jl(ROOT / "deliveries" / f"{r['run_id']}.jsonl")
        if not d:
            continue
        lat = sorted(x["latency_ms"] for x in d if x.get("latency_ms") is not None)
        byv = defaultdict(int)
        for x in d:
            byv[x.get("served_by_version") or "-"] += 1
        held = [x["held_ms"] for x in d if x.get("held_ms")]
        rd = jl(ROOT / "readings" / f"{r['run_id']}.jsonl")
        calls = sum(1 for x in rd if (x.get("model") or "none") != "none")
        cost = sum(float(((x.get("usage") or {}).get("cost_usd")) or 0) for x in rd)
        p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else None
        out.append(
            f"| {r['label']} | {len(d)} | {sum(1 for x in d if x.get('status') == 'handled')} | "
            f"{sum(1 for x in d if x.get('status') == 'deferred')} | "
            f"{sum(1 for x in d if not x.get('status'))} | "
            f"{', '.join(f'{k}: {v}' for k, v in sorted(byv.items()))} | "
            f"{fmt_s(statistics.median(lat) / 1000) if lat else '-'} | {fmt_s(p95 / 1000) if p95 else '-'} | "
            f"{len(held)}, {fmt_s(max(held) / 1000) if held else '-'} | {calls} | {money(cost)} | {money(cost / len(d))} |")
    return out


def change_table(runs: list[dict]) -> list[str]:
    out = ["| run | change | path | time to report live | model cost to live | total order cost | regression gate | ledger note |",
           "|---|---|---|---|---|---|---|---|"]
    for r in runs:
        ledger = jl(ROOT / "ledger" / f"{r['run_id']}.jsonl")
        for i, x in enumerate(ledger):
            if x["stage"] == "change" and x.get("outcome") == "live":
                order = [y for y in ledger if y.get("order_id") == x.get("order_id")]
                before = [y for y in ledger[:i] if y.get("order_id") == x.get("order_id")]
                cost = sum(y.get("cost_usd") or 0 for y in before)
                total = sum(y.get("cost_usd") or 0 for y in order)
                reg = next((y.get("notes") for y in reversed(before)
                            if y["stage"] == "evaluate" and "regression" in (y.get("notes") or "")), "-")
                path = "structural (builder patch)" if "structural" in (x.get("notes") or "") else "data-only"
                out.append(f"| {r['label']} | {x.get('order_id')} | {path} | {fmt_s(x.get('seconds'))} | "
                           f"{money(cost)} | {money(total)} | {reg} | {x.get('notes')} |")
    return out


def results_generated() -> str:
    runs = [r for r in RUNS if (ROOT / "ledger" / f"{r['run_id']}.jsonl").exists()]
    parts = [BEGIN, "",
             "### Runs", "", "| run | scenario | composite (runs.json) | submitted |", "|---|---|---|---|"]
    parts += [f"| {r['label']} `{r['run_id'][:8]}` | {r['scenario']} | {r['composite'] if r.get('composite') is not None else '-'} | {'yes' if r.get('submitted') else ''} |"
              for r in runs]
    parts += ["", "### Time to release and to change", ""] + build_times(runs)
    parts += ["", "### Cost and time per stage (from ledger/)", "",
              "Times sum successful stage calls including retries. Parallel calls overlap. Failed calls are listed separately.", ""]
    parts += stage_table(runs)
    parts += ["", "### Per accepted change (from ledger/)", "",
              "Costs sum ledger charges for that order before the live row and across the whole order,",
              "respectively. The latter includes any recorded post-release examination and audit.", ""] + change_table(runs)
    parts += ["", "### Per delivery (from deliveries/ and readings/)", "",
              "Answer times use recorded receipt and answer timestamps where both exist. Reader cost per delivery",
              "divides the cost of cached model readings by all delivery records, including repeats and deferrals.", ""]
    parts += delivery_table(runs)
    parts += ["", END]
    return "\n".join(parts)


def main() -> None:
    (ROOT / "RELEASES.md").write_text(releases_md())
    res = ROOT / "RESULTS.md"
    text = res.read_text() if res.exists() else f"# Results\n\n{BEGIN}\n{END}\n"
    if BEGIN in text and END in text:
        head, rest = text.split(BEGIN, 1)
        tail = rest.split(END, 1)[1]
        text = head + results_generated() + tail
    else:
        text += "\n" + results_generated() + "\n"
    res.write_text(text)
    print("RELEASES.md and RESULTS.md written", file=sys.stderr)


if __name__ == "__main__":
    main()
