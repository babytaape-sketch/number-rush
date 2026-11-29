# NUMBER RUSH — Cloudflare migration

This branch is an isolated migration target. It does not replace the production Render deployment and must not be connected to the production Telegram bot until the migration is verified.

## Current staging scope

- Python Workers runtime entry point: `cloudflare/worker.py`
- Health endpoint: `GET /health`
- Optional D1 binding: `DB`
- Production database and bot token are intentionally not configured here.

## Local validation

Requires Python 3.13+, uv, and the Cloudflare Wrangler tooling.

```bash
uv run pywrangler dev
```

Then request `http://localhost:8787/health`. Without a D1 binding, the endpoint reports that the database is not configured; this is expected for the initial scaffold.

## Next migration stages

1. Inventory all SQLite tables, indexes, migrations, and transaction boundaries.
2. Create a versioned D1 schema and an idempotent data export/import path.
3. Replace synchronous sqlite3 access with an explicit D1 repository layer. Do not emulate SQLite transactions with unsafe read/modify/write sequences.
4. Port Telegram long polling to a webhook endpoint and validate Telegram WebApp init-data signatures.
5. Move auction settlement and notification retries to Durable Objects/Queues or scheduled tasks with idempotency.
6. Port API routes and static assets, then run parity tests against a sanitized database snapshot.
7. Only after all checks pass, configure production secrets and plan a controlled cutover.

## Safety rules

- Never commit Telegram bot tokens, Cloudflare API tokens, production database exports, or user personal data.
- Never point this staging Worker at the production bot token.
- Keep Render live until the replacement passes API, auction, payment, notification, and persistence tests.
- Cloudflare Free plan limits apply; exceeding daily limits can cause requests/queries to fail until reset.


Staging branch trigger: 2026-11-28. This commit is only to trigger a fresh Cloudflare build from `cloudflare-migration`; it does not change production behavior.
