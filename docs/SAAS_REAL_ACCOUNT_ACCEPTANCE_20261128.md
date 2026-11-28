# P0.5b / P1 / P2.2c — separate real-account acceptance

Original reviewed source: docs/P1_FIELD_ACCEPTANCE.md (unchanged).

## Reviewed separate-account execution matrix (2026-11-28)

Before any external action, the owner must provide two distinct disposable MAX accounts and two distinct authorized Telegram test destinations (test forum/topic mappings plus a dedicated test bot) and confirm that every participant/destination is synthetic or explicitly opted in. Do not use personal account state or copy browser sessions/tokens into GitHub, chat, logs or source. Use isolated runtime state, encrypted credential enrollment through the normal supported login flow, redacted account/destination IDs in evidence, and explicit owner authorization for logout, outages or crash tests. Never perform those actions on the live personal bridge.

Acceptance order:
1. Establish exact source revision, separately owned test volumes, baseline history cursor, account/destination bindings and initial health; prohibit cross-account delivery before opening admission.
2. Send unique test identifiers in both directions, including reply, edit and supported media, and independently check exact sender, topic, destination, receipt and message mapping on both sides. Confirm no delivery to the other test account or any personal chat.
3. Test pause/resume and one isolated reconnect; audit all known identifiers, retained offsets, pending/UNKNOWN rows. Never replay an ambiguous effect automatically.
4. Individually authorized faults of the test-only cohort: broker/controller failure, reconnect, test-only logout, network interruption, and restart. Observe fail-closed behavior and distinguish an intentionally retained UNKNOWN from loss or duplicate. Stop on wrong destination, missing/duplicate effect, unverified restart, uncontrolled scope or credentials in logs.
5. Perform continuous two-account 24 h only on the dedicated approved runtime, recording anonymized counts/latency, per-role RAM/CPU/FD/storage and checkpoints with no manual resets. Preserve evidence, report any failed or unobserved condition, then stop only the test runtime. Do not claim production readiness until independent review.

The synthetic 24 h preset is separate from this real-account exercise; neither can substitute for the other. No accounts or consent have been supplied for this field run, so all external actions remain blocked.
