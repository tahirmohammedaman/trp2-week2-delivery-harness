# Astra review

All 43 tests passed with `uv run pytest -q` in the toolbox using temporary state. No Sim Hours runs or pushes. Paths below are relative to `src/harness/`.

1. **Order acknowledgment — already fine** (`frontdoor/relay.py:74–85`, `frontdoor/dispatch.py:110–123`, `orders.py:46–61`). The relay schedules the ack immediately. Acceptance saves the order and schedules the build. Live network latency was not measured.
2. **Backoff — fixed** (`a67a544`, `35b01ef`). Jittered exponential delays from 1 to 30 seconds honor longer `Retry-After` values in seconds or HTTP dates. Tests check both MCP copies match.
3. **Stop on closure — fixed** (`a67a544`, `35b01ef`). Run closure and individual token failures persist across processes and restarts. A closed run leaves the shared relay available. Update after `ff42c42` — a relay 401 pauses polling for 30 seconds and the poller tries again.
4. **World timeout — fixed** (`a67a544`). A 30-second attempt includes initialization and streaming. The 130-second router client connects to localhost (`traffic/router.py:39–40,66`).
5. **Restart — fixed for queued orders** (`165b976`). Live releases and accepted, unstarted orders resume. Stage state, answers and artifacts persist (`orders.py:42`, `discovery/interview.py:228`, `stages/new_product.py:65–76`). Interrupted interviews, builds and changes have no safe mid-stage resume. A restart during a change can leave the previous policy serving traffic.
6. **Deferred work — fixed** (`165b976`). The router retries missing handoffs. The product revisits unfinished work beyond the 45-minute retry window and after restart. A test interrupted a refund workflow and verified the ticket update with one payment. Completion still needs a live product, valid access and a working handler.

**Remaining risks** — A prolonged outage at `mark_build_complete` can restart the entire new-product pipeline. Existing release directories retain their old runtime. A closure with no notification or error is only detectable at expiry.
