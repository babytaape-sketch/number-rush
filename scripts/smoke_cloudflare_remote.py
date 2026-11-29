#!/usr/bin/env python3
"""Read-only authenticated smoke test against the deployed staging Worker.

Uses the existing bot token only to sign synthetic initData. It never calls
Telegram's Bot API, changes the webhook, or touches production data. The sole
write is creation of a clearly synthetic user row in the staging D1 database.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode
from urllib.request import Request, urlopen

BASE = os.environ.get("BASE_URL", "https://number-rush-staging.babytaape.workers.dev").rstrip("/")
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
# Within Telegram's documented 52-bit user-id range; reserved synthetic staging identity.
USER_ID = 4_500_000_000_000_000


def make_init_data(user_id: int = USER_ID) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "AAE-number-rush-staging-auth-smoke",
        "user": json.dumps(
            {"id": user_id, "first_name": "Staging", "username": "number_rush_staging_smoke"},
            separators=(",", ":"),
        ),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def call(path: str, init_data: str | None = None, expected: int = 200):
    headers = {"Accept": "application/json"}
    if init_data is not None:
        headers["Authorization"] = "tma " + init_data
    request = Request(BASE + path, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=20) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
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
    tampered = urlencode(tampered_values)
    call("/api/me", init_data=tampered, expected=401)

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

    print("Remote staging auth smoke passed: existing bot token HMAC, invalid-signature rejection, profile, and all Mini App read APIs.")


if __name__ == "__main__":
    main()
