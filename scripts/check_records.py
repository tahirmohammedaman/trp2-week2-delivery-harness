"""Read-only checks for the exported records, generated tables and local evidence in CLAIMS.md."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

try:
    if __package__:
        from . import records
    else:
        import records
except (OSError, ValueError) as exc:
    # records loads the run manifest at import time.
    raise SystemExit(f"FAIL runs.json {exc}") from exc

ROOT = records.ROOT
EXPORTS = ("conversations", "deliveries", "ledger", "releases", "events")
DATA_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError)


def tables(text: str) -> dict[str, list[str]]:
    """Only compare tables, so editing the surrounding explanation is harmless."""
    rows = {}
    heading = ""
    for line in text.splitlines():
        if line.startswith("### "):
            heading = line[4:]
        elif line.startswith("|"):
            rows.setdefault(heading, []).append(line)
    return rows


def compare(label: str, expected: list[str], actual: list[str]) -> tuple[str, bool]:
    missing = Counter(expected) - Counter(actual)
    extra = Counter(actual) - Counter(expected)
    details = [f"missing {row}" for row in missing.elements()] + [f"unexpected {row}" for row in extra.elements()]
    return (label + (" — " + " / ".join(details) if details else ""), not details)


def check_results():
    text = (ROOT / "RESULTS.md").read_text()
    if (text.count(records.BEGIN) != 1 or text.count(records.END) != 1
            or text.index(records.END) < text.index(records.BEGIN)):
        yield "RESULTS.md generated table markers", False
        return
    actual = tables(text.split(records.BEGIN)[1].split(records.END)[0])
    expected = tables(records.results_generated())
    for title in sorted(expected.keys() | actual.keys()):
        yield compare(f"RESULTS.md {title}", expected.get(title, []), actual.get(title, []))


def check_releases():
    # Include exports outside runs.json. Match whole rows under the correct run, even for repeated SHAs.
    actual = defaultdict(list)
    run_id = ""
    for line in (ROOT / "RELEASES.md").read_text().splitlines():
        if line.startswith("## "):
            match = re.search(r"\(`([^`]+)`\)", line)
            run_id = match[1] if match else ""
        elif line.startswith("|") and not line.startswith(("| product | version |", "|---")):
            actual[run_id].append(line)
    for path in sorted((ROOT / "releases").glob("*.jsonl")):
        try:
            releases = records.jl(path)
            expected = [records.release_row(x) for x in releases]
            ledger = records.jl(ROOT / "ledger" / path.name)
            live = [x for x in ledger if x.get("stage") in ("release", "change") and x.get("outcome") == "live"]

            def identity(row):
                return " ".join(str(row[key]) for key in ("run_id", "product_id", "order_id", "commit_sha"))

            yield compare(f"ledger releases {path.stem}", [identity(x) for x in releases], [identity(x) for x in live])
        except DATA_ERRORS as exc:
            yield f"{path.relative_to(ROOT)} {exc}", False
            continue
        yield compare(f"RELEASES.md {path.stem}", expected, actual.pop(path.stem, []))
    for run_id, rows in actual.items():
        yield compare(f"RELEASES.md {run_id}", [], rows)


# Product and holdout repositories and uncommitted runtime state have no local evidence path.
EXTERNAL = ("app/", "mold/", "var/", "*/")
EXTERNAL_FILES = {"checks.json", "checks-v1.1.0.json", "decide.py", "gather.py"}


def citations(text: str) -> set[str]:
    text = re.sub(r"https?://[^)\s]+", "", text)
    text = re.sub(r"checks repo `[^`]+`", "", text)
    links = set(re.findall(r"\]\(([^)\s#]+)", text))
    paths = set()
    # Also catch bare paths and pytest node ids, including those inside backticks.
    paths.update(re.findall(r"(?<![\w./-])(?:[\w.*<>-]+/)*[\w*<>-][\w.*<>-]*\."
                            r"(?:py|sh|md|jsonl?|txt|log|toml|ya?ml|csv)\b", text))
    paths.update(re.findall(r"`([\w.*<>-]+/[\w./*<>-]*)", text))
    return links | {p for p in paths - EXTERNAL_FILES if not p.startswith(EXTERNAL)}


def exists(name: str) -> bool:
    if Path(name).is_absolute() or ".." in Path(name).parts:
        return False
    return any(p.resolve().is_relative_to(ROOT) and (p.is_dir() if name.endswith("/") else p.is_file())
               for p in ROOT.glob(name))


def check_claims():
    for citation in sorted(citations((ROOT / "CLAIMS.md").read_text())):
        paths = [citation]
        if "<run>" in citation:
            paths = [citation.replace("<run>", run["run_id"]) for run in records.RUNS]
        missing = [path for path in paths if not exists(path)]
        detail = " — missing " + ", ".join(missing) if missing else ""
        yield f"CLAIMS.md {citation}{detail}", not missing


def check_submitted_deliveries():
    for run in records.RUNS:
        if not run.get("submitted"):
            continue
        name = f"{run['run_id']}.jsonl"
        versions = {(r["product_id"], r["version"]) for r in records.jl(ROOT / "releases" / name)}
        rows = records.jl(ROOT / "deliveries" / name)
        invalid = [str(i) for i, row in enumerate(rows, 1)
                   if not all(row.get(k) for k in ("request_id", "status", "received", "answered"))
                   or row.get("run_id") != run["run_id"]
                   or (row.get("product_id"), row.get("served_by_version")) not in versions]
        detail = " — invalid rows " + ", ".join(invalid) if invalid else ""
        yield f"submitted deliveries/{name} ({len(rows)} rows){detail}", bool(rows) and not invalid


def checks():
    for run in records.RUNS:
        for folder in EXPORTS:
            suffix = "md" if folder == "conversations" else "jsonl"
            path = f"{folder}/{run['run_id']}.{suffix}"
            yield path, (ROOT / path).is_file()
    for check in (check_results, check_releases, check_submitted_deliveries, check_claims):
        try:
            yield from check()
        except DATA_ERRORS as exc:
            yield f"{check.__name__} {exc}", False


def main() -> int:
    failed = False
    for label, ok in checks():
        print("ok" if ok else "FAIL", label)
        failed |= not ok
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
