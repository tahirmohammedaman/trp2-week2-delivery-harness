# trp2-week2-delivery-harness

A delivery harness. It takes a client's order through Sim Hours' Factory contract v1, asks the
client's people what they know, writes a mold, has a builder agent write the product, gates it on
holdout checks written by a separate examiner, deploys it next to the version before it and serves
its live traffic, including a change order halfway through the shift.

- How it works: [DESIGN.md](DESIGN.md)
- What it claims, with the file behind each claim, and its known gaps: [CLAIMS.md](CLAIMS.md)
- Releases of every product: [RELEASES.md](RELEASES.md)
- Cost and time per stage, per change and per delivery, and routing changes: [RESULTS.md](RESULTS.md)
- Records: `ledger/` (every stage run), `conversations/` (the interviews behind each mold),
  `deliveries/` (request ID, serving version, status and timestamps where recorded), `releases/`, `events/`
  (timelines, e.g. the change-over), `readings/` (the product's model reads of customer text, with cost)

## Start it

Use Linux with Python 3.12, [uv](https://docs.astral.sh/uv/), Git and Podman. Configure a Sim Hours
Factory relay endpoint, GitHub App credentials and model keys. The builder and gate use separate
Podman containers. Set `HARNESS_CHECKS_DIR` to the checkout of
[the holdout checks](https://github.com/tahirmohammedaman/trp2-week2-holdout-checks) outside the
product repositories. To block initial releases after a failed gate, set `HARNESS_GATE_WAIVER=0`.

For a new build, `HARNESS_STRICT_PLANS=1` retries an incomplete interface once and stops if it
still lacks required schemas or valid tool mappings. It also prevents waivers when the gate cannot
run, has no checks, or more than half the checks crash or produce invalid plans. The gate checks
for a named outcome and a mapped action when actions are supplied or explicitly expected.
This option defaults to off and leaves live change orders alone.

```sh
cp .env.example .env
chmod 600 .env
# Fill in the credentials and paths in .env before starting.
uv sync
uv run harness serve
```

On Fedora Silverblue, the alternative launcher `./scripts/serve.sh` uses `systemd-inhibit` and
`toolbox run`. Inside Toolbox the harness calls host Podman through `flatpak-spawn`.
Use `MODE=explore ./scripts/serve.sh` for interviews without a build.

While the harness is running, open **My agents → Endpoints** in Sim Hours. Select the Factory
endpoint with Relay transport, check health and contract, then start a run. Stop with Ctrl-C
or use `./scripts/stop.sh` for the launcher.

Other commands:

```sh
uv run pytest -q                                          # harness and runtime tests
uv run python scripts/rehearse.py                         # whole run against the local mock world
./scripts/after_run.sh RUN_ID "LABEL" SCENARIO [COMPOSITE] # export, update runs.json, rebuild tables and verify releases
uv run python scripts/check_records.py                    # compare exports, tables and local CLAIMS.md paths (read-only)
uv run python -m harness.export --run RUN_ID              # write ledger/, conversations/, deliveries/ ... for a run
uv run python scripts/records.py                          # RELEASES.md and the measured tables in RESULTS.md
uv run python scripts/plant_bugs.py PRODUCT_ID            # plant bugs in a release, record which checks catch them
uv run python scripts/verify_releases.py                  # check remote commits where a repository URL is recorded
uv run python scripts/probe_world.py RUN_ID               # does the run's world answer its factory and app tokens?
```

Each product's own repository is created by the harness's GitHub App in the organisation named by
`GITHUB_ORG`. Checks are written to the repository named by `HARNESS_CHECKS_DIR` (default
`../trp2-week2-holdout-checks`), which the builder never gets.

## Coding harnesses and models registered

The harness tries provider routes from left to right. Since 20 Dec every route uses two models
only: Claude Opus 5.5 through the Claude Code CLI (`claude-cli`) and gpt-6.3-astra through the
Codex CLI (`codex-cli`). Each call is a plain prompt-in, text-out run in an empty temporary
folder: Claude with no tools, Codex with a read-only sandbox, and both told to answer from the
prompt alone. Neither CLI is given the product repository or the checks repository.
See `ROUTES` in `src/harness/stages/router.py`, the reader in `src/harness/kit/runtime/reader.py`
and `_cli_once` in `src/harness/kit/runtime/llm.py`.

| Stage | Harness | Provider routes in order |
|---|---|---|
| discover | `harness.discovery` | claude-cli, codex-cli |
| analyse | `harness.mold` | claude-cli, codex-cli |
| plan | `harness.plan` | claude-cli, codex-cli |
| implement | builder agent with Podman tests | claude-cli, codex-cli |
| implement_core (decision code) | builder agent with Podman tests | claude-cli, codex-cli |
| examine | examiner (different family from the builder) | codex-cli, claude-cli |
| audit | `harness.examiner` | codex-cli, claude-cli |
| change | `harness.change` (Opus at low effort) | claude-cli, codex-cli |
| change_patch | builder agent | claude-cli, codex-cli |
| product reader | runtime reader (Opus at low effort) | claude-cli, codex-cli |

| Route | Model | Binary (set in `.env`) |
|---|---|---|
| claude-cli | claude-opus-5-5 (`HARNESS_CLAUDE_MODELS`) | `HARNESS_CLAUDE_BIN`, else `claude` on PATH |
| codex-cli | gpt-6.3-astra (`HARNESS_CODEX_MODELS`) | `HARNESS_CODEX_BIN`, else `codex` on PATH |

The HTTP providers used in earlier runs (tenx, Gemini, Groq, OpenRouter, Mistral, Cerebras) are
still in `llm.py` but are no longer on any route; RESULTS.md shows which runs used them.
Stage results are in `ledger/` and product reader usage is in `readings/`.

## Credits and what is mine

Tahir Mohammedaman built the harness, runtime, scripts, mock world and tests with coding assistance
from Claude Code (Anthropic) and Codex (OpenAI). My implementations include the relay, stage routing,
MCP clients (`src/harness/world/mcp_http.py` and `src/harness/kit/runtime/mcp_http.py`), model client,
gate and traffic router. The clients use httpx. Other dependencies include Starlette and uvicorn for
the app server, PyJWT for GitHub App tokens, python-dotenv and pytest. See `pyproject.toml` for the
dependency list. Sandboxes use `docker.io/library/python:3.12-slim` by default.

The product apps (`app/` in each product repository) are written by the builder agent, not by hand;
their `runtime/` is this repository's `src/harness/kit/runtime/`, copied in at each release.
