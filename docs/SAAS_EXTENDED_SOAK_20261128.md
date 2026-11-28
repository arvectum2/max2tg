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
