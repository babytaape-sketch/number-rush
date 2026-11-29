#!/usr/bin/env python3
"""Authenticated smoke test against an isolated Cloudflare Worker.

Uses the configured bot token only to sign synthetic initData. It never calls
Telegram's Bot API or changes the webhook. The sole write is creation of a
clearly synthetic user row; the calling workflow deletes that row afterwards.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import time
from urllib.parse import parse_qsl, urlencode

BASE = os.environ.get("BASE_URL", "https://number-rush-staging.babytaape.workers.dev").rstrip("/")
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
# Telegram user IDs are within the documented 52-bit range. Use a distinct
# reserved synthetic identity per environment, and always clean it up.
USER_ID = int(os.environ.get("SMOKE_USER_ID", "4500000000000000"))


def make_init_data(user_id: int = USER_ID) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "AAE-number-rush-auth-smoke",
        "user": json.dumps(
            {"id": user_id, "first_name": "Smoke", "username": "number_rush_smoke"},
            separators=(",", ":"),
        ),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def call(path: str, init_data: str | None = None, expected: int = 200):
    # Use system curl: Cloudflare may block Python urllib TLS fingerprints.
    config = [f'url = "{BASE + path}"', 'header = "Accept: application/json"', 'max-time = 20']
    if init_data is not None:
        config.append(f'header = "Authorization: tma {init_data}"')
    result = subprocess.run(
        ["curl", "--silent", "--show-error", "--config", "-", "--output", "-", "--write-out", "\n%{http_code}"],
        input="\n".join(config) + "\n",
        capture_output=True,
        text=True,
        check=True,
    )
    body, status_text = result.stdout.rsplit("\n", 1)
    status, raw = int(status_text), body.encode("utf-8")
    if status != expected:
        raise AssertionError(
            f"GET {path}: expected HTTP {expected}, got {status}: "
            + raw.decode("utf-8", errors="replace")[:400]
        )
    if not raw:
        return None
    return json.loads(raw)


def main():
    init_data = make_init_data()
    call("/api/me", expected=401)
    tampered_values = dict(parse_qsl(init_data, keep_blank_values=True))
    old_hash = tampered_values["hash"]
    tampered_values["hash"] = ("0" if old_hash[0] != "0" else "1") + old_hash[1:]
    call("/api/me", init_data=urlencode(tampered_values), expected=401)

    profile = call("/api/me", init_data=init_data)
    assert str(profile["id"]) == str(USER_ID), profile

    for path in (
        "/api/collection",
        "/api/market",
        "/api/leaderboard",
        "/api/daily-streak",
        "/api/daily-tasks",
        "/api/achievements",
        "/api/shop",
        "/api/region-choice/options",
        f"/api/player/{USER_ID}",
    ):
        call(path, init_data=init_data)

    print("Remote auth smoke passed: HMAC validation, invalid-signature rejection, profile, and Mini App read APIs.")


if __name__ == "__main__":
    main()
