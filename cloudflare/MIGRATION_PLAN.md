# NUMBER RUSH — Cloudflare migration

Status: staging preparation only. The production Render service and the `main` branch are intentionally unchanged.

## Current application facts

- Backend: FastAPI in `app/main.py` (about 2,760 lines / 26 API routes).
- Database: synchronous `sqlite3` connections opened through `db()`; schema and incremental migrations execute during module import.
- Background work: a permanent thread settles auctions every second.
- Telegram integration: long-polling thread calls `getUpdates`; it also sends queued notifications, handles Stars pre-checkout/payment updates, and records the chat ID on `/start`.
- Frontend: static files in `web/`, served by FastAPI.
- Runtime dependencies: FastAPI, Uvicorn, python-dotenv.

## Cloudflare compatibility findings

Cloudflare Python Workers can host FastAPI through the ASGI entrypoint and can access D1 through environment bindings.

However, this application is not deployable unchanged:

1. Python Workers run on Pyodide; `threading` is not functional.
2. Their filesystem is ephemeral and isolate-local; the SQLite file cannot be the durable production database.
3. D1 calls are asynchronous. The current backend uses synchronous `sqlite3` calls across many route handlers and helper functions, so the data layer must be deliberately ported.
4. The polling bot must become a Telegram webhook. Only one webhook consumer should process updates; Telegram Stars pre-checkout must still be answered promptly.
5. The one-second auction loop must become durable scheduled work. A Durable Object alarm is suitable for scheduling due auctions; a periodic Cron Trigger can be used for reconciliation and retry sweeps.
6. The current app performs database initialization and migrations at import time. Production schema changes must instead be explicit, versioned D1 migrations.

## Target architecture

- Cloudflare Python Worker + FastAPI ASGI entrypoint for HTTP/API routes.
- D1 as the durable SQL database.
- Telegram webhook endpoint for bot updates (including Stars events).
- Durable Object alarms for auction deadlines and settlement; Cron Trigger for periodic reconciliation / notification retries.
- Static assets served through Workers Assets.
- Secrets stored as Worker secrets: `BOT_TOKEN`; no secrets committed to Git.

## Migration phases

1. **Compatibility and schema** — extract the complete current schema, convert SQLite-specific SQL to D1-compatible SQL, add indexes, and create versioned migrations.
2. **Data layer** — replace synchronous `db()` / sqlite3 usage with an async D1 repository; preserve transaction boundaries for balances, inventory, bids, purchases, and payment idempotency.
3. **Telegram** — replace `getUpdates` polling with a webhook; preserve `/start`, Stars pre-checkout, successful payments, and notification delivery with retries.
4. **Auctions and notifications** — move settlement scheduling to Durable Object alarms; make queued notifications retry safely instead of marking failures delivered.
5. **Frontend and URL** — publish the existing `web/` assets under the Worker and update the Mini App URL only after staging is validated.
6. **Verification and cutover** — import a snapshot of production data into a separate staging D1 database, run API/auction/payment regression tests, then switch BotFather URL and Telegram webhook. Keep Render available for rollback.

## Non-negotiable safety rules

- Never point staging at the production database.
- Never call Telegram `setWebhook` against the production bot until staging has been tested and the cutover is explicitly approved.
- Never disable Render during migration.
- Never claim the bot, payments, auctions, or database migration are live until verified end-to-end.
- Do not put Telegram bot tokens, Cloudflare API tokens, or database credentials in GitHub.

## Free-plan constraints to monitor

Workers Free currently has request, CPU, and subrequest limits. D1 Free has storage and daily row-read/write limits; hitting daily query limits causes D1 queries to fail until the limit resets. The app must be measured against expected traffic before promising unlimited free operation.
