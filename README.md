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

The harness tries provider routes from left to right and skips providers without keys.
See `ROUTES` in `src/harness/stages/router.py` and the reader in `src/harness/kit/runtime/reader.py`.

| Stage | Harness | Provider routes in order |
|---|---|---|
| discover | `harness.discovery` | tenx-fast, groq, gemini, openrouter, gemini-lite |
| analyse | `harness.mold` | tenx, gemini-pro, openrouter, gemini-lite |
| plan | `harness.plan` | tenx, gemini-pro, openrouter, gemini-lite |
| implement | builder agent with Podman tests | tenx, gemini-pro, openrouter, gemini-lite |
| implement_core (decision code) | builder agent with Podman tests | tenx, gemini-pro, openrouter |
| examine | examiner | tenx-alt, groq, openrouter |
| audit | `harness.examiner` | tenx-alt, groq, gemini-lite, openrouter |
| change | `harness.change` | tenx-fast, groq, gemini-lite |
| change_patch | builder agent | tenx-fast, groq, gemini-lite, gemini, openrouter |
| product reader | runtime reader | tenx-fast, groq, gemini-lite, openrouter |

Default model IDs come from `DEFAULT_MODELS` in `src/harness/kit/runtime/llm.py`. Override them
with comma-separated lists such as `HARNESS_TENX_FAST_MODELS` and `HARNESS_GEMINI_PRO_MODELS`.

| Route | Registered defaults in order |
|---|---|
| tenx | anthropic/claude-sonnet-5.5, openai/gpt-6.1-sol |
| tenx-fast | anthropic/claude-haiku-5.5, deepseek/deepseek-v4.1-flash |
| tenx-alt | openai/gpt-6.1-sol, deepseek/deepseek-v4-pro |
| groq | openai/gpt-oss-120b, qwen/qwen3.8-27b |
| gemini | gemini-3.5-flash, gemini-flash-latest, gemini-3.5-flash-lite, gemini-3.8-flash |
| gemini-pro | gemini-3.5-flash, gemini-flash-latest, gemini-3.8-flash, gemini-3.5-flash-lite |
| gemini-lite | gemini-3.5-flash-lite, gemini-flash-lite-latest, gemini-3.1-flash-lite |
| openrouter | openrouter/free, z-ai/glm-5.3:free, nvidia/nemotron-3-ultra-550b-a55b:free, nvidia/nemotron-3.5-super-vl:free |
| mistral (unused) | devstral-medium-latest, mistral-medium-latest, codestral-latest, mistral-small-latest |
| cerebras (unused) | gpt-oss-120b, qwen-3-235b-a22b-instruct-2507 |

The tenx routes share the cohort's metered key. Even the core route can reach Flash Lite
through gemini-pro. Stage results are in `ledger/` and product reader usage is in `readings/`.

## Credits and what is mine

Tahir Mohammedaman built the harness, runtime, scripts, mock world and tests with coding assistance
from Claude Code (Anthropic) and Codex (OpenAI). My implementations include the relay, stage routing,
MCP clients (`src/harness/world/mcp_http.py` and `src/harness/kit/runtime/mcp_http.py`), model client,
gate and traffic router. The clients use httpx. Other dependencies include Starlette and uvicorn for
the app server, PyJWT for GitHub App tokens, python-dotenv and pytest. See `pyproject.toml` for the
dependency list. Sandboxes use `docker.io/library/python:3.12-slim` by default.

The product apps (`app/` in each product repository) are written by the builder agent, not by hand;
their `runtime/` is this repository's `src/harness/kit/runtime/`, copied in at each release.
