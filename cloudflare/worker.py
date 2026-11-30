"""NUMBER RUSH: Cloudflare Workers ASGI API backed by D1."""
# Production source of truth is main; temporary 1 RUB pricing remains staging-only.
# Staging rollout marker: keep production isolated until staging verification passes.
import hashlib
import hmac
import json
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from workers import asgi, handler
from js import fetch, Object
from pyodide.ffi import to_js
from plate_knowledge import analyze_standard_plate, market_plate_tags
from telegram_auth import validate_telegram_init_data
from payment_logic import validate_star_payment  # shared pre-checkout and charge validation
from leaderboard import LEADERBOARD_QUERY, build_rankings, build_best_plate_ranking

app = FastAPI(title="NUMBER RUSH API", docs_url=None, redoc_url=None)

PROGRESS_HTML = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NUMBER RUSH</title><body style="font:16px system-ui;max-width:760px;margin:40px auto;padding:0 18px;background:#0b1018;color:#edf2f8"><h1>NUMBER RUSH — Cloudflare Worker</h1><p>Игровой сервер NUMBER RUSH.</p><p>Проверка API: <a href="/health">/health</a></p></body></html>"""

RARITY_RU = {"Common": "Обычный", "Uncommon": "Необычный", "Rare": "Редкий", "Epic": "Эпический", "Legendary": "Легендарный", "Mythic": "Легендарный"}


def db(request):
    return request.scope["env"].DB


def web_app_url(env):
    return str(getattr(env, "WEB_APP_URL", "https://number-rush-staging.babytaape.workers.dev")).rstrip("/")


async def current_user(request):
    authorization = request.headers.get("authorization", "")
    raw = authorization.removeprefix("tma ").strip()
    env = request.scope["env"]
    bot_token = getattr(env, "BOT_TOKEN", None)
    webapp_secret = getattr(env, "TELEGRAM_WEBAPP_SECRET", None)
    if not raw:
        raise HTTPException(401, "Открой игру из Telegram")
    if not bot_token and not webapp_secret:
        raise HTTPException(503, "Telegram авторизация ещё не настроена на Cloudflare")
    try:
        tg_user = validate_telegram_init_data(raw, bot_token, secret_key_hex=webapp_secret)
        uid = str(tg_user["id"])
    except Exception:
        raise HTTPException(401, "Некорректная или устаревшая авторизация Telegram")
    username = tg_user.get("username") or tg_user.get("first_name") or "Player"
    now = int(time.time())
    database = db(request)
    row = await database.prepare("SELECT * FROM users WHERE user_id=?").bind(uid).first()
    if not row:
        await database.prepare("""INSERT OR IGNORE INTO users
            (user_id, username, coins, spins, created_at) VALUES (?, ?, 1000, 0, ?)""").bind(uid, username, now).run()
        row = await database.prepare("SELECT * FROM users WHERE user_id=?").bind(uid).first()
    elif row.get("username") != username or (tg_user.get("photo_url") and row.get("photo_url") != tg_user.get("photo_url")):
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


async def telegram_api(env, method, payload, token=None):
    token = token or getattr(env, "BOT_TOKEN", None)
    if not token:
        return None
    options = to_js({
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload, ensure_ascii=False)
    }, dict_converter=Object.fromEntries)
    response = await fetch(f"https://api.telegram.org/bot{token}/{method}", options)
    raw = await response.text()
    try:
        data = json.loads(raw)
    except Exception:
        data = {"ok": False, "description": "Telegram вернул некорректный JSON"}
    if not response.ok or not data.get("ok"):
        print(f"Telegram {method} failed: HTTP {response.status}, {data.get('description', 'unknown error')}")
        return None
    return data


async def deliver_market_notifications(env):
    token = getattr(env, "BOT_TOKEN", None)
    if not token:
        return
    database = env.DB
    now = int(time.time())
    pending = await database.prepare("""SELECT n.id,n.user_id,n.message,u.telegram_chat_id
        FROM market_notifications n JOIN users u ON u.user_id=n.user_id
        WHERE n.delivered_at IS NULL AND u.telegram_chat_id IS NOT NULL
          AND (n.claimed_at IS NULL OR n.claimed_at<?)
        ORDER BY n.id LIMIT 25""").bind(now-300).all()
    for item in pending.results:
        claim = await database.prepare("""UPDATE market_notifications SET claimed_at=?
            WHERE id=? AND delivered_at IS NULL
              AND (claimed_at IS NULL OR claimed_at<?)""").bind(now,item["id"],now-300).run()
        if int((claim.meta or {}).get("changes",0)) != 1:
            continue
        result = None
        try:
            result = await telegram_api(env,"sendMessage",{
                "chat_id":item["telegram_chat_id"],
                "text":item["message"],
                "reply_markup":{"inline_keyboard":[[{
                    "text":"🎮 Открыть NUMBER RUSH",
                    "web_app":{"url":web_app_url(env)}
                }]]}
            })
        except Exception as exc:
            print(f"Market notification error for queue item {item['id']}: {exc}")
        if result:
            await database.prepare("""UPDATE market_notifications
                SET delivered_at=?,claimed_at=NULL WHERE id=? AND claimed_at=? AND delivered_at IS NULL""").bind(
                    now,item["id"],now).run()
        else:
            await database.prepare("""UPDATE market_notifications SET claimed_at=NULL
                WHERE id=? AND claimed_at=? AND delivered_at IS NULL""").bind(item["id"],now).run()


@app.get("/health")
async def health(request: Request):
    is_production = str(getattr(request.scope["env"], "APP_ENV", "staging")).lower() == "production"
    service_name = "NUMBER RUSH Cloudflare production" if is_production else "NUMBER RUSH Cloudflare staging"
    result = {"ok": True, "ready": False, "service": service_name, "runtime": "fastapi", "production": is_production, "database": "unavailable", "tables": []}
    try:
        rows = await db(request).prepare("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").all()
        result["database"] = "connected"
        result["tables"] = [row["name"] for row in rows.results]
        required = {
            "users", "plates", "listings", "market_transactions",
            "auction_bids", "auction_bid_history", "star_payments",
            "daily_task_progress", "market_notifications",
            "app_migrations", "user_achievements", "auction_settlements", "support_messages", "support_tickets",
        }
        tables = set(result["tables"])
        missing = sorted(required - tables)
        notification_columns = []
        if "market_notifications" in tables:
            columns = await db(request).prepare(
                "PRAGMA table_info(market_notifications)"
            ).all()
            notification_columns = [row["name"] for row in columns.results]
        if "claimed_at" not in notification_columns:
            missing.append("market_notifications.claimed_at")
        result["missing_schema"] = missing
        result["ready"] = not missing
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
    stats = await database.prepare("""SELECT
        (SELECT COUNT(*) FROM plates WHERE owner_id=u.user_id) AS collection_count,
        (SELECT json_object('number',number,'rarity',rarity) FROM plates WHERE owner_id=u.user_id
            ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5 WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC, id DESC LIMIT 1) AS rarest_plate_json,
        (SELECT COUNT(*) FROM market_transactions WHERE seller_id=u.user_id) AS sales_count,
        (SELECT COUNT(*) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_count
        FROM users u WHERE u.user_id=?""").bind(uid).first()
    if not stats:
        raise HTTPException(404, "Игрок не найден")
    rarest = json.loads(stats["rarest_plate_json"]) if stats.get("rarest_plate_json") else None
    now = int(time.time())
    last_free = int(user.get("last_free_spin_at") or 0)
    return {
        "id": uid, "username": user["username"], "coins": user["coins"], "spins": user["spins"],
        "total_spins": user.get("total_spins", 0), "collection_count": int(stats["collection_count"] or 0),
        "collection_limit": int(user.get("inventory_slots") or 10), "created_at": user["created_at"],
        "rarest_plate": rarest, "purchases_count": int(stats["purchases_count"] or 0), "sales_count": int(stats["sales_count"] or 0),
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
        item["tags"] = market_plate_tags(item["number"])
        item["analysis"] = analyze_standard_plate(item["number"], item["rarity"])
        item["market_value"] = int(plate_value(item["number"], item["rarity"]))
        item["quick_sell_price"] = max(5, int(item["market_value"] * 0.70))
        result.append(item)
    return result



@app.post("/api/plates/{plate_id}/quick-sell")
async def quick_sell_plate(plate_id: int, request: Request):
    user = await current_user(request)
    database = db(request)
    uid = user["user_id"]
    plate = await database.prepare("SELECT id, number, rarity FROM plates WHERE id=? AND owner_id=?").bind(plate_id, uid).first()
    if not plate:
        raise HTTPException(404, "Номер не найден в коллекции")
    listing = await database.prepare("SELECT 1 AS found FROM listings WHERE plate_id=? LIMIT 1").bind(plate_id).first()
    if listing:
        raise HTTPException(409, "Сначала снимите номер с рынка")
    price = max(5, int(plate_value(plate["number"], plate["rarity"]) * 0.70))
    now = int(time.time())
    # Keep deletion, credit, history and task progress in one atomic D1 batch.
    results = await database.batch([
        database.prepare("""DELETE FROM plates WHERE id=? AND owner_id=?
            AND NOT EXISTS (SELECT 1 FROM listings WHERE plate_id=?)""").bind(plate_id, uid, plate_id),
        database.prepare("""UPDATE users SET coins=coins+?,xp=COALESCE(xp,0)+15
            WHERE user_id=? AND changes()=1""").bind(price, uid),
        database.prepare("""INSERT INTO market_transactions(plate_id,buyer_id,seller_id,price,created_at)
            SELECT ?,'INSTANT_SALE',?,?,? WHERE changes()=1""").bind(plate_id, uid, price, now),
        database.prepare("""INSERT INTO daily_task_progress(user_id,task_date,task_key,progress,claimed)
            SELECT ?,?,'sell_1',1,0 WHERE changes()=1
            ON CONFLICT(user_id,task_date,task_key)
            DO UPDATE SET progress=MIN(1,progress+1) WHERE claimed=0""").bind(uid, daily_task_date(now)),
    ])
    if int((results[0].meta or {}).get("changes", 0)) != 1:
        raise HTTPException(409, "Номер уже изменился или выставлен на рынок")
    updated = await database.prepare("SELECT coins FROM users WHERE user_id=?").bind(uid).first()
    return {"ok": True, "success": True, "coins_added": price, "coins": int(updated["coins"])}


MARKET_AUCTION_WAIT_SECONDS = 24 * 60 * 60
MARKET_AUCTION_SECONDS = 10 * 60
MARKET_AUCTION_EXTENSION_SECONDS = 60
MARKET_AUCTION_MIN_STEP_RATE = 0.05

def auction_min_step(price):
    return max(1, int(price * MARKET_AUCTION_MIN_STEP_RATE + 0.999999))


def auction_current_price(current_price_floor, bids):
    active = sorted(
        [dict(row) for row in bids if int(row["is_active"])],
        key=lambda item: (-int(item["max_bid"]), int(item["created_at"]), int(item["id"]))
    )
    if not active:
        return int(current_price_floor), None
    leader = active[0]
    if not bool(leader["auto_bid"]):
        return max(int(current_price_floor), int(leader["max_bid"])), leader
    if len(active) == 1:
        return int(current_price_floor), leader
    runner_up = active[1]
    needed = int(runner_up["max_bid"]) + auction_min_step(int(runner_up["max_bid"]))
    return min(int(leader["max_bid"]), max(int(current_price_floor), needed)), leader


async def settle_due_auctions(request: Request, now: int | None = None):
    now = int(now or time.time())
    database = db(request)
    due = await database.prepare("""SELECT * FROM listings WHERE listing_type='auction'
        AND ((auction_started_at IS NULL AND COALESCE(auction_expires_at,created_at+?)<=?)
          OR (auction_started_at IS NOT NULL AND COALESCE(auction_ends_at,0)<=?))""").bind(
              MARKET_AUCTION_WAIT_SECONDS, now, now).all()
    for listing in due.results:
        bids_result = await database.prepare("""SELECT * FROM auction_bids
            WHERE listing_id=? AND is_active=1 ORDER BY max_bid DESC,created_at ASC,id ASC""").bind(listing["id"]).all()
        bids = [dict(b) for b in bids_result.results]
        if not bids:
            await database.prepare("""DELETE FROM listings WHERE id=? AND listing_type='auction'
                AND auction_started_at IS NULL AND COALESCE(auction_expires_at,created_at+?)<=?""").bind(
                    listing["id"], MARKET_AUCTION_WAIT_SECONDS, now).run()
            continue
        final_price, winner = auction_current_price(int(listing["price"]), bids)
        if not winner:
            continue
        plate = await database.prepare("SELECT number FROM plates WHERE id=? AND owner_id=?").bind(
            listing["plate_id"], listing["seller_id"]).first()
        if not plate:
            continue
        seller_payout = int(final_price * 0.95)
        task_date = daily_task_date(now)
        # Each invocation gets a distinct token. The durable per-listing marker
        # prevents a second scheduled invocation (which may have fetched the same
        # due auction before the first batch committed) from replaying payouts.
        settlement_token = hashlib.sha256(
            f"{listing['id']}:{now}:{time.time_ns()}:{id(request)}".encode()
        ).hexdigest()
        statements = [
            # Transfer ownership first, but only while this exact due auction and
            # the seller's ownership are both still present.
            database.prepare("""UPDATE plates SET owner_id=? WHERE id=? AND owner_id=?
                AND EXISTS(SELECT 1 FROM listings WHERE id=? AND listing_type='auction'
                    AND auction_started_at IS NOT NULL AND auction_ends_at<=?)""").bind(
                        winner["bidder_id"], listing["plate_id"], listing["seller_id"], listing["id"], now),
            database.prepare("""INSERT INTO market_transactions(plate_id,buyer_id,seller_id,price,created_at)
                SELECT ?,?,?,?,? WHERE changes()=1""").bind(
                    listing["plate_id"], winner["bidder_id"], listing["seller_id"], final_price, now),
            database.prepare("""INSERT INTO auction_settlements(listing_id,settlement_token,settled_at)
                SELECT ?,?,? WHERE changes()=1
                ON CONFLICT(listing_id) DO NOTHING""").bind(
                    listing["id"], settlement_token, now),
        ]
        # Only the invocation that inserted this listing's unique settlement marker
        # may perform financial and notification side effects.
        marker = """EXISTS(SELECT 1 FROM auction_settlements
            WHERE listing_id=? AND settlement_token=?)"""
        marker_args = (listing["id"], settlement_token)
        for bid in bids:
            refund = int(bid["max_bid"]) if int(bid.get("reserved") or 0) else 0
            if str(bid["bidder_id"]) == str(winner["bidder_id"]) and refund:
                refund = max(0, refund-final_price)
            if refund:
                statements.append(database.prepare(f"""UPDATE users SET coins=coins+?
                    WHERE user_id=? AND {marker}""").bind(refund, bid["bidder_id"], *marker_args))
        statements.extend([
            database.prepare(f"""UPDATE users SET coins=coins+?,xp=COALESCE(xp,0)+15
                WHERE user_id=? AND {marker}""").bind(seller_payout, listing["seller_id"], *marker_args),
            database.prepare(f"""UPDATE users SET xp=COALESCE(xp,0)+5
                WHERE user_id=? AND {marker}""").bind(winner["bidder_id"], *marker_args),
            database.prepare(f"""UPDATE auction_bids SET is_active=0,reserved=0
                WHERE listing_id=? AND {marker}""").bind(listing["id"], *marker_args),
            database.prepare(f"""INSERT INTO market_notifications(user_id,message,created_at)
                SELECT ?,?,? WHERE {marker}""").bind(
                    winner["bidder_id"], f"🏆 Вы выиграли аукцион NUMBER RUSH! Номер: {plate['number']}. Итоговая цена: {final_price:,} ₽. Номер уже находится в вашей коллекции.".replace(",", " "), now, *marker_args),
            database.prepare(f"""INSERT INTO market_notifications(user_id,message,created_at)
                SELECT ?,?,? WHERE {marker}""").bind(
                    listing["seller_id"], f"💰 Ваш номер {plate['number']} продан на аукционе за {final_price:,} ₽. На баланс начислено: {seller_payout:,} ₽ (комиссия рынка 5%).".replace(",", " "), now, *marker_args),
            database.prepare(f"""INSERT INTO daily_task_progress(user_id,task_date,task_key,progress,claimed)
                SELECT ?,?,'sell_1',1,0 WHERE {marker}
                ON CONFLICT(user_id,task_date,task_key) DO UPDATE SET progress=MIN(1,progress+1)
                WHERE claimed=0""").bind(listing["seller_id"], task_date, *marker_args),
            database.prepare("""DELETE FROM listings WHERE id=? AND EXISTS(
                SELECT 1 FROM auction_settlements WHERE listing_id=? AND settlement_token=?)""").bind(
                    listing["id"], listing["id"], settlement_token),
        ])
        await database.batch(statements)


@app.get("/api/market")
async def market(request: Request):
    user = await current_user(request)
    await settle_due_auctions(request)
    try:
        page_size = min(50, max(1, int(request.query_params.get("limit", "30"))))
        before_id = int(request.query_params["before_id"]) if request.query_params.get("before_id") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректные параметры страницы рынка.")
    # Cursor pagination bounds the response and D1 work to a small newest-first
    # window. The cursor is the last listing ID from the previous page.
    query = """SELECT l.*, p.number, p.rarity,
        (SELECT json_group_array(json_object(
            'id', b.id, 'listing_id', b.listing_id, 'bidder_id', b.bidder_id,
            'max_bid', b.max_bid, 'created_at', b.created_at,
            'is_active', b.is_active, 'auto_bid', b.auto_bid, 'reserved', b.reserved
        )) FROM (
            SELECT * FROM auction_bids
            WHERE listing_id=l.id AND is_active=1
            ORDER BY max_bid DESC, created_at ASC, id ASC
        ) b) AS active_bids_json,
        (SELECT json_group_array(json_object(
            'amount', h.amount, 'is_auto', h.is_auto, 'created_at', h.created_at
        )) FROM (
            SELECT amount, is_auto, created_at FROM auction_bid_history
            WHERE listing_id=l.id ORDER BY id DESC LIMIT 5
        ) h) AS bid_history_json,
        (SELECT COUNT(*) FROM auction_bid_history h WHERE h.listing_id=l.id) AS bid_count
        FROM listings l JOIN plates p ON p.id=l.plate_id
        WHERE (? IS NULL OR l.id < ?)
        ORDER BY l.id DESC LIMIT ?"""
    rows = await db(request).prepare(query).bind(before_id, before_id, page_size + 1).all()
    has_more = len(rows.results) > page_size
    result = []
    for row in rows.results:
        item = dict(row)
        item["listing_id"] = item["id"]
        item["is_mine"] = item["seller_id"] == user["user_id"]
        item["rarity_ru"] = RARITY_RU.get(item["rarity"], item["rarity"])
        item["market_value"] = int(plate_value(item["number"], item["rarity"]))
        item["tags"] = market_plate_tags(item["number"])
        item["analysis"] = analyze_standard_plate(item["number"], item["rarity"])
        is_auction = item["listing_type"] == "auction"
        active = json.loads(item.pop("active_bids_json") or "[]") if is_auction else []
        history = json.loads(item.pop("bid_history_json") or "[]") if is_auction else []
        item["bid_count"] = int(item["bid_count"] or 0) if is_auction else 0
        current_price, leader = auction_current_price(int(item["price"]), active) if is_auction else (int(item["price"]), None)
        my_bid = next((b for b in active if b["bidder_id"] == user["user_id"]), None)
        item["bid_history"] = [{"amount": int(b["amount"]), "is_auto": bool(b["is_auto"]), "created_at": int(b["created_at"])} for b in history]
        item["current_price"] = current_price
        item["price"] = current_price
        item["starting_price"] = int(item.get("auction_start_price") or item["price"]) if is_auction else int(item["price"])
        item["auction_started"] = bool(item.get("auction_started_at"))
        item["auction_seconds_left"] = max(0, int(item.get("auction_ends_at") or 0)-int(time.time()) if item["auction_started"] else int(item.get("auction_expires_at") or 0)-int(time.time())) if is_auction else 0
        item["my_is_leading"] = bool(leader and leader["bidder_id"] == user["user_id"])
        item["my_max_bid"] = int(my_bid["max_bid"]) if my_bid else None
        item["my_auto_bid"] = bool(my_bid["auto_bid"]) if my_bid else False
        result.append(item)
    if has_more:
        result = result[:page_size]
    return {
        "items": result,
        "has_more": has_more,
        "next_cursor": result[-1]["listing_id"] if result else None,
    }


@app.post("/api/market/list")
async def list_plate(request: Request):
    user = await current_user(request)
    try:
        payload = await request.json()
        plate_id = int(payload.get("plate_id", 0))
        price = int(payload.get("price", 0))
        listing_type = str(payload.get("listing_type", "fixed"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректные данные объявления.")
    if price < 1 or price > 10000000:
        raise HTTPException(400, "Цена должна быть от 1 до 10 000 000 ₽.")
    if listing_type not in {"fixed", "auction"}:
        raise HTTPException(400, "Неизвестный тип объявления.")
    database = db(request)
    plate = await database.prepare("SELECT id,number,rarity FROM plates WHERE id=? AND owner_id=?").bind(plate_id, user["user_id"]).first()
    if not plate:
        raise HTTPException(404, "Номер не найден в коллекции.")
    now = int(time.time())
    if listing_type == "auction":
        estimated = int(plate_value(plate["number"], plate["rarity"]))
        minimum = max(100, int(math.ceil(estimated * 0.5 / 50) * 50))
        if price < minimum:
            raise HTTPException(400, f"Минимальная стартовая цена для этого номера — {minimum:,} ₽.".replace(",", " "))
    try:
        if listing_type == "auction":
            await database.prepare("""INSERT INTO listings
                (plate_id,seller_id,price,created_at,listing_type,auction_expires_at,auction_start_price)
                VALUES (?,?,?,?, 'auction',?,?)""").bind(plate_id,user["user_id"],price,now,now+MARKET_AUCTION_WAIT_SECONDS,price).run()
        else:
            await database.prepare("""INSERT INTO listings
                (plate_id, seller_id, price, created_at, listing_type)
                VALUES (?, ?, ?, ?, 'fixed')""").bind(plate_id, user["user_id"], price, now).run()
    except Exception as exc:
        message = str(exc).lower()
        if "unique" in message or "constraint" in message:
            raise HTTPException(409, "Этот номер уже выставлен на рынок.")
        raise
    return {"ok": True, "listing_type": listing_type}



@app.post("/api/market/{listing_id}/bid")
async def bid_on_auction(listing_id: int, request: Request):
    user = await current_user(request)
    uid = str(user["user_id"])
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(400, "Некорректная ставка.")
        max_bid = int(payload.get("max_bid", 0))
        auto_bid_value = payload.get("auto_bid", True)
        if not isinstance(auto_bid_value, bool):
            raise HTTPException(400, "Параметр автоставки должен быть логическим значением.")
        auto_bid = auto_bid_value
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Некорректная ставка.")
    if not 1 <= max_bid <= 10000000000:
        raise HTTPException(400, "Ставка должна быть от 1 до 10 000 000 000 ₽.")
    now = int(time.time())
    database = db(request)
    await settle_due_auctions(request, now)
    listing = await database.prepare("SELECT * FROM listings WHERE id=? AND listing_type='auction'").bind(listing_id).first()
    if not listing:
        raise HTTPException(404, "Аукцион не найден или уже завершён.")
    if str(listing["seller_id"]) == uid:
        raise HTTPException(400, "Нельзя делать ставки на собственный номер.")
    if listing.get("auction_ends_at") and int(listing["auction_ends_at"]) <= now:
        raise HTTPException(400, "Время аукциона истекло.")
    active_result = await database.prepare("SELECT * FROM auction_bids WHERE listing_id=? AND is_active=1").bind(listing_id).all()
    active = [dict(x) for x in active_result.results]
    existing = await database.prepare("SELECT * FROM auction_bids WHERE listing_id=? AND bidder_id=?").bind(listing_id,uid).first()
    start_price = int(listing.get("auction_start_price") or listing["price"])
    current_price, _ = auction_current_price(int(listing["price"]), active)
    minimum = (int(listing["price"]) if listing.get("auction_started_at") else start_price) if not active else current_price + auction_min_step(current_price)
    if existing and int(existing["is_active"]):
        minimum = max(minimum, int(existing["max_bid"])+1)
    if max_bid < minimum:
        raise HTTPException(400, f"Минимальная ставка — {minimum:,} ₽.".replace(",", " "))
    account = await database.prepare("SELECT coins,inventory_slots,legendary_spins_pending FROM users WHERE user_id=?").bind(uid).first()
    if not account:
        raise HTTPException(404, "Игрок не найден.")
    reservations = await database.prepare("""SELECT COUNT(*) AS n FROM auction_bids b JOIN listings l ON l.id=b.listing_id
        WHERE b.bidder_id=? AND b.is_active=1 AND b.reserved=1 AND l.listing_type='auction'""").bind(uid).first()
    old_reserved = int(existing["max_bid"]) if existing and int(existing["is_active"]) and int(existing["reserved"]) else 0
    reserved_elsewhere = int(reservations["n"])-(1 if old_reserved else 0)
    owned = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
    if int(owned["n"])+int(account.get("legendary_spins_pending") or 0)+reserved_elsewhere >= int(account.get("inventory_slots") or DEFAULT_COLLECTION_SLOTS):
        raise HTTPException(400, "Не хватает свободного места в коллекции для участия в аукционе.")
    delta=max_bid-old_reserved
    if delta>int(account.get("coins") or 0):
        raise HTTPException(400, "Недостаточно рублей для резервирования этой ставки.")
    proposed=[b for b in active if not (existing and int(b["id"])==int(existing["id"]))]
    if existing:
        proposed_id=int(existing["id"])
    else:
        mx=await database.prepare("SELECT COALESCE(MAX(id),0)+1 AS next_id FROM auction_bids").first()
        proposed_id=int(mx["next_id"])
    proposed.append({"id":proposed_id,"bidder_id":uid,"max_bid":max_bid,
        "created_at":now,"is_active":1,"auto_bid":int(auto_bid),"reserved":1})
    predicted_price,leader=auction_current_price(int(listing["price"]),proposed)
    losers=[b for b in proposed if leader and int(b["id"])!=int(leader["id"])]
    parts=[]; binds=[]
    for b in active:
        parts.append("(b.id=? AND b.max_bid=? AND b.created_at=? AND b.reserved=? AND b.auto_bid=?)")
        binds.extend([b["id"],b["max_bid"],b["created_at"],b["reserved"],b["auto_bid"]])
    snapshot=" OR ".join(parts) if parts else "0"
    guard=database.prepare(f"""UPDATE listings SET price=price WHERE id=? AND listing_type='auction' AND price=?
        AND COALESCE(auction_ends_at,0)=? AND COALESCE(auction_started_at,0)=? AND COALESCE(auction_expires_at,0)=?
        AND (SELECT COUNT(*) FROM auction_bids WHERE listing_id=? AND is_active=1)=?
        AND NOT EXISTS(SELECT 1 FROM auction_bids b WHERE b.listing_id=? AND b.is_active=1 AND NOT ({snapshot}))""").bind(
        listing_id,listing["price"],int(listing.get("auction_ends_at") or 0),int(listing.get("auction_started_at") or 0),
        int(listing.get("auction_expires_at") or 0),listing_id,len(active),listing_id,*binds)
    statements=[guard,
        database.prepare("UPDATE users SET coins=coins-? WHERE user_id=? AND coins>=? AND changes()=1").bind(delta,uid,delta),
        database.prepare("""INSERT INTO auction_bids(listing_id,bidder_id,max_bid,created_at,is_active,auto_bid,reserved)
            SELECT ?,?,?,?,?,?,1 WHERE changes()=1
            ON CONFLICT(listing_id,bidder_id) DO UPDATE SET max_bid=excluded.max_bid,created_at=excluded.created_at,
            is_active=1,auto_bid=excluded.auto_bid,reserved=1""").bind(listing_id,uid,max_bid,now,1,int(auto_bid))]
    for b in losers:
        if int(b.get("reserved") or 0):
            statements.append(database.prepare("UPDATE users SET coins=coins+? WHERE user_id=? AND changes()=1").bind(int(b["max_bid"]),b["bidder_id"]))
            statements.append(database.prepare("UPDATE auction_bids SET is_active=0,reserved=0 WHERE listing_id=? AND bidder_id=? AND is_active=1 AND changes()=1").bind(listing_id,b["bidder_id"]))
        else:
            statements.append(database.prepare("UPDATE auction_bids SET is_active=0,reserved=0 WHERE listing_id=? AND bidder_id=? AND is_active=1 AND changes()=1").bind(listing_id,b["bidder_id"]))
    left=MARKET_AUCTION_SECONDS if not listing.get("auction_started_at") else max(0,int(listing.get("auction_ends_at") or 0)-now)
    end=now+MARKET_AUCTION_SECONDS if not listing.get("auction_started_at") else (now+MARKET_AUCTION_EXTENSION_SECONDS if left<MARKET_AUCTION_EXTENSION_SECONDS else int(listing["auction_ends_at"]))
    statements.extend([
        database.prepare("UPDATE listings SET price=?,auction_started_at=COALESCE(auction_started_at,?),auction_ends_at=? WHERE id=? AND changes()=1").bind(predicted_price,now,end,listing_id),
        database.prepare("""INSERT INTO auction_bid_history(listing_id,bidder_id,amount,is_auto,created_at)
            SELECT ?,?,?,?,? WHERE changes()=1 AND EXISTS(SELECT 1 FROM listings WHERE id=? AND price=?)""").bind(listing_id,uid,predicted_price,int(auto_bid),now,listing_id,predicted_price)
    ])
    results=await database.batch(statements)
    if int((results[0].meta or {}).get("changes",0))!=1:
        raise HTTPException(409,"Аукцион уже изменился. Обнови страницу и повтори ставку.")
    if int((results[1].meta or {}).get("changes",0))!=1 or int((results[2].meta or {}).get("changes",0))!=1:
        raise HTTPException(409,"Не удалось зарезервировать или сохранить ставку. Обнови страницу.")
    seconds_left=MARKET_AUCTION_SECONDS if not listing.get("auction_started_at") else (MARKET_AUCTION_EXTENSION_SECONDS if left<MARKET_AUCTION_EXTENSION_SECONDS else left)
    return {"ok":True,"current_price":predicted_price,"minimum_next_bid":predicted_price+auction_min_step(predicted_price),
        "seconds_left":seconds_left,"auto_bid":auto_bid}


@app.post("/api/market/{listing_id}/buy")
async def buy_listing(listing_id: int, request: Request):
    user = await current_user(request)
    uid = user["user_id"]
    database = db(request)
    listing = await database.prepare("""SELECT l.id, l.plate_id, l.seller_id, l.price, l.listing_type,
        p.number, p.rarity
        FROM listings l JOIN plates p ON p.id=l.plate_id WHERE l.id=?""").bind(listing_id).first()
    if not listing:
        raise HTTPException(404, "Предложение не найдено.")
    if listing["listing_type"] != "fixed":
        raise HTTPException(400, "Этот номер продаётся через аукцион — сделай ставку.")
    if listing["seller_id"] == uid:
        raise HTTPException(400, "Нельзя купить собственное объявление.")
    price = int(listing["price"])
    seller_id = listing["seller_id"]
    plate_id = int(listing["plate_id"])
    now = int(time.time())
    payout = int(price * 0.95)
    task_date = daily_task_date(now)

    # D1 batch executes these statements as one transaction. Each step is guarded
    # by changes() from the previous statement, so a failed debit cannot pay a seller.
    statements = [
        database.prepare("""UPDATE users SET coins=coins-?, xp=COALESCE(xp,0)+5
            WHERE user_id=? AND coins>=?
            AND EXISTS (SELECT 1 FROM listings WHERE id=? AND listing_type='fixed' AND seller_id=?)
            AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                + COALESCE((SELECT legendary_spins_pending FROM users WHERE user_id=?),0)
                + (SELECT COUNT(DISTINCT listing_id) FROM auction_bids
                   WHERE bidder_id=? AND is_active=1 AND reserved=1)
                < COALESCE((SELECT inventory_slots FROM users WHERE user_id=?),?)
            """).bind(price, uid, price, listing_id, seller_id, uid, uid, uid, uid, DEFAULT_COLLECTION_SLOTS),
        database.prepare("""UPDATE users SET coins=coins+?, xp=COALESCE(xp,0)+15
            WHERE user_id=? AND changes()=1
            AND EXISTS (SELECT 1 FROM listings WHERE id=? AND listing_type='fixed')""").bind(payout, seller_id, listing_id),
        database.prepare("""UPDATE plates SET owner_id=? WHERE id=? AND owner_id=?
            AND changes()=1 AND EXISTS (SELECT 1 FROM listings WHERE id=? AND listing_type='fixed')""").bind(uid, plate_id, seller_id, listing_id),
        database.prepare("""INSERT INTO market_transactions (plate_id,buyer_id,seller_id,price,created_at)
            SELECT ?,?,?,?,? WHERE changes()=1""").bind(plate_id, uid, seller_id, price, now),
        database.prepare("""INSERT INTO daily_task_progress(user_id,task_date,task_key,progress,claimed)
            SELECT ?,?,'sell_1',1,0 WHERE changes()=1
            ON CONFLICT(user_id,task_date,task_key)
            DO UPDATE SET progress=MIN(1,progress+1) WHERE claimed=0""").bind(seller_id, task_date),
        database.prepare("""INSERT INTO market_notifications(user_id,message,created_at)
            SELECT ?, '🛍️ Вы купили номер ' || ? || ' на рынке NUMBER RUSH за ' || ? || ' ₽. Номер уже находится в вашей коллекции.', ?
            WHERE EXISTS (SELECT 1 FROM market_transactions WHERE plate_id=? AND buyer_id=? AND seller_id=? AND created_at=?)""").bind(uid, listing["number"], str(price), now, plate_id, uid, seller_id, now),
        database.prepare("""INSERT INTO market_notifications(user_id,message,created_at)
            SELECT ?, '💰 Ваш номер ' || ? || ' продан за ' || ? || ' ₽. На баланс начислено: ' || ? || ' ₽ (комиссия рынка 5%).', ?
            WHERE EXISTS (SELECT 1 FROM market_transactions WHERE plate_id=? AND buyer_id=? AND seller_id=? AND created_at=?)""").bind(seller_id, listing["number"], str(price), str(payout), now, plate_id, uid, seller_id, now),
        database.prepare("""DELETE FROM listings WHERE id=? AND listing_type='fixed'
            AND EXISTS (SELECT 1 FROM market_transactions WHERE plate_id=? AND buyer_id=? AND seller_id=? AND created_at=?)""").bind(listing_id, plate_id, uid, seller_id, now)
    ]
    try:
        results = await database.batch(statements)
    except Exception as exc:
        raise HTTPException(409, "Не удалось завершить сделку. Средства и номер не должны были измениться.") from exc
    first_changes = int(((results[0].meta or {}).get("changes", 0)) if results else 0)
    if first_changes != 1:
        fresh = await database.prepare("SELECT coins, inventory_slots FROM users WHERE user_id=?").bind(uid).first()
        count = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
        if int((fresh or {}).get("coins", 0)) < price:
            raise HTTPException(400, "Недостаточно рублей.")
        if int((count or {}).get("n", 0)) >= int((fresh or {}).get("inventory_slots") or DEFAULT_COLLECTION_SLOTS):
            raise HTTPException(400, "Коллекция заполнена: освободи место или купи дополнительные слоты.")
        raise HTTPException(409, "Объявление уже продано или изменилось. Обнови рынок.")
    return {"ok": True}


@app.post("/api/market/{listing_id}/cancel")
async def cancel_listing(listing_id: int, request: Request):
    user = await current_user(request)
    database = db(request)
    listing = await database.prepare("SELECT id, seller_id, listing_type FROM listings WHERE id=?").bind(listing_id).first()
    if not listing:
        raise HTTPException(404, "Объявление не найдено.")
    if listing["seller_id"] != user["user_id"]:
        raise HTTPException(403, "Можно снять только своё объявление.")
    if listing["listing_type"] == "auction":
        history = await database.prepare("SELECT COUNT(*) AS n FROM auction_bid_history WHERE listing_id=?").bind(listing_id).first()
        if int(history["n"]) > 0:
            raise HTTPException(400, "Аукцион нельзя отменить после первой ставки.")
        deleted = await database.prepare("""DELETE FROM listings WHERE id=? AND seller_id=? AND listing_type='auction'
            AND NOT EXISTS(SELECT 1 FROM auction_bid_history WHERE listing_id=?)""").bind(
                listing_id,user["user_id"],listing_id).run()
    else:
        deleted = await database.prepare("DELETE FROM listings WHERE id=? AND seller_id=? AND listing_type='fixed'").bind(listing_id, user["user_id"]).run()
    if int((deleted.meta or {}).get("changes", 0)) != 1:
        raise HTTPException(409, "Объявление уже изменилось.")
    return {"ok": True}


REGION_CHOICE_PRICE = 10000
INVENTORY_SLOT_PACK_PRICE = 300000
INVENTORY_SLOT_PACK_SIZE = 5
MAX_COLLECTION_SLOTS = 40
DEFAULT_COLLECTION_SLOTS = 10


@app.get("/api/region-choice/options")
async def region_choice_options(request: Request):
    await current_user(request)
    options = [
        {"code": code, "name": name}
        for name, codes in REGION_CHOICE_REGIONS.items()
        for code in codes
    ]
    return sorted(options, key=lambda item: (len(item["code"]), item["code"], item["name"]))


@app.post("/api/region-choice/purchase")
async def purchase_region_choice(request: Request):
    user = await current_user(request)
    payload = await request.json()
    code = str(payload.get("region_code", "")).strip()
    available = {code for codes in REGION_CHOICE_REGIONS.values() for code in codes}
    if code not in available:
        raise HTTPException(400, "Выбери доступный код региона из списка.")
    database = db(request)
    changed = await database.prepare("""UPDATE users
        SET coins=coins-?, next_region_code=?
        WHERE user_id=? AND COALESCE(next_region_code, '')=''
        AND coins>=?""").bind(REGION_CHOICE_PRICE, code, user["user_id"], REGION_CHOICE_PRICE).run()
    if int((changed.meta or {}).get("changes", 0)) != 1:
        fresh = await database.prepare("SELECT coins, next_region_code FROM users WHERE user_id=?").bind(user["user_id"]).first()
        if fresh and fresh.get("next_region_code"):
            raise HTTPException(400, "У тебя уже выбран регион для следующего номера. Сначала прокрути номер.")
        raise HTTPException(400, "Недостаточно рублей. Нужно 10 000₽.")
    fresh = await database.prepare("SELECT coins FROM users WHERE user_id=?").bind(user["user_id"]).first()
    region_name = next((name for name, codes in REGION_CHOICE_REGIONS.items() if code in codes), "Регион")
    return {"success": True, "coins": int(fresh["coins"]), "region_code": code, "region_name": region_name, "price": REGION_CHOICE_PRICE}


@app.post("/api/inventory-slots/purchase")
async def purchase_inventory_slots(request: Request):
    user = await current_user(request)
    database = db(request)
    row = await database.prepare("SELECT coins, inventory_slots FROM users WHERE user_id=?").bind(user["user_id"]).first()
    current_slots = int((row or {}).get("inventory_slots") or DEFAULT_COLLECTION_SLOTS)
    if current_slots >= MAX_COLLECTION_SLOTS:
        raise HTTPException(400, "Уже достигнут максимум — 40 слотов.")
    changed = await database.prepare("""UPDATE users
        SET coins=coins-?, inventory_slots=MIN(?, COALESCE(NULLIF(inventory_slots,0),?)+?)
        WHERE user_id=? AND coins>=? AND COALESCE(NULLIF(inventory_slots,0),?)<?
        """).bind(INVENTORY_SLOT_PACK_PRICE, MAX_COLLECTION_SLOTS, DEFAULT_COLLECTION_SLOTS, INVENTORY_SLOT_PACK_SIZE,
                  user["user_id"], INVENTORY_SLOT_PACK_PRICE, DEFAULT_COLLECTION_SLOTS, MAX_COLLECTION_SLOTS).run()
    if int((changed.meta or {}).get("changes", 0)) != 1:
        fresh = await database.prepare("SELECT coins, inventory_slots FROM users WHERE user_id=?").bind(user["user_id"]).first()
        if int((fresh or {}).get("inventory_slots") or DEFAULT_COLLECTION_SLOTS) >= MAX_COLLECTION_SLOTS:
            raise HTTPException(400, "Уже достигнут максимум — 40 слотов.")
        raise HTTPException(400, "Недостаточно рублей. Нужно 300 000₽.")
    fresh = await database.prepare("SELECT coins, inventory_slots FROM users WHERE user_id=?").bind(user["user_id"]).first()
    new_slots = int(fresh["inventory_slots"])
    return {"success": True, "coins": int(fresh["coins"]), "inventory_slots": new_slots,
            "slots_added": new_slots-current_slots, "price": INVENTORY_SLOT_PACK_PRICE, "max_slots": MAX_COLLECTION_SLOTS}


@app.get("/api/leaderboard")
async def leaderboard(request: Request):
    user = await current_user(request)
    database = db(request)
    ranked_rows = await database.prepare(LEADERBOARD_QUERY).bind(user["user_id"]).all()
    rankings, total_players = build_rankings(ranked_rows.results, user["user_id"], level_info)
    plate_rows = await database.prepare("""SELECT p.owner_id, p.number, p.rarity, u.username, u.photo_url
        FROM plates p JOIN users u ON u.user_id=p.owner_id ORDER BY p.id ASC""").all()
    best_plate = build_best_plate_ranking(plate_rows.results, user["user_id"], leaderboard_plate_value, RARITY_NAMES)
    return {**rankings, "best_plate": best_plate, "total_players": total_players}



# Game number-generation rules copied from the stable game implementation.
import random
RARITIES = [
    ("Common", 72.5818181818, 100),
    ("Uncommon", 15.1212121212, 250),
    ("Rare", 9.0727272727, 600),
    ("Epic", 3.0242424242, 1500),
    ("Legendary", 0.2, 5000),
]

RARITY_NAMES = {
    "Common": "Обычная",
    "Uncommon": "Необычная",
    "Rare": "Редкая",
    "Epic": "Эпическая",
    "Legendary": "Легендарная",
}


LETTERS = "АВЕКМНОРСТУХ"

REGIONS = {
    "Республика Адыгея": ["01", "101"],
    "Башкортостан": ["02", "102", "702"],
    "Республика Бурятия": ["03", "103"],
    "Республика Алтай": ["04"],
    "Республика Дагестан": ["05", "105"],
    "Республика Ингушетия": ["06"],
    "Кабардино-Балкарская Республика": ["07"],
    "Республика Калмыкия": ["08"],
    "Карачаево-Черкесская Республика": ["09", "109"],
    "Карелия": ["10"],
    "Республика Коми": ["11", "111"],
    "Марий Эл": ["12"],
    "Мордовия": ["13", "113"],
    "Якутия": ["14"],
    "Республика Северная Осетия — Алания": ["15"],
    "Татарстан": ["16", "116", "716"],
    "Республика Тыва": ["17"],
    "Удмуртия": ["18", "118"],
    "Республика Хакасия": ["19"],
    "Чеченская Республика": ["20", "95"],
    "Чувашия": ["21", "121"],
    "Алтайский край": ["22", "122", "222"],
    "Краснодарский край": ["23", "93", "123", "193", "323"],
    "Красноярский край": ["24", "88", "124", "224"],
    "Приморский край": ["25", "125", "725"],
    "Ставропольский край": ["26", "126"],
    "Хабаровский край": ["27", "127"],
    "Амурская область": ["28"],
    "Архангельская область": ["29"],
    "Астраханская область": ["30", "130"],
    "Белгородская область": ["31", "131"],
    "Брянская область": ["32"],
    "Владимирская область": ["33", "133"],
    "Волгоградская область": ["34", "134"],
    "Вологодская область": ["35"],
    "Воронежская область": ["36", "136"],
    "Ивановская область": ["37"],
    "Иркутская область": ["38", "138"],
    "Калининградская область": ["39", "91", "139"],
    "Калужская область": ["40"],
    "Камчатский край": ["41"],
    "Кемеровская область — Кузбасс": ["42", "142"],
    "Кировская область": ["43"],
    "Костромская область": ["44"],
    "Курганская область": ["45"],
    "Курская область": ["46"],
    "Ленинградская область": ["47", "147"],
    "Липецкая область": ["48"],
    "Магаданская область": ["49"],
    "Московская область": ["50", "90", "150", "190", "250", "550", "750", "790"],
    "Мурманская область": ["51"],
    "Нижегородская область": ["52", "152", "252"],
    "Новгородская область": ["53"],
    "Новосибирская область": ["54", "154", "754"],
    "Омская область": ["55", "155"],
    "Оренбургская область": ["56", "156"],
    "Орловская область": ["57"],
    "Пензенская область": ["58", "158"],
    "Пермский край": ["59", "159"],
    "Псковская область": ["60"],
    "Ростовская область": ["61", "161", "761"],
    "Рязанская область": ["62"],
    "Самарская область": ["63", "163", "763"],
    "Саратовская область": ["64", "164"],
    "Сахалинская область": ["65"],
    "Свердловская область": ["66", "96", "166", "196"],
    "Смоленская область": ["67"],
    "Тамбовская область": ["68"],
    "Тверская область": ["69", "169"],
    "Томская область": ["70"],
    "Тульская область": ["71"],
    "Тюменская область": ["72", "172"],
    "Ульяновская область": ["73", "173"],
    "Челябинская область": ["74", "174", "774"],
    "Забайкальский край": ["75"],
    "Ярославская область": ["76", "176"],
    "Москва": ["77", "97", "99", "177", "197", "199", "777", "797", "799", "977", "997"],
    "Санкт-Петербург": ["78", "98", "178", "198", "778"],
    "Еврейская автономная область": ["79"],
    "Донецкая Народная Республика": ["80", "180"],
    "Луганская Народная Республика": ["81", "181"],
    "Крым": ["82", "182"],
    "Ненецкий автономный округ": ["83"],
    "Херсонская область": ["84", "184"],
    "Запорожская область": ["85", "185"],
    "Ханты-Мансийский АО": ["86", "186"],
    "Чукотский автономный округ": ["87"],
    "Ямало-Ненецкий АО": ["89"],
    "Севастополь": ["92", "192"],
    "Байконур": ["94"],
}

# Единый справочник для обычной генерации и платного выбора региона.
REGION_CHOICE_REGIONS = REGIONS

REGION_WEIGHTS = {
    "Москва": 12,
    "Московская область": 10,
    "Санкт-Петербург": 8,
    "Краснодарский край": 7,
    "Татарстан": 6,
    "Свердловская область": 5,
    "Ростовская область": 5,
    "Нижегородская область": 4,
    "Самарская область": 4,
    "Челябинская область": 4,
    "Башкортостан": 4,
    "Красноярский край": 3,
    "Новосибирская область": 3,
    "Приморский край": 3,
}

# Серии, которые учитываются только с указанными кодами.
SPECIAL_SERIES = {
    "АМР": ["97"],
    "ЕКХ": ["77", "97", "99", "177", "197", "199"],
    "СКР": ["197", "199"],
    "ХКХ": ["77"],
    "ВВВ": ["77"],
    "КОО": ["77"],
    "ВКР": ["177"],
    "ААА": ["77", "99"],
    "ООО": ["77"],
    "МММ": ["50", "90"],
    "ССС": ["77", "97", "99"],
    # МУР — Московский уголовный розыск; только московские коды региона.
    "МУР": ["77", "97", "99", "177", "197", "199", "777", "797", "799", "977", "997"],
}

GOLD_SERIES = [
    "ААА", "ВВВ", "ЕЕЕ", "ККК",
    "МММ", "ННН", "ООО", "РРР",
    "ССС", "ТТТ", "УУУ", "ХХХ"
]

WORD_SERIES = [
    "ВАМ", "ВАУ", "ХАМ", "ХЕР", "ОВН", "УХА",
    "НОТ", "ВОТ", "ТАМ", "ОСА", "МУР"
]

SPECIAL_DIGITS = {
    "007", "100",
    "111", "222", "333", "444",
    "555", "666", "700", "777",
    "800", "888", "900", "999"
}

LADDER_DIGITS = {
    "123", "234", "345", "456",
    "567", "678", "789"
}

BEAUTIFUL_DIGITS = SPECIAL_DIGITS | LADDER_DIGITS
RARE_WITH_PLAIN_DIGITS = {"ХАМ", "ХЕР", "ОВН", "ОСА"}


def pick_region():
    regions = []
    weights = []

    for name, codes in REGIONS.items():
        weight = REGION_WEIGHTS.get(name, 1)

        for code in codes:
            regions.append((code, name))
            weights.append(weight / len(codes))

    return random.choices(regions, weights=weights, k=1)[0]


def pick_special_series():
    series = random.choice(list(SPECIAL_SERIES.keys()))
    region = random.choice(SPECIAL_SERIES[series])

    region_name = next(
        (
            name for name, codes in REGIONS.items()
            if region in codes
        ),
        "Москва"
    )

    return series, region, region_name


def random_letters(ordinary=False):
    while True:
        letters = "".join(random.choices(LETTERS, k=3))

        if ordinary:
            if letters in SPECIAL_SERIES or letters in GOLD_SERIES:
                continue

            if letters[0] == letters[1] or letters[1] == letters[2]:
                continue

        return letters

def random_pretty_letters():
    # Чаще выдаём запоминающиеся буквенные сочетания, не меняя редкость номера.
    if random.random() < 0.30:
        return random.choice([series for series in WORD_SERIES if series != "МУР"])
    return random_letters(ordinary=True)


def random_digits():
    digits = "".join(random.choices("0123456789", k=3))
    while digits == "000":
        digits = "".join(random.choices("0123456789", k=3))
    return digits


# =========================================================
# ХАРАКТЕРИСТИКИ И ОПРЕДЕЛЕНИЕ РЕДКОСТИ
# =========================================================

def is_special_series(letters, region_code):
    return (
        letters in SPECIAL_SERIES
        and region_code in SPECIAL_SERIES[letters]
    )


def has_rare_letter_feature(letters):
    # Лесенка становится Rare только вместе с выразительным рисунком букв.
    return letters in WORD_SERIES or letters[0] == letters[2]


def random_rare_letters():
    # В редких номерах чаще показываем красивые словесные серии и зеркальные буквы.
    if random.random() < 0.5:
        return random.choice([series for series in WORD_SERIES if series != "МУР"])
    while True:
        letters = random_letters(ordinary=True)
        if letters[0] == letters[2]:
            return letters


def classify_plate(letters, digits, region_code):
    special = is_special_series(letters, region_code)

    if special and digits in SPECIAL_DIGITS:
        return "Legendary"

    if digits == "000":
        if letters in RARE_WITH_PLAIN_DIGITS and digits not in BEAUTIFUL_DIGITS:
        return "Rare"

    return "Common"

    # 001 is a recognizable but less powerful pattern: Rare, not Epic.
    if digits == "001":
        return "Rare"

    if (
        digits in SPECIAL_DIGITS
        or len(set(digits)) == 1
    ):
        return "Epic"

    if digits in LADDER_DIGITS:
        return "Rare" if has_rare_letter_feature(letters) else "Uncommon"

    if digits[0] == digits[2]:
        return "Rare"

    if (
        digits[0] == digits[1]
        or digits[1] == digits[2]
        or letters[0] == letters[1]
        or letters[1] == letters[2]
    ):
        return "Uncommon"

    return "Common"




def get_plate_tags(letters, digits, region_code=None):
    tags = []
    if len(set(digits)) == 1: tags.append("Три одинаковые цифры")
    elif digits[0] == digits[2]: tags.append("Зеркальные цифры")
    if digits in LADDER_DIGITS: tags.append("Цифровая лесенка")
    if digits in SPECIAL_DIGITS: tags.append("Особая комбинация")
    if is_special_series(letters, region_code): tags.append("Специальная серия")
    elif letters in SPECIAL_SERIES: tags.append("Известная серия")
    if letters in GOLD_SERIES: tags.append("Тройные буквы")
    if letters in WORD_SERIES: tags.append("Словесная серия")
    if letters[0] == letters[1] or letters[1] == letters[2]: tags.append("Повтор букв")
    return tags

def generate_plate_details(forced_rarity=None, forced_region_code=None):
    if forced_rarity == "Mythic":
        forced_rarity = "Legendary"
    rarity = forced_rarity or random.choices(
        [item[0] for item in RARITIES],
        weights=[item[1] for item in RARITIES],
        k=1
    )[0]

    if forced_region_code:
        region_code = str(forced_region_code)
        region_name = next((name for name, codes in REGIONS.items() if region_code in codes), None)
        if not region_name:
            region_name = next((name for name, codes in REGION_CHOICE_REGIONS.items() if region_code in codes), None)
        if not region_name:
            raise ValueError("Unsupported forced region")
    else:
        region_code, region_name = pick_region()

    if forced_region_code and rarity == "Legendary":
        compatible_series = [
            series for series, codes in SPECIAL_SERIES.items()
            if region_code in codes
        ]
        # Легендарная серия допустима только для закреплённых за ней регионов.
        # Для остальных выбранных регионов этот редкий исход становится Epic,
        # чтобы выбранный код региона всегда сохранялся.
        if not compatible_series:
            rarity = "Epic"

    if rarity == "Common":
        while True:
            letters = random_pretty_letters()
            digits = random_digits()

            if classify_plate(letters, digits, region_code) == "Common":
                break

    elif rarity == "Uncommon":
        uncommon_patterns = [
            "110", "112", "122", "211",
            "221", "233", "344", "455",
            "566", "677", "788", "899",
            "123", "234", "345", "456", "567", "678", "789"
        ]
        # Slightly favor the more immediately recognizable paired patterns.
        featured = {"112", "122", "211", "221"}
        digits = random.choices(
            uncommon_patterns,
            weights=[1.5 if value in featured else 1 for value in uncommon_patterns],
            k=1
        )[0]
        letters = random_pretty_letters()
        if digits in LADDER_DIGITS:
            while has_rare_letter_feature(letters):
                letters = random_pretty_letters()

    elif rarity == "Rare":
        rare_patterns = [
            "001", "101", "202", "303", "404",
            "505", "606", "707", "808", "909",
            "123", "234", "345", "456", "567", "678", "789"
        ]
        # Mirror digits and 001 are Rare; ladders need a strong letter pattern.
        digits = random.choice(rare_patterns)
        letters = random_rare_letters() if digits in LADDER_DIGITS else random_pretty_letters()

    elif rarity == "Epic":
        epic_patterns = [
            "111", "222", "333", "444",
            "555", "666", "888", "999",
            "007", "100", "200", "300",
            "500", "700", "800", "900"
        ]
        # Triple repeats stand out more, so favor them without changing Epic odds.
        digits = random.choices(
            epic_patterns,
            weights=[1.5 if len(set(value)) == 1 else 1 for value in epic_patterns],
            k=1
        )[0]
        letters = random_pretty_letters()

    elif rarity == "Legendary":
        # Легендарный номер всегда использует подтверждённую серию и допустимую особую комбинацию.
        if forced_region_code:
            compatible = [series for series, codes in SPECIAL_SERIES.items() if region_code in codes]
            if not compatible:
                raise ValueError("No Legendary series for selected region")
            letters = random.choice(compatible)
        else:
            letters, region_code, region_name = pick_special_series()
        digits = random.choice(sorted(SPECIAL_DIGITS))

    else:  # Legacy Mythic requests are normalized to Legendary
        if forced_region_code:
            compatible = [series for series, codes in SPECIAL_SERIES.items() if region_code in codes]
            if not compatible:
                raise ValueError("No Legendary series for selected region")
            letters = random.choice(compatible)
        else:
            letters, region_code, region_name = pick_special_series()
        digits = random_digits()
        while digits in BEAUTIFUL_DIGITS:
            digits = random_digits()

    # В 10% обычных генераций подбираем цифры из семейства выбранного региона.
    # Региональное совпадение само влияет на редкость, поэтому фиксируем итоговую классификацию.
    if not forced_rarity and random.random() < 0.10:
        region_family = next(
            (codes for name, codes in REGIONS.items() if region_code in codes),
            [region_code]
        )
        matching_digits = sorted({str(code).zfill(3) for code in region_family} - {"000"})
        if matching_digits:
            digits = random.choice(matching_digits)

    # Комбинация 000 не существует: блокируем её независимо от ветки генерации.
    if digits == "000":
        return generate_plate_details(forced_rarity, forced_region_code)

    # Дополнительная проверка: номер должен соответствовать редкости.
    actual_rarity = classify_plate(letters, digits, region_code)
    if not forced_rarity:
        rarity = actual_rarity

    if actual_rarity != rarity:
        # Защита от случайного несоответствия.
        # При покупке сохраняем запрошенную редкость при повторной генерации.
        return generate_plate_details(forced_rarity, forced_region_code)

    tags = get_plate_tags(letters, digits, region_code)

    number = f"{letters[0]}{digits}{letters[1:]} {region_code}"

    return {
        "number": number,
        "rarity": rarity,
        "rarity_ru": RARITY_NAMES[rarity],
        "points": len(tags),
        "tags": tags,
        "price": random.randint(700, 1400),
        "region": region_code,
        "region_name": region_name,
    }



def plate_value(number, rarity):
    base = {"Common":504,"Uncommon":1008,"Rare":2016,"Epic":4200,"Legendary":11200,"Mythic":11200}
    parts = number.split()
    if len(parts) != 2 or len(parts[0]) != 6: return base.get(rarity,90)
    body, region = parts
    letters, digits = body[0]+body[4:6], body[1:4]
    value = float(base.get(rarity,90))
    if len(set(digits)) == 1: value *= 1.5646
    elif digits in SPECIAL_DIGITS: value *= 2.2
    elif digits in LADDER_DIGITS: value *= 1.423
    elif digits[0] == digits[2]: value *= 1.39
    elif digits[0] == digits[1] or digits[1] == digits[2]: value *= 1.18
    if digits in {"007","100","777","888","999"}: value *= 1.145
    if letters in SPECIAL_SERIES and region in SPECIAL_SERIES[letters]: value *= 1.98
    elif letters in GOLD_SERIES: value *= 1.8
    elif letters in WORD_SERIES: value *= 1.32
    elif len(set(letters)) == 1: value *= 1.6
    elif letters[0] == letters[1] or letters[1] == letters[2]: value *= 1.2
    region_name = next((name for name,codes in REGIONS.items() if region in codes), "")
    value *= 1 + min(REGION_WEIGHTS.get(region_name,1),12)*0.025
    if len(region)==3: value *= 1.12
    if region in {"77","97","99","177","197","199","777","799"}: value *= 1.2
    value *= 1 + min(len(get_plate_tags(letters,digits,region)),5)*0.056
    return max(100,int(round(value/50)*50))


def legacy_plate_tags(letters, digits, region_code=None):
    """Match Render's legacy valuation tags without changing market pricing."""
    tags = []
    if len(set(digits)) == 1:
        tags.append("Три одинаковые цифры")
    elif digits[0] == digits[2]:
        tags.append("Зеркальные цифры")
    if digits in LADDER_DIGITS:
        tags.append("Цифровая лесенка")
    if digits in SPECIAL_DIGITS:
        tags.append("Особая комбинация")
    is_round_hundred = digits.endswith("00")
    if digits.startswith("00") or is_round_hundred:
        tags.append("Круглые сотни" if is_round_hundred else "Круглые цифры")
    if (digits[0] == digits[1] or digits[1] == digits[2]) and not is_round_hundred:
        if len(set(digits)) != 1:
            tags.append("Парные цифры")
    if region_code and is_special_series(letters, region_code):
        tags.append("Специальная серия")
    elif letters in SPECIAL_SERIES:
        tags.append("Известная серия")
    elif letters in GOLD_SERIES:
        tags.append("Тройные буквы")
    if letters in WORD_SERIES:
        tags.append("Словесная серия")
    if (letters[0] == letters[1] or letters[1] == letters[2]) and letters not in GOLD_SERIES:
        tags.append("Повтор букв")
    return tags


def leaderboard_plate_value(number, rarity):
    """Mirror Render's calculate_plate_value; isolated from market/economy pricing."""
    base = {"Common":504,"Uncommon":1008,"Rare":2016,"Epic":4200,"Legendary":11200,"Mythic":11200}
    parts = str(number).strip().split()
    if len(parts) != 2 or len(parts[0]) != 6:
        return base.get(rarity,90)
    body, region = parts
    letters, digits = body[0]+body[4:6], body[1:4]
    value = float(base.get(rarity,90))
    if len(set(digits)) == 1: value *= 1.5646
    elif digits in SPECIAL_DIGITS: value *= 2.2
    elif digits in LADDER_DIGITS: value *= 1.423
    elif digits[0] == digits[2]: value *= 1.39
    elif digits[0] == digits[1] or digits[1] == digits[2]: value *= 1.18
    if digits in {"007","100","777","888","999"}: value *= 1.145
    if letters in SPECIAL_SERIES and region in SPECIAL_SERIES[letters]: value *= 1.98
    elif letters in GOLD_SERIES: value *= 1.8
    elif letters in WORD_SERIES: value *= 1.32
    elif len(set(letters)) == 1: value *= 1.6
    elif letters[0] == letters[1] or letters[1] == letters[2]: value *= 1.2
    region_name = next((name for name,codes in REGIONS.items() if region in codes), "")
    value *= 1 + min(REGION_WEIGHTS.get(region_name,1),12)*0.025
    if len(region)==3: value *= 1.12
    if region in {"77","97","99","177","197","199","777","799"}: value *= 1.2
    value *= 1 + min(len(legacy_plate_tags(letters,digits,region)),5)*0.056
    return max(100,int(round(value/50)*50))


@app.post("/api/spin")
async def spin(request: Request, free: bool = False, bonus: bool = False, legendary: bool = False):
    user = await current_user(request)
    database = db(request)
    uid = user["user_id"]
    now = int(time.time())
    row = await database.prepare("""SELECT coins,spins,last_free_spin_at,bonus_spins_pending,
        legendary_spins_pending,next_region_code,inventory_slots,bonus_spin_progress
        FROM users WHERE user_id=?""").bind(uid).first()
    if not row:
        raise HTTPException(404, "Игрок не найден")

    count = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
    capacity = int(row.get("inventory_slots") or 10)
    pending_after = max(0, int(row.get("legendary_spins_pending") or 0) - (1 if legendary else 0))
    if int(count["n"]) + pending_after >= capacity:
        raise HTTPException(400, f"Коллекция заполнена: {count['n']} из {capacity} слотов.")

    free_ready = int(row.get("last_free_spin_at") or 0) == 0 or now-int(row.get("last_free_spin_at") or 0) >= 86400
    used_free = used_bonus = used_paid = used_legendary = False
    if legendary:
        if int(row.get("legendary_spins_pending") or 0) <= 0:
            raise HTTPException(400, "У тебя нет купленного легендарного спина.")
        consume = database.prepare("""UPDATE users SET legendary_spins_pending=legendary_spins_pending-1
            WHERE user_id=? AND legendary_spins_pending>0
              AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                  + MAX(0,COALESCE(legendary_spins_pending,0)-1) < COALESCE(inventory_slots,10)""").bind(uid, uid)
        used_legendary = True
    elif bonus:
        if int(row.get("bonus_spins_pending") or 0) <= 0:
            raise HTTPException(400, "Бонусный спин пока недоступен.")
        consume = database.prepare("""UPDATE users SET bonus_spins_pending=bonus_spins_pending-1
            WHERE user_id=? AND bonus_spins_pending>0
              AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                  + MAX(0,COALESCE(legendary_spins_pending,0)) < COALESCE(inventory_slots,10)""").bind(uid, uid)
        used_bonus = True
    elif free:
        if not free_ready:
            raise HTTPException(400, "Бесплатный спин пока недоступен.")
        consume = database.prepare("""UPDATE users SET last_free_spin_at=?,free_spin_notified_for=0
            WHERE user_id=? AND (last_free_spin_at=0 OR last_free_spin_at<=?)
              AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                  + MAX(0,COALESCE(legendary_spins_pending,0)) < COALESCE(inventory_slots,10)""").bind(
                      now, uid, now-86400, uid)
        used_free = True
    elif int(row.get("spins") or 0) > 0:
        consume = database.prepare("""UPDATE users SET spins=spins-1
            WHERE user_id=? AND spins>0
              AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                  + MAX(0,COALESCE(legendary_spins_pending,0)) < COALESCE(inventory_slots,10)""").bind(uid, uid)
    elif int(row.get("coins") or 0) >= 1000:
        consume = database.prepare("""UPDATE users SET coins=coins-1000
            WHERE user_id=? AND coins>=1000
              AND (SELECT COUNT(*) FROM plates WHERE owner_id=?)
                  + MAX(0,COALESCE(legendary_spins_pending,0)) < COALESCE(inventory_slots,10)""").bind(uid, uid)
        used_paid = True
    else:
        raise HTTPException(400, "1 спин — 1 000₽")

    # Generate before spending so a generation error cannot consume a spin.
    selected_region = row.get("next_region_code")
    plate_data = generate_plate_details(
        forced_rarity="Legendary" if used_legendary else None,
        forced_region_code=selected_region,
    )
    number, rarity_name = plate_data["number"], plate_data["rarity"]
    is_rare = rarity_name in ("Rare", "Epic", "Legendary", "Mythic")
    xp_gain = 10 + (20 if is_rare else 0)
    task_date = daily_task_date(now)

    # All balance consumption, reward counters, plate creation and task progress
    # commit together. The capacity predicate is rechecked in the consuming UPDATE
    # to prevent two simultaneous spins from exceeding inventory capacity.
    results = await database.batch([
        consume,
        database.prepare("""UPDATE users SET total_spins=total_spins+1,
            bonus_spin_progress=CASE WHEN bonus_spin_progress>=19 THEN 0 ELSE bonus_spin_progress+1 END,
            bonus_spins_pending=bonus_spins_pending+CASE WHEN bonus_spin_progress>=19 THEN 1 ELSE 0 END,
            rare_plates=rare_plates+?,xp=COALESCE(xp,0)+?,next_region_code=NULL
            WHERE user_id=? AND changes()=1""").bind(1 if is_rare else 0, xp_gain, uid),
        database.prepare("""INSERT INTO plates(owner_id,number,rarity,created_at)
            SELECT ?,?,?,? WHERE changes()=1""").bind(uid, number, rarity_name, now),
        database.prepare("""INSERT INTO daily_task_progress(user_id,task_date,task_key,progress,claimed)
            SELECT ?,?,'spin_5',1,0 WHERE changes()=1
            ON CONFLICT(user_id,task_date,task_key)
            DO UPDATE SET progress=MIN(5,progress+1)""").bind(uid, task_date),
        database.prepare("""INSERT INTO daily_task_progress(user_id,task_date,task_key,progress,claimed)
            SELECT ?,?,'rare_1',1,0 WHERE changes()=1 AND ?=1
            ON CONFLICT(user_id,task_date,task_key)
            DO UPDATE SET progress=MIN(1,progress+1)""").bind(uid, task_date, 1 if is_rare else 0),
    ])
    if int((results[0].meta or {}).get("changes", 0)) != 1:
        raise HTTPException(409, "Баланс, спины или место в коллекции изменились. Обнови игру и попробуй снова.")
    plate_id = (results[2].meta or {}).get("last_row_id")
    updated = await database.prepare("""SELECT coins,spins,last_free_spin_at,bonus_spin_progress,
        bonus_spins_pending,legendary_spins_pending FROM users WHERE user_id=?""").bind(uid).first()
    seconds = max(0, 86400-(now-int(updated.get("last_free_spin_at") or 0)))
    return {"plate":{"id":plate_id,"number":number,"rarity":rarity_name,"rarity_ru":RARITY_NAMES[rarity_name],
        "tags":plate_data["tags"],"points":plate_data["points"],"region":plate_data["region"],
        "region_name":plate_data["region_name"],"quick_sell_price":int(plate_value(number,rarity_name)*0.70)},
        "reward":0,"coins":updated["coins"],"spins":updated["spins"],"used_free_spin":used_free,
        "used_bonus_spin":used_bonus,"bonus_spin_progress":int(updated["bonus_spin_progress"]),
        "bonus_spins_pending":int(updated["bonus_spins_pending"]),"used_paid_spin":used_paid,
        "used_legendary_spin":used_legendary,"legendary_spins_pending":int(updated["legendary_spins_pending"] or 0),
        "used_region_choice":bool(selected_region),"free_spin_available":seconds==0,"free_spin_seconds":seconds,
        "plate_analysis":None}



DAILY_TASKS = [
    {"key": "spin_5", "title": "Сделать 5 прокруток", "description": "Используй бесплатные или платные прокрутки", "target": 5, "reward": 500},
    {"key": "sell_1", "title": "Продать 1 номер", "description": "Продай номер через рынок или быструю продажу", "target": 1, "reward": 400},
    {"key": "rare_1", "title": "Получить редкий номер", "description": "Получи номер редкости «Редкая» или выше", "target": 1, "reward": 800},
]
DAILY_STREAK_REWARDS = [1000, 1500, 2000, 2500, 3000, 3500, 5000]

def daily_task_date(now=None):
    return time.strftime("%Y-%m-%d", time.gmtime(now or time.time()))

async def update_daily_task(database, uid, task_key):
    if not any(item["key"] == task_key for item in DAILY_TASKS):
        return
    today = daily_task_date()
    await database.prepare("""INSERT OR IGNORE INTO daily_task_progress
        (user_id, task_date, task_key, progress, claimed) VALUES (?, ?, ?, 0, 0)""").bind(uid, today, task_key).run()
    await database.prepare("""UPDATE daily_task_progress SET progress=MIN(progress+1, 1000000)
        WHERE user_id=? AND task_date=? AND task_key=? AND claimed=0""").bind(uid, today, task_key).run()

@app.get("/api/daily-streak")
async def get_daily_streak(request: Request):
    user = await current_user(request)
    today = daily_task_date()
    yesterday = time.strftime("%Y-%m-%d", time.gmtime(time.time()-86400))
    row = await db(request).prepare("SELECT daily_streak, last_daily_claim_date FROM users WHERE user_id=?").bind(user["user_id"]).first()
    last_date = row.get("last_daily_claim_date") or ""
    streak = int(row.get("daily_streak") or 0)
    if last_date not in (today, yesterday):
        streak = 0
    next_day = streak % 7 + 1
    return {"streak": streak, "next_day": next_day, "reward": DAILY_STREAK_REWARDS[next_day-1], "claimed_today": last_date == today, "rewards": DAILY_STREAK_REWARDS}

@app.post("/api/daily-streak/claim")
async def claim_daily_streak(request: Request):
    user = await current_user(request)
    database = db(request)
    today = daily_task_date()
    yesterday = time.strftime("%Y-%m-%d", time.gmtime(time.time()-86400))
    row = await database.prepare("SELECT daily_streak, last_daily_claim_date FROM users WHERE user_id=?").bind(user["user_id"]).first()
    last_date = row.get("last_daily_claim_date") or ""
    if last_date == today:
        raise HTTPException(400, "Ежедневная награда уже получена.")
    streak = int(row.get("daily_streak") or 0) + 1 if last_date == yesterday else 1
    reward = DAILY_STREAK_REWARDS[(streak-1) % 7]
    changed = await database.prepare("""UPDATE users SET daily_streak=?, last_daily_claim_date=?, coins=coins+?, xp=COALESCE(xp,0)+10
        WHERE user_id=? AND COALESCE(last_daily_claim_date,'')<>?""").bind(streak, today, reward, user["user_id"], today).run()
    if not (getattr(changed, "meta", None) and changed.meta.changes == 1):
        raise HTTPException(400, "Ежедневная награда уже получена.")
    return {"ok": True, "streak": streak, "reward": reward, "next_day": streak % 7 + 1}

@app.get("/api/daily-tasks")
async def get_daily_tasks(request: Request):
    user = await current_user(request)
    database = db(request)
    today = daily_task_date()
    await database.batch([
        database.prepare("""INSERT OR IGNORE INTO daily_task_progress
            (user_id, task_date, task_key, progress, claimed) VALUES (?, ?, ?, 0, 0)""").bind(user["user_id"], today, task["key"])
        for task in DAILY_TASKS
    ])
    rows = await database.prepare("""SELECT task_key, progress, claimed FROM daily_task_progress
        WHERE user_id=? AND task_date=?""").bind(user["user_id"], today).all()
    progress = {r["task_key"]: r for r in rows.results}
    return {"date": today, "tasks": [{**task, "progress": int(progress.get(task["key"], {}).get("progress", 0)),
        "completed": int(progress.get(task["key"], {}).get("progress", 0)) >= task["target"],
        "claimed": bool(progress.get(task["key"], {}).get("claimed", 0))} for task in DAILY_TASKS]}

@app.post("/api/daily-tasks/{task_key}/claim")
async def claim_daily_task(task_key: str, request: Request):
    user = await current_user(request)
    task = next((item for item in DAILY_TASKS if item["key"] == task_key), None)
    if not task:
        raise HTTPException(404, "Задание не найдено")
    today = daily_task_date()
    database = db(request)
    results = await database.batch([
        database.prepare("""UPDATE daily_task_progress SET claimed=1
            WHERE user_id=? AND task_date=? AND task_key=? AND progress>=? AND claimed=0""").bind(
                user["user_id"], today, task_key, task["target"]),
        database.prepare("""UPDATE users SET coins=coins+?, xp=COALESCE(xp,0)+10
            WHERE user_id=? AND changes()=1""").bind(task["reward"], user["user_id"])
    ])
    if int((results[0].meta or {}).get("changes", 0)) != 1:
        raise HTTPException(400, "Сначала выполни задание или награда уже получена")
    return {"ok": True, "reward": task["reward"]}



ACHIEVEMENTS = [
    {"key": "collect_10", "title": "Первая коллекция", "description": "Получи 10 номеров в генераторе", "target": 10, "reward": 1750, "stat": "total_spins"},
    {"key": "rare_5", "title": "Охотник за редкостью", "description": "Получи 5 номеров редкости «Редкая» или выше", "target": 5, "reward": 3500, "stat": "rare_plates"},
    {"key": "spin_100", "title": "Крутильщик", "description": "Сделай 100 прокруток", "target": 100, "reward": 5250, "stat": "total_spins"},
    {"key": "sell_10", "title": "Торговец", "description": "Продай 10 номеров через рынок или быструю продажу", "target": 10, "reward": 7000, "stat": "sales"},
    {"key": "coins_10000", "title": "Богач", "description": "Накопи 100 000 рублей одновременно", "target": 100000, "reward": 10500, "stat": "coins"},
    {"key": "spin_25", "title": "Разогрев", "description": "Сделай 25 прокруток", "target": 25, "reward": 1050, "stat": "total_spins"},
    {"key": "spin_250", "title": "Без остановки", "description": "Сделай 250 прокруток", "target": 250, "reward": 8400, "stat": "total_spins"},
    {"key": "spin_500", "title": "Мастер генератора", "description": "Сделай 500 прокруток", "target": 500, "reward": 17500, "stat": "total_spins"},
    {"key": "spin_1000", "title": "Тысяча попыток", "description": "Сделай 1 000 прокруток", "target": 1000, "reward": 42000, "stat": "total_spins"},
    {"key": "spin_2500", "title": "Легенда прокруток", "description": "Сделай 2 500 прокруток", "target": 2500, "reward": 105000, "stat": "total_spins"},
    {"key": "rare_1", "title": "Первая удача", "description": "Получи первый номер редкости «Редкая» или выше", "target": 1, "reward": 700, "stat": "rare_plates"},
    {"key": "rare_10", "title": "Коллекционер редкостей", "description": "Получи 10 номеров редкости «Редкая» или выше", "target": 10, "reward": 8400, "stat": "rare_plates"},
    {"key": "rare_25", "title": "Ценитель редких серий", "description": "Получи 25 номеров редкости «Редкая» или выше", "target": 25, "reward": 21000, "stat": "rare_plates"},
    {"key": "rare_50", "title": "Охотник за легендами", "description": "Получи 50 номеров редкости «Редкая» или выше", "target": 50, "reward": 52500, "stat": "rare_plates"},
    {"key": "sell_1", "title": "Первая сделка", "description": "Продай первый номер через рынок или быструю продажу", "target": 1, "reward": 700, "stat": "sales"},
    {"key": "sell_25", "title": "Активный продавец", "description": "Продай 25 номеров через рынок или быструю продажу", "target": 25, "reward": 17500, "stat": "sales"},
    {"key": "sell_50", "title": "Король рынка", "description": "Продай 50 номеров через рынок или быструю продажу", "target": 50, "reward": 42000, "stat": "sales"},
    {"key": "coins_250000", "title": "Крупный капитал", "description": "Накопи 250 000 рублей одновременно", "target": 250000, "reward": 21000, "stat": "coins"},
    {"key": "coins_500000", "title": "Рублёвый магнат", "description": "Накопи 500 000 рублей одновременно", "target": 500000, "reward": 45500, "stat": "coins"},
    {"key": "coins_1000000", "title": "Миллионер", "description": "Накопи 1 000 000 рублей одновременно", "target": 1000000, "reward": 105000, "stat": "coins"},
]

@app.get("/api/achievements")
async def get_achievements(request: Request):
    user = await current_user(request)
    uid = user["user_id"]
    database = db(request)
    stats = await database.prepare("""SELECT coins,total_spins,rare_plates FROM users WHERE user_id=?""").bind(uid).first()
    sales = await database.prepare("SELECT COUNT(*) AS n FROM market_transactions WHERE seller_id=?").bind(uid).first()
    values = {"coins": int(stats.get("coins") or 0), "total_spins": int(stats.get("total_spins") or 0),
              "rare_plates": int(stats.get("rare_plates") or 0), "sales": int(sales["n"])}
    now = int(time.time())
    unlocks = [
        database.prepare("""INSERT OR IGNORE INTO user_achievements
            (user_id,achievement_key,unlocked_at,claimed) VALUES (?,?,?,0)""").bind(
                uid, achievement["key"], now)
        for achievement in ACHIEVEMENTS
        if values[achievement["stat"]] >= achievement["target"]
    ]
    if unlocks:
        await database.batch(unlocks)
    rows = await database.prepare("""SELECT achievement_key,unlocked_at,claimed
        FROM user_achievements WHERE user_id=?""").bind(uid).all()
    saved = {r["achievement_key"]: dict(r) for r in rows.results}
    return {"achievements": [{**item,
        "progress": item["target"] if item["key"] in saved else min(values[item["stat"]], item["target"]),
        "completed": item["key"] in saved,
        "claimed": bool(saved.get(item["key"], {}).get("claimed", 0))}
        for item in ACHIEVEMENTS]}


@app.post("/api/achievements/{achievement_key}/claim")
async def claim_achievement(achievement_key: str, request: Request):
    user = await current_user(request)
    achievement = next((item for item in ACHIEVEMENTS if item["key"] == achievement_key), None)
    if not achievement:
        raise HTTPException(404, "Достижение не найдено")
    database = db(request)
    results = await database.batch([
        database.prepare("""UPDATE user_achievements SET claimed=1
            WHERE user_id=? AND achievement_key=? AND claimed=0""").bind(user["user_id"], achievement_key),
        database.prepare("""UPDATE users SET coins=coins+?,xp=COALESCE(xp,0)+25
            WHERE user_id=? AND changes()=1""").bind(achievement["reward"], user["user_id"])
    ])
    if int((results[0].meta or {}).get("changes", 0)) != 1:
        row = await database.prepare("""SELECT claimed FROM user_achievements
            WHERE user_id=? AND achievement_key=?""").bind(user["user_id"], achievement_key).first()
        if not row:
            raise HTTPException(400, "Сначала выполни достижение")
        raise HTTPException(400, "Награда уже получена")
    return {"ok": True, "reward": achievement["reward"]}


@app.post("/api/rescue-fund/claim")
async def claim_rescue_fund(request: Request):
    user = await current_user(request)
    database = db(request)
    now = int(time.time())
    uid = user["user_id"]
    changed = await database.prepare("""UPDATE users SET coins=coins+1000,rescue_fund_last_claim_at=?
        WHERE user_id=? AND coins<1000
        AND ? - COALESCE(rescue_fund_last_claim_at,0) >= 180
        AND NOT EXISTS (SELECT 1 FROM plates WHERE owner_id=?)""").bind(now, uid, now, uid).run()
    if int((changed.meta or {}).get("changes", 0)) != 1:
        row = await database.prepare("SELECT coins,rescue_fund_last_claim_at FROM users WHERE user_id=?").bind(uid).first()
        count = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
        if int(row.get("coins") or 0) >= 1000 or int(count["n"]) > 0:
            raise HTTPException(400, "Фонд спасения доступен, только если баланс меньше 1 000 монет и в коллекции нет номеров.")
        seconds = max(0, 180 - (now - int(row.get("rescue_fund_last_claim_at") or 0)))
        raise HTTPException(400, f"Повторно получить помощь можно через {seconds} сек.")
    return {"ok": True, "coins_added": 1000, "cooldown_seconds": 180}



STAR_PACKAGES = {
    "coins_5000": {"type": "coins", "coins": 50000, "stars": 25, "title": "50 000 рублей"},
    "coins_12000": {"type": "coins", "coins": 120000, "stars": 50, "title": "120 000 рублей"},
    "coins_35000": {"type": "coins", "coins": 350000, "stars": 100, "title": "350 000 рублей"},
    "plate_legendary": {"type": "plate", "coins": 0, "rarity": "Legendary", "stars": 300, "title": "Легендарный номер"},
    "plate_mythic": {"type": "plate", "coins": 0, "rarity": "Legendary", "stars": 500, "title": "Легендарный номер"},
}

@app.get("/api/plate-analysis")
async def plate_analysis(number: str, request: Request):
    await current_user(request)
    return analyze_standard_plate(number)


@app.get("/api/shop")
async def get_shop(request: Request):
    await current_user(request)
    return [{"id": key, **value} for key, value in STAR_PACKAGES.items() if key != "plate_mythic"]


@app.post("/api/shop/{package_id}/invoice")
async def create_star_invoice(package_id: str, request: Request):
    user = await current_user(request)
    package = STAR_PACKAGES.get(package_id)
    if not package or package_id == "plate_mythic":
        raise HTTPException(404, "Набор не найден")
    env = request.scope["env"]
    if not getattr(env, "BOT_TOKEN", None):
        raise HTTPException(503, "Оплата Telegram Stars ещё не настроена")
    uid = str(user["user_id"])
    if package["type"] == "plate":
        database = db(request)
        owned = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
        capacity = await database.prepare("SELECT inventory_slots,legendary_spins_pending FROM users WHERE user_id=?").bind(uid).first()
        reservations = await database.prepare("""SELECT COUNT(*) AS n FROM auction_bids b
            JOIN listings l ON l.id=b.listing_id WHERE b.bidder_id=? AND b.is_active=1
            AND b.reserved=1 AND l.listing_type='auction'""").bind(uid).first()
        if int(owned["n"])+int(capacity.get("legendary_spins_pending") or 0)+int(reservations["n"]) >= int(capacity.get("inventory_slots") or DEFAULT_COLLECTION_SLOTS):
            raise HTTPException(400, "Коллекция заполнена: освободи место или увеличь количество слотов.")
    payload = json.dumps({"user_id":uid,"package_id":package_id,"coins":int(package["coins"]),
        "nonce":hashlib.sha256(f"{uid}:{time.time_ns()}".encode()).hexdigest()[:24]},separators=(",",":"))
    result = await telegram_api(env,"createInvoiceLink",{
        "title":package["title"],
        "description":(f"Пополнение баланса на {package['coins']:,} рублей".replace(",", " ")
            if package["type"] == "coins" else f"Гарантированный номер редкости: {RARITY_RU.get(package['rarity'], package['rarity'])}"),
        "payload":payload,"provider_token":"","currency":"XTR",
        "prices":[{"label":package["title"],"amount":int(package["stars"])}]
    })
    if not result or not result.get("result"):
        raise HTTPException(502,"Не удалось создать счёт Telegram Stars")
    return {"invoice_url":result["result"]}


@app.get("/api/player/{player_id}")
async def get_public_player(player_id: str, request: Request):
    await current_user(request)
    database = db(request)
    player = await database.prepare("""SELECT u.user_id,u.username,u.photo_url,u.coins,u.total_spins,
        COALESCE(u.xp,0) AS xp,u.created_at,u.rare_plates,u.inventory_slots,
        (SELECT COUNT(*) FROM plates p WHERE p.owner_id=u.user_id) AS collection_count,
        COALESCE((SELECT json_group_object(rarity,amount) FROM (
            SELECT rarity,COUNT(*) AS amount FROM plates
            WHERE owner_id=u.user_id GROUP BY rarity
        )), '{}') AS rarities_json,
        (SELECT COUNT(*) FROM market_transactions WHERE seller_id=u.user_id) AS sales_count,
        (SELECT COALESCE(SUM(price),0) FROM market_transactions WHERE seller_id=u.user_id) AS sales_total,
        (SELECT COUNT(*) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_count,
        (SELECT COALESCE(SUM(price),0) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_total,
        (SELECT json_object('number',number,'rarity',rarity) FROM plates WHERE owner_id=u.user_id
            ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5
            WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC,
            id DESC LIMIT 1) AS best_plate_json
        FROM users u WHERE u.user_id=?""").bind(player_id).first()
    if not player:
        raise HTTPException(404, "Игрок не найден")
    rarities = json.loads(player.get("rarities_json") or "{}")
    best = json.loads(player["best_plate_json"]) if player.get("best_plate_json") else None
    return {
        "username": player["username"], "avatar_url": player.get("photo_url"),
        "coins": int(player.get("coins") or 0), "total_spins": int(player.get("total_spins") or 0),
        "rare_plates": int(player.get("rare_plates") or 0), "collection_count": int(player["collection_count"]),
        "collection_limit": int(player.get("inventory_slots") or DEFAULT_COLLECTION_SLOTS),
        "created_at": int(player.get("created_at") or 0),
        "rarities": {key: int(value) for key, value in rarities.items()},
        "sales_count": int(player["sales_count"]), "sales_total": int(player["sales_total"]),
        "purchases_count": int(player["purchases_count"]), "purchases_total": int(player["purchases_total"]),
        "best_plate": {"number": best["number"], "rarity": best["rarity"],
            "rarity_ru": RARITY_RU.get(best["rarity"], best["rarity"])} if best else None,
        **level_info(player.get("xp", 0))
    }


@app.get("/progress")
async def progress():
    return HTMLResponse(PROGRESS_HTML)


async def support_admin_message(env, token, admin_id, text_value, keyboard=None):
    payload = {"chat_id": int(admin_id), "text": text_value}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    return await telegram_api(env, "sendMessage", payload, token=token)


async def support_show_tickets(env, token, admin_id, status="active"):
    where = "status IN ('open','working')" if status == "active" else "status=?"
    params = [] if status == "active" else [status]
    query = f"SELECT id,user_id,username,status,created_at,updated_at FROM support_tickets WHERE {where} ORDER BY updated_at DESC LIMIT 20"
    statement = env.DB.prepare(query)
    if params:
        statement = statement.bind(*params)
    rows = await statement.all()
    tickets = rows.results or []
    counts = await env.DB.prepare(
        "SELECT status,COUNT(*) AS total FROM support_tickets GROUP BY status"
    ).all()
    totals = {row["status"]: int(row["total"]) for row in (counts.results or [])}
    title = "АКТИВНЫЕ" if status == "active" else ("НОВЫЕ" if status == "open" else "ЗАКРЫТЫЕ")
    lines = [f"🎧 NUMBER RUSH — {title}",
             f"Новые: {totals.get('open', 0)} · В работе: {totals.get('working', 0)} · Закрыты: {totals.get('closed', 0)}"]
    keyboard = []
    for ticket in tickets:
        label = "🟢" if ticket["status"] == "open" else ("🟡" if ticket["status"] == "working" else "⚫")
        name = str(ticket.get("username") or ticket["user_id"])
        lines.append(f"{label} #{ticket['id']} · {name}")
        keyboard.append([{"text": f"#{ticket['id']} · {name[:24]}", "callback_data": f"support:view:{ticket['id']}"}])
    if not tickets:
        lines.append("Заявок в этом разделе пока нет.")
    keyboard.append([
        {"text": "🆕 Новые", "callback_data": "support:list:open"},
        {"text": "🟡 Активные", "callback_data": "support:list:active"},
        {"text": "⚫ Закрытые", "callback_data": "support:list:closed"}
    ])
    await support_admin_message(env, token, admin_id, "\n".join(lines), keyboard)


@app.post("/telegram/support-webhook")
async def telegram_support_webhook(request: Request):
    env = request.scope["env"]
    expected_secret = getattr(env, "SUPPORT_BOT_WEBHOOK_SECRET", None)
    received_secret = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not expected_secret or not hmac.compare_digest(str(expected_secret), received_secret):
        raise HTTPException(403, "Forbidden")
    token = getattr(env, "SUPPORT_BOT_TOKEN", None)
    admin_id = str(getattr(env, "SUPPORT_ADMIN_CHAT_ID", "") or "")
    if not token or not admin_id:
        raise HTTPException(503, "Support bot is not configured")
    try:
        update = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректное обновление Telegram")

    callback = update.get("callback_query")
    if isinstance(callback, dict):
        callback_id = callback.get("id")
        sender_id = str((callback.get("from") or {}).get("id") or "")
        data = str(callback.get("data") or "")
        if sender_id != admin_id or not data.startswith("support:"):
            if callback_id:
                await telegram_api(env, "answerCallbackQuery", {"callback_query_id": callback_id, "text": "Нет доступа"}, token=token)
            return {"ok": True}
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        if action == "list":
            status = parts[2] if len(parts) > 2 else "active"
            if status not in ("active", "open", "closed"):
                status = "active"
            await support_show_tickets(env, token, admin_id, status)
        elif len(parts) > 2 and parts[2].isdigit():
            ticket_id = int(parts[2])
            ticket = await env.DB.prepare("SELECT * FROM support_tickets WHERE id=?").bind(ticket_id).first()
            if ticket:
                if action == "claim":
                    await env.DB.prepare("UPDATE support_tickets SET status='working',claimed_by=?,updated_at=? WHERE id=? AND status!='closed'").bind(sender_id, sender_id, int(time.time()), ticket_id).run()
                elif action == "close":
                    await env.DB.prepare("UPDATE support_tickets SET status='closed',closed_at=?,updated_at=? WHERE id=?").bind(int(time.time()), int(time.time()), ticket_id).run()
                elif action == "reopen":
                    await env.DB.prepare("UPDATE support_tickets SET status='open',closed_at=NULL,updated_at=? WHERE id=?").bind(int(time.time()), ticket_id).run()
                elif action == "view":
                    messages = await env.DB.prepare("SELECT COUNT(*) AS total FROM support_messages WHERE ticket_id=?").bind(ticket_id).first()
                    status_text = {"open": "Новая", "working": "В работе", "closed": "Закрыта"}.get(ticket["status"], ticket["status"])
                    text_value = (f"Заявка #{ticket_id}\nИгрок: {ticket.get('username') or 'Игрок'}\nTelegram ID: {ticket['user_id']}\n"
                                  f"Статус: {status_text}\nСообщений: {int((messages or {}).get('total', 0))}\n\n"
                                  "Чтобы ответить игроку, нажми «Ответить» на его пересланном сообщении в этом чате.")
                    actions = []
                    if ticket["status"] == "closed":
                        actions.append({"text": "↩️ Открыть", "callback_data": f"support:reopen:{ticket_id}"})
                    else:
                        if ticket["status"] == "open":
                            actions.append({"text": "🙋 Взять в работу", "callback_data": f"support:claim:{ticket_id}"})
                        actions.append({"text": "✅ Закрыть", "callback_data": f"support:close:{ticket_id}"})
                    actions.append({"text": "← К активным", "callback_data": "support:list:active"})
                    await support_admin_message(env, token, admin_id, text_value, [actions])
                if action in ("claim", "close", "reopen"):
                    await support_admin_message(env, token, admin_id, f"Статус заявки #{ticket_id} обновлён.")
                    await support_show_tickets(env, token, admin_id, "active")
            else:
                await support_admin_message(env, token, admin_id, "Заявка не найдена.")
        if callback_id:
            await telegram_api(env, "answerCallbackQuery", {"callback_query_id": callback_id}, token=token)
        return {"ok": True}

    message = update.get("message")
    if not isinstance(message, dict):
        return {"ok": True}
    sender = message.get("from") or {}
    chat = message.get("chat") or {}
    sender_id = str(sender.get("id") or "")
    chat_id = str(chat.get("id") or "")
    if not sender_id or not chat_id:
        return {"ok": True}

    text_value = str(message.get("text") or "")
    if sender_id == admin_id and chat_id == admin_id:
        command = text_value.split()[0].split("@")[0].lower() if text_value.startswith("/") else ""
        if command in ("/start", "/help"):
            await support_admin_message(env, token, admin_id,
                "Панель поддержки NUMBER RUSH\n/support — активные заявки\n/support new — новые\n/support closed — закрытые\n\nЧтобы ответить игроку, ответь (Reply) на его пересланное сообщение.")
            return {"ok": True}
        if command == "/support":
            section = text_value.split(maxsplit=1)[1].strip().lower() if len(text_value.split(maxsplit=1)) > 1 else "active"
            status = {"new": "open", "open": "open", "closed": "closed", "active": "active", "all": "active"}.get(section, "active")
            await support_show_tickets(env, token, admin_id, status)
            return {"ok": True}
        # Admin replies to the copied user message. The D1 mapping routes it privately.
        reply = message.get("reply_to_message") or {}
        replied_message_id = reply.get("message_id")
        if replied_message_id:
            route_row = await env.DB.prepare(
                "SELECT user_chat_id,ticket_id FROM support_messages WHERE admin_message_id=?"
            ).bind(int(replied_message_id)).first()
            if route_row:
                copied = await telegram_api(env, "copyMessage", {
                    "chat_id": route_row["user_chat_id"],
                    "from_chat_id": chat_id,
                    "message_id": int(message["message_id"]),
                }, token=token)
                if not copied:
                    raise HTTPException(502, "Не удалось отправить ответ пользователю")
                if route_row.get("ticket_id"):
                    await env.DB.prepare("UPDATE support_tickets SET updated_at=? WHERE id=?").bind(int(time.time()), route_row["ticket_id"]).run()
        return {"ok": True}

    if chat.get("type") != "private":
        return {"ok": True}
    if text_value.startswith("/start"):
        await telegram_api(env, "sendMessage", {
            "chat_id": chat_id,
            "text": "Это служба поддержки NUMBER RUSH. Напиши сюда свой вопрос — сообщение попадёт администратору. Ответ придёт в этот чат."
        }, token=token)
        return {"ok": True}

    username = sender.get("username") or sender.get("first_name") or "Игрок"
    now = int(time.time())
    ticket = await env.DB.prepare(
        "SELECT id FROM support_tickets WHERE user_id=? AND status!='closed' ORDER BY updated_at DESC LIMIT 1"
    ).bind(sender_id).first()
    if ticket:
        ticket_id = int(ticket["id"])
        await env.DB.prepare("UPDATE support_tickets SET updated_at=?,username=? WHERE id=?").bind(now, username, ticket_id).run()
    else:
        created = await env.DB.prepare(
            "INSERT INTO support_tickets (user_chat_id,user_id,username,status,created_at,updated_at) VALUES (?,?,?,'open',?,?) RETURNING id"
        ).bind(chat_id, sender_id, username, now, now).first()
        ticket_id = int(created["id"])
    user_label = f"🎧 Заявка #{ticket_id} · NUMBER RUSH\nОт: {username}\nTelegram ID: {sender_id}"
    notice = await telegram_api(env, "sendMessage", {
        "chat_id": int(admin_id),
        "text": user_label,
        "reply_markup": {"inline_keyboard": [[
            {"text": "Открыть заявку", "callback_data": f"support:view:{ticket_id}"},
            {"text": "🙋 Взять", "callback_data": f"support:claim:{ticket_id}"},
            {"text": "✅ Закрыть", "callback_data": f"support:close:{ticket_id}"}
        ]]}
    }, token=token)
    if not notice:
        raise HTTPException(502, "Не удалось уведомить администратора")
    copied = await telegram_api(env, "copyMessage", {
        "chat_id": int(admin_id),
        "from_chat_id": int(chat_id),
        "message_id": int(message["message_id"]),
    }, token=token)
    if not copied:
        raise HTTPException(502, "Не удалось передать сообщение поддержке")
    await env.DB.prepare("""INSERT OR REPLACE INTO support_messages
        (admin_message_id,user_chat_id,user_id,created_at,ticket_id)
        VALUES (?,?,?,?,?)""").bind(
            int(copied["result"]["message_id"]), chat_id, sender_id, now, ticket_id
        ).run()
    return {"ok": True}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    env = request.scope["env"]
    expected_secret = getattr(env, "TELEGRAM_WEBHOOK_SECRET", None)
    received_secret = request.headers.get("x-telegram-bot-api-secret-token", "")
    if not expected_secret or not hmac.compare_digest(str(expected_secret),received_secret):
        raise HTTPException(403,"Forbidden")
    try:
        update = await request.json()
    except Exception:
        raise HTTPException(400,"Некорректное обновление Telegram")
    database = env.DB

    pre_checkout = update.get("pre_checkout_query")
    if pre_checkout:
        valid = False
        error_message = "Счёт недействителен. Открой магазин и попробуй снова."
        try:
            payload = json.loads(pre_checkout.get("invoice_payload") or "{}")
            package_id = payload.get("package_id")
            package = STAR_PACKAGES.get(package_id)
            uid = str(payload.get("user_id") or "")
            valid = validate_star_payment(
                package_id, package, payload,
                sender_id=(pre_checkout.get("from") or {}).get("id"),
                currency=pre_checkout.get("currency"),
                total_amount=pre_checkout.get("total_amount"),
            )
            if valid and package["type"] == "plate":
                owned = await database.prepare("SELECT COUNT(*) AS n FROM plates WHERE owner_id=?").bind(uid).first()
                capacity = await database.prepare("SELECT inventory_slots,legendary_spins_pending FROM users WHERE user_id=?").bind(uid).first()
                reserved = await database.prepare("""SELECT COUNT(*) AS n FROM auction_bids b
                    JOIN listings l ON l.id=b.listing_id WHERE b.bidder_id=? AND b.is_active=1
                    AND b.reserved=1 AND l.listing_type='auction'""").bind(uid).first()
                valid = bool(capacity and int(owned["n"])+int(capacity.get("legendary_spins_pending") or 0)+int(reserved["n"]) < int(capacity.get("inventory_slots") or DEFAULT_COLLECTION_SLOTS))
        except Exception:
            valid = False
        await telegram_api(env,"answerPreCheckoutQuery",{
            "pre_checkout_query_id":pre_checkout["id"],"ok":valid,
            **({"error_message":error_message} if not valid else {})
        })
        return {"ok":True}

    message = update.get("message") or update.get("edited_message")
    if not message:
        return {"ok":True}
    payment = message.get("successful_payment")
    if payment:
        try:
            payload = json.loads(payment.get("invoice_payload") or "{}")
            package_id = payload.get("package_id")
            package = STAR_PACKAGES.get(package_id)
            uid = str(payload.get("user_id") or "")
            sender_id = str((message.get("from") or {}).get("id") or "")
            charge_id = payment.get("telegram_payment_charge_id")
            if not validate_star_payment(
                package_id, package, payload,
                sender_id=sender_id,
                currency=payment.get("currency"),
                total_amount=payment.get("total_amount"),
                charge_id=charge_id,
                require_charge_id=True,
            ):
                return {"ok":True}
            now = int(time.time())
            insert = database.prepare("""INSERT OR IGNORE INTO star_payments
                (telegram_charge_id,user_id,package_id,coins,stars,created_at)
                VALUES (?,?,?,?,?,?)""").bind(str(charge_id),uid,payload["package_id"],
                    int(package["coins"]),int(package["stars"]),now)
            if package["type"] == "coins":
                credit = database.prepare("""UPDATE users SET coins=coins+?
                    WHERE user_id=? AND changes()=1""").bind(int(package["coins"]),uid)
                results = await database.batch([insert,credit])
                processed = int((results[0].meta or {}).get("changes",0)) == 1
                credited = int((results[1].meta or {}).get("changes",0)) == 1
                if processed and not credited:
                    refund = await telegram_api(env,"refundStarPayment",{
                        "user_id":int(uid),"telegram_payment_charge_id":str(charge_id)})
                    success_text = ("Не удалось зачислить платёж. Деньги возвращены."
                        if refund else "Не удалось зачислить платёж. Обратись в поддержку для возврата.")
                else:
                    success_text = (f"Оплата прошла успешно! Начислено {int(package['coins']):,} рублей.".replace(",", " ")
                        if processed else "Этот платёж уже был обработан.")
            else:
                capacity_update = database.prepare("""UPDATE users SET legendary_spins_pending=COALESCE(legendary_spins_pending,0)+1
                    WHERE user_id=? AND changes()=1
                    AND (SELECT COUNT(*) FROM plates WHERE owner_id=?) + COALESCE(legendary_spins_pending,0)
                    + (SELECT COUNT(*) FROM auction_bids b JOIN listings l ON l.id=b.listing_id
                       WHERE b.bidder_id=? AND b.is_active=1 AND b.reserved=1 AND l.listing_type='auction')
                    < COALESCE(inventory_slots,?)""").bind(uid,uid,uid,DEFAULT_COLLECTION_SLOTS)
                results = await database.batch([insert,capacity_update])
                processed = int((results[0].meta or {}).get("changes",0)) == 1
                granted = int((results[1].meta or {}).get("changes",0)) == 1
                if processed and not granted:
                    refund = await telegram_api(env,"refundStarPayment",{
                        "user_id":int(uid),"telegram_payment_charge_id":str(charge_id)})
                    success_text = ("Коллекция заполнена. Оплата за номер возвращена."
                        if refund else "Коллекция заполнена. Не удалось автоматически оформить возврат; обратись в поддержку.")
                else:
                    success_text = ("Оплата прошла успешно! Легендарный спин готов. Вернись в NUMBER RUSH и нажми золотую кнопку «Легендарный спин»."
                        if granted else "Этот платёж уже был обработан.")
            await telegram_api(env,"sendMessage",{"chat_id":message["chat"]["id"],"text":success_text})
        except Exception as exc:
            # Do not acknowledge a charged payment when D1 processing failed.
            # Telegram retries non-2xx webhook deliveries; the charge-id primary
            # key makes the retry safe and prevents duplicate credit.
            print(f"Stars payment processing error: {exc}")
            raise HTTPException(500, "Не удалось обработать оплату. Telegram повторит доставку.") from exc
        return {"ok":True}

    sender = message.get("from") or {}
    chat = message.get("chat") or {}
    user_id = sender.get("id")
    chat_id = chat.get("id")
    if not user_id or not chat_id or not str(message.get("text","")).startswith("/start"):
        return {"ok":True}
    username = sender.get("username") or sender.get("first_name") or "Player"
    now = int(time.time())
    await database.prepare("""INSERT OR IGNORE INTO users
        (user_id,username,coins,spins,created_at) VALUES (?,?,1000,0,?)""").bind(
            str(user_id),str(username),now).run()
    await database.prepare("UPDATE users SET telegram_chat_id=?,username=? WHERE user_id=?").bind(
        str(chat_id),str(username),str(user_id)).run()
    await telegram_api(env,"sendMessage",{
        "chat_id":chat_id,
        "text":"Добро пожаловать в NUMBER RUSH! Нажми кнопку ниже, чтобы открыть игру.",
        "reply_markup":{"inline_keyboard":[[{
            "text":"🎮 Играть в NUMBER RUSH",
            "web_app":{"url":web_app_url(env)}
        }]]}
    })
    return {"ok":True}


@handler
async def on_scheduled(event, env, ctx):
    class ScheduledRequest:
        scope = {"env": env}

    await settle_due_auctions(ScheduledRequest())
    await deliver_market_notifications(env)


Default = asgi.entrypoint(app)
