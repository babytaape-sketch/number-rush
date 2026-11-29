"""NUMBER RUSH: Cloudflare Workers ASGI API backed by D1."""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from workers import asgi
from js import Uint8Array

app = FastAPI(title="NUMBER RUSH API", docs_url=None, redoc_url=None)

PROGRESS_HTML = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NUMBER RUSH</title><body style="font:16px system-ui;max-width:760px;margin:40px auto;padding:0 18px;background:#0b1018;color:#edf2f8"><h1>NUMBER RUSH — Cloudflare staging</h1><p>Render остаётся основной версией до полной проверки переноса.</p><p>Проверка API: <a href="/health">/health</a></p></body></html>"""

RARITY_RU = {"Common": "Обычный", "Uncommon": "Необычный", "Rare": "Редкий", "Epic": "Эпический", "Legendary": "Легендарный", "Mythic": "Легендарный"}


def db(request):
    return request.scope["env"].DB


async def current_user(request):
    authorization = request.headers.get("authorization", "")
    raw = authorization.removeprefix("tma ").strip()
    env = request.scope["env"]
    bot_token = getattr(env, "BOT_TOKEN", None)
    if not raw:
        raise HTTPException(401, "Открой игру из Telegram")
    if not bot_token:
        raise HTTPException(503, "Telegram авторизация ещё не настроена на Cloudflare")
    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        received_hash = pairs.pop("hash")
        auth_date = int(pairs.get("auth_date", "0"))
        if time.time() - auth_date > 86400 or auth_date > time.time() + 60:
            raise ValueError("expired")
        data_check = "\\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            raise ValueError("signature")
        tg_user = json.loads(pairs["user"])
        uid = str(tg_user["id"])
    except Exception:
        raise HTTPException(401, "Некорректная или устаревшая авторизация Telegram")
    username = tg_user.get("username") or tg_user.get("first_name") or "Player"
    now = int(time.time())
    database = db(request)
    await database.prepare("""INSERT OR IGNORE INTO users
        (user_id, username, coins, spins, created_at) VALUES (?, ?, 1000, 0, ?)""").bind(uid, username, now).run()
    await database.prepare("UPDATE users SET username=?, photo_url=COALESCE(?, photo_url) WHERE user_id=?").bind(username, tg_user.get("photo_url"), uid).run()
    row = await database.prepare("SELECT * FROM users WHERE user_id=?").bind(uid).first()
    if not row:
        raise HTTPException(500, "Не удалось загрузить профиль")
    return row


def level_info(xp):
    xp = max(0, int(xp or 0))
    level = 1
    while level < 100 and xp >= 50 * level * (level + 1):
        level += 1
    floor = 50 * (level - 1) * level
    ceiling = 50 * level * (level + 1)
    titles = [(1, "Новичок"), (5, "Любитель номеров"), (10, "Коллекционер"), (15, "Знаток дорог"), (20, "Эксперт"), (30, "Мастер номеров"), (40, "Ветеран"), (50, "Легенда NUMBER RUSH")]
    title = max((item for item in titles if level >= item[0]), key=lambda item: item[0])[1]
    return {"level": level, "title": title, "xp": xp, "level_xp": xp-floor, "next_level_xp": ceiling-floor if level < 100 else 0, "xp_to_next": max(0, ceiling-xp) if level < 100 else 0, "progress_percent": min(100, int((xp-floor)*100/max(1, ceiling-floor))) if level < 100 else 100}


@app.get("/health")
async def health(request: Request):
    result = {"ok": True, "ready": False, "service": "NUMBER RUSH Cloudflare staging", "runtime": "fastapi", "production": False, "database": "unavailable", "tables": []}
    try:
        rows = await db(request).prepare("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").all()
        result["database"] = "connected"
        result["tables"] = [row["name"] for row in rows.results]
        required = {"users", "plates", "listings", "market_transactions"}
        result["ready"] = required.issubset(set(result["tables"]))
        result["migration_required"] = not result["ready"]
    except Exception as exc:
        result["error"] = str(exc)[:240]
    return JSONResponse(result)


@app.get("/api/status")
async def api_status(request: Request):
    return await health(request)


@app.get("/api/me")
async def me(request: Request):
    user = await current_user(request)
    database = db(request)
    uid = user["user_id"]
    count = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
    rarest = await database.prepare("""SELECT number, rarity FROM plates WHERE owner_id=?
        ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5 WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC, id DESC LIMIT 1""").bind(uid).first()
    sales = await database.prepare("SELECT COUNT(*) AS n FROM market_transactions WHERE seller_id=?").bind(uid).first()
    purchases = await database.prepare("SELECT COUNT(*) AS n FROM market_transactions WHERE buyer_id=?").bind(uid).first()
    now = int(time.time())
    last_free = int(user.get("last_free_spin_at") or 0)
    return {
        "id": uid, "username": user["username"], "coins": user["coins"], "spins": user["spins"],
        "total_spins": user.get("total_spins", 0), "collection_count": count["n"],
        "collection_limit": int(user.get("inventory_slots") or 10), "created_at": user["created_at"],
        "rarest_plate": dict(rarest) if rarest else None, "purchases_count": purchases["n"], "sales_count": sales["n"],
        **level_info(user.get("xp", 0)), "free_spin_available": now-last_free >= 86400,
        "free_spin_seconds": max(0, 86400-(now-last_free)),
        "bonus_spin_progress": int(user.get("bonus_spin_progress") or 0),
        "bonus_spins_pending": int(user.get("bonus_spins_pending") or 0),
        "legendary_spins_pending": int(user.get("legendary_spins_pending") or 0),
        "next_region_code": user.get("next_region_code"),
        "rescue_fund_seconds": max(0, 180-(now-int(user.get("rescue_fund_last_claim_at") or 0)))
    }


@app.get("/api/collection")
async def collection(request: Request):
    user = await current_user(request)
    rows = await db(request).prepare("""SELECT p.id, p.number, p.rarity, p.created_at,
        EXISTS(SELECT 1 FROM listings l WHERE l.plate_id=p.id) AS is_listed,
        (SELECT l.id FROM listings l WHERE l.plate_id=p.id LIMIT 1) AS listing_id,
        (SELECT l.listing_type FROM listings l WHERE l.plate_id=p.id LIMIT 1) AS listing_type,
        (SELECT COUNT(*) FROM auction_bid_history h WHERE h.listing_id=(SELECT l.id FROM listings l WHERE l.plate_id=p.id LIMIT 1)) AS listing_bid_count
        FROM plates p WHERE p.owner_id=? ORDER BY p.id DESC""").bind(user["user_id"]).all()
    result = []
    for row in rows.results:
        item = dict(row)
        item["rarity_ru"] = RARITY_RU.get(item["rarity"], item["rarity"])
        item["tags"] = []
        item["analysis"] = None
        item["market_value"] = 0
        item["quick_sell_price"] = 0
        result.append(item)
    return result


@app.get("/api/leaderboard")
async def leaderboard(request: Request):
    user = await current_user(request)
    rows = await db(request).prepare("""SELECT user_id, username, photo_url, coins, total_spins, COALESCE(xp,0) AS xp
        FROM users ORDER BY coins DESC, total_spins DESC, username COLLATE NOCASE ASC""").all()
    players = [dict(row) for row in rows.results]
    def ranking(field, limit=10):
        ordered = sorted(players, key=lambda x: (-int(x.get(field) or 0), str(x["username"]).lower()))
        values = [{"rank": i+1, "user_id": p["user_id"], "username": p["username"], "avatar_url": p.get("photo_url"), "value": int(p.get(field) or 0), **({"title": level_info(p.get("xp"))["title"]} if field == "xp" else {}), "is_me": p["user_id"] == user["user_id"]} for i,p in enumerate(ordered)]
        return {"top": values[:limit], "my_rank": next((x for x in values if x["is_me"]), None)}
    return {"money": ranking("coins"), "spins": ranking("total_spins"), "xp": ranking("xp"), "best_plate": {"top": [], "my_rank": None}, "total_players": len(players)}


@app.get("/progress")
async def progress():
    return HTMLResponse(PROGRESS_HTML)


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
async def frontend(path: str, request: Request):
    env = request.scope["env"]
    asset_path = path or "index.html"
    # The frontend references /static/*.css and /static/*.js, while the
    # Cloudflare assets directory (./web) publishes those files at its root.
    if asset_path.startswith("static/"):
        asset_path = asset_path[len("static/"):]
    upstream = await env.ASSETS.fetch(f"https://assets.local/{asset_path}")

    # Convert the Fetch API response explicitly for Starlette. A JS Headers
    # object is not a Python mapping, and Response.bytes() is not portable
    # across Workers runtimes.
    body = bytes(Uint8Array.new(await upstream.arrayBuffer()).to_py())
    headers = {}
    for name in ("content-type", "cache-control", "etag", "last-modified"):
        value = upstream.headers.get(name)
        if value:
            headers[name] = value
    return Response(content=body, status_code=upstream.status, headers=headers)


Default = asgi.entrypoint(app)
