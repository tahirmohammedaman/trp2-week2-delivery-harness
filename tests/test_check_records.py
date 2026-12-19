"""Exercise both scripts in a disposable repository with one measured run."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def invoke(root, script):
    return subprocess.run([sys.executable, root / "scripts" / script], cwd=root, capture_output=True, text=True)


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "scripts").mkdir()
    for script in ("records.py", "check_records.py"):
        shutil.copy(SCRIPTS / script, tmp_path / "scripts")
    (tmp_path / "runs.json").write_text(json.dumps([{"run_id": "demo", "label": "Example", "scenario": "shop"}]))
    (tmp_path / "conversations").mkdir()
    (tmp_path / "conversations/demo.md").write_text("Interview")
    exports = {
        "events": [{"kind": "new_product", "at": "2026-12-19T10:00:00"},
                   {"kind": "release.marked", "at": "2026-12-19T10:00:10"}],
        "ledger": [{"stage": "plan", "model": "planner", "tokens_in": 1234},
                   {"stage": "release", "outcome": "live", "run_id": "demo", "product_id": "shop",
                    "order_id": "o", "commit_sha": "abcdef123456789"},
                   {"stage": "change", "outcome": "live", "seconds": 17, "run_id": "demo",
                    "order_id": "c", "product_id": "shop", "commit_sha": "123456abcdef789"}],
        "deliveries": [{"status": "handled", "served_by_version": "1.0.0"}],
        "readings": [{"model": "reader", "usage": {"cost_usd": 0.05}}],
        "releases": [{"run_id": "demo", "order_id": "o", "product_id": "shop", "version": "1.0.0", "commit_sha": "abcdef123456789",
                      "live": "2026-12-19T10:00:10", "state": "live"},
                     {"run_id": "demo", "order_id": "c", "product_id": "shop", "version": "1.1.0",
                      "commit_sha": "123456abcdef789", "live": "2026-12-19T10:00:27", "state": "live"}],
    }
    for folder, rows in exports.items():
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "demo.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    (tmp_path / "CLAIMS.md").write_text(
        "`conversations/<run>.md` and [code](scripts/records.py#tables). See RESULTS.md.\n"
        "Product repo `mold/MOLD.md` and checks repo `shop/gate-records/`. [External](https://example.org/page.md)\n")
    generated = invoke(tmp_path, "records.py")
    assert generated.returncode == 0, generated.stderr
    return tmp_path


def test_matching_tables_and_local_evidence(tree):
    result = invoke(tree, "check_records.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok CLAIMS.md scripts/records.py" in result.stdout
    assert "ok RELEASES.md demo" in result.stdout


@pytest.mark.parametrize("report,old,new", [
    ("RESULTS.md", "shop", "other"),
    ("RESULTS.md", "10 s", "20 s"),
    ("RESULTS.md", "1234", "4321"),
    ("RESULTS.md", "17 s", "18 s"),
    ("RESULTS.md", "$0.0500", "$0.0000"),
    ("RELEASES.md", "10:00:10", "10:00:50"),
    ("RELEASES.md", "abcdef123456", "ffffffffffff"),
])
def test_changed_table_cell_fails_without_rewriting(tree, report, old, new):
    path = tree / report
    changed = path.read_text().replace(old, new, 1)
    path.write_text(changed)
    result = invoke(tree, "check_records.py")
    assert result.returncode == 1
    assert f"FAIL {report}" in result.stdout and new in result.stdout
    assert path.read_text() == changed


def test_reports_all_missing_files_unlisted_releases_and_broken_citations(tree):
    (tree / "conversations/demo.md").unlink()
    shutil.copy(tree / "releases/demo.jsonl", tree / "releases/unlisted.jsonl")
    with (tree / "CLAIMS.md").open("a") as f:
        f.write("`tests/lost.py::test_refund` and [missing](evidence/file.txt#part)")
    result = invoke(tree, "check_records.py")
    assert result.returncode == 1
    for check in ("conversations/demo.md", "RELEASES.md unlisted", "CLAIMS.md conversations/<run>.md",
                  "CLAIMS.md tests/lost.py", "CLAIMS.md evidence/file.txt"):
        assert f"FAIL {check}" in result.stdout


def test_duplicate_release_row_is_not_counted_as_one(tree):
    report = tree / "RELEASES.md"
    row = next(line for line in report.read_text().splitlines() if line.startswith("| shop |"))
    report.write_text(report.read_text() + row + "\n")
    result = invoke(tree, "check_records.py")
    assert result.returncode == 1
    assert "FAIL RELEASES.md demo" in result.stdout and "unexpected" in result.stdout


def test_empty_export_is_required_even_when_there_are_no_releases(tree):
    path = tree / "releases/demo.jsonl"
    path.write_text("")
    (tree / "ledger/demo.jsonl").write_text("")
    assert invoke(tree, "records.py").returncode == 0
    assert invoke(tree, "check_records.py").returncode == 0
    path.unlink()
    result = invoke(tree, "check_records.py")
    assert result.returncode == 1
    assert "FAIL releases/demo.jsonl" in result.stdout


def test_separate_change_costs_and_build_rounds(tree):
    rows = [
        {"stage": "evaluate", "notes": "round 1: 1/1"},
        {"stage": "change", "order_id": "other", "cost_usd": 1},
        {"stage": "evaluate", "order_id": "other", "notes": "change regression: 0/1"},
        {"stage": "change", "order_id": "c", "cost_usd": 0.1},
        {"stage": "evaluate", "order_id": "c", "notes": "change regression: 1/1"},
        {"stage": "change", "order_id": "c", "outcome": "live", "seconds": 17},
        {"stage": "audit", "order_id": "c", "cost_usd": 0.2},
        {"stage": "evaluate", "order_id": "c", "notes": "post-change full gate"},
    ]
    (tree / "ledger/demo.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert invoke(tree, "records.py").returncode == 0
    report = (tree / "RESULTS.md").read_text()
    assert "| Example | 10 s | - | 1 |" in report
    assert "| 17 s | $0.1000 | $0.3000 | change regression: 1/1 |" in report


def test_release_must_match_full_ledger_sha(tree):
    path = tree / "ledger/demo.jsonl"
    path.write_text(path.read_text().replace("abcdef123456789", "abcdef123456000"))
    assert "FAIL ledger releases demo" in invoke(tree, "check_records.py").stdout


def test_missing_debrief_fails_only_when_cited(tree):
    assert invoke(tree, "check_records.py").returncode == 0
    (tree / "CLAIMS.md").write_text("`debriefs/<run>/debrief.json`")
    assert "missing debriefs/demo/debrief.json" in invoke(tree, "check_records.py").stdout


def test_submitted_delivery_needs_a_released_version_and_answer(tree):
    manifest = tree / "runs.json"
    run, = json.loads(manifest.read_text())
    manifest.write_text(json.dumps([dict(run, submitted=True)]))
    row = dict(run_id="demo", product_id="shop", request_id="r", status="handled",
               received="2026-12-19T10:00:11", answered="2026-12-19T10:00:12", served_by_version="1.0.0")
    for record, valid in [(row, True), (dict(row, answered=None), False), (dict(row, served_by_version="x"), False)]:
        (tree / "deliveries/demo.jsonl").write_text(json.dumps(record) + "\n")
        assert invoke(tree, "records.py").returncode == 0
        result = invoke(tree, "check_records.py")
        assert result.returncode == (0 if valid else 1), result.stdout
        if not valid:
            assert "FAIL submitted deliveries/demo.jsonl" in result.stdout


def test_failed_stage_calls_are_reported_separately(tree):
    with (tree / "ledger/demo.jsonl").open("a") as f:
        f.write(json.dumps(dict(stage="plan", model="none", outcome="error", seconds=45)) + "\n")
    assert invoke(tree, "records.py").returncode == 0
    report = (tree / "RESULTS.md").read_text()
    assert "| Example | plan | 1 | 45 s | $0.0000 |" in report
    assert "| Example | plan | 1 | 0 s | 1234 |" in report
