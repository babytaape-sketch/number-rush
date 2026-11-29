-- Durable one-time settlement claim for each auction listing.
-- The token binds all side effects to the invocation that won the ownership transfer.
CREATE TABLE IF NOT EXISTS auction_settlements (
  listing_id INTEGER PRIMARY KEY,
  settlement_token TEXT NOT NULL,
  settled_at INTEGER NOT NULL
);
