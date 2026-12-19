"""The two CLI providers (Claude Opus 5.5 via the Claude CLI, gpt-6.3-astra via the Codex CLI),
exercised with fake binaries so the tests run offline."""

import asyncio
import os
import stat

import pytest

from harness.kit.runtime import llm
from harness.stages import router


def _fake(tmp_path, name: str, body: str) -> str:
    p = tmp_path / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("HARNESS_DOTENV", raising=False)
    monkeypatch.delenv("HARNESS_DISABLE_CLI", raising=False)
    llm._CLI_SEM.clear()


def test_claude_cli_parses_result_and_usage(monkeypatch, tmp_path):
    # records its arguments, ignores stdin, answers like `claude -p --output-format json`
    args = tmp_path / "args.txt"
    binary = _fake(tmp_path, "claude", f'echo "$@" > {args}\ncat > /dev/null\n'
                   'echo \'{"is_error": false, "result": "{\\"ok\\": true}", "total_cost_usd": 0.01, '
                   '"usage": {"input_tokens": 5, "cache_read_input_tokens": 7, "output_tokens": 3}}\'\n')
    monkeypatch.setenv("HARNESS_CLAUDE_BIN", binary)
    res = asyncio.run(llm.complete_json("claude-cli", "sys", "user", timeout_s=20))
    assert res.data == {"ok": True}
    assert (res.provider, res.model) == ("claude-cli", "claude-opus-5-5")
    assert (res.tokens_in, res.tokens_out, res.cost_usd) == (12, 3, 0.01)
    called = args.read_text()
    assert "--tools" in called and "--strict-mcp-config" in called and "--no-session-persistence" in called


def test_claude_cli_error_is_llm_error(monkeypatch, tmp_path):
    binary = _fake(tmp_path, "claude", 'cat > /dev/null\necho \'{"is_error": true, "result": "boom"}\'\nexit 1\n')
    monkeypatch.setenv("HARNESS_CLAUDE_BIN", binary)
    with pytest.raises(llm.LlmError):
        asyncio.run(llm.complete_json("claude-cli", "sys", "user", timeout_s=5, total_budget_s=8))


def test_codex_cli_reads_output_file(monkeypatch, tmp_path):
    # writes its answer to the file after -o, like `codex exec -o FILE -`
    binary = _fake(tmp_path, "codex", 'cat > /dev/null\nwhile [ "$1" != "-o" ]; do shift; done\n'
                   'echo \'{"checks": [1, 2]}\' > "$2"\necho "tokens used 1,234"\n')
    monkeypatch.setenv("HARNESS_CODEX_BIN", binary)
    res = asyncio.run(llm.complete_json("codex-cli", "sys", "user", timeout_s=20))
    assert res.data == {"checks": [1, 2]}
    assert (res.model, res.tokens_out) == ("gpt-6.3-astra", 1234)


def test_cli_unavailable_without_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("HARNESS_CLAUDE_BIN", str(tmp_path / "missing"))
    assert not llm.available("claude-cli")
    monkeypatch.setenv("HARNESS_CLAUDE_BIN", _fake(tmp_path, "claude", "exit 0\n"))
    assert llm.available("claude-cli")
    monkeypatch.setenv("HARNESS_DISABLE_CLI", "1")
    assert not llm.available("claude-cli")


def test_every_route_uses_only_opus_and_astra():
    for stage, route in router.ROUTES.items():
        assert set(route["providers"]) == {"claude-cli", "codex-cli"}, stage
    # the examiner is a different family from the builder
    assert router.ROUTES["implement_core"]["providers"][0] == "claude-cli"
    assert router.ROUTES["examine"]["providers"][0] == "codex-cli"
    assert router.family("claude-opus-5-5") != router.family("gpt-6.3-astra")
