"""Export records from the harness database into the repo (all redacted):

  ledger/<run>.jsonl          every stage run: product, stage, harness, model, tokens, cost, time, outcome, commit
  conversations/<run>.md      the question-and-answer log that produced each mold
  deliveries/<run>.jsonl      each delivery: request id, version that served it, status, times, held ms
  releases/<run>.jsonl        each release: version, commit, time, port, state
  events/<run>.jsonl          timeline (order states, switch, change gate) for the change-over story
  readings/<run>.jsonl        the product's model reads of customer text, with model and usage (cost per delivery)

  uv run python -m harness.export --run RUN_ID [--out DIR]
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from .config import redact, settings
from .store import store


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds") if ms else None


def export_run(run_id: str, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    counts = {}
    rows = store.all("SELECT * FROM ledger WHERE run_id=? ORDER BY id", (run_id,))
    _jsonl(out / "ledger" / f"{run_id}.jsonl", [{**r, "started": _iso(r["started_ms"]), "ended": _iso(r["ended_ms"]),
                                                 "seconds": ((r["ended_ms"] - r["started_ms"]) / 1000) if r["started_ms"] and r["ended_ms"] else None}
                                                for r in rows])
    counts["ledger"] = len(rows)
    conv = store.all("SELECT * FROM conversations WHERE run_id=? ORDER BY id", (run_id,))
    md = [f"# Discovery conversation, run {run_id}", ""]
    for c in conv:
        md += [f"## {c['topic']} (to {c['persona_id']}, order {c['order_id']}, {_iso(c['asked_ms'])})", "",
               f"**Q:** {c['question']}", "", f"**A:** {c['answer']}", ""]
    (out / "conversations").mkdir(parents=True, exist_ok=True)
    (out / "conversations" / f"{run_id}.md").write_text("\n".join(md))
    counts["questions"] = len(conv)
    dl = store.all("SELECT run_id, product_id, request_id, kind, virtual_now, status, served_by_version, summary,"
                   " received_ms, answered_ms, deadline_ms, held_ms, payload FROM deliveries WHERE run_id=? ORDER BY received_ms",
                   (run_id,))
    _jsonl(out / "deliveries" / f"{run_id}.jsonl", [{**d, "received": _iso(d["received_ms"]), "answered": _iso(d["answered_ms"]),
                                                     "latency_ms": (d["answered_ms"] - d["received_ms"]) if d["answered_ms"] else None}
                                                    for d in dl])
    counts["deliveries"] = len(dl)
    rel = _releases_from_events(run_id, store.all("SELECT * FROM releases WHERE run_id=? ORDER BY created_ms", (run_id,)))
    _jsonl(out / "releases" / f"{run_id}.jsonl", [{**r, "created": _iso(r["created_ms"]), "live": _iso(r["live_ms"])} for r in rel])
    counts["releases"] = len(rel)
    ev = store.all("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))
    _jsonl(out / "events" / f"{run_id}.jsonl", [{"at": _iso(e["at_ms"]), "kind": e["kind"], **json.loads(e["data"] or "{}")} for e in ev])
    counts["events"] = len(ev)
    counts["readings"] = _export_readings(run_id, out)
    wh = store.all("SELECT run_id, webhook_id, type, received_ms, routed_version FROM webhooks WHERE run_id=?", (run_id,))
    _jsonl(out / "deliveries" / f"{run_id}.webhooks.jsonl", [{**w, "received": _iso(w["received_ms"])} for w in wh])
    return counts


def _export_readings(run_id: str, out: Path) -> int:
    """The product's model reads of customer text (one per subject), with model and usage, from its state db."""
    import sqlite3
    rows = []
    for db_path in settings.products_dir.glob(f"*/state/{run_id}.sqlite"):
        try:
            db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            for r in db.execute("SELECT subject, reading, model, at_ms FROM readings ORDER BY at_ms"):
                reading = json.loads(r["reading"] or "{}")
                rows.append({"product_id": db_path.parent.parent.name, "subject": r["subject"], "model": r["model"],
                             "usage": reading.get("_usage"), "at": _iso(r["at_ms"]),
                             "reading": {k: v for k, v in reading.items() if not k.startswith("_")}})
            db.close()
        except sqlite3.Error:
            continue
    _jsonl(out / "readings" / f"{run_id}.jsonl", rows)
    return len(rows)


def _jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for r in rows:
            f.write(json.dumps(redact(r), default=str) + "\n")



def _releases_from_events(run_id: str, rows: list[dict]) -> list[dict]:
    """The release table holds the latest state; the event log holds what happened when. Created, live
    and order come from the first events for each version (a harness restart re-registers a live app and
    used to overwrite its row); where the row disagrees, its values are kept under `row` and flagged."""
    ev = store.all("SELECT kind, at_ms, data FROM events WHERE run_id=? ORDER BY at_ms", (run_id,))
    first: dict[tuple[str, str], int] = {}
    order: dict[str, str] = {}
    last_live = None
    for e in ev:
        d = json.loads(e["data"] or "{}")
        if e["kind"] == "deploy.healthy":
            first.setdefault(("created", d.get("version")), e["at_ms"])
        elif e["kind"] == "traffic.switch":
            first.setdefault(("live", d.get("to")), e["at_ms"])
            last_live = d.get("to")
        elif e["kind"] == "release.marked":
            v = ((d.get("result") or {}).get("data") or {}).get("version")
            if v:
                order.setdefault(v, d.get("order_id"))
        elif e["kind"] == "release.change_live":
            v = ((d.get("result") or {}).get("data") or {}).get("version")
            if v:
                order.setdefault(v, d.get("order_id"))
    out = []
    for r in rows:
        v = r["version"]
        fixed = dict(r)
        fixed["created_ms"] = first.get(("created", v), r["created_ms"])
        fixed["live_ms"] = first.get(("live", v), r["live_ms"])
        fixed["order_id"] = order.get(v, r["order_id"])
        if not r.get("retired_ms") and v == last_live:
            fixed["state"] = "live"
        diff = {k: r[k] for k in ("created_ms", "live_ms", "order_id", "state") if r[k] != fixed[k]}
        if diff:
            fixed["row"] = diff
            fixed["note"] = "times and order from the event log; the release row was re-registered by a harness restart"
        out.append(fixed)
    return sorted(out, key=lambda x: x["created_ms"] or 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--out", default=str(settings.root))
    ap.add_argument("--only", choices=["readings", "releases"], help="write only this record (keeps a closed run's committed files)")
    a = ap.parse_args()
    if a.only == "readings":
        print({"readings": _export_readings(a.run, Path(a.out))})
        return
    if a.only == "releases":
        rel = _releases_from_events(a.run, store.all("SELECT * FROM releases WHERE run_id=? ORDER BY created_ms", (a.run,)))
        _jsonl(Path(a.out) / "releases" / f"{a.run}.jsonl",
               [{**r, "created": _iso(r["created_ms"]), "live": _iso(r["live_ms"])} for r in rel])
        print({"releases": len(rel)})
        return
    print(export_run(a.run, Path(a.out)))


if __name__ == "__main__":
    main()

