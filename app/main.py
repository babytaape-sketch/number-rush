
import hashlib
import hmac
import json
import math
import os
import random
import secrets
import re
import sqlite3
import time
import threading
from pathlib import Path
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .plate_knowledge import analyze_standard_plate
from .leaderboard import LEADERBOARD_QUERY, build_rankings, build_best_plate_ranking


load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
DB_PATH = os.getenv("DATABASE_PATH", str(BASE_DIR / "number_rush.db"))
DEFAULT_COLLECTION_SLOTS = 10
MAX_COLLECTION_SLOTS = 40
INVENTORY_SLOT_PACK_SIZE = 5
INVENTORY_SLOT_PACK_PRICE = 300000
REGION_CHOICE_PRICE = 10000
DEV_MODE = os.getenv("DEV_MODE", "false").lower() == "true"
BOT_TOKEN = os.getenv("BOT_TOKEN", "")

app = FastAPI(title="NUMBER RUSH API")


# =========================================================
# РЕДКОСТИ И НАГРАДЫ
# =========================================================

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

RARITY_ORDER = [
    "Common",
    "Uncommon",
    "Rare",
    "Epic",
    "Legendary",
]

RARITY_REWARDS = {
    name: reward
    for name, chance, reward in RARITIES
}


# =========================================================
# БАЗА ДАННЫХ
# =========================================================

def db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    return con

def reserved_auction_slots(con, user_id):
    # Only the current leader reserves a collection slot.
    return int(con.execute(
        """SELECT COUNT(*) FROM auction_bids b
        JOIN listings l ON l.id=b.listing_id
        WHERE b.bidder_id=? AND b.is_active=1 AND b.reserved=1
          AND l.listing_type='auction'""",
        (str(user_id),)
    ).fetchone()[0])


def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id TEXT PRIMARY KEY,
            username TEXT NOT NULL DEFAULT 'Player',
            coins INTEGER NOT NULL DEFAULT 100,
            spins INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            last_free_spin_at INTEGER NOT NULL DEFAULT 0,
            total_spins INTEGER NOT NULL DEFAULT 0,
            rare_plates INTEGER NOT NULL DEFAULT 0,
            telegram_chat_id TEXT,
            free_spin_notified_for INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS plates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id TEXT NOT NULL,
            number TEXT NOT NULL,
            rarity TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate_id INTEGER NOT NULL UNIQUE,
            seller_id TEXT NOT NULL,
            price INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS market_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plate_id INTEGER NOT NULL,
            buyer_id TEXT NOT NULL,
            seller_id TEXT NOT NULL,
            price INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS auction_bids (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id INTEGER NOT NULL,
            bidder_id TEXT NOT NULL,
            max_bid INTEGER NOT NULL,
            created_at INTEGER NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            auto_bid INTEGER NOT NULL DEFAULT 1,
            reserved INTEGER NOT NULL DEFAULT 1,
            UNIQUE(listing_id, bidder_id)
        );

        CREATE TABLE IF NOT EXISTS auction_bid_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id INTEGER NOT NULL,
            bidder_id TEXT NOT NULL,
            amount INTEGER NOT NULL,
            is_auto INTEGER NOT NULL DEFAULT 1,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS star_payments (
            telegram_charge_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            package_id TEXT NOT NULL,
            coins INTEGER NOT NULL,
            stars INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS daily_task_progress (
            user_id TEXT NOT NULL,
            task_date TEXT NOT NULL,
            task_key TEXT NOT NULL,
            progress INTEGER NOT NULL DEFAULT 0,
            claimed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, task_date, task_key)
        );
        """)


init_db()

with db() as con:
    columns = [
        row["name"]
        for row in con.execute("PRAGMA table_info(users)").fetchall()
    ]

    if "rescue_fund_last_claim_at" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN rescue_fund_last_claim_at INTEGER NOT NULL DEFAULT 0")

    if "photo_url" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN photo_url TEXT")

    if "xp" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN xp INTEGER NOT NULL DEFAULT 0")

    if "last_free_spin_at" not in columns:
        con.execute(
            "ALTER TABLE users ADD COLUMN last_free_spin_at "
            "INTEGER NOT NULL DEFAULT 0"
        )

    if "total_spins" not in columns:
        con.execute(
            "ALTER TABLE users ADD COLUMN total_spins "
            "INTEGER NOT NULL DEFAULT 0"
        )

    if "bonus_spin_progress" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN bonus_spin_progress INTEGER NOT NULL DEFAULT 0")

    if "bonus_spins_pending" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN bonus_spins_pending INTEGER NOT NULL DEFAULT 0")

    if "legendary_spins_pending" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN legendary_spins_pending INTEGER NOT NULL DEFAULT 0")

    if "rare_plates" not in columns:
        con.execute(
            "ALTER TABLE users ADD COLUMN rare_plates "
            "INTEGER NOT NULL DEFAULT 0"
        )

    if "telegram_chat_id" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN telegram_chat_id TEXT")

    if "free_spin_notified_for" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN free_spin_notified_for INTEGER NOT NULL DEFAULT 0")

    if "daily_streak" not in columns:
        con.execute(
            "ALTER TABLE users ADD COLUMN daily_streak "
            "INTEGER NOT NULL DEFAULT 0"
        )

    if "last_daily_claim_date" not in columns:
        con.execute(
            "ALTER TABLE users ADD COLUMN last_daily_claim_date "
            "TEXT NOT NULL DEFAULT ''"
        )

    if "next_region_code" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN next_region_code TEXT")

    if "preferred_region_code" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN preferred_region_code TEXT")

    if "inventory_slots" not in columns:
        con.execute("ALTER TABLE users ADD COLUMN inventory_slots INTEGER NOT NULL DEFAULT 10")

    listing_columns = [row["name"] for row in con.execute("PRAGMA table_info(listings)").fetchall()]
    if "listing_type" not in listing_columns:
        con.execute("ALTER TABLE listings ADD COLUMN listing_type TEXT NOT NULL DEFAULT 'fixed'")
    if "auction_expires_at" not in listing_columns:
        con.execute("ALTER TABLE listings ADD COLUMN auction_expires_at INTEGER")
    if "auction_started_at" not in listing_columns:
        con.execute("ALTER TABLE listings ADD COLUMN auction_started_at INTEGER")
    if "auction_ends_at" not in listing_columns:
        con.execute("ALTER TABLE listings ADD COLUMN auction_ends_at INTEGER")
    if "auction_start_price" not in listing_columns:
        con.execute("ALTER TABLE listings ADD COLUMN auction_start_price INTEGER")
        con.execute("UPDATE listings SET auction_start_price=price WHERE listing_type='auction'")
    bid_columns = [row["name"] for row in con.execute("PRAGMA table_info(auction_bids)").fetchall()]
    if "reserved" not in bid_columns:
        con.execute("ALTER TABLE auction_bids ADD COLUMN reserved INTEGER NOT NULL DEFAULT 1")

    con.execute("""CREATE TABLE IF NOT EXISTS market_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        message TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        delivered_at INTEGER
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS app_migrations (migration_id TEXT PRIMARY KEY, applied_at INTEGER NOT NULL)""")
    escrow_migration = "release_outbid_auction_escrow_v1"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (escrow_migration,)).fetchone():
        for auction in con.execute("SELECT id FROM listings WHERE listing_type='auction'").fetchall():
            bids = con.execute(
                "SELECT * FROM auction_bids WHERE listing_id=? AND is_active=1 ORDER BY max_bid DESC, created_at ASC, id ASC",
                (auction["id"],)
            ).fetchall()
            leader_id = bids[0]["bidder_id"] if bids else None
            for bid in bids:
                if bid["bidder_id"] != leader_id and int(bid["reserved"]):
                    con.execute("UPDATE users SET coins=coins+? WHERE user_id=?", (bid["max_bid"], bid["bidder_id"]))
                    con.execute("UPDATE auction_bids SET reserved=0 WHERE id=?", (bid["id"],))
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (escrow_migration, int(time.time())))
    inventory_migration = "backfill_inventory_slots_for_existing_collections_v1"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (inventory_migration,)).fetchone():
        con.execute("""UPDATE users SET inventory_slots=MIN(40, MAX(10, ((
            SELECT COUNT(*) FROM plates WHERE plates.owner_id=users.user_id
        ) + 4) / 5 * 5))""")
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (inventory_migration, int(time.time())))
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", ("backfill_rare_plates_counter",)).fetchone():
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )"""
        )
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            ("backfill_rare_plates_counter", int(time.time()))
        )

    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", ("remove_initial_five_spins",)).fetchone():
        con.execute("UPDATE users SET spins=0")
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", ("remove_initial_five_spins", int(time.time())))

    # Preserve purchasing power after the economy rebalance, exactly once.
    economy_migration = "economy_rebalance_x10_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (economy_migration,)).fetchone():
        con.execute("UPDATE users SET coins=coins*10")
        con.execute("UPDATE listings SET price=price*10")
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (economy_migration, int(time.time())))

    xp_migration = "player_levels_initial_xp_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (xp_migration,)).fetchone():
        con.execute("""
            UPDATE users
            SET xp = total_spins * 10
                + rare_plates * 20
                + (SELECT COUNT(*) FROM market_transactions WHERE seller_id=users.user_id) * 15
                + (SELECT COUNT(*) FROM market_transactions WHERE buyer_id=users.user_id) * 5
        """)
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (xp_migration, int(time.time())))


DAILY_TASKS = [
    {"key": "spin_5", "title": "Сделать 5 прокруток", "description": "Используй бесплатные или платные прокрутки", "target": 5, "reward": 500},
    {"key": "sell_1", "title": "Продать 1 номер", "description": "Продай номер через рынок или быструю продажу", "target": 1, "reward": 400},
    {"key": "rare_1", "title": "Получить редкий номер", "description": "Получи номер редкости «Редкая» или выше", "target": 1, "reward": 800},
]


def daily_task_date(now=None):
    return time.strftime("%Y-%m-%d", time.gmtime(now or time.time()))


DAILY_STREAK_REWARDS = [1000, 1500, 2000, 2500, 3000, 3500, 5000]

MARKET_SELLER_FEE_RATE = 0.05


STAR_PACKAGES = {
    "coins_5000": {"type": "coins", "coins": 50000, "stars": 25, "title": "50 000 рублей"},
    "coins_12000": {"type": "coins", "coins": 120000, "stars": 50, "title": "120 000 рублей"},
    "coins_35000": {"type": "coins", "coins": 350000, "stars": 100, "title": "350 000 рублей"},
    "plate_legendary": {"type": "plate", "coins": 0, "rarity": "Legendary", "stars": 300, "title": "Легендарный номер"},
    # Legacy package retained for already-issued invoices; hidden from the shop listing.
    "plate_mythic": {"type": "plate", "coins": 0, "rarity": "Legendary", "stars": 500, "title": "Легендарный номер"},
}


class RegionChoicePurchase(BaseModel):
    region_code: str


@app.get("/api/region-choice/options")
def region_choice_options(authorization: str | None = Header(default=None)):
    current_user(authorization)
    all_regions = [
        {"code": code, "name": name}
        for name, codes in REGION_CHOICE_REGIONS.items()
        for code in codes
    ]
    return sorted(all_regions, key=lambda item: (len(item["code"]), item["code"], item["name"]))


@app.post("/api/region-choice/purchase")
def purchase_region_choice(payload: RegionChoicePurchase, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    code = str(payload.region_code).strip()
    available_codes = {code for codes in REGION_CHOICE_REGIONS.values() for code in codes}
    if code not in available_codes:
        raise HTTPException(400, "Выбери доступный код региона из списка.")
    region_name = next((name for name, codes in REGION_CHOICE_REGIONS.items() if code in codes), "Регион")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT coins FROM users WHERE user_id=?", (user["user_id"],)).fetchone()
        if row["coins"] < REGION_CHOICE_PRICE:
            con.rollback()
            raise HTTPException(400, "Недостаточно рублей. Нужно 10 000₽.")
        con.execute(
            "UPDATE users SET coins=coins-?, preferred_region_code=?, next_region_code=NULL WHERE user_id=?",
            (REGION_CHOICE_PRICE, code, user["user_id"])
        )
        new_balance = row["coins"] - REGION_CHOICE_PRICE
        con.commit()
    return {"success": True, "coins": new_balance, "region_code": code, "region_name": region_name, "price": REGION_CHOICE_PRICE}


@app.post("/api/region-choice/clear")
def clear_region_choice(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with db() as con:
        con.execute(
            "UPDATE users SET preferred_region_code=NULL, next_region_code=NULL WHERE user_id=?",
            (user["user_id"],)
        )
    return {"success": True, "preferred_region_code": None}

@app.post("/api/inventory-slots/purchase")
def purchase_inventory_slots(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT coins, inventory_slots FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()
        current_slots = int(row["inventory_slots"] or DEFAULT_COLLECTION_SLOTS)
        if current_slots >= MAX_COLLECTION_SLOTS:
            con.rollback()
            raise HTTPException(400, "Уже достигнут максимум — 40 слотов.")
        if row["coins"] < INVENTORY_SLOT_PACK_PRICE:
            con.rollback()
            raise HTTPException(400, "Недостаточно рублей. Нужно 300 000₽.")
        new_slots = min(MAX_COLLECTION_SLOTS, current_slots + INVENTORY_SLOT_PACK_SIZE)
        new_coins = int(row["coins"]) - INVENTORY_SLOT_PACK_PRICE
        con.execute(
            "UPDATE users SET coins=?, inventory_slots=? WHERE user_id=?",
            (new_coins, new_slots, uid)
        )
        con.commit()
    return {
        "success": True,
        "coins": new_coins,
        "inventory_slots": new_slots,
        "slots_added": new_slots - current_slots,
        "price": INVENTORY_SLOT_PACK_PRICE,
        "max_slots": MAX_COLLECTION_SLOTS,
    }


@app.get("/api/shop")
def get_shop(authorization: str | None = Header(default=None)):
    current_user(authorization)
    return [{"id": key, **value} for key, value in STAR_PACKAGES.items() if key != "plate_mythic"]


@app.post("/api/shop/{package_id}/invoice")
def create_star_invoice(package_id: str, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    package = STAR_PACKAGES.get(package_id)
    if not package:
        raise HTTPException(404, "Набор не найден")
    if package["type"] == "plate":
        with db() as con:
            count = con.execute(
                "SELECT COUNT(*) FROM plates WHERE owner_id=?",
                (user["user_id"],)
            ).fetchone()[0]
            capacity = con.execute(
                "SELECT inventory_slots, legendary_spins_pending FROM users WHERE user_id=?",
                (user["user_id"],)
            ).fetchone()
        if count + int(capacity["legendary_spins_pending"] or 0) + reserved_auction_slots(con, user["user_id"]) >= int(capacity["inventory_slots"] or DEFAULT_COLLECTION_SLOTS):
            raise HTTPException(400, "Коллекция заполнена: сначала освободи место или увеличь количество слотов.")
    if not BOT_TOKEN:
        raise HTTPException(503, "Оплата Stars временно недоступна")
    payload = json.dumps({
        "user_id": str(user["user_id"]),
        "package_id": package_id,
        "coins": package["coins"],
        "nonce": secrets.token_urlsafe(12)
    }, separators=(",", ":"))
    try:
        result = telegram_request("createInvoiceLink", {
            "title": package["title"],
            "description": (
                f"Пополнение баланса на {package['coins']:,} рублей".replace(",", " ")
                if package["type"] == "coins"
                else f"Гарантированный номер редкости: {RARITY_NAMES[package['rarity']]}"
            ),
            "payload": payload,
            "provider_token": "",
            "currency": "XTR",
            "prices": [{"label": package["title"], "amount": package["stars"]}]
        })
    except Exception as exc:
        print(f"Stars invoice error: {exc}")
        raise HTTPException(502, "Не удалось создать счёт Telegram Stars")
    if not result.get("ok") or not result.get("result"):
        raise HTTPException(502, "Telegram не создал счёт на оплату")
    return {"invoice_url": result["result"]}




@app.get("/api/daily-streak")
def get_daily_streak(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    today = daily_task_date()
    yesterday = time.strftime(
        "%Y-%m-%d",
        time.gmtime(time.time() - 86400)
    )

    with db() as con:
        row = con.execute(
            "SELECT daily_streak, last_daily_claim_date FROM users WHERE user_id=?",
            (user["user_id"],)
        ).fetchone()

    last_date = row["last_daily_claim_date"] or ""
    streak = int(row["daily_streak"])
    if last_date not in (today, yesterday):
        streak = 0

    next_day = (streak % 7) + 1
    return {
        "streak": streak,
        "next_day": next_day,
        "reward": DAILY_STREAK_REWARDS[next_day - 1],
        "claimed_today": last_date == today,
        "rewards": DAILY_STREAK_REWARDS,
    }


@app.post("/api/daily-streak/claim")
def claim_daily_streak(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    today = daily_task_date()
    yesterday = time.strftime(
        "%Y-%m-%d",
        time.gmtime(time.time() - 86400)
    )

    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT daily_streak, last_daily_claim_date FROM users WHERE user_id=?",
            (user["user_id"],)
        ).fetchone()

        last_date = row["last_daily_claim_date"] or ""
        if last_date == today:
            con.rollback()
            raise HTTPException(400, "Ежедневная награда уже получена.")

        streak = int(row["daily_streak"]) + 1 if last_date == yesterday else 1
        reward = DAILY_STREAK_REWARDS[(streak - 1) % 7]

        con.execute(
            """UPDATE users
            SET daily_streak=?, last_daily_claim_date=?, coins=coins+?, xp=xp+10
            WHERE user_id=?""",
            (streak, today, reward, user["user_id"])
        )
        con.commit()

    return {
        "ok": True,
        "streak": streak,
        "reward": reward,
        "next_day": (streak % 7) + 1,
    }


def update_daily_task(con, uid, task_key, now=None):
    task = next((item for item in DAILY_TASKS if item["key"] == task_key), None)
    if not task:
        return

    today = daily_task_date(now)
    con.execute(
        """INSERT OR IGNORE INTO daily_task_progress
        (user_id, task_date, task_key, progress, claimed)
        VALUES (?, ?, ?, 0, 0)""",
        (uid, today, task_key)
    )
    row = con.execute(
        """SELECT progress, claimed FROM daily_task_progress
        WHERE user_id=? AND task_date=? AND task_key=?""",
        (uid, today, task_key)
    ).fetchone()

    if row["claimed"] or row["progress"] >= task["target"]:
        return

    progress = min(task["target"], row["progress"] + 1)
    con.execute(
        """UPDATE daily_task_progress SET progress=?
        WHERE user_id=? AND task_date=? AND task_key=?""",
        (progress, uid, today, task_key)
    )


@app.get("/api/daily-tasks")
def get_daily_tasks(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    today = daily_task_date()

    with db() as con:
        for task in DAILY_TASKS:
            con.execute(
                """INSERT OR IGNORE INTO daily_task_progress
                (user_id, task_date, task_key, progress, claimed)
                VALUES (?, ?, ?, 0, 0)""",
                (user["user_id"], today, task["key"])
            )
        rows = con.execute(
            """SELECT task_key, progress, claimed FROM daily_task_progress
            WHERE user_id=? AND task_date=?""",
            (user["user_id"], today)
        ).fetchall()

    progress = {row["task_key"]: dict(row) for row in rows}
    return {
        "date": today,
        "tasks": [
            {
                **task,
                "progress": progress[task["key"]]["progress"],
                "completed": int(progress[task["key"]]["progress"]) >= task["target"],
                "claimed": bool(progress[task["key"]]["claimed"]),
            }
            for task in DAILY_TASKS
        ]
    }


@app.post("/api/daily-tasks/{task_key}/claim")
def claim_daily_task(task_key: str, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    task = next((item for item in DAILY_TASKS if item["key"] == task_key), None)
    if not task:
        raise HTTPException(404, "Задание не найдено")

    today = daily_task_date()
    with db() as con:
        row = con.execute(
            """SELECT progress, claimed FROM daily_task_progress
            WHERE user_id=? AND task_date=? AND task_key=?""",
            (user["user_id"], today, task_key)
        ).fetchone()

        if not row or row["progress"] < task["target"]:
            raise HTTPException(400, "Сначала выполни задание")
        if row["claimed"]:
            raise HTTPException(400, "Награда уже получена")

        claimed_update = con.execute(
            """UPDATE daily_task_progress SET claimed=1
            WHERE user_id=? AND task_date=? AND task_key=? AND claimed=0""",
            (user["user_id"], today, task_key)
        )
        if claimed_update.rowcount != 1:
            raise HTTPException(400, "Награда уже получена")
        con.execute(
            "UPDATE users SET coins=coins+?, xp=xp+10 WHERE user_id=?",
            (task["reward"], user["user_id"])
        )

    return {"ok": True, "reward": task["reward"]}


# =========================================================
# ДОСТИЖЕНИЯ
# =========================================================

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
def get_achievements(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]

    with db() as con:
        stats = con.execute(
            "SELECT coins, total_spins, rare_plates FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()
        sales = con.execute(
            "SELECT COUNT(*) n FROM market_transactions WHERE seller_id=?",
            (uid,)
        ).fetchone()["n"]

        values = {
            "coins": int(stats["coins"]),
            "total_spins": int(stats["total_spins"]),
            "rare_plates": int(stats["rare_plates"]),
            "sales": int(sales),
        }

        con.execute(
            """CREATE TABLE IF NOT EXISTS user_achievements (
                user_id TEXT NOT NULL,
                achievement_key TEXT NOT NULL,
                unlocked_at INTEGER NOT NULL,
                claimed INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, achievement_key)
            )"""
        )

        for achievement in ACHIEVEMENTS:
            if values[achievement["stat"]] >= achievement["target"]:
                con.execute(
                    """INSERT OR IGNORE INTO user_achievements
                    (user_id, achievement_key, unlocked_at, claimed)
                    VALUES (?, ?, ?, 0)""",
                    (uid, achievement["key"], int(time.time()))
                )

        rows = con.execute(
            "SELECT achievement_key, unlocked_at, claimed FROM user_achievements WHERE user_id=?",
            (uid,)
        ).fetchall()

    saved = {row["achievement_key"]: dict(row) for row in rows}
    return {
        "achievements": [
            {
                **achievement,
                "progress": achievement["target"] if achievement["key"] in saved else min(
                    values[achievement["stat"]], achievement["target"]
                ),
                "completed": achievement["key"] in saved,
                "claimed": bool(saved.get(achievement["key"], {}).get("claimed", 0)),
            }
            for achievement in ACHIEVEMENTS
        ]
    }


@app.post("/api/achievements/{achievement_key}/claim")
def claim_achievement(achievement_key: str, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    achievement = next((item for item in ACHIEVEMENTS if item["key"] == achievement_key), None)
    if not achievement:
        raise HTTPException(404, "Достижение не найдено")

    with db() as con:
        row = con.execute(
            """SELECT claimed FROM user_achievements
            WHERE user_id=? AND achievement_key=?""",
            (user["user_id"], achievement_key)
        ).fetchone()

        if not row:
            raise HTTPException(400, "Сначала выполни достижение")
        if row["claimed"]:
            raise HTTPException(400, "Награда уже получена")

        updated = con.execute(
            """UPDATE user_achievements SET claimed=1
            WHERE user_id=? AND achievement_key=? AND claimed=0""",
            (user["user_id"], achievement_key)
        )
        if updated.rowcount != 1:
            raise HTTPException(400, "Награда уже получена")

        con.execute(
            "UPDATE users SET coins=coins+?, xp=xp+25 WHERE user_id=?",
            (achievement["reward"], user["user_id"])
        )

    return {"ok": True, "reward": achievement["reward"]}


# =========================================================
# TELEGRAM АВТОРИЗАЦИЯ
# =========================================================

def validate_init_data(raw: str):
    if DEV_MODE:
        return {
            "id": 10001,
            "first_name": "Demo Player",
            "username": "demo"
        }

    if not BOT_TOKEN:
        raise HTTPException(500, "BOT_TOKEN is not configured")

    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        received_hash = pairs.pop("hash")
        auth_date = int(pairs.get("auth_date", "0"))

        if time.time() - auth_date > 86400:
            raise ValueError("initData expired")

        data_check = "\n".join(
            f"{k}={v}" for k, v in sorted(pairs.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            BOT_TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated = hmac.new(
            secret_key,
            data_check.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated, received_hash):
            raise ValueError("bad signature")

        return json.loads(pairs["user"])

    except Exception:
        raise HTTPException(401, "Invalid Telegram initData")


def current_user(authorization: str | None):
    raw = (authorization or "").removeprefix("tma ").strip()

    if not raw and not DEV_MODE:
        raise HTTPException(401, "Open this app from Telegram")

    user = validate_init_data(raw)

    uid = str(user.get("id", "demo"))
    username = (
        user.get("username")
        or user.get("first_name")
        or "Player"
    )

    with db() as con:
        con.execute(
            """
            INSERT OR IGNORE INTO users
            (user_id, username, coins, spins, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (uid, username, 1000, 0, int(time.time()))
        )

        con.execute(
            "UPDATE users SET username=?, photo_url=COALESCE(?, photo_url) WHERE user_id=?",
            (username, user.get("photo_url"), uid)
        )

        row = con.execute(
            "SELECT * FROM users WHERE user_id=?",
            (uid,)
        ).fetchone()

    return row


# =========================================================
# ГЕНЕРАТОР НОМЕРОВ
# =========================================================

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
    "НОТ", "ВОТ", "ТАМ", "ОСА", "МУР",
    "СРУ", "МНУ", "ГНУ", "ОРУ"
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


def region_digit_match_kind(digits, region_code):
    """Only an exact match to the selected region code counts."""
    region_code = str(region_code or "").strip()
    if not re.fullmatch(r"\d{2,3}", region_code) or not re.fullmatch(r"\d{3}", str(digits)):
        return None
    return "exact" if str(digits) == region_code.zfill(3) else None


def _rarity_rank(rarity):
    return RARITY_ORDER.index(rarity)


def _rarity_from_rank(rank):
    return RARITY_ORDER[min(max(rank, 0), len(RARITY_ORDER) - 1)]


def classify_plate(letters, digits, region_code):
    """Classify independent digit, letter and region features without double counting."""
    letters = str(letters or "").upper()
    digits = str(digits or "")
    region_code = str(region_code or "").strip()

    if not re.fullmatch(r"[АВЕКМНОРСТУХ]{3}", letters) or not re.fullmatch(r"\d{3}", digits):
        return "Common"

    special = is_special_series(letters, region_code)
    # 000 is deliberately excluded from the collectible rarity ladder.
    if digits == "000":
        return "Common"

    triple_digits = len(set(digits)) == 1
    triple_letters = len(set(letters)) == 1

    # Three identical letters together with three identical digits are Legendary,
    # regardless of whether the letter series is assigned to this region.
    if triple_digits and triple_letters:
        return "Legendary"

    mirror_digits = digits[0] == digits[2]
    mirror_letters = letters[0] == letters[2]
    adjacent_digit_pair = digits[0] == digits[1] or digits[1] == digits[2]
    adjacent_letter_pair = letters[0] == letters[1] or letters[1] == letters[2]

    # Confirmed special series in its assigned region plus a strong digit pattern.
    if special and digits in SPECIAL_DIGITS:
        return "Legendary"

    # A triple in either symbol group is independently Epic.
    if triple_digits or triple_letters or digits in SPECIAL_DIGITS:
        base = "Epic"
    elif digits == "001":
        # Strong market-recognized first-number pattern.
        base = "Rare"
    elif digits in LADDER_DIGITS:
        base = "Rare" if has_rare_letter_feature(letters) or mirror_letters else "Uncommon"
    elif mirror_digits or mirror_letters:
        base = "Rare"
    elif adjacent_digit_pair or adjacent_letter_pair:
        base = "Uncommon"
    else:
        base = "Common"

    # A repeated letter pair together with a repeated digit pair is at least Rare.
    # This combines two independent visual features (e.g. В008ВР 08).
    repeated_letters = len(set(letters)) < 3
    repeated_digits = len(set(digits)) < 3
    if repeated_letters and repeated_digits and digits != "000":
        if _rarity_rank(base) < _rarity_rank("Rare"):
            base = "Rare"

    # An exact match between the three digits and the selected region code
    # is an additional rarity factor when either letters or digits repeat.
    exact_region_match = region_digit_match_kind(digits, region_code) == "exact"
    if exact_region_match and (repeated_letters or repeated_digits):
        if _rarity_rank(base) < _rarity_rank("Rare"):
            base = "Rare"

    # These four word series are at least Rare (except 000); strong patterns can rank higher.
    if letters in RARE_WITH_PLAIN_DIGITS and digits != "000":
        if _rarity_rank(base) < _rarity_rank("Rare"):
            base = "Rare"

    # Exact three-digit region match (e.g. 041 for region 41) is at least Uncommon.
    # It must never be classified as an ordinary plate, even when the letters are plain.
    if digits == region_code.zfill(3) and _rarity_rank(base) < _rarity_rank("Uncommon"):
        base = "Uncommon"

    return base


# Reclassify existing plates: only the selected region's exact code matches.
with db() as con:
    migration_id = "exact_selected_region_code_only_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            con.execute(
                "UPDATE plates SET rarity=? WHERE id=?",
                (classify_plate(letters, digits, region_code), row["id"])
            )
        con.execute("""
            UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary')
            )
        """)
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            (migration_id, int(time.time()))
        )


# Recalculate every stored plate under the unified digit/letter/region classifier.
with db() as con:
    migration_id = "unified_letter_and_region_rarity_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            new_rarity = classify_plate(letters, digits, region_code)
            con.execute("UPDATE plates SET rarity=? WHERE id=?", (new_rarity, row["id"]))
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


# Reclassify existing plates after making selected word series Rare with plain digits.
with db() as con:
    migration_id = "rare_word_series_minimum_rare_2026_11_v2"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            con.execute(
                "UPDATE plates SET rarity=? WHERE id=?",
                (classify_plate(letters, digits, region_code), row["id"])
            )
        con.execute("""
            UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary')
            )
        """)
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            (migration_id, int(time.time()))
        )


# OVE 77 is not a special Legendary series; recalculate existing plates.
with db() as con:
    migration_id = "remove_ove_77_legendary_series_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute(
            "SELECT id, number FROM plates WHERE rarity='Legendary' AND number LIKE '%ОВЕ 77'"
        ).fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if letters == "ОВЕ" and region_code == "77":
                new_rarity = classify_plate(letters, digits, region_code)
                con.execute("UPDATE plates SET rarity=? WHERE id=?", (new_rarity, row["id"]))
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


# Historical letter series are Legendary only with a special digit pattern.
with db() as con:
    migration_id = "require_special_digits_for_historical_legendary_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, owner_id, number FROM plates WHERE rarity='Legendary'").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if is_special_series(letters, region_code) and digits not in BEAUTIFUL_DIGITS:
                new_rarity = classify_plate(letters, digits, region_code)
                con.execute("UPDATE plates SET rarity=? WHERE id=?", (new_rarity, row["id"]))
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


# Reclassify existing non-special 777 plates: triple digits are Epic, not Legendary.
with db() as con:
    migration_id = "reclassify_non_special_777_as_epic_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, owner_id, number FROM plates WHERE rarity='Legendary'").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if digits == "777" and not is_special_series(letters, region_code):
                con.execute("UPDATE plates SET rarity='Epic' WHERE id=?", (row["id"],))
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


# АКР 177 is not a verified special series: remove its special rarity for existing plates too.
with db() as con:
    migration_id = "remove_unverified_akr_177_special_series_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute(
            "SELECT id, number FROM plates WHERE rarity='Legendary' AND number LIKE '%АКР 177'"
        ).fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if letters == "АКР" and region_code == "177":
                con.execute(
                    "UPDATE plates SET rarity=? WHERE id=?",
                    (classify_plate(letters, digits, region_code), row["id"])
                )
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


def get_legacy_plate_tags(letters, digits, region_code=None):
    """Keep the original compact feature count for the in-game price formula."""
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
    # Последние две одинаковые цифры у круглой сотни — часть того же признака.
    # Не начисляем за них второй бонус в общем счётчике особенностей.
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


def get_plate_tags(letters, digits, region_code=None):
    """Return every applicable, non-duplicated structural and contextual feature."""
    region_code = str(region_code or "").strip()
    number = f"{letters[0]}{digits}{letters[1:]} {region_code}".strip()
    analysis = analyze_standard_plate(number)
    tags = []

    if analysis.get("supported"):
        digit_patterns = analysis.get("digit_patterns", [])
        letter_patterns = analysis.get("letter_patterns", [])
        tags.extend(digit_patterns)
        tags.extend(letter_patterns)
        if digits in SPECIAL_DIGITS and len(set(digits)) > 1 and not digits.endswith("00"):
            tags.append(f"Особая числовая комбинация ({digits})")

        lexical = analysis.get("lexical")
        if lexical and lexical.get("reading") and lexical.get("confidence") in {"high", "medium"}:
            reading = lexical["reading"].strip()
            meaning = lexical.get("meaning", "").strip()
            label = f"Буквенное сочетание: «{reading}»"
            if meaning:
                label += f" — {meaning}"
            tags.append(label)

        if analysis.get("historical_associations"):
            tags.append("Есть историческая ассоциация серии (не текущий статус ведомства)")

        # Keep region identity distinct from digit-pattern labels.
        if analysis.get("region"):
            tags.append(f"Регион: {analysis['region']} (код {region_code})")
        if region_code and digits == region_code:
            tags.append("Цифры полностью совпадают с кодом региона")
        elif len(region_code) == 2 and digits == region_code.zfill(3):
            tags.append("Цифры совпадают с кодом региона с ведущим нулём")

    match_kind = region_digit_match_kind(digits, region_code)
    has_exact_region_tag = any("совпадают с кодом региона" in tag.lower() for tag in tags)
    if match_kind == "exact" and not has_exact_region_tag:
        tags.append("Цифры совпадают с кодом региона")
    elif match_kind == "same_region_family":
        tags.append("Цифры совпадают с другим кодом этого же региона")

    # Retain established game-specific series labels, without generic duplicate pair labels.
    if region_code and is_special_series(letters, region_code):
        tags.append("Специальная серия")
    elif letters in SPECIAL_SERIES:
        tags.append("Известная серия")
    if letters in GOLD_SERIES and "Три одинаковые буквы" not in tags:
        tags.append("Тройные буквы")
    # Word-series classification is an independent game feature.
    # Keep it visible even when lexical analysis also recognizes the letters.
    if letters in WORD_SERIES:
        tags.append("Словесная серия")
    if letters == "МУР":
        tags.append("МУР — Московский уголовный розыск")

    # Preserve order while removing duplicate labels.
    return list(dict.fromkeys(tags))


def get_number_features(number):
    """
    Определяет характеристики номера.
    Работает и со старыми номерами из базы данных.
    """

    try:
        parts = number.strip().split()

        if len(parts) != 2:
            return []

        body = parts[0]
        region_code = parts[1]

        if len(body) != 6:
            return []

        letters = body[0] + body[4:6]
        digits = body[1:4]

        if not re.fullmatch(r"[АВЕКМНОРСТУХ]{3}", letters):
            return []

        if not re.fullmatch(r"\d{3}", digits):
            return []

        return get_plate_tags(letters, digits, region_code)

    except Exception:
        return []


@app.get("/api/plate-analysis")
def plate_analysis(number: str, authorization: str | None = Header(default=None)):
    current_user(authorization)
    return analyze_standard_plate(number)


def calculate_plate_value(number, rarity):
    """Детерминированная оценка с учётом редкости и особенностей номера."""
    base_values = {
        "Common": 504, "Uncommon": 1008, "Rare": 2016,
        "Epic": 4200, "Legendary": 11200, "Mythic": 11200
    }
    parts = str(number).strip().split()
    if len(parts) != 2 or len(parts[0]) != 6:
        return base_values.get(rarity, 90)
    body, region = parts
    letters = body[0] + body[4:6]
    digits = body[1:4]
    value = float(base_values.get(rarity, 90))
    tags = get_plate_tags(letters, digits, region)

    if len(set(digits)) == 1:
        value *= 1.5646
    elif digits in SPECIAL_DIGITS:
        value *= 2.2
    elif digits in LADDER_DIGITS:
        value *= 1.423
    elif digits[0] == digits[2]:
        value *= 1.39
    elif digits[0] == digits[1] or digits[1] == digits[2]:
        value *= 1.18
    if digits in {"007", "100", "777", "888", "999"}:
        value *= 1.145

    if letters in SPECIAL_SERIES and region in SPECIAL_SERIES[letters]:
        value *= 1.98
    elif letters in GOLD_SERIES:
        value *= 1.8
    elif letters in WORD_SERIES:
        value *= 1.32
    elif len(set(letters)) == 1:
        value *= 1.6
    elif letters[0] == letters[1] or letters[1] == letters[2]:
        value *= 1.2

    if region_digit_match_kind(digits, region):
        value *= 1.15

    region_name = next((name for name, codes in REGIONS.items() if region in codes), "")
    region_weight = REGION_WEIGHTS.get(region_name, 1)
    value *= 1 + min(region_weight, 12) * 0.025
    if len(region) == 3:
        value *= 1.12
    if region in {"77", "97", "99", "177", "197", "199", "777", "799"}:
        value *= 1.2

    value *= 1 + min(len(get_legacy_plate_tags(letters, digits, region)), 5) * 0.056
    return max(100, int(round(value / 50) * 50))


def calculate_quick_sell_price(number, rarity):
    return max(5, int(calculate_plate_value(number, rarity) * 0.70))


# =========================================================
# ГЕНЕРАЦИЯ НОМЕРОВ ПОД КОНКРЕТНУЮ РЕДКОСТЬ
# =========================================================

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

    if rarity == "Legendary":
        # Легендарные номера остаются привязаны к подтверждённым специальным сериям.
        if forced_region_code:
            compatible = [series for series, codes in SPECIAL_SERIES.items() if region_code in codes]
            if not compatible:
                raise ValueError("No Legendary series for selected region")
            letters = random.choice(compatible)
        else:
            letters, region_code, region_name = pick_special_series()
        digits = random.choice(sorted(SPECIAL_DIGITS))

    else:
        # Широкая генерация: все допустимые буквы и цифры, а редкость
        # определяется единым классификатором, а не узким пулом шаблонов.
        # Небольшой региональный уклон сохранён для обычных прокруток.
        for _attempt in range(20000):
            letters = random_letters()
            digits = random_digits()

            if not forced_rarity and random.random() < 0.10:
                region_family = next(
                    (codes for name, codes in REGIONS.items() if region_code in codes),
                    [region_code]
                )
                matching_digits = sorted(
                    {str(code).zfill(3) for code in region_family} - {"000"}
                )
                if matching_digits:
                    digits = random.choice(matching_digits)

            candidate_rarity = classify_plate(letters, digits, region_code)
            if candidate_rarity == rarity:
                break
        else:
            # Страховочный выход для крайне редких сочетаний.
            if rarity == "Epic":
                digits = random.choice(sorted(SPECIAL_DIGITS))
                letters = random_letters()
            elif rarity == "Rare":
                digits = random.choice(["001", "101", "202", "303", "404", "505", "606", "707", "808", "909"])
                letters = random_letters()
            elif rarity == "Uncommon":
                digits = random.choice(["110", "112", "122", "211", "221", "233", "344", "455", "566", "677", "788", "899"])
                letters = random_letters()
            else:
                letters = random_letters(ordinary=True)
                digits = random_digits()

    # 000 исключён из коллекции независимо от способа генерации.
    if digits == "000":
        return generate_plate_details(forced_rarity, forced_region_code)

    actual_rarity = classify_plate(letters, digits, region_code)
    if not forced_rarity:
        rarity = actual_rarity

    if actual_rarity != rarity:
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


def generate_plate():
    return generate_plate_details()["number"]


# =========================================================
# ОСНОВНЫЕ СТРАНИЦЫ
# =========================================================

@app.get("/")
def home():
    return FileResponse(
        WEB_DIR / "index.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@app.get("/health")
def health():
    # Read-only database check: does not modify player data or schema.
    with db() as con:
        con.execute("SELECT 1").fetchone()
    return {"ok": True, "service": "NUMBER RUSH", "database": "connected"}


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


# =========================================================
# УРОВНИ ИГРОКОВ
# =========================================================

def player_level_info(xp):
    xp = max(0, int(xp or 0))
    level = 1
    while level < 100 and xp >= 50 * level * (level + 1):
        level += 1
    current_floor = 50 * (level - 1) * level
    next_floor = 50 * level * (level + 1)
    titles = [
        (1, "Новичок"), (5, "Любитель номеров"), (10, "Коллекционер"),
        (15, "Знаток дорог"), (20, "Эксперт"), (30, "Мастер номеров"),
        (40, "Ветеран"), (50, "Легенда NUMBER RUSH")
    ]
    title = max((name for required, name in titles if level >= required), key=lambda x: next(required for required, name in titles if name == x))
    return {
        "level": level,
        "title": title,
        "xp": xp,
        "level_xp": xp - current_floor,
        "next_level_xp": next_floor - current_floor if level < 100 else 0,
        "xp_to_next": max(0, next_floor - xp) if level < 100 else 0,
        "progress_percent": min(100, int((xp - current_floor) * 100 / max(1, next_floor - current_floor))) if level < 100 else 100,
    }


# =========================================================
# ПРОФИЛЬ ИГРОКА
# =========================================================

@app.get("/api/me")
def me(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    now = int(time.time())
    uid = user["user_id"]

    with db() as con:
        row = con.execute(
            """SELECT u.last_free_spin_at, u.total_spins, u.bonus_spin_progress,
                u.bonus_spins_pending, u.legendary_spins_pending, u.xp,
                u.next_region_code, u.preferred_region_code, u.inventory_slots, u.rescue_fund_last_claim_at,
                (SELECT COUNT(*) FROM plates WHERE owner_id=u.user_id) AS collection_count,
                (SELECT number FROM plates WHERE owner_id=u.user_id
                    ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5
                    WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC,
                    id DESC LIMIT 1) AS rarest_number,
                (SELECT rarity FROM plates WHERE owner_id=u.user_id
                    ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5
                    WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC,
                    id DESC LIMIT 1) AS rarest_rarity,
                (SELECT COUNT(*) FROM market_transactions WHERE seller_id=u.user_id) AS sales_count,
                (SELECT COUNT(*) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_count
            FROM users u WHERE u.user_id=?""", (uid,)
        ).fetchone()

    level_info = player_level_info(row["xp"])
    seconds_left = max(0, 86400 - (now - row["last_free_spin_at"]))
    return {
        "id": uid, "username": user["username"], "coins": user["coins"],
        "spins": user["spins"], "total_spins": row["total_spins"],
        "collection_count": int(row["collection_count"]), "collection_limit": int(row["inventory_slots"] or DEFAULT_COLLECTION_SLOTS), "created_at": user["created_at"],
        "rarest_plate": ({"number": row["rarest_number"], "rarity": row["rarest_rarity"]} if row["rarest_number"] else None),
        "purchases_count": int(row["purchases_count"]), "sales_count": int(row["sales_count"]),
        **level_info,
        "free_spin_available": seconds_left == 0,
        "free_spin_seconds": seconds_left,
        "bonus_spin_progress": int(row["bonus_spin_progress"]),
        "bonus_spins_pending": int(row["bonus_spins_pending"]),
        "legendary_spins_pending": int(row["legendary_spins_pending"] or 0),
        "next_region_code": row["next_region_code"],
        "preferred_region_code": row["preferred_region_code"],
        "rescue_fund_seconds": max(0, 180 - (now - int(user["rescue_fund_last_claim_at"] or 0)))
    }


@app.post("/api/rescue-fund/claim")
def claim_rescue_fund(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    now = int(time.time())
    uid = user["user_id"]
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT coins, rescue_fund_last_claim_at FROM users WHERE user_id=?", (uid,)).fetchone()
        plate_count = con.execute("SELECT COUNT(*) n FROM plates WHERE owner_id=?", (uid,)).fetchone()["n"]
        if int(row["coins"]) >= 1000 or plate_count > 0:
            con.rollback()
            raise HTTPException(400, "Фонд спасения доступен, только если баланс меньше 1 000 монет и в коллекции нет номеров.")
        seconds_left = max(0, 180 - (now - int(row["rescue_fund_last_claim_at"] or 0)))
        if seconds_left:
            con.rollback()
            raise HTTPException(400, f"Повторно получить помощь можно через {seconds_left} сек.")
        con.execute("UPDATE users SET coins=coins+1000, rescue_fund_last_claim_at=? WHERE user_id=?", (now, uid))
        con.commit()
    return {"ok": True, "coins_added": 1000, "cooldown_seconds": 180}


# =========================================================
# РЕЙТИНГ ИГРОКОВ
# =========================================================

@app.get("/api/leaderboard")
def get_leaderboard(authorization: str | None = Header(default=None)):
    user = current_user(authorization)

    with db() as con:
        ranked_rows = con.execute(LEADERBOARD_QUERY, (user["user_id"],)).fetchall()
        plate_rows = con.execute(
            """SELECT p.owner_id, p.number, p.rarity, u.username, u.photo_url
            FROM plates p JOIN users u ON u.user_id=p.owner_id ORDER BY p.id ASC"""
        ).fetchall()

    rankings, total_players = build_rankings(ranked_rows, user["user_id"], player_level_info)
    best_plate = build_best_plate_ranking(plate_rows, user["user_id"], calculate_plate_value, RARITY_NAMES)
    return {**rankings, "best_plate": best_plate, "total_players": total_players}


@app.get("/api/player/{player_id}")
def get_public_player(player_id: str, authorization: str | None = Header(default=None)):
    current_user(authorization)
    with db() as con:
        player = con.execute(
            """SELECT u.user_id, u.username, u.photo_url, u.coins, u.total_spins,
                COALESCE(u.xp, 0) AS xp, u.created_at, u.rare_plates, u.inventory_slots,
                (SELECT COUNT(*) FROM plates p WHERE p.owner_id=u.user_id) AS collection_count,
                COALESCE((SELECT json_group_object(rarity, amount) FROM (
                    SELECT rarity, COUNT(*) AS amount FROM plates
                    WHERE owner_id=u.user_id GROUP BY rarity
                )), '{}') AS rarities_json,
                (SELECT COUNT(*) FROM market_transactions WHERE seller_id=u.user_id) AS sales_count,
                (SELECT COALESCE(SUM(price), 0) FROM market_transactions WHERE seller_id=u.user_id) AS sales_total,
                (SELECT COUNT(*) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_count,
                (SELECT COALESCE(SUM(price), 0) FROM market_transactions WHERE buyer_id=u.user_id) AS purchases_total,
                (SELECT json_object('number', number, 'rarity', rarity) FROM plates
                    WHERE owner_id=u.user_id
                    ORDER BY CASE rarity WHEN 'Mythic' THEN 5 WHEN 'Legendary' THEN 5
                    WHEN 'Epic' THEN 4 WHEN 'Rare' THEN 3 WHEN 'Uncommon' THEN 2 ELSE 1 END DESC,
                    id DESC LIMIT 1) AS best_plate_json
            FROM users u WHERE u.user_id=?""",
            (player_id,)
        ).fetchone()
        if not player:
            raise HTTPException(404, "Игрок не найден")

    rarities = json.loads(player["rarities_json"] or "{}")
    best = json.loads(player["best_plate_json"]) if player["best_plate_json"] else None
    level = player_level_info(player["xp"])
    return {
        "username": player["username"],
        "avatar_url": player["photo_url"],
        "coins": int(player["coins"] or 0),
        "total_spins": int(player["total_spins"] or 0),
        "rare_plates": int(player["rare_plates"] or 0),
        "collection_count": int(player["collection_count"]),
        "collection_limit": int(player["inventory_slots"] or DEFAULT_COLLECTION_SLOTS),
        "created_at": int(player["created_at"] or 0),
        "rarities": {key: int(value) for key, value in rarities.items()},
        "sales_count": int(player["sales_count"]),
        "sales_total": int(player["sales_total"]),
        "purchases_count": int(player["purchases_count"]),
        "purchases_total": int(player["purchases_total"]),
        "best_plate": {
            "number": best["number"], "rarity": best["rarity"],
            "rarity_ru": RARITY_NAMES.get(best["rarity"], best["rarity"])
        } if best else None,
        **level
    }



# =========================================================
# ПРОКРУТКА
# =========================================================

@app.post("/api/spin")
def spin(free: bool = False, bonus: bool = False, legendary: bool = False, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]
    now = int(time.time())

    with db() as con:
        con.execute("BEGIN IMMEDIATE")

        row = con.execute(
            """
            SELECT coins, spins, last_free_spin_at, bonus_spins_pending, legendary_spins_pending, next_region_code, preferred_region_code, inventory_slots
            FROM users WHERE user_id=?
            """,
            (uid,)
        ).fetchone()

        collection_size = con.execute(
            "SELECT COUNT(*) FROM plates WHERE owner_id=?",
            (uid,)
        ).fetchone()[0]
        reserved_pending = max(0, int(row["legendary_spins_pending"] or 0) - (1 if legendary else 0))
        if collection_size + reserved_pending + reserved_auction_slots(con, uid) >= int(row["inventory_slots"] or DEFAULT_COLLECTION_SLOTS):
            con.rollback()
            raise HTTPException(
                400,
                f"Коллекция заполнена: {collection_size} из {int(row['inventory_slots'] or DEFAULT_COLLECTION_SLOTS)} слотов. Продай номер или купи дополнительные слоты."
            )

        free_spin_ready = (
            row["last_free_spin_at"] == 0
            or now - row["last_free_spin_at"] >= 86400
        )

        used_free_spin = False
        used_bonus_spin = False
        used_paid_spin = False
        used_legendary_spin = False

        if legendary:
            if row["legendary_spins_pending"] <= 0:
                con.rollback()
                raise HTTPException(400, "У тебя нет купленного легендарного спина.")
            used_legendary_spin = True
            con.execute("UPDATE users SET legendary_spins_pending=legendary_spins_pending-1 WHERE user_id=?", (uid,))

        elif bonus:
            if row["bonus_spins_pending"] <= 0:
                con.rollback()
                raise HTTPException(400, "Бонусный спин пока недоступен.")
            used_bonus_spin = True
            con.execute("UPDATE users SET bonus_spins_pending=bonus_spins_pending-1 WHERE user_id=?", (uid,))

        elif free:
            if not free_spin_ready:
                con.rollback()
                raise HTTPException(400, "Бесплатный спин пока недоступен.")
            used_free_spin = True
            con.execute(
                """UPDATE users
                SET last_free_spin_at=?, free_spin_notified_for=0
                WHERE user_id=?""",
                (now, uid)
            )

        elif not row["preferred_region_code"] and row["spins"] > 0:
            con.execute(
                "UPDATE users SET spins=spins-1 WHERE user_id=?",
                (uid,)
            )

        else:
            paid_spin_price = REGION_CHOICE_PRICE if row["preferred_region_code"] else 1000
            if row["coins"] < paid_spin_price:
                con.rollback()
                raise HTTPException(
                    400,
                    f"1 спин - {paid_spin_price:,}₽".replace(",", " ")
                )
            used_paid_spin = True
            con.execute(
                "UPDATE users SET coins=coins-? WHERE user_id=?",
                (paid_spin_price, uid)
            )

        selected_region_code = row["preferred_region_code"] or row["next_region_code"]
        plate_data = generate_plate_details(forced_rarity="Legendary" if used_legendary_spin else None, forced_region_code=selected_region_code)

        number = plate_data["number"]
        rarity = plate_data["rarity"]
        reward = 0  # За выпадение номера рублейы не начисляются.

        if not free and not bonus:
            con.execute(
                """UPDATE users
                SET total_spins=total_spins+1,
                    bonus_spin_progress=CASE WHEN bonus_spin_progress >= 19 THEN 0 ELSE bonus_spin_progress+1 END,
                    bonus_spins_pending=bonus_spins_pending+CASE WHEN bonus_spin_progress >= 19 THEN 1 ELSE 0 END,
                    rare_plates=rare_plates+?
                WHERE user_id=?""",
                (1 if rarity in ("Rare", "Epic", "Legendary", "Mythic") else 0, uid)
            )
        else:
            con.execute(
                """UPDATE users SET total_spins=total_spins+1, rare_plates=rare_plates+?
                WHERE user_id=?""",
                (1 if rarity in ("Rare", "Epic", "Legendary", "Mythic") else 0, uid)
            )

        xp_gain = 10 + (20 if rarity in ("Rare", "Epic", "Legendary", "Mythic") else 0)
        con.execute("UPDATE users SET xp=xp+?, next_region_code=NULL WHERE user_id=?", (xp_gain, uid))

        cur = con.execute(
            """
            INSERT INTO plates(owner_id, number, rarity, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (uid, number, rarity, now)
        )

        plate_id = cur.lastrowid
        update_daily_task(con, uid, "spin_5", now)
        if rarity in ("Rare", "Epic", "Legendary", "Mythic"):
            update_daily_task(con, uid, "rare_1", now)

        updated = con.execute(
            """
            SELECT coins, spins, last_free_spin_at, bonus_spin_progress, bonus_spins_pending, legendary_spins_pending
            FROM users WHERE user_id=?
            """,
            (uid,)
        ).fetchone()

        con.commit()

    seconds_left = max(
        0,
        86400 - (now - updated["last_free_spin_at"])
    )

    return {
        "plate": {
            "id": plate_id,
            "number": number,
            "rarity": rarity,
            "rarity_ru": RARITY_NAMES[rarity],
            "tags": plate_data["tags"],
            "points": plate_data["points"],
            "region": plate_data["region"],
            "region_name": plate_data["region_name"],
            "quick_sell_price": calculate_quick_sell_price(number, rarity),
        },
        "reward": reward,
        "coins": updated["coins"],
        "spins": updated["spins"],
        "used_free_spin": used_free_spin,
        "used_bonus_spin": used_bonus_spin,
        "bonus_spin_progress": int(updated["bonus_spin_progress"]),
        "bonus_spins_pending": int(updated["bonus_spins_pending"]),
        "used_paid_spin": used_paid_spin,
        "used_legendary_spin": used_legendary_spin,
        "legendary_spins_pending": int(updated["legendary_spins_pending"] or 0),
        "used_region_choice": bool(selected_region_code),
        "free_spin_available": seconds_left == 0,
        "free_spin_seconds": seconds_left,
        "plate_analysis": analyze_standard_plate(number, rarity)
    }


# =========================================================
# ГАРАЖИ И АВТОМОБИЛИ
# =========================================================

# =========================================================
# КОЛЛЕКЦИЯ
# =========================================================

@app.get("/api/collection")
def collection(authorization: str | None = Header(default=None)):
    user = current_user(authorization)

    with db() as con:
        # Завершаем истёкшие аукционы до чтения коллекции:
        # выигранные номера сразу переходят победителю, объявления исчезают с рынка.
        con.execute("BEGIN IMMEDIATE")
        settle_due_market_listings(con)
        rows = con.execute(
            """
            SELECT
                p.id, p.number, p.rarity, p.created_at,
                EXISTS(
                    SELECT 1 FROM listings l WHERE l.plate_id=p.id
                ) AS is_listed,
                (
                    SELECT l.id FROM listings l WHERE l.plate_id=p.id LIMIT 1
                ) AS listing_id,
                (
                    SELECT l.listing_type FROM listings l WHERE l.plate_id=p.id LIMIT 1
                ) AS listing_type,
                (
                    SELECT COUNT(*) FROM auction_bid_history h
                    WHERE h.listing_id=(SELECT l.id FROM listings l WHERE l.plate_id=p.id LIMIT 1)
                ) AS listing_bid_count
            FROM plates p
            WHERE p.owner_id=?
            ORDER BY p.id DESC
            """,
            (user["user_id"],)
        ).fetchall()
        con.commit()

    result = []

    for row in rows:
        item = dict(row)
        item["rarity_ru"] = RARITY_NAMES.get(
            item["rarity"],
            item["rarity"]
        )
        item["tags"] = get_number_features(item["number"])
        item["analysis"] = analyze_standard_plate(item["number"], item["rarity"])
        item["market_value"] = calculate_plate_value(item["number"], item["rarity"])
        item["quick_sell_price"] = calculate_quick_sell_price(item["number"], item["rarity"])
        result.append(item)

    return result


@app.post("/api/plates/{plate_id}/quick-sell")
def quick_sell_plate(
    plate_id: int,
    authorization: str | None = Header(default=None)
):
    user = current_user(authorization)
    uid = user["user_id"]

    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        plate = con.execute(
            "SELECT id, number, rarity FROM plates WHERE id=? AND owner_id=?",
            (plate_id, uid)
        ).fetchone()
        if not plate:
            con.rollback()
            raise HTTPException(404, "Номер не найден в коллекции")

        listed = con.execute(
            "SELECT 1 FROM listings WHERE plate_id=?",
            (plate_id,)
        ).fetchone()
        if listed:
            con.rollback()
            raise HTTPException(409, "Сначала снимите номер с рынка")

        price = calculate_quick_sell_price(plate["number"], plate["rarity"])
        now = int(time.time())
        con.execute("UPDATE users SET coins=coins+?, xp=xp+15 WHERE user_id=?", (price, uid))
        con.execute(
            """INSERT INTO market_transactions
            (plate_id, buyer_id, seller_id, price, created_at)
            VALUES (?, 'INSTANT_SALE', ?, ?, ?)""",
            (plate_id, uid, price, now)
        )
        con.execute("DELETE FROM plates WHERE id=?", (plate_id,))
        update_daily_task(con, uid, "sell_1", now)
        con.commit()

    return {"ok": True, "price": price}


# =========================================================
# РЫНОК
# =========================================================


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


def queue_market_notification(con, user_id, message, now=None):
    con.execute(
        "INSERT INTO market_notifications (user_id, message, created_at) VALUES (?, ?, ?)",
        (str(user_id), message, int(now or time.time()))
    )


def settle_due_market_listings(con, now=None):
    now = int(now or time.time())
    rows = con.execute("SELECT * FROM listings WHERE listing_type='auction'").fetchall()
    for listing in rows:
        bids = con.execute(
            "SELECT * FROM auction_bids WHERE listing_id=?",
            (listing["id"],)
        ).fetchall()
        active_bids = [bid for bid in bids if int(bid["is_active"])]
        if not active_bids:
            expires_at = (
                int(listing["auction_ends_at"] or 0)
                if listing["auction_started_at"]
                else int(listing["auction_expires_at"] or (listing["created_at"] + MARKET_AUCTION_WAIT_SECONDS))
            )
            if expires_at and expires_at <= now:
                con.execute("DELETE FROM listings WHERE id=?", (listing["id"],))
            continue
        if not listing["auction_ends_at"] or int(listing["auction_ends_at"]) > now:
            continue

        final_price, winner = auction_current_price(int(listing["price"]), active_bids)
        if not winner:
            continue
        # Возвращаем оставшиеся резервы; победитель платит только итоговую цену.
        for bid in bids:
            refund = int(bid["max_bid"]) if int(bid["reserved"]) else 0
            if bid["bidder_id"] == winner["bidder_id"] and int(bid["reserved"]):
                refund = max(0, int(bid["max_bid"]) - final_price)
            if refund > 0:
                con.execute("UPDATE users SET coins=coins+? WHERE user_id=?", (refund, bid["bidder_id"]))
        seller_payout = int(final_price * (1 - MARKET_SELLER_FEE_RATE))
        con.execute(
            "UPDATE users SET coins=coins+?, xp=xp+15 WHERE user_id=?",
            (seller_payout, listing["seller_id"])
        )
        con.execute("UPDATE users SET xp=xp+5 WHERE user_id=?", (winner["bidder_id"],))
        con.execute("UPDATE plates SET owner_id=? WHERE id=?", (winner["bidder_id"], listing["plate_id"]))
        con.execute(
            """INSERT INTO market_transactions
            (plate_id, buyer_id, seller_id, price, created_at)
            VALUES (?, ?, ?, ?, ?)""",
            (listing["plate_id"], winner["bidder_id"], listing["seller_id"], final_price, now)
        )
        update_daily_task(con, listing["seller_id"], "sell_1", now)
        plate = con.execute("SELECT number FROM plates WHERE id=?", (listing["plate_id"],)).fetchone()
        plate_number = plate["number"] if plate else "номерной знак"
        price_text = f"{final_price:,}".replace(",", " ")
        payout_text = f"{seller_payout:,}".replace(",", " ")
        queue_market_notification(
            con, winner["bidder_id"],
            f"🏆 Вы выиграли аукцион NUMBER RUSH!\nНомер: {plate_number}\nИтоговая цена: {price_text} ₽.\nНомер уже находится в вашей коллекции.",
            now
        )
        queue_market_notification(
            con, listing["seller_id"],
            f"💰 Ваш номер {plate_number} продан на аукционе за {price_text} ₽.\nНа баланс начислено: {payout_text} ₽ (комиссия рынка 5%).",
            now
        )
        con.execute("UPDATE auction_bids SET is_active=0 WHERE listing_id=?", (listing["id"],))
        con.execute("DELETE FROM listings WHERE id=?", (listing["id"],))


def auction_settlement_loop():
    while True:
        try:
            with db() as con:
                con.execute("BEGIN IMMEDIATE")
                settle_due_market_listings(con)
                con.commit()
        except Exception as exc:
            print(f"Auction settlement error: {exc}")
        time.sleep(1)


@app.get("/api/market")
def market(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        settle_due_market_listings(con)
        rows = con.execute(
            """SELECT l.*, p.number, p.rarity, p.id AS plate_id
            FROM listings l JOIN plates p ON p.id=l.plate_id
            ORDER BY l.id DESC"""
        ).fetchall()
        result = []
        now = int(time.time())
        for row in rows:
            item = dict(row)
            item["is_mine"] = item["seller_id"] == uid
            item["rarity_ru"] = RARITY_NAMES.get(item["rarity"], item["rarity"])
            item["market_value"] = calculate_plate_value(item["number"], item["rarity"])
            item["tags"] = get_number_features(item["number"])
            item["analysis"] = analyze_standard_plate(item["number"], item["rarity"])
            is_auction = item["listing_type"] == "auction"
            item["bid_count"] = int(con.execute(
                "SELECT COUNT(*) FROM auction_bid_history WHERE listing_id=?", (item["id"],)
            ).fetchone()[0]) if is_auction else 0
            active_bids = con.execute(
                "SELECT * FROM auction_bids WHERE listing_id=?", (item["id"],)
            ).fetchall() if is_auction else []
            start_price = int(item.get("auction_start_price") or item["price"])
            current_price, leader = auction_current_price(int(item["price"]), active_bids) if is_auction else (item["price"], None)
            item["listing_id"] = item["id"]
            item["starting_price"] = start_price if is_auction else item["price"]
            item["current_price"] = current_price
            item["price"] = current_price
            item["auction_started"] = bool(item["auction_started_at"])
            item["auction_seconds_left"] = max(
                0,
                int(item["auction_ends_at"] or 0) - now
                if item["auction_started"]
                else int(item["auction_expires_at"] or 0) - now
            ) if is_auction else 0
            item["my_is_leading"] = bool(leader and leader["bidder_id"] == uid)
            my_bid = con.execute(
                "SELECT max_bid, auto_bid FROM auction_bids WHERE listing_id=? AND bidder_id=? AND is_active=1",
                (item["id"], uid)
            ).fetchone() if is_auction else None
            item["my_max_bid"] = int(my_bid["max_bid"]) if my_bid else None
            item["my_auto_bid"] = bool(my_bid["auto_bid"]) if my_bid else False
            item["bid_history"] = [
                {"amount": int(bid["amount"]), "is_auto": bool(bid["is_auto"]), "created_at": int(bid["created_at"])}
                for bid in con.execute(
                    "SELECT amount, is_auto, created_at FROM auction_bid_history WHERE listing_id=? ORDER BY id DESC LIMIT 5",
                    (item["id"],)
                ).fetchall()
            ] if is_auction else []
            result.append(item)
        con.commit()
    return result


class ListingRequest(BaseModel):
    plate_id: int
    price: int
    listing_type: str = "fixed"


class AuctionBidRequest(BaseModel):
    max_bid: int
    auto_bid: bool = True


@app.post("/api/market/list")
def list_plate(payload: ListingRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    if payload.price < 1 or payload.price > 10000000:
        raise HTTPException(400, "Цена должна быть от 1 до 10 000 000 ₽.")
    if payload.listing_type not in {"fixed", "auction"}:
        raise HTTPException(400, "Неизвестный тип объявления.")
    now = int(time.time())
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        plate = con.execute(
            "SELECT id, number, rarity FROM plates WHERE id=? AND owner_id=?",
            (payload.plate_id, user["user_id"])
        ).fetchone()
        if not plate:
            con.rollback()
            raise HTTPException(404, "Номер не найден в коллекции.")
        if payload.listing_type == "auction":
            estimated_value = calculate_plate_value(plate["number"], plate["rarity"])
            minimum_auction_price = max(100, int(math.ceil(estimated_value * 0.5 / 50) * 50))
            if payload.price < minimum_auction_price:
                con.rollback()
                raise HTTPException(400, f"Минимальная стартовая цена для этого номера — {minimum_auction_price:,} ₽.".replace(",", " "))
        try:
            con.execute(
                """INSERT INTO listings
                (plate_id, seller_id, price, created_at, listing_type, auction_expires_at, auction_start_price)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (payload.plate_id, user["user_id"], payload.price, now,
                 payload.listing_type, now + MARKET_AUCTION_WAIT_SECONDS if payload.listing_type == "auction" else None,
                 payload.price if payload.listing_type == "auction" else None)
            )
            con.commit()
        except sqlite3.IntegrityError:
            con.rollback()
            raise HTTPException(409, "Этот номер уже выставлен на рынок.")
    return {"ok": True, "listing_type": payload.listing_type}


@app.post("/api/market/{listing_id}/bid")
def bid_on_auction(listing_id: int, payload: AuctionBidRequest, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]
    if payload.max_bid < 1 or payload.max_bid > 10000000000:
        raise HTTPException(400, "Ставка должна быть от 1 до 10 000 000 000 ₽.")
    now = int(time.time())
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        settle_due_market_listings(con, now)
        listing = con.execute("SELECT * FROM listings WHERE id=?", (listing_id,)).fetchone()
        if not listing or listing["listing_type"] != "auction":
            con.rollback()
            raise HTTPException(404, "Аукцион не найден или уже завершён.")
        if listing["seller_id"] == uid:
            con.rollback()
            raise HTTPException(400, "Нельзя делать ставки на собственный номер.")
        if listing["auction_ends_at"] and int(listing["auction_ends_at"]) <= now:
            con.rollback()
            raise HTTPException(400, "Время аукциона истекло.")

        active = con.execute(
            "SELECT * FROM auction_bids WHERE listing_id=? AND is_active=1", (listing_id,)
        ).fetchall()
        start_price = int(listing["auction_start_price"] or listing["price"])
        current_price, _ = auction_current_price(int(listing["price"]), active)
        existing = con.execute(
            "SELECT * FROM auction_bids WHERE listing_id=? AND bidder_id=?", (listing_id, uid)
        ).fetchone()
        minimum = (int(listing["price"]) if listing["auction_started_at"] else start_price) if not active else current_price + auction_min_step(current_price)
        if existing and int(existing["is_active"]):
            minimum = max(minimum, int(existing["max_bid"]) + 1)
        if payload.max_bid < minimum:
            con.rollback()
            raise HTTPException(400, f"Минимальная ставка — {minimum:,} ₽.".replace(",", " "))

        collection_size = con.execute("SELECT COUNT(*) FROM plates WHERE owner_id=?", (uid,)).fetchone()[0]
        capacity = con.execute("SELECT inventory_slots, legendary_spins_pending FROM users WHERE user_id=?", (uid,)).fetchone()
        own_reserved_slot = bool(existing and int(existing["is_active"]) and int(existing["reserved"]))
        reservations_excluding_this = reserved_auction_slots(con, uid) - (1 if own_reserved_slot else 0)
        if collection_size + int(capacity["legendary_spins_pending"] or 0) + reservations_excluding_this >= int(capacity["inventory_slots"] or DEFAULT_COLLECTION_SLOTS):
            con.rollback()
            raise HTTPException(400, "Не хватает свободного места в коллекции для участия в аукционе.")

        old_reserved = int(existing["max_bid"]) if existing and int(existing["is_active"]) and int(existing["reserved"]) else 0
        delta = int(payload.max_bid) - old_reserved
        balance = con.execute("SELECT coins FROM users WHERE user_id=?", (uid,)).fetchone()
        if delta > int(balance["coins"]):
            con.rollback()
            raise HTTPException(400, "Недостаточно рублей для резервирования этой ставки.")
        if delta > 0:
            con.execute("UPDATE users SET coins=coins-? WHERE user_id=?", (delta, uid))
        elif delta < 0:
            con.execute("UPDATE users SET coins=coins+? WHERE user_id=?", (-delta, uid))

        if existing:
            con.execute(
                "UPDATE auction_bids SET max_bid=?, created_at=?, is_active=1, auto_bid=?, reserved=1 WHERE id=?",
                (payload.max_bid, now, int(payload.auto_bid), existing["id"])
            )
        else:
            con.execute(
                """INSERT INTO auction_bids
                (listing_id, bidder_id, max_bid, created_at, is_active, auto_bid, reserved)
                VALUES (?, ?, ?, ?, 1, ?, 1)""",
                (listing_id, uid, payload.max_bid, now, int(payload.auto_bid))
            )

        active = con.execute(
            "SELECT * FROM auction_bids WHERE listing_id=? AND is_active=1", (listing_id,)
        ).fetchall()
        current_price, leader = auction_current_price(int(listing["price"]), active)
        # Once another bidder's maximum is beaten, refund their full escrow
        # and deactivate their proxy so they cannot win without reserved funds.
        for bid in active:
            if leader and int(bid["id"]) != int(leader["id"]):
                if int(bid["reserved"]):
                    con.execute("UPDATE users SET coins=coins+? WHERE user_id=?", (int(bid["max_bid"]), bid["bidder_id"]))
                con.execute("UPDATE auction_bids SET is_active=0, reserved=0 WHERE id=?", (bid["id"],))

        con.execute("UPDATE listings SET price=? WHERE id=?", (current_price, listing_id))
        con.execute(
            """INSERT INTO auction_bid_history (listing_id, bidder_id, amount, is_auto, created_at)
            VALUES (?, ?, ?, ?, ?)""",
            (listing_id, uid, current_price, int(payload.auto_bid), now)
        )
        if not listing["auction_started_at"]:
            con.execute(
                "UPDATE listings SET auction_started_at=?, auction_ends_at=? WHERE id=?",
                (now, now + MARKET_AUCTION_SECONDS, listing_id)
            )
            seconds_left = MARKET_AUCTION_SECONDS
        else:
            seconds_left = max(0, int(listing["auction_ends_at"] or 0) - now)
            if seconds_left < MARKET_AUCTION_EXTENSION_SECONDS:
                con.execute(
                    "UPDATE listings SET auction_ends_at=? WHERE id=?",
                    (now + MARKET_AUCTION_EXTENSION_SECONDS, listing_id)
                )
                seconds_left = MARKET_AUCTION_EXTENSION_SECONDS
        con.commit()
    return {
        "ok": True,
        "current_price": current_price,
        "minimum_next_bid": current_price + auction_min_step(current_price),
        "seconds_left": seconds_left,
        "auto_bid": payload.auto_bid
    }


@app.post("/api/market/{listing_id}/buy")
def buy_listing(listing_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    uid = user["user_id"]
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        listing = con.execute("SELECT * FROM listings WHERE id=?", (listing_id,)).fetchone()
        if not listing:
            con.rollback()
            raise HTTPException(404, "Предложение не найдено.")
        if listing["listing_type"] == "auction":
            con.rollback()
            raise HTTPException(400, "Этот номер продаётся через аукцион — сделай ставку.")
        if listing["seller_id"] == uid:
            con.rollback()
            raise HTTPException(400, "Нельзя купить собственное объявление.")
        collection_size = con.execute("SELECT COUNT(*) FROM plates WHERE owner_id=?", (uid,)).fetchone()[0]
        capacity = con.execute("SELECT inventory_slots, legendary_spins_pending FROM users WHERE user_id=?", (uid,)).fetchone()
        if collection_size + int(capacity["legendary_spins_pending"] or 0) + reserved_auction_slots(con, uid) >= int(capacity["inventory_slots"] or DEFAULT_COLLECTION_SLOTS):
            con.rollback()
            raise HTTPException(400, "Коллекция заполнена: освободи место или купи дополнительные слоты.")
        sold_plate = con.execute("SELECT number, rarity FROM plates WHERE id=?", (listing["plate_id"],)).fetchone()
        buyer = con.execute("SELECT coins FROM users WHERE user_id=?", (uid,)).fetchone()
        if buyer["coins"] < listing["price"]:
            con.rollback()
            raise HTTPException(400, "Недостаточно рублей.")
        con.execute("UPDATE users SET coins=coins-?, xp=xp+5 WHERE user_id=?", (listing["price"], uid))
        seller_payout = int(listing["price"] * (1 - MARKET_SELLER_FEE_RATE))
        con.execute("UPDATE users SET coins=coins+?, xp=xp+15 WHERE user_id=?", (seller_payout, listing["seller_id"]))
        con.execute("UPDATE plates SET owner_id=? WHERE id=?", (uid, listing["plate_id"]))
        con.execute(
            """INSERT INTO market_transactions (plate_id, buyer_id, seller_id, price, created_at)
            VALUES (?, ?, ?, ?, ?)""",
            (listing["plate_id"], uid, listing["seller_id"], listing["price"], int(time.time()))
        )
        con.execute("DELETE FROM listings WHERE id=?", (listing_id,))
        update_daily_task(con, listing["seller_id"], "sell_1", int(time.time()))
        sold_number = sold_plate["number"]
        sale_price_text = f"{int(listing['price']):,}".replace(",", " ")
        payout_text = f"{seller_payout:,}".replace(",", " ")
        notify_now = int(time.time())
        queue_market_notification(
            con, uid,
            f"🛍️ Вы купили номер {sold_number} на рынке NUMBER RUSH за {sale_price_text} ₽.\nНомер уже находится в вашей коллекции.",
            notify_now
        )
        queue_market_notification(
            con, listing["seller_id"],
            f"💰 Ваш номер {sold_number} продан за {sale_price_text} ₽.\nНа баланс начислено: {payout_text} ₽ (комиссия рынка 5%).",
            notify_now
        )
        con.commit()
    return {"ok": True}


@app.post("/api/market/{listing_id}/cancel")
def cancel_listing(listing_id: int, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        listing = con.execute("SELECT * FROM listings WHERE id=?", (listing_id,)).fetchone()
        if not listing:
            con.rollback()
            raise HTTPException(404, "Объявление не найдено.")
        if listing["seller_id"] != user["user_id"]:
            con.rollback()
            raise HTTPException(403, "Можно снять только своё объявление.")
        if listing["listing_type"] == "auction":
            has_bids = con.execute(
                "SELECT 1 FROM auction_bid_history WHERE listing_id=? LIMIT 1", (listing_id,)
            ).fetchone()
            if has_bids:
                con.rollback()
                raise HTTPException(400, "Аукцион нельзя отменить после первой ставки.")
        con.execute("DELETE FROM listings WHERE id=?", (listing_id,))
        con.commit()
    return {"ok": True}


# =========================================================
# TELEGRAM-БОТ
# =========================================================

TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
WEB_APP_URL = "https://number-rush-ru-daniilpnmrv.msk1.amvera.tech/"


def telegram_request(method, payload):
    request = Request(
        f"{TELEGRAM_API}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urlopen(request, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))


def telegram_polling():
    if not BOT_TOKEN or DEV_MODE:
        return

    offset = 0

    while True:
        try:
            result = telegram_request(
                "getUpdates",
                {"offset": offset, "timeout": 25}
            )

            # Проверяем, кому пора отправить напоминание о бесплатном спине.
            now = int(time.time())
            with db() as con:
                due_users = con.execute(
                    """SELECT user_id, telegram_chat_id, last_free_spin_at
                    FROM users
                    WHERE telegram_chat_id IS NOT NULL
                      AND last_free_spin_at > 0
                      AND ? - last_free_spin_at >= 86400
                      AND free_spin_notified_for != last_free_spin_at""",
                    (now,)
                ).fetchall()

                for due in due_users:
                    try:
                        telegram_request("sendMessage", {
                            "chat_id": due["telegram_chat_id"],
                            "text": "🎁 Бесплатный спин NUMBER RUSH снова доступен! Заходи и испытай удачу.",
                            "reply_markup": {
                                "inline_keyboard": [[{
                                    "text": "🎮 Открыть NUMBER RUSH",
                                    "web_app": {"url": WEB_APP_URL}
                                }]]
                            }
                        })
                        con.execute(
                            "UPDATE users SET free_spin_notified_for=? WHERE user_id=?",
                            (due["last_free_spin_at"], due["user_id"])
                        )
                    except Exception as exc:
                        print(f"Free spin notification error for {due['user_id']}: {exc}")
                # Отправляем уведомления о покупках и завершённых аукционах.
                pending_notifications = con.execute(
                    """SELECT n.id, n.message, u.telegram_chat_id
                    FROM market_notifications n
                    JOIN users u ON u.user_id=n.user_id
                    WHERE n.delivered_at IS NULL AND u.telegram_chat_id IS NOT NULL
                    ORDER BY n.id LIMIT 30"""
                ).fetchall()
                for notification in pending_notifications:
                    try:
                        telegram_request("sendMessage", {
                            "chat_id": notification["telegram_chat_id"],
                            "text": notification["message"],
                            "reply_markup": {
                                "inline_keyboard": [[{
                                    "text": "🎮 Открыть NUMBER RUSH",
                                    "web_app": {"url": WEB_APP_URL}
                                }]]
                            }
                        })
                    except Exception as exc:
                        print(f"Market notification error for queue item {notification['id']}: {exc}")
                    finally:
                        con.execute(
                            "UPDATE market_notifications SET delivered_at=? WHERE id=?",
                            (now, notification["id"])
                        )
                con.commit()

            for update in result.get("result", []):
                offset = update["update_id"] + 1

                pre_checkout = update.get("pre_checkout_query")
                if pre_checkout:
                    valid = False
                    try:
                        payload = json.loads(pre_checkout.get("invoice_payload", "{}"))
                        package = STAR_PACKAGES.get(payload.get("package_id"))
                        valid = bool(
                            package
                            and str(payload.get("user_id")) == str(pre_checkout["from"]["id"])
                            and pre_checkout.get("currency") == "XTR"
                            and int(pre_checkout.get("total_amount", 0)) == package["stars"]
                        )
                        if valid and package["type"] == "plate":
                            with db() as con:
                                count = con.execute(
                                    "SELECT COUNT(*) FROM plates WHERE owner_id=?",
                                    (str(payload["user_id"]),)
                                ).fetchone()[0]
                                capacity = con.execute(
                                    "SELECT inventory_slots, legendary_spins_pending FROM users WHERE user_id=?",
                                    (str(payload["user_id"]),)
                                ).fetchone()
                            valid = count + int(capacity["legendary_spins_pending"] or 0) + reserved_auction_slots(con, str(payload["user_id"])) < int(capacity["inventory_slots"] or DEFAULT_COLLECTION_SLOTS)
                    except Exception:
                        valid = False
                    telegram_request("answerPreCheckoutQuery", {
                        "pre_checkout_query_id": pre_checkout["id"],
                        "ok": valid,
                        **({"error_message": "Счёт недействителен. Открой магазин и попробуй снова."} if not valid else {})
                    })
                    continue

                message = update.get("message")
                if message and message.get("successful_payment"):
                    payment = message["successful_payment"]
                    try:
                        payload = json.loads(payment.get("invoice_payload", "{}"))
                        package = STAR_PACKAGES.get(payload.get("package_id"))
                        uid = str(payload.get("user_id", ""))
                        if (package and uid == str(message["from"]["id"])
                                and payment.get("currency") == "XTR"
                                and int(payment.get("total_amount", 0)) == package["stars"]):
                            with db() as con:
                                con.execute("BEGIN IMMEDIATE")
                                cur = con.execute(
                                    """INSERT OR IGNORE INTO star_payments
                                    (telegram_charge_id, user_id, package_id, coins, stars, created_at)
                                    VALUES (?, ?, ?, ?, ?, ?)""",
                                    (payment["telegram_payment_charge_id"], uid,
                                     payload["package_id"], package["coins"],
                                     package["stars"], int(time.time()))
                                )
                                if cur.rowcount:
                                    if package["type"] == "coins":
                                        credited_coins = int(payload.get("coins", package["coins"]))
                                        con.execute("UPDATE users SET coins=coins+? WHERE user_id=?",
                                                    (credited_coins, uid))
                                        success_text = f"Оплата прошла успешно! Начислено {credited_coins:,} рублей.".replace(",", " ")
                                    else:
                                        collection_size = con.execute(
                                            "SELECT COUNT(*) FROM plates WHERE owner_id=?",
                                            (uid,)
                                        ).fetchone()[0]
                                        capacity = con.execute(
                                            "SELECT inventory_slots, legendary_spins_pending FROM users WHERE user_id=?", (uid,)
                                        ).fetchone()
                                        if collection_size + int(capacity["legendary_spins_pending"] or 0) + reserved_auction_slots(con, uid) >= int(capacity["inventory_slots"] or DEFAULT_COLLECTION_SLOTS):
                                            con.execute(
                                                "DELETE FROM star_payments WHERE telegram_charge_id=?",
                                                (payment["telegram_payment_charge_id"],)
                                            )
                                            con.rollback()
                                            try:
                                                telegram_request("refundStarPayment", {
                                                    "user_id": int(uid),
                                                    "telegram_payment_charge_id": payment["telegram_payment_charge_id"]
                                                })
                                                success_text = "Коллекция уже заполнена. Оплата за номер возвращена."
                                            except Exception as refund_exc:
                                                print(f"Stars refund error: {refund_exc}")
                                                success_text = "Коллекция заполнена. Напиши в поддержку для возврата оплаты."
                                            telegram_request("sendMessage", {
                                                "chat_id": message["chat"]["id"],
                                                "text": success_text
                                            })
                                            continue
                                        con.execute(
                                            "UPDATE users SET legendary_spins_pending=legendary_spins_pending+1 WHERE user_id=?",
                                            (uid,)
                                        )
                                        success_text = (
                                            "Оплата прошла успешно! Легендарный спин готов. "
                                            "Вернись в NUMBER RUSH и нажми золотую кнопку «Легендарный спин», "
                                            "чтобы запустить барабаны и получить номер."
                                        )
                                else:
                                    success_text = "Этот платёж уже был обработан."
                                con.commit()
                            telegram_request("sendMessage", {
                                "chat_id": message["chat"]["id"],
                                "text": success_text
                            })
                    except Exception as exc:
                        print(f"Stars payment processing error: {exc}")
                    continue

                if not message:
                    continue

                chat_id = message["chat"]["id"]
                message_text = message.get("text", "")

                if message_text.startswith("/start"):
                    with db() as con:
                        con.execute(
                            "UPDATE users SET telegram_chat_id=? WHERE user_id=?",
                            (str(chat_id), str(message.get("from", {}).get("id", "")))
                        )

                    keyboard = {
                        "inline_keyboard": [[
                            {
                                "text": "🎮 Играть в NUMBER RUSH",
                                "web_app": {"url": WEB_APP_URL}
                            }
                        ]]
                    }

                    telegram_request("sendPhoto", {
                        "chat_id": chat_id,
                        "photo": "https://i.ibb.co/S75Hgs9M/AA0-D37-A9-7-F44-432-A-AF8-C-B7-ED9-D8-D659-F.png",
                        "caption": (
                            "Добро пожаловать в NUMBER RUSH! "
                            "Выбей номер мечты!"
                        ),
                        "reply_markup": keyboard
                    })

        except Exception as exc:
            print(f"Telegram polling error: {exc}")
            time.sleep(5)


@app.on_event("startup")
def start_telegram_bot():
    threading.Thread(target=auction_settlement_loop, daemon=True).start()
    if not BOT_TOKEN or DEV_MODE:
        print("Telegram bot is disabled")
        return

    try:
        telegram_request("deleteWebhook", {})
        print("Telegram webhook removed")

    except Exception as exc:
        print(f"Webhook error: {exc}")

    threading.Thread(
        target=telegram_polling,
        daemon=True
    ).start()

# Serve the Mini App frontend from the application root.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web-root")


# Ensure exact region-code matches are never left Common in existing collections.
with db() as con:
    migration_id = "exact_region_digit_match_min_uncommon_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            digits = body[1:4]
            if digits == str(region_code).zfill(3):
                current = con.execute("SELECT rarity FROM plates WHERE id=?", (row["id"],)).fetchone()
                if current and current["rarity"] == "Common":
                    con.execute("UPDATE plates SET rarity='Uncommon' WHERE id=?", (row["id"],))
        con.execute(
            """UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary')
            )"""
        )
        con.execute("INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)", (migration_id, int(time.time())))


# Triple identical letters plus triple identical digits are Legendary in every region.
with db() as con:
    migration_id = "triple_letters_and_digits_legendary_2026_11"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if len(set(letters)) == 1 and len(set(digits)) == 1 and digits != "000":
                con.execute("UPDATE plates SET rarity='Legendary' WHERE id=?", (row["id"],))
        con.execute("""
            UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )
        """)
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            (migration_id, int(time.time()))
        )


# Reclassify existing plates with the combined repeated-letter + repeated-digit rule.
with db() as con:
    migration_id = "combined_letter_digit_pairs_min_rare_2026_12"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            if (
                len(set(letters)) < 3
                and len(set(digits)) < 3
                and digits != "000"
            ):
                current = con.execute("SELECT rarity FROM plates WHERE id=?", (row["id"],)).fetchone()
                if current and _rarity_rank(current["rarity"]) < _rarity_rank("Rare"):
                    con.execute("UPDATE plates SET rarity='Rare' WHERE id=?", (row["id"],))
        con.execute("""
            UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )
        """)
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            (migration_id, int(time.time()))
        )


# Exact region match combined with either repeated letters or repeated digits is at least Rare.
with db() as con:
    migration_id = "region_match_with_repeated_pattern_min_rare_2026_12"
    if not con.execute("SELECT 1 FROM app_migrations WHERE migration_id=?", (migration_id,)).fetchone():
        rows = con.execute("SELECT id, number FROM plates").fetchall()
        for row in rows:
            parts = str(row["number"] or "").strip().split()
            if len(parts) != 2 or len(parts[0]) != 6:
                continue
            body, region_code = parts
            letters, digits = body[0] + body[4:6], body[1:4]
            exact_region_match = region_digit_match_kind(digits, region_code) == "exact"
            repeated_letters = len(set(letters)) < 3
            repeated_digits = len(set(digits)) < 3
            if exact_region_match and (repeated_letters or repeated_digits) and digits != "000":
                current = con.execute("SELECT rarity FROM plates WHERE id=?", (row["id"],)).fetchone()
                if current and _rarity_rank(current["rarity"]) < _rarity_rank("Rare"):
                    con.execute("UPDATE plates SET rarity='Rare' WHERE id=?", (row["id"],))
        con.execute("""
            UPDATE users SET rare_plates=(
                SELECT COUNT(*) FROM plates
                WHERE plates.owner_id=users.user_id
                AND plates.rarity IN ('Rare','Epic','Legendary','Mythic')
            )
        """)
        con.execute(
            "INSERT INTO app_migrations (migration_id, applied_at) VALUES (?, ?)",
            (migration_id, int(time.time()))
        )
