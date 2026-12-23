CREATE TABLE IF NOT EXISTS urls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  short_code TEXT UNIQUE NOT NULL,
  long_url TEXT NOT NULL,
  expiration_date DATETIME NOT NULL,
  clicks INTEGER NOT NULL DEFAULT 0,
  uses_limit INTEGER DEFAULT NULL,
  warn_redirect INTEGER NOT NULL DEFAULT 0,
  burn_after_read INTEGER NOT NULL DEFAULT 0,
  password_hash TEXT DEFAULT NULL,
  delete_token_hash TEXT DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_urls_expiration_date ON urls (expiration_date);
