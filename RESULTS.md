# Results

<!-- generated: scripts/records.py -->

### Runs

| run | scenario | composite (runs.json) | submitted |
|---|---|---|---|
| Halden run 1 `01a27fbc` | halden-trail | 56 |  |
| Halden run 2 `01a27fef` | halden-trail | 59 |  |
| Halden run 3 `01a28017` | halden-trail | 74 |  |
| Halden run 4 `01a28030` | halden-trail | 79 | yes |
| Contract check (ungraded practice) `01a28b76` | contract-check-shop | - |  |
| Larkspur run 1 `01a28f31` | larkspur-pantry | 59 |  |
| Larkspur run 3 `01a28f74` | larkspur-pantry | 62 |  |
| Larkspur run 2 `01a28f5c` | larkspur-pantry | 11 |  |
| Larkspur run 4 `01a28fae` | larkspur-pantry | 55 |  |

### Time to release and to change

| run | order to release.marked | change to release.change_live | initial gate rounds |
|---|---|---|---|
| Halden run 1 | 23.6 min | 32 s | 3 |
| Halden run 2 | 23.6 min | 13 s | 3 |
| Halden run 3 | 11.2 min | 27 s | 1 |
| Halden run 4 | 16.4 min | 47 s | 2 |
| Contract check (ungraded practice) | 30.7 min | 8 s | 3 |
| Larkspur run 1 | 40.4 min | - | 3 |
| Larkspur run 3 | 17.3 min | 33 s | 2 |
| Larkspur run 2 | - | - | 1 |
| Larkspur run 4 | 18.5 min | 13 s | 3 |

### Cost and time per stage (from ledger/)

Times sum successful stage calls including retries. Parallel calls overlap. Failed calls are listed separately.

| run | stage | model calls | wall time (sum of calls) | tokens in | tokens out | cost |
|---|---|---|---|---|---|---|
| Halden run 1 | discover | 2 | 13 s | 5843 | 5261 | $0.0000 |
| Halden run 1 | analyse | 1 | 289 s | 6756 | 7284 | $0.0000 |
| Halden run 1 | plan | 1 | 296 s | 13583 | 7981 | $0.0000 |
| Halden run 1 | implement | 5 | 13.3 min | 69285 | 92912 | $0.0000 |
| Halden run 1 | examine | 6 | 86 s | 24117 | 19672 | $0.0000 |
| Halden run 1 | audit | 3 | 56 s | 18269 | 5023 | $0.0000 |
| Halden run 1 | change | 2 | 7 s | 8425 | 2075 | $0.0000 |
| Halden run 2 | discover | 2 | 171 s | 4914 | 2369 | $0.0000 |
| Halden run 2 | analyse | 1 | 42 s | 7801 | 6955 | $0.0000 |
| Halden run 2 | plan | 1 | 31 s | 12257 | 9377 | $0.0000 |
| Halden run 2 | implement | 7 | 12.5 min | 116645 | 120398 | $0.0000 |
| Halden run 2 | examine | 8 | 80 s | 31396 | 23230 | $0.0000 |
| Halden run 2 | audit | 3 | 11.5 min | 16939 | 3324 | $0.0000 |
| Halden run 2 | change | 2 | 5 s | 8444 | 868 | $0.0000 |
| Halden run 3 | discover | 2 | 9 s | 5321 | 3206 | $0.0000 |
| Halden run 3 | analyse | 1 | 63 s | 6295 | 6514 | $0.0000 |
| Halden run 3 | plan | 1 | 66 s | 12767 | 8780 | $0.0000 |
| Halden run 3 | implement | 4 | 593 s | 72122 | 62465 | $0.0000 |
| Halden run 3 | examine | 7 | 145 s | 28579 | 18157 | $0.0000 |
| Halden run 3 | audit | 3 | 10.0 min | 16597 | 2114 | $0.0000 |
| Halden run 3 | change | 2 | 19 s | 8185 | 1273 | $0.0000 |
| Halden run 4 | discover | 2 | 12 s | 5934 | 4147 | $0.0000 |
| Halden run 4 | analyse | 1 | 53 s | 7083 | 9393 | $0.0000 |
| Halden run 4 | plan | 1 | 46 s | 13876 | 12070 | $0.0000 |
| Halden run 4 | implement | 8 | 14.4 min | 166256 | 155015 | $0.0000 |
| Halden run 4 | examine | 2 | 27 s | 8963 | 7000 | $0.0000 |
| Halden run 4 | audit | 1 | 215 s | 7128 | 1849 | $0.0000 |
| Halden run 4 | change | 2 | 37 s | 10297 | 1754 | $0.0000 |
| Contract check (ungraded practice) | discover | 2 | 5 s | 2258 | 2169 | $0.0000 |
| Contract check (ungraded practice) | analyse | 1 | 148 s | 3686 | 3407 | $0.0000 |
| Contract check (ungraded practice) | plan | 1 | 157 s | 7683 | 5953 | $0.0000 |
| Contract check (ungraded practice) | implement | 10 | 33.2 min | 115808 | 145754 | $0.0000 |
| Contract check (ungraded practice) | examine | 5 | 27 s | 15492 | 13573 | $0.0000 |
| Contract check (ungraded practice) | audit | 3 | 12 s | 10714 | 5110 | $0.0000 |
| Contract check (ungraded practice) | change | 2 | 4 s | 4102 | 1488 | $0.0000 |
| Larkspur run 1 | discover | 3 | 14 s | 4965 | 9979 | $0.0000 |
| Larkspur run 1 | analyse | 1 | 83 s | 4992 | 6540 | $0.0000 |
| Larkspur run 1 | plan | 1 | 62 s | 5995 | 5770 | $0.0000 |
| Larkspur run 1 | implement | 7 | 15.2 min | 78503 | 97522 | $0.0000 |
| Larkspur run 1 | examine | 6 | 334 s | 21960 | 17460 | $0.0000 |
| Larkspur run 1 | audit | 2 | 7 s | 9497 | 3438 | $0.0000 |
| Larkspur run 3 | discover | 2 | 12 s | 4501 | 8966 | $0.0000 |
| Larkspur run 3 | analyse | 1 | 118 s | 8112 | 6030 | $0.0000 |
| Larkspur run 3 | plan | 1 | 113 s | 14779 | 16000 | $0.1896 |
| Larkspur run 3 | implement | 6 | 304 s | 139736 | 55538 | $0.8349 |
| Larkspur run 3 | examine | 9 | 36.2 min | 41329 | 26685 | $0.1968 |
| Larkspur run 3 | audit | 4 | 10.9 min | 21489 | 13949 | $0.0475 |
| Larkspur run 3 | change | 2 | 28 s | 11498 | 6005 | $0.0042 |
| Larkspur run 2 | discover | 2 | 10 s | 4653 | 7108 | $0.0000 |
| Larkspur run 2 | analyse | 1 | 133 s | 8318 | 4960 | $0.0000 |
| Larkspur run 2 | plan | 1 | 126 s | 11632 | 7577 | $0.0000 |
| Larkspur run 2 | implement | 5 | 25.0 min | 85000 | 62669 | $0.0000 |
| Larkspur run 2 | examine | 4 | 32 s | 14926 | 13164 | $0.0000 |
| Larkspur run 2 | audit | 2 | 29 s | 10599 | 3421 | $0.0000 |
| Larkspur run 4 | discover | 2 | 28 s | 5900 | 6556 | $0.0039 |
| Larkspur run 4 | analyse | 1 | 101 s | 9185 | 14672 | $0.1651 |
| Larkspur run 4 | plan | 1 | 123 s | 22043 | 16000 | $0.2041 |
| Larkspur run 4 | implement | 6 | 13.6 min | 124473 | 88653 | $0.5315 |
| Larkspur run 4 | examine | 7 | 27.8 min | 47788 | 23070 | $0.0000 |
| Larkspur run 4 | audit | 3 | 13 s | 31499 | 2886 | $0.0000 |
| Larkspur run 4 | change | 2 | 9 s | 13411 | 3445 | $0.0000 |

### Failed stage calls without a model response (from ledger/)

| run | stage | failed calls | sum of call times | recorded cost |
|---|---|---|---|---|
| Larkspur run 4 | examine | 5 | 107.9 min | $0.0000 |

### Per accepted change (from ledger/)

Costs sum ledger charges for that order before the live row and across the whole order,
respectively. The latter includes any recorded post-release examination and audit.

| run | change | path | time to report live | model cost to live | total order cost | regression gate | ledger note |
|---|---|---|---|---|---|---|---|
| Halden run 1 | halden-change-1 | structural (builder patch) | 32 s | $0.0000 | $0.0000 | change regression: 13/19 | 1.1.0 live in 31.8s (structural) |
| Halden run 2 | halden-change-1 | structural (builder patch) | 13 s | $0.0000 | $0.0000 | change regression: 5/17 | 1.1.0 live in 13.3s (structural) |
| Halden run 3 | halden-change-1 | structural (builder patch) | 27 s | $0.0000 | $0.0000 | change regression: 9/10 | 1.1.0 live in 27.4s (structural) |
| Halden run 4 | halden-change-1 | structural (builder patch) | 47 s | $0.0000 | $0.0000 | change regression: 7/8 | 1.1.0 live in 47.4s (structural) |
| Contract check (ungraded practice) | check-change-1 | data-only | 8 s | $0.0000 | $0.0000 | change regression: 0/7 | 1.1.0 live in 8.3s (data-only) |
| Larkspur run 3 | larkspur-change-1 | structural (builder patch) | 33 s | $0.0042 | $0.0911 | change regression: 19/21 | 1.1.0 live in 33.2s (structural) |
| Larkspur run 4 | larkspur-change-1 | structural (builder patch) | 13 s | $0.0000 | $0.0000 | change regression: 2/16 | 1.1.0 live in 12.6s (structural) |

### Per delivery (from deliveries/ and readings/)

Answer times use recorded receipt and answer timestamps where both exist. Reader cost per delivery
divides the cost of cached model readings by all delivery records, including repeats and deferrals.

| run | deliveries | handled | deferred | missing status | by version | median answer | p95 answer | held for change (count, max) | reader calls | reader cost | cost per delivery |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Halden run 1 | 27 | 27 | 0 | 0 | 1.0.0: 24, 1.1.0: 3 | 16 s | 48 s | 0, - | 27 | $0.0000 | $0.0000 |
| Halden run 2 | 27 | 27 | 0 | 0 | 1.0.0: 24, 1.1.0: 3 | 16 s | 40 s | 0, - | 27 | $0.0000 | $0.0000 |
| Halden run 3 | 27 | 27 | 0 | 0 | 1.0.0: 24, 1.1.0: 3 | 16 s | 30 s | 0, - | 27 | $0.0000 | $0.0000 |
| Halden run 4 | 27 | 27 | 0 | 0 | 1.0.0: 24, 1.1.0: 3 | 11 s | 37 s | 1, 11 s | 27 | $0.0000 | $0.0000 |
| Contract check (ungraded practice) | 3 | 1 | 2 | 0 | 1.0.0: 1, 1.1.0: 2 | 53 s | 53 s | 0, - | 0 | $0.0000 | $0.0000 |
| Larkspur run 1 | 77 | 0 | 72 | 5 | 1.0.0: 77 | 53 s | 53 s | 0, - | 49 | $0.0000 | $0.0000 |
| Larkspur run 3 | 294 | 233 | 61 | 0 | 1.0.0: 141, 1.1.0: 153 | 10 s | 53 s | 3, 24 s | 292 | $0.0403 | $0.0001 |
| Larkspur run 4 | 311 | 311 | 0 | 0 | 1.0.0: 141, 1.1.0: 170 | 4 s | 18 s | 1, 3 s | 298 | $0.0000 | $0.0000 |

<!-- end generated -->

## Routing changes and their measured effect

Use the run IDs above to find the corresponding `ledger/`, `events/` and `readings/` files.
These are observations across builds. Provider availability, app code, discovery and traffic
also changed. The ledger identifies the answering model and includes retry time in each stage
call. It cannot isolate the time spent on each provider or explain every fallback.

| Routing decision | Reason | Observed result |
|---|---|---|
| Start on free tiers, split examiner and builder work, and pause a rate-limited key per model (`fc889ea`, `3d96258`, `8378ec9`) | Keep other models available when a quota runs out. | In Halden run 1 Groq handled discovery in 13 s and examination in 86 s. The ledger has no separate measure of time saved by pausing keys. |
| Audit checks separately (`b7ababf`) | Compare expected answers with an independent reading of the policy. | Halden run 1 added 3 audit calls taking 56 s in total. |
| Prefer Gemini 3.5 Flash for the builder and allow Lite as a fallback (`f9cb31f`, `250d386`) | Keep building through slow responses and daily limits. | Halden run 1 used 3.5 Flash for all 5 builder calls, taking 55–418 s each. Halden run 4 used Lite for a decision rewrite. |
| Patch decision code on the fast route (`8a4216a`) | Limit the wait for deliveries held during a live change. | Halden runs 1–4 reported changes live in 32, 13, 27 and 47 s. Only run 4 recorded a hold, lasting 11 s. |
| Move Gemini 3.5 Flash ahead of 3.8 on the general route (`f62e0ea`) | The 3.8 follow-up call took 168 s of Halden run 2's 171 s discovery total. | Discovery took 9 s and 12 s in runs 3 and 4. Groq answered both calls in each run, so these runs do not measure the Gemini reorder directly. |
| Extend planning and implementation timeouts (`f90501d`) | Give slower providers time to answer. | Larkspur run 2 still spent 25.0 min in builder calls, including 919 s on the call that returned via OpenRouter. It never reached release. |
| Prefer the metered key for stage calls and the product reader, retaining free fallbacks (`5125028`, `77d10e8`) | Reduce long builder waits and use separate models for planning and checking. | Larkspur run 1 used 15.2 min of free builder calls and waived 9/14. Run 3 used 304 s of Sonnet calls at $0.8349 and passed 19/21. Its 292 Haiku readings cost $0.0403. |

In Larkspur run 4, three Sonnet builder calls followed by three Gemini calls took 13.6 min
in total and cost $0.5315, and the gate was waived at 2/16
(`ledger/01a28fae-2598-768d-8f59-15bd0bcfec3f.jsonl`,
`events/01a28fae-2598-768d-8f59-15bd0bcfec3f.jsonl`).

The metered stage budget checks recorded spending over the previous 24 hours before a call
(`src/harness/stages/router.py`). Concurrent calls can cross that threshold. Product reader
charges are tracked separately. A recorded zero can also mean that no price was supplied.
