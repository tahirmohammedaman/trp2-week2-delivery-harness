# Releases

Every release of every product, written by `scripts/records.py` from `releases/<run>.jsonl` and the
ledger's release rows. Each commit is in the product repository named in the table; each was made
by the harness's GitHub App in the Sim Hours run named beside it (pushed by the App; change releases
made before 19 Dec carry the git author name `delivery-harness[bot]` because the change path read the
App's bot name before loading it, fixed since). `scripts/verify_releases.py` checks every commit below.

## Halden run 1 (`01a27fbc-5660-7636-b0a6-c394bd42a1c0`)

Product repository: https://github.com/trp-harness-tahir/halden-trail-halden-trail-returns

Note: 1.1.0 (c68addcc) was committed in the run but did not reach the product repository then (the push ran in a background task after the switch); the harness pushed it on 19 Dec 2026 to branch run-01a27fbc (scripts/verify_releases.py finds it).

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| halden-trail-01a27fbc | 1.0.0 | `0e22a9a824e2` | 2026-12-16T17:06:32.641+00:00 | halden-order-1 | retired |
| halden-trail-01a27fbc | 1.1.0 | `c68addcc06ae` | 2026-12-16T17:11:29.085+00:00 | halden-change-1 | live |

## Halden run 2 (`01a27fef-de7a-7445-967b-450c6eb4ee6a`)

Product repository: https://github.com/trp-harness-tahir/halden-trail-halden-trail-returns

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| halden-trail-01a27fef | 1.0.0 | `66624bc2352f` | 2026-12-16T18:02:57.105+00:00 | halden-order-1 | retired |
| halden-trail-01a27fef | 1.1.0 | `579ff2831d2f` | 2026-12-16T18:07:49.725+00:00 | halden-change-1 | live |

## Halden run 3 (`01a28017-375d-709c-9819-23ad2398cacb`)

Product repository: https://github.com/trp-harness-tahir/halden-trail-halden-trail-returns

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| halden-trail-01a28017 | 1.0.0 | `9ff4940438cc` | 2026-12-16T18:33:21.710+00:00 | halden-order-1 | retired |
| halden-trail-01a28017 | 1.1.0 | `c87fb32964c7` | 2026-12-16T18:38:10.389+00:00 | halden-change-1 | live |

## Halden run 4 (`01a28030-3c48-75a1-861d-dff5cdbdc909`)

Product repository: https://github.com/trp-harness-tahir/halden-trail-halden-trail-returns

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| halden-trail-01a28030 | 1.0.0 | `afd03fb6b948` | 2026-12-16T19:05:54.143+00:00 | halden-order-1 | retired |
| halden-trail-01a28030 | 1.1.0 | `3ce54664769e` | 2026-12-16T19:10:57.950+00:00 | halden-change-1 | live |

## Larkspur run 1 (`01a28f31-a412-7582-ad4e-7cb473affa85`)

Product repository: https://github.com/trp-harness-tahir/larkspur-pantry-larkspur-pantry

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| larkspur-pantry-01a28f31 | 1.0.0 | `02813b63d141` | 2026-12-19T17:25:48.049+00:00 | larkspur-order-1 | live |

## Larkspur run 3 (`01a28f74-9de5-74cf-bc2f-59f8a4fde8d3`)

Product repository: https://github.com/trp-harness-tahir/larkspur-pantry-larkspur-pantry

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| larkspur-pantry-01a28f74 | 1.0.0 | `148c72b6b5be` | 2026-12-19T18:15:56.159+00:00 | larkspur-order-1 | retired |
| larkspur-pantry-01a28f74 | 1.1.0 | `8b52a4c77aef` | 2026-12-19T18:38:11.438+00:00 | larkspur-change-1 | live |

## Larkspur run 4 (`01a28fae-2598-768d-8f59-15bd0bcfec3f`)

Product repository: https://github.com/trp-harness-tahir/larkspur-pantry-larkspur-pantry

| product | version | commit | live at (UTC) | order | state |
|---|---|---|---|---|---|
| larkspur-pantry-01a28fae | 1.0.0 | `4afb9a56a50e` | 2026-12-19T19:20:10.683+00:00 | larkspur-order-1 | retired |
| larkspur-pantry-01a28fae | 1.1.0 | `dfb1179d7c60` | 2026-12-19T19:37:15.358+00:00 | larkspur-change-1 | live |

