# Shared TypeScript Application

- `app.ts`: browser authentication, enrollment, user/readings/Sync routes, JSON APIs.
- `ui.ts`, `integrated_ui.ts`, `../static/`: server-rendered views and browser bridge controller.
- `scale_api.ts`, `ws30_md5.ts`: model-specific Wi-Fi authentication, settings, clock and idempotent readings ingestion.
- `webhooks.ts`: the outgoing reading notification webhook.
- `metrics.ts`: documented metric names, exact decimal values, observed-metric selection and backup validation; unknown sensor fields stay raw.
- `withings_protocol.ts`, `withings_capture.ts`: one read-only migration exchange and public-HTTPS transport for both runtimes/models.
- `bridge.ts`: transport-independent pairing/routing. `bridge_node.ts` uses `ws`; `../cloudflare/bridge_do.ts` uses hibernating Worker WebSockets.
- `backup.ts`: explicit backup schema, validation/staging and transactional merge/replace.
- `sqlite.ts`: Node adapter implementing the used D1 subset, including atomic batches.
- `local.ts`: loopback application, optional native HTTPS and separate scale-only listener.

Run `npm run server:typecheck`, `npm run worker:typecheck` and `npm run server:test` from the root. Tests use temporary databases and synthetic credentials. Production Withings responses are represented by sanitized fixtures; tests do not contact the vendor or hardware.

Migrations are under `server/migrations/`, shared by SQLite/D1. Keep schema changes covered by transaction and backup tests.

## WBS05S owner firmware weight trend trial

This opt-in trial needs hardware verification. Set `YOW_WBS05S_TREND=1` in the server environment and restart it. For Docker Compose, use a build containing this change and set the variable in the service's env file. For Workers, apply migration 0014 to D1 before deploying and set the variable as a string. Local SQLite migrates on startup.

Only authenticated WBS05S sessions reporting owner firmware 100 (based on stock 171) receive trend screen 6. The trial requests trend first, then body fat when available, then BMI. Body fat appearing before BMI indicates that the scale applied the trial order. The summary includes each active roster member with at least six trusted weights, using up to seven readings from that person across scales, newest first. Shorter histories are omitted so the scale can retain local points.

To check the trial, let the scale sync, then record two consecutive assigned weigh-ins. Compare the second displayed change with the difference between the two weights rounded individually to tenths of a kilogram. Record the device-reported model, firmware, units, times, and whether the graph appeared. Queued uploads can affect the comparison. Unset the variable and restart to restore the previous server responses.

## WBS06 owner firmware weight trend trial

Set `YOW_WBS06_TREND=1` for sessions reporting firmware 127. This independent trial keeps the imported screen list, which should already include embedded trend screen 6. It updates only the weight series for roster members with at least six eligible readings, using the same newest-first history as the WBS05S trial. The saved import remains unchanged. Unset the variable to resume serving the original summary.
