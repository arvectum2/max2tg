# Stage 3 — private real-client identity pilot

A separate one-participant pilot is prepared, not launched. This deliberately verifies the Telegram client before any real MAX authorization. Telegram inline WebAppInfo sends signed initData for server validation (official docs https://core.telegram.org/bots/webapps and https://core.telegram.org/api/bots/webapps). Real iOS fragment preservation, platform behavior and external TLS are not inferred from Chromium tests.

## Preconditions (HOLD until supplied and reviewed)

- Owner designates a dedicated test bot (not the live bridge), its numeric ID, and exactly one consenting Telegram participant, who has already started the bot. No personal production registry or runtime.
- The new test bot token is provisioned privately on the dedicated pilot host in an explicitly named owner-only regular file, mode 0600, not chat, Git, command arguments or existing production configuration.
- Agree a dedicated HTTPS origin and reviewed reverse proxy: exact host, valid certificate, only pilot routes, request and response body logging disabled, overwrite Host and X-Forwarded-Proto, loopback-only backend, bounded body/rate/header/request timeouts. No public deployment has been made. Use a disposable nonproduction Linux host outside the day VM; enforce independent bounded process lifetime and remove the route afterwards. The WSGI development listener is only for this small pilot and is not a production server. Local processes and proxy are trusted; forwarded headers alone are not TLS proof.
- Full exact CI and explicit go decision before external send or deployment.

## Execution

Run on approved host from the accepted checkout using the pinned dependencies, with actual approved values (placeholders below are not defaults):
```sh
timeout --kill-after=5s 150s python -m app.miniapp_client_pilot \
  --approved-test-only --actor APPROVED_ACTOR_ID --bot-id DEDICATED_BOT_ID \
  --origin https://APPROVED_PILOT_HOST --port APPROVED_LOOPBACK_PORT \
  --token-file /ABSOLUTE/PRIVATE/TEST_TOKEN_FILE
```

CLI refuses without explicit test-only flag; private token file checks, exact get_me bot identity, one outbound invitation to the nominated participant, no polling or automatic retry. Temporary registry and one unconfigured capsule created and closed/deleted on normal exit. Hard termination may leave temporary files; independently remove only the exact dedicated pilot directory after confirming process exit. Loopback listener, exact proxy host/scheme check, 120 s local deadline, 64 accepted request cap, three-second per-socket timeout. Outer deadline and proxy body/request limits required (socket timeout alone is not a hard per-request bound). Quiet handler and redacted aggregate result, no raw grant/proof/token output. Identity-only notice, no MAX form, browser display/control, worker activation or session export.

On iPhone: open the invitation in the test bot, tap Continue, verify identity success, Cancel, confirm cancellation, then return to the chat. Owner manually confirms open/close behavior and appearance; server evidence only records issued/verified/cancelled, not client-side closure. Expired or lost response -> stop and use new explicit run, no auto replay. Pass requires both real signed identity verification and cancellation, zero active workers, and manual client confirmation. Fail if foreign client accepted, unsafe logs, missing fragment, TLS failure or unexpected external effect. No production account or actual MAX credential tests here; separate real-account matrix remains required.

Local focused 40/40 including actual loopback HTTP GET/redeem/cancel, wrong bot and identity, wrong host/scheme/peer, replay, expiry, cleanup, private token file. Mock Bot API and synthetic Telegram signature only. External HTTPS, real Bot API and iPhone not exercised. Day same invocation active at 2026-11-30 15:27:39 UTC, 98864 emitted/98864 effects, final=false. #111/#112 each 6/7 hosted checks, Docker pending. No guest or personal runtime changes.

Full local ARC 15f8f0e8-076f-4821-a900-8bae9f8c4d79 exit 0: 1362 passed, 26 skipped, 57 existing PTB deprecation warnings; Node 10/10, Spec Kit structural and 8/8, Ruff/diff PASS. Latest day read-only sample at 15:28:56 UTC: 98910 emitted/98910 effects, final=false. New hosted CI required. No real Bot API call, no approved public route, no live iPhone result.
