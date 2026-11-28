-- NUMBER RUSH Cloudflare D1 schema (fresh staging database).
-- Production Render/SQLite database is not modified by this migration.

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
  free_spin_notified_for INTEGER NOT NULL DEFAULT 0,
  rescue_fund_last_claim_at INTEGER NOT NULL DEFAULT 0,
  photo_url TEXT,
  xp INTEGER NOT NULL DEFAULT 0,
  bonus_spin_progress INTEGER NOT NULL DEFAULT 0,
  bonus_spins_pending INTEGER NOT NULL DEFAULT 0,
  legendary_spins_pending INTEGER NOT NULL DEFAULT 0,
  daily_streak INTEGER NOT NULL DEFAULT 0,
  last_daily_claim_date TEXT NOT NULL DEFAULT '',
  next_region_code TEXT,
  inventory_slots INTEGER NOT NULL DEFAULT 10
);

CREATE TABLE IF NOT EXISTS plates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id TEXT NOT NULL,
  number TEXT NOT NULL,
  rarity TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plates_owner ON plates(owner_id);

CREATE TABLE IF NOT EXISTS listings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plate_id INTEGER NOT NULL UNIQUE,
  seller_id TEXT NOT NULL,
  price INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  listing_type TEXT NOT NULL DEFAULT 'fixed',
  auction_expires_at INTEGER,
  auction_started_at INTEGER,
  auction_ends_at INTEGER,
  auction_start_price INTEGER
);
CREATE INDEX IF NOT EXISTS idx_listings_seller ON listings(seller_id);
CREATE INDEX IF NOT EXISTS idx_listings_type ON listings(listing_type);

CREATE TABLE IF NOT EXISTS market_transactions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plate_id INTEGER NOT NULL,
  buyer_id TEXT NOT NULL,
  seller_id TEXT NOT NULL,
  price INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_market_transactions_buyer ON market_transactions(buyer_id);
CREATE INDEX IF NOT EXISTS idx_market_transactions_seller ON market_transactions(seller_id);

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
CREATE INDEX IF NOT EXISTS idx_auction_bids_listing ON auction_bids(listing_id);

CREATE TABLE IF NOT EXISTS auction_bid_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  listing_id INTEGER NOT NULL,
  bidder_id TEXT NOT NULL,
  amount INTEGER NOT NULL,
  is_auto INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auction_bid_history_listing ON auction_bid_history(listing_id);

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

CREATE TABLE IF NOT EXISTS market_notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL,
  message TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  delivered_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_market_notifications_pending
  ON market_notifications(delivered_at, id);

CREATE TABLE IF NOT EXISTS app_migrations (
  migration_id TEXT PRIMARY KEY,
  applied_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS user_achievements (
  user_id TEXT NOT NULL,
  achievement_key TEXT NOT NULL,
  unlocked_at INTEGER NOT NULL,
  claimed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, achievement_key)
);
-- Composite indexes used by the high-traffic market and history queries.
CREATE INDEX IF NOT EXISTS idx_listings_type_created ON listings(listing_type, created_at);
CREATE INDEX IF NOT EXISTS idx_auction_bids_listing_active ON auction_bids(listing_id, is_active);
CREATE INDEX IF NOT EXISTS idx_notifications_pending ON market_notifications(delivered_at, id);
CREATE INDEX IF NOT EXISTS idx_transactions_buyer_created ON market_transactions(buyer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_transactions_seller_created ON market_transactions(seller_id, created_at);
