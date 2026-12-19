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
  `deliveries/` (every delivery served: request id, version, status, time), `releases/`, `events/`
  (timelines, e.g. the change-over), `readings/` (the product's model reads of customer text, with cost)

## Start it

Requirements: Linux, Python 3.12 with [uv](https://docs.astral.sh/uv/), podman (sandboxes for the
builder's tests and the gate), git. On Fedora Silverblue the harness runs inside `toolbox` and reaches
podman on the host through `flatpak-spawn --host podman` (detected automatically).

```sh
cp .env.example .env        # fill in: Sim Hours relay key, GitHub App, model keys (never commit .env)
chmod 600 .env
uv sync
./scripts/serve.sh          # relay front door + stage loop; keeps the machine awake (systemd-inhibit)
./scripts/stop.sh           # stop it
```

Then in Sim Hours: My agents > Endpoints > (endpoint with contract `factory`, transport Relay) >
Check health, Check contract, and start a run. `MODE=explore ./scripts/serve.sh` plays a run without
building an app (captures the world's tools and the people's answers), for learning a new world safely.

Other commands:

```sh
uv run pytest -q                                          # harness and runtime tests
uv run python scripts/rehearse.py                         # whole run against the local mock world
./scripts/after_run.sh RUN_ID "LABEL" SCENARIO [COMPOSITE] # export, update runs.json, rebuild tables and verify releases
uv run python scripts/check_records.py                    # compare exports, tables and local CLAIMS.md paths (read-only)
uv run python -m harness.export --run RUN_ID              # write ledger/, conversations/, deliveries/ ... for a run
uv run python scripts/records.py                          # RELEASES.md and the measured tables in RESULTS.md
uv run python scripts/plant_bugs.py PRODUCT_ID            # plant bugs in a release, record which checks catch them
uv run python scripts/verify_releases.py                  # every release commit is in its product repository
uv run python scripts/probe_world.py RUN_ID               # does the run's world answer its factory and app tokens?
```

Each product's own repository is created by the harness's GitHub App in the organisation named by
`GITHUB_ORG`. Checks are written to the repository named by `HARNESS_CHECKS_DIR` (default
`../trp2-week2-holdout-checks`), which the builder never gets.

## Coding harnesses and models registered

The stage routes are data in `src/harness/stages/router.py` (`ROUTES`); the models per provider are in
`src/harness/kit/runtime/llm.py` (`DEFAULT_MODELS`), overridable per provider with
`HARNESS_<PROVIDER>_MODELS` in `.env`.

| stage | coding harness | providers, in order |
|---|---|---|
| discover | `harness.discovery` (question planner) | tenx-fast, Groq, Gemini, OpenRouter free, Gemini lite |
| analyse (mold) | `harness.mold` | tenx, Gemini, OpenRouter free, Gemini lite |
| plan (interface) | `harness.plan` | tenx, Gemini, OpenRouter free, Gemini lite |
| implement | builder agent, tests in a podman sandbox | tenx, Gemini, OpenRouter free (lite never writes `decide.py`) |
| examine / audit | examiner, a different model family from the builder | tenx-alt, Groq, OpenRouter free |
| change / change patch | `harness.change` + builder patch | tenx-fast, Groq, Gemini lite |
| product reader | `runtime/reader.py` in each app | tenx-fast, Groq, Gemini lite, OpenRouter free |

Providers: Google AI Studio (Gemini 3.5 Flash family), Groq (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`),
OpenRouter free models, and `tenx`: the cohort's metered OpenAI-compatible key, with models per role set
in `.env` (`HARNESS_TENX_MODELS`, `HARNESS_TENX_FAST_MODELS`, `HARNESS_TENX_ALT_MODELS`). A provider
with no key is skipped. Every call is a ledger row with its model, tokens, time and cost.

## Credits and what is mine

All code under `src/`, `scripts/`, `mockworld/` and `tests/` was written for this project by Tahir
Mohammedaman, pair-programming with Claude Code (Anthropic) as the coding assistant. No code was copied
from other projects. It uses these libraries as dependencies (not vendored): httpx (HTTP client),
Starlette and uvicorn (product apps' HTTP server), PyJWT (GitHub App tokens), python-dotenv; pytest for
tests. `mcp` and `google-genai` are declared in `pyproject.toml` but not imported: the MCP Streamable
HTTP client (`src/harness/world/mcp_http.py`, `src/harness/kit/runtime/mcp_http.py`) and the model
clients (`src/harness/kit/runtime/llm.py`) are my own, over plain httpx. The container image for
sandboxes is `docker.io/library/python:3.12-slim`.

The product apps (`app/` in each product repository) are written by the builder agent, not by hand;
their `runtime/` is this repository's `src/harness/kit/runtime/`, copied in at each release.
