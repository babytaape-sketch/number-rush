# NUMBER RUSH — Cloudflare staging runbook

This is a staging-only deployment procedure. Render remains production until the
staging acceptance checklist is complete and a separately approved cutover is
scheduled.

## Prerequisites

- Wrangler authenticated to the intended Cloudflare account (npx wrangler login).
- Access to the number-rush-staging Worker and number-rush-db D1 database.
- The existing production Telegram bot token may be supplied as the GitHub Actions secret `TELEGRAM_BOT_TOKEN` for staging Mini App signature checks. A separate test bot is not required. Never commit or paste the token into chat.
- A staging webhook secret is required only for webhook tests; no webhook is set by the staging deploy workflow.
- Confirm the current Render bot process is not polling before changing the
  Telegram webhook. Telegram long polling and webhooks must not be active at
  the same time for one bot.

## Build and local verification

~~~bash
npm install --global wrangler
uv sync --dev
uv run python -m compileall -q cloudflare
uv run python -m unittest discover -s tests -v
uv run pywrangler d1 migrations apply number-rush-db --local
uv run pywrangler dev
~~~

In a second terminal, check http://127.0.0.1:8787/health. Expected:
"ready": true, "database": "connected" and the required D1 tables.

## Automated remote staging deployment

For the manual GitHub Actions deploy workflow, add these repository Actions
secrets under Settings → Secrets and variables → Actions:
- `CLOUDFLARE_API_TOKEN` — token with permission to edit Workers Scripts and D1.
- `CLOUDFLARE_ACCOUNT_ID` — Cloudflare account ID for the staging project.

Optionally add `TELEGRAM_BOT_TOKEN` — the existing `@Number_Rush_Bot` token. The deploy workflow derives the Telegram WebApp HMAC key in the GitHub runner and stores only that derived key as staging Worker secret `TELEGRAM_WEBAPP_SECRET` (the raw bot token is not sent to Cloudflare), then runs a remote authenticated smoke test with synthetic initData signed using that token. This verifies the HMAC configuration without changing the production bot webhook or sending real Telegram updates. The smoke test creates one synthetic user in staging D1 and only reads the remaining API endpoints.

After adding the Cloudflare secrets (and optionally `TELEGRAM_BOT_TOKEN`), request a staging deployment. To deploy after adding or changing secrets, create an explicit `[deploy-staging]` commit on `cloudflare-integration`
(or via workflow_dispatch when available). This prevents ordinary code pushes
from automatically deploying. The workflow
applies migrations only to the D1 database configured in wrangler.jsonc and
deploys only the Worker named `number-rush-staging`. It never calls Telegram `setWebhook`, never stops Render polling, and never changes the production bot webhook. Without `TELEGRAM_BOT_TOKEN`, deployment still succeeds but the authenticated remote smoke test is skipped.

## Remote staging deployment

1. Confirm the selected Cloudflare account and Worker name in wrangler.jsonc.
2. Apply D1 migrations to the staging database only:

   ~~~bash
   uv run pywrangler d1 migrations apply number-rush-db --remote
   ~~~

3. Configure secrets interactively (do not put secret values in source control):

   ~~~bash
   npx wrangler secret put BOT_TOKEN
   npx wrangler secret put TELEGRAM_WEBHOOK_SECRET
   ~~~

4. Deploy the staging Worker:

   ~~~bash
   uv run pywrangler deploy
   ~~~

5. Verify the staging /health endpoint reports ready: true, then test the
   frontend, Telegram initData authorization, spins, inventory, marketplace,
   auction settlement, notifications and payment flows with test accounts.

## Existing Render SQLite data export

Only export data after the current production database has been safely obtained.
Do not redeploy or restart a free Render service to add an export endpoint: its
local filesystem is ephemeral and may be cleared on restart or spin-down.

With a private copy of the SQLite file available locally, run:

~~~bash
python scripts/export_sqlite_to_d1.py /path/to/number_rush.db \
  --output number_rush_d1_import.sql
~~~

The exporter checks source tables and columns against the current D1 migrations,
then writes one INSERT statement per row. Review the printed row counts and
reconcile them against the source before importing. The SQL file contains player
data; keep it private and never commit it.

After applying migrations to the intended **staging** D1 database, import with:

~~~bash
npx wrangler d1 execute number-rush-db --remote --file=number_rush_d1_import.sql
~~~

This command targets the database configured in wrangler.jsonc. Do not run it
against production until a separate cutover plan and backup are approved.

## Telegram webhook — do not switch production prematurely

Only after an approved cutover, and after confirming the Render process has
stopped polling, set the Telegram webhook to:

https://number-rush-staging.babytaape.workers.dev/telegram/webhook

Use Telegram's setWebhook method with the same TELEGRAM_WEBHOOK_SECRET
configured on the Worker as secret_token. Verify getWebhookInfo afterwards.
Do not perform this step while the Render bot is polling.

## Latest staging hardening

- Auction settlement uses a unique per-listing claim token so overlapping scheduled
  runs cannot replay seller payouts, bid refunds, XP, or notifications.
- Spin consumption, reward counters, plate creation, and task progress are committed
  in one D1 batch; collection capacity is rechecked in the consuming statement.
- Quick-sell deletion, credit, transaction history, and task progress are atomic.
- Failed Telegram Stars payment processing returns a retryable HTTP 500; charge IDs
  keep webhook retries idempotent.
- CI runs an authenticated local API smoke test using synthetic Telegram initData
  and a dummy bot token. It covers profile, read APIs, spin, collection, listing,
  cancellation, quick-sell, cooldown, and webhook-secret rejection. It does not
  contact Telegram or use production credentials.

## Acceptance checklist before production cutover

- [ ] D1 remote migrations applied and schema verified, including the unique per-listing auction settlement claim (`0003_auction_settlement_claims.sql`).
- [ ] Existing users, balances, plates, listings and transaction history
      reconciled against the production database with a safe migration plan.
- [ ] Staging Telegram initData HMAC verified with the existing bot token; separately confirm an actual Telegram Mini App launch before cutover.
- [ ] Spin, shop, Stars invoice, pre-checkout, successful payment and refund
      behavior tested end-to-end.
- [ ] Fixed listings, bids, auto-bids, refunds and scheduled auction settlement
      tested for concurrency and idempotency.
- [ ] Notification delivery and retry behavior tested.
- [ ] Frontend assets and every client API route smoke-tested.
- [ ] Monitoring, rollback and a cutover window agreed.
- [ ] Explicit approval received before changing the production bot/webhook.

**Important:** D1 currently has a schema and test data only in the local CI
environment. The production Render SQLite database has not been copied into D1.
Do not point real users or payments at this staging database.
