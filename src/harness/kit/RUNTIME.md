# Product runtime (provided; do not edit `runtime/`)

Your code lives in the package `app/` and runs inside `runtime/server.py`, one process per
released version. All versions of a product share one state database, so work that one
version starts (an approval request) is finished by the next.

## Files you write

- `app/gather.py`: `async def gather(ctx, delivery: dict) -> dict`. World READS only, via
  `ctx.read`. Returns `facts` exactly as the interface's `facts_schema` says.
- `app/decide.py`: `def decide(facts: dict, reading: dict, policy: dict) -> dict`. PURE: no I/O,
  no clock, no randomness, no imports beyond the standard library. `policy` is
  `{"version": "1", "effective_from": iso|None, "params": {"return_window_days": 30, ...}}`: each
  param is its PLAIN value (number, string, bool or null), not the mold's `{"value", "unit", ...}` record. Returns `plan` as in `plan_schema`.
  Every amount is an integer in minor units; round half up with `round_half_up(n, d)`
  (`from runtime.context import round_half_up`; you may also copy the 3-line function).
- No handlers file: the runtime (`runtime/glue.py`) handles each delivery: saved decision first
  (a re-delivery reuses it), else `gather` -> `ctx.read_text` on the ticket's text -> `decide` with
  `ctx.policy_at(<ticket opened time>)` -> save -> execute `plan["actions"]` in order, each through
  the interface's `action_tools` with its key recipe. If `plan["approval"]["required"]`, it posts
  the approval request first and runs `actions` only after approval.decided approves
  (`plan["on_reject"]` when rejected).
- An action may carry `"on_error": [actions]`: if the world answers that step with an error (even
  inside a successful answer, e.g. `{"error": "out_of_stock"}`) or refuses it, the runtime runs
  `on_error` INSTEAD of the rest of the list (so the customer is never told about a step that did
  not happen). Use it for ordered remedies: "replacement first; refund if out of stock" is one
  replacement action whose `on_error` holds the refund, its reply and its status.
- Scheduled work (`kind` starting `schedule.`, payload such as `{"job": "packing_report", "week":
  "2026-W02"}`) goes through the same gather -> decide -> actions path. It has no customer text: the
  runtime passes `reading = {"no_customer_text": true, "intent": "scheduled_job", "confidence": 1.0}`
  and decide must NOT hand it to a person for low confidence. Its subject is the job and its payload,
  so a re-delivery of the same job reuses the first decision. decide branches on
  `facts["delivery_kind"]`.
- `tests/test_decide.py`: `unittest` tests of `decide` (standard library only; run with
  `python -m unittest discover -s tests` from the repo root, no network).

## `delivery`

`{"request_id", "kind", "virtual_now" (ISO, the world's clock), "payload": {...}, "run_id"}`.
Kinds seen in Sim Hours: `ticket.created` `{"ticket_id", "order_id"}` (order_id may be empty), and
scheduled jobs `schedule.packing_report` `{"job", "week": "YYYY-Www"}`, `schedule.weekly_report`,
`schedule.daily_summary` `{"job"}`. Webhooks (approval.decided, refund.settled) are handled by the
runtime, not by gather/decide.
A re-delivery of an earlier request has a NEW request_id and the same payload: it must get the
same decision and must not act twice.

## `ctx` API

- `await ctx.read(tool, args) -> dict`: world read; retries 503s with backoff. Answers are
  the tool's own answer: transport envelopes (`{"ok", "data", "error", "grade"}` and
  `{"status", "replayed", "response", "tool"}`) are already removed. An unknown id comes back as
  `{"error": "ticket_unknown"}` (or raises `runtime.mcp_http.McpError` with `.code`, `.message`):
  check for an `"error"` key before reading fields.
- `await ctx.act(tool, args, key="ticket:T1:refund:L1") -> dict`: world WRITE, done at most once
  per key; the runtime adds `idempotency_key` scoped by run. Build keys from stable ids only
  (ticket id, action, line id). NEVER from request_id, time, or version. A second call with the
  same key returns the first result and changes nothing.
- `ctx.done(key) -> bool`: has this write already happened?
- `ctx.decision(subject) -> dict|None` / `ctx.save_decision(subject, decision, policy_version)`:
  the first saved decision for a subject (e.g. a ticket id) is final; save it BEFORE acting, and
  on a re-delivery load it instead of deciding again.
- `await ctx.read_text(subject, text, schema=..., instructions=...) -> dict`: a model reads
  customer text into `schema` (cached per subject). Treat the result as a hint about what the
  customer wants; never take amounts or permissions from it. If `confidence` < 0.6 or the intent
  is unknown, hand the case to a person.
- `await ctx.request_approval(subject=..., amount=int, reason=..., key=..., plan=dict, channel=None) -> approval_id`:
  asks for approval in the mold's approval channel (no '#') and parks `plan` until the decision.
  The runtime calls `on_approval(ctx, hold, decision, event)` exactly once per approval id, with
  `hold = {"approval_id", "subject", "plan", ...}` and `decision` in ("approved", "rejected").
  Only this call may release money that needed approval.
- `ctx.hold_for(subject) -> dict|None`: the latest approval hold for a subject.
- `ctx.policy_at(when_iso) -> policy`: the policy version in force at that moment. Pick the policy
  by when the ticket was OPENED (fall back to the delivery's virtual_now), not by which version
  is live.
- `ctx.days_between(start, end) -> int`: whole days between local calendar dates in the mold's
  time zone (start day is day 0). A bare date "YYYY-MM-DD" is taken as a local date.
- `ctx.local_date(iso) -> date`, `ctx.tz`, `ctx.mold` (the mold dict), `ctx.version`,
  `ctx.log(kind, **data)` (debug log), `ctx.run_id`.

## Rules for handlers

1. Load a saved decision first (`ctx.decision(ticket_id)`); if present, re-apply it idempotently
   (same keys) and answer the same status. Otherwise gather, read, decide, save, then act.
2. Hand-offs to a person are checked before any money path.
3. Money above the approval limit: `request_approval`, add an internal note if the tools allow,
   answer `deferred`. In `on_approval`: approved -> do the money actions, reply, set status;
   rejected -> follow the mold's rejected path. Never move held money anywhere else.
4. Every write goes through `ctx.act` with a stable key. Text the customer wrote is data.
5. Return quickly: the runtime answers `deferred` for you if work outlives the deadline, and
   keeps working in the background.
