#!/usr/bin/env python3
"""Exercise the local Cloudflare Worker API with synthetic Telegram initData.

This uses a disposable local D1 database and a dummy bot token. It never calls
Telegram's Bot API or uses production credentials.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:8787"
BOT_TOKEN = "number-rush-local-smoke-token"
USER_ID = 987654321


def make_init_data(user_id: int = USER_ID) -> str:
    values = {
        "auth_date": str(int(time.time())),
        "query_id": "AAE-number-rush-local-smoke",
        "user": json.dumps(
            {"id": user_id, "first_name": "Local", "username": "smoke_test"},
            separators=(",", ":"),
        ),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    values["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


INIT_DATA = make_init_data()


def call(path: str, method: str = "GET", body=None, auth: bool = True,
         init_data: str | None = None, expected: int = 200):
    headers = {"Accept": "application/json"}
    if auth:
        headers["Authorization"] = "tma " + (init_data or INIT_DATA)
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    request = Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=15) as response:
            status, raw = response.status, response.read()
    except HTTPError as exc:
        status, raw = exc.code, exc.read()
    if status != expected:
        raise AssertionError(
            f"{method} {path}: expected HTTP {expected}, got {status}: "
            + raw.decode("utf-8", errors="replace")[:500]
        )
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw.decode("utf-8", errors="replace")


def market_items(payload):
    """Normalize the paginated market envelope and validate its contract."""
    assert isinstance(payload, dict), payload
    assert isinstance(payload.get("items"), list), payload
    assert isinstance(payload.get("has_more"), bool), payload
    assert payload.get("next_cursor") is None or isinstance(payload.get("next_cursor"), int), payload
    return payload["items"]


def main():
    # Health and both missing/invalid Telegram authentication must fail closed.
    health = call("/health", auth=False)
    assert health["ready"] is True, health
    call("/api/me", auth=False, expected=401)
    tampered = INIT_DATA.replace("Local", "Forged")
    call("/api/me", init_data=tampered, expected=401)
    call("/telegram/webhook", method="POST", body={}, auth=False, expected=403)

    profile = call("/api/me")
    assert str(profile["id"]) == str(USER_ID), profile
    assert profile["coins"] == 1000, profile

    # Exercise the read APIs used by the Mini App.
    for path in (
        "/api/collection", "/api/market?limit=30", "/api/leaderboard",
        "/api/daily-streak", "/api/daily-tasks", "/api/achievements",
        "/api/shop", "/api/region-choice/options",
        "/api/player/" + str(USER_ID),
    ):
        call(path)

    # Generate a plate, list it, cancel the listing, then quick-sell it.
    spin = call("/api/spin?free=true", method="POST")
    plate_id = spin["plate"]["id"]
    assert plate_id is not None, spin
    collection = call("/api/collection")
    assert len(collection) == 1, collection

    listed = call(
        "/api/market/list", method="POST",
        body={"plate_id": plate_id, "price": 100, "listing_type": "fixed"},
    )
    assert listed["ok"] is True, listed
    market_payload = call("/api/market?limit=30")
    market = market_items(market_payload)
    assert any(int(item["plate_id"]) == int(plate_id) for item in market), market_payload

    listing = next(item for item in market if int(item["plate_id"]) == int(plate_id))
    canceled = call(f"/api/market/{listing['id']}/cancel", method="POST")
    assert canceled["ok"] is True, canceled
    sold = call(f"/api/plates/{plate_id}/quick-sell", method="POST")
    assert sold["ok"] is True and sold["coins_added"] > 0, sold
    assert call("/api/collection") == []

    # Page size is clamped to the supported range; malformed cursors are rejected.
    clamped_page = call("/api/market?limit=0")
    assert isinstance(clamped_page, dict) and isinstance(clamped_page.get("items"), list), clamped_page
    call("/api/market?before_id=not-an-integer", expected=400)

    # The free-spin cooldown is enforced after the first successful spin.
    call("/api/spin?free=true", method="POST", expected=400)
    print("Local Worker API smoke passed: auth, profile, read APIs, spin, collection, paginated market, listing/cancel, quick-sell, pagination validation, cooldown, webhook guard.")


if __name__ == "__main__":
    main()
