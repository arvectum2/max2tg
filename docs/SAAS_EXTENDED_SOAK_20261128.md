# P2.2b — extended continuous synthetic acceptance

The accepted 40-cycle hour run on e690cb3 remains unchanged. Add two explicitly selected four-tenant presets, not arbitrary durations or larger cohorts:

| Mode | Cycles | New exact effects | Last emission | Minimum continuous measured window |
|---|---:|---:|---:|---:|
| four-hour | 160 | 16640 | 14380 s | 14400 s |
| day | 960 | 99840 | 86380 s | 86400 s |

Both use the same actual gateway/worker runtimes, synthetic upstreams, native volumes, long polling, WAL maintenance, phase anchor and per-cycle idle verification. Unlike the previous hour mode, completion requires the full measured wall-clock interval even when all messages drain sooner. No process restart, reinitialization or segmentation can substitute for continuous operation. Existing deadlines (last cycle +105 s), exact effects/receipts, 1024 MiB sampled RAM and 250% sampled CPU stop bounds remain. Every idle checkpoint must additionally satisfy per-role growth bounds relative to the first idle sample, not just endpoint equality. Initial/final profile comparison is retained even if the initial stdout marker rotates out; extended sampling transfers only the emitted count until final full evidence read. The underlying synthetic journal still grows with workload; actual resource use at long duration is unproven.

Preflight requires at least 3500 MiB Docker VM memory, 2048 MiB sampled free headroom and 4 GiB free workspace space; day mode requires Linux and no running Docker containers. These are preflight minimums, not disk quota or proof of dedicated hardware. Operator must provide a dedicated disposable Linux runner, isolated volumes and reviewed exact image/ref. Never run on personal or production runtime. No third-party APIs, no account tokens, no new runner registration. The day mode has no hosted dispatch workflow because standard GitHub-hosted jobs are limited to 6 hours (https://docs.github.com/en/actions/reference/limits). At preflight the repository had zero self-hosted runners. Do not split 24 h into shorter jobs and claim continuity.

Four-hour: manual-only existing workflow hour-soak-acceptance.yml with duration=four-hour, 270 min job timeout and same concurrency group (one active soak). Dispatch after CI acceptance of the exact reviewed source; this is synthetic acceptance, not proof of the new stopped rotation channel or joint runtime. Existing hour default remains. The duration is a test plan, not claimed completed; actual run ID, logs, result and cleanup must be recorded.

Day: on an explicitly authorized dedicated Linux runner, after exact reviewed clean source and image build, use:
`python3 scripts/test-placed-runtime.py --image <reviewed-image-id> --native-volumes --tenants 4 --profile --long-poll --mixed --soak --day-soak --wal-maintenance`
The source and image must correspond; do not use an existing live runner. No automatic restart or rerun after failure. Dedicated runner and review still open. Long runs can consume GitHub Actions minutes; do not assume unused quota or zero cost.

New deterministic tests cover both complete schedules, unique effects, every idle gate, rejecting missing final idle observations and intermediate resource regression. Targeted scheduling/resource tests 17/17 passed; invalid mixed duration flags rejected before Docker operations. These contract checks are not elapsed-duration evidence.

Local full pytest job d263c506-550f-4c2c-a675-8c909e3ff401: 1211 passed, 17 Linux-only skipped (unchanged Linux protocol tests had 17/17 on Linux), 54 existing PTB warnings. Its structural check initially rejected an appendix to protected P1_FIELD_ACCEPTANCE.md. Original bytes restored and separate SAAS_REAL_ACCOUNT_ACCEPTANCE_20261128.md created; structural Spec Kit and all eight validation tests then passed, Node syntax and diff checks passed. Original reviewed source unchanged. No full elapsed-duration run launched ahead of remote CI.

## Bounded synthetic evidence path

The original synthetic broker replaced its entire counts.json on each effect. Deterministic cardinality estimate from complete scheduled IDs and representative timings: 40 cycles ~245804 final JSON bytes / ~0.48 GiB total rewrites, 160 cycles ~1014768 bytes / ~7.86 GiB, 960 cycles ~6283248 bytes / ~292.12 GiB, for effect-triggered snapshots alone (other reports excluded). These are analytical write-volume estimates, not observed disk I/O or storage footprint. Such quadratic fixture overhead would confound long-duration storage measurements.

ExtendedSoakEvidence now appends each newly observed effect to a private test-only JSONL stream and publishes a small atomic progress file. Full counts snapshots at initial anchor and explicitly requested final observation. Finalization requires exact line-by-line journal equivalence (including ordering and duplicate entries), exact central receipt counts and worker SENT counts, full elapsed interval for extended presets, exact destination effects, and existing every-cycle gates. The progress file alone is not delivery proof. No replay or resume on an existing stream; missing/extra/changed journal evidence fails finalization. The append file is observation evidence, not fsynced production receipt storage. Final reads still check exact effects and SQLite receipts. Existing hour preset unchanged. Ordinary four-tenant three-cycle rehearsal now exercises the same extended evidence path; hosted workflow paths include soak fixture/driver changes, so that real runtime acceptance runs before dispatching the four-hour test.

24 targeted tests passed, including full 99840-effect deterministic append/finalization, journal under 8 MiB, no growing full JSON rewrite during emission, duplicate preservation, missing/extra/changed journal rejection, and no reuse. This is not 24 h elapsed acceptance.

Full local regression after bounded evidence changes: ARC job 1a36af7f-12a6-4468-82f0-6701119d0ce2 exited 0; 1218 pytest passed, 17 Linux-only skipped (previously validated separately), 54 existing PTB warnings; Node syntax, structural Spec Kit and 8/8 checks passed. New real three-cycle CI and four-hour run still pending.

## Four-hour dispatch

PR #91 all eight checks passed; exact b4f77364e8b96f5104fefcb17ebc3b0cc4abb4e5 candidate merged, tree equality verified, main de89c6446a72016342eb6d93b6a745b7b4ddddc3. Operator continuation authorized the prepared synthetic acceptance. Existing hour workflow dispatched once with duration=four-hour on main; run 46183066246, created 2026-11-28T19:48:17Z, exact head confirmed, in_progress. https://github.com/arvectum2/max2tg/actions/runs/46183066246. No elapsed-duration result yet. GitHub Actions minutes consumed; remaining allowance not verified. No dedicated runner provisioned or personal runtime changes.
