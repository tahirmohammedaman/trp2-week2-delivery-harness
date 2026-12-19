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

Times sum successful stage calls including retries. Parallel calls overlap. Failed chains with no model are excluded.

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

Hand-written; each figure is from `ledger/<run>.jsonl` (model, stage, call start and end) or the
generated tables above, and each change is a commit in this repository.

| when | change (commit) | why | measured effect |
|---|---|---|---|
| 16 Dec, before run 1 | Groq for discovery, examiner and change; Gemini for analyse, plan and builder; a rate limit parks the key for that model only (`fc889ea`, `8378ec9`, `3d96258`) | free tiers only; Groq meters each model separately, so one model's quota must not stop the others | run 1: discovery 13 s on Groq; builder 5 calls on gemini-3.5-flash, 55-418 s each |
| 16 Dec 21:15 EAT, between runs 2 and 3 | gemini-3.5-flash first on every Gemini route (`f62e0ea`) | in run 2 the route still reached gemini-3.8-flash, which took 171 s for one discovery call and timed out at 90 s on others that evening | discovery 171 s (run 2) -> 9 s and 12 s (runs 3, 4); order -> 1.0.0 live 23.6 min (runs 1, 2) -> 11.2 and 16.4 min (runs 3, 4). The shorter build in runs 3 and 4 also had other changes behind it (`bb745f5`, `a5d0961`), so the gain is not this change alone |
| 16 Dec 18:24 EAT, before run 1 | change orders patch `decide.py` on a fast route (Groq) instead of a full rebuild (`8a4216a`) | a change has to be live while the shift runs | change order -> new version live: 32 s, 13 s, 27 s, 47 s (runs 1-4) |
| 19 Dec | the cohort's metered key first on every stage (builder and planner on a strong model, examiner on another family), free tiers behind it; spend capped at `HARNESS_TENX_BUDGET_USD` per 24 h (`5125028`) | the free tiers were slow on 18-19 Dec (gemini-3.5-flash 150-240 s per builder call, one timeout at 240 s in the 19 Dec contract check) | Larkspur run 1 (free tiers) against run 3 (key added at 21:01 EAT, after run 3's analyse call): implement 15.2 min over 7 calls -> 304 s over 6 calls ($0.83); order -> 1.0.0 live 40.4 min -> 17.3 min (run 1 includes an outage wait); gate 9/14 waived -> 19/21 passed (gate records in the checks repo). The $3 key ran out at 22:09 EAT during run 4's build; a 401 took it out of rotation at once and the rest fell back to the free tiers (`ledger/` rows for run 4 show the switch) |
