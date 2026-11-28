ALTER TABLE market_notifications ADD COLUMN claimed_at INTEGER;
CREATE INDEX IF NOT EXISTS idx_market_notifications_claim
  ON market_notifications(delivered_at, claimed_at, id);
