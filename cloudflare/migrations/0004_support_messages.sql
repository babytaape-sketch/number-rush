-- Maps copied support messages in the admin chat back to the originating user.
CREATE TABLE IF NOT EXISTS support_messages (
  admin_message_id INTEGER PRIMARY KEY,
  user_chat_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_support_messages_user
  ON support_messages(user_id, created_at);
