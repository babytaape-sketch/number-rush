# Render SQLite backup and Cloudflare D1 rehearsal

This procedure is non-destructive. Do not change the Render service, Telegram
webhook, production bot token, or production database while performing it.

## 1. Create a consistent production backup

Open Render Dashboard → **number-rush** → **Shell** on the running instance.
From the repository root, run:

```bash
python scripts/backup_sqlite_readonly.py --output /tmp/number-rush-production-backup.sqlite3
```

The script uses SQLite's online backup API (including committed WAL contents),
opens the source read-only, runs `PRAGMA integrity_check`, and prints metadata
only: file size, SHA-256, table row counts, and integrity status. It refuses to
overwrite an existing backup. The file contains private player IDs, balances,
inventory, and payment records. Do not commit it to Git or upload it publicly.

If the command reports that the DB file is missing, inspect the service's
`DATABASE_PATH` setting and pass that exact path with `--database`. Do not
create an empty database as a substitute.

## 2. Transfer and verify the backup privately

Transfer the file only through an approved private, access-controlled channel.
Keep the SHA-256 and metadata output. Do not use a public paste service or
repository commit, and do not paste the database contents into chat.

## 3. Export into a D1 import script

After placing the backup at a private local path:

```bash
python scripts/export_sqlite_to_d1.py /private/path/number-rush-production-backup.sqlite3 \
  --output /private/path/number-rush-d1-import.sql
```

The exporter fails closed if the source contains an unknown table or column,
or if a required D1 column is missing. Review row counts before importing.

## 4. Rehearse only against an empty staging database

Never import production rows into the existing staging D1 database. Create a
separate empty rehearsal D1 database, apply all migrations, and import there.
Compare per-table row counts, balances, collection ownership, listings, active
auction reservations, transaction history, and payment charge IDs. Do not
issue real Stars payments or refunds during this test.

## 5. Production cutover remains a separate approval

The staging rehearsal does not authorize changes to the production bot
webhook, menu button, Render environment, or production URL. Obtain explicit
approval after the backup and parity report are reviewed.
