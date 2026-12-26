import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends

DB_PATH = Path(os.environ.get("CONTABLE_DB", "data/contable.db"))

# Money is stored as integer cents to avoid float rounding in sums.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    password_changed_at INTEGER NOT NULL DEFAULT 0  -- unix seconds; sessions issued before are invalid
);
-- One-time links to set a password (invitation or reset). Only the SHA-256 of the token is stored.
CREATE TABLE IF NOT EXISTS password_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    purpose TEXT NOT NULL CHECK (purpose IN ('invite', 'reset')),
    expires_at INTEGER NOT NULL,
    used_at INTEGER
);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    UNIQUE (user_id, name)
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    date TEXT NOT NULL,
    concept TEXT NOT NULL,
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    balance_cents INTEGER NOT NULL,
    category TEXT NOT NULL,
    category_manual INTEGER NOT NULL DEFAULT 0,  -- 1 = chosen by hand for this row: rules never overwrite it
    rule_key TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',  -- the user's own remark ("Observaciones")
    fixed_manual INTEGER,  -- expense chosen by hand as fixed (1) or variable (0); NULL = detected
    pot_id INTEGER REFERENCES pots(id),  -- expense paid from this pot (same account): it draws it down
    UNIQUE (account_id, date, concept, amount_cents, balance_cents)
);
CREATE INDEX IF NOT EXISTS transactions_user_date ON transactions (user_id, date);
CREATE INDEX IF NOT EXISTS transactions_user_rule ON transactions (user_id, rule_key);
CREATE TABLE IF NOT EXISTS category_rules (
    user_id INTEGER NOT NULL REFERENCES users(id),
    key TEXT NOT NULL,
    category TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
-- Pots (huchas): money set aside inside one bank account. Nothing moves in the bank.
CREATE TABLE IF NOT EXISTS pots (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    name TEXT NOT NULL COLLATE NOCASE,
    UNIQUE (account_id, name)
);
-- What the user put in (+) or took out (-). Balance = entries + expenses paid from the pot.
CREATE TABLE IF NOT EXISTS pot_entries (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    pot_id INTEGER NOT NULL REFERENCES pots(id),
    date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    leftover_of TEXT  -- start of the pay period whose leftover this is (sent once per period)
);
-- People the user shares expenses with. Balance > 0: they owe the user; < 0: the user owes them.
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL COLLATE NOCASE,
    email TEXT NOT NULL DEFAULT '',
    UNIQUE (user_id, name)
);
-- + : the user paid for them or lent them money; - : they paid for the user or paid the user back.
-- transaction_id links the bank movement it comes from (NULL: written by hand, nothing in the bank).
CREATE TABLE IF NOT EXISTS debt_entries (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    transaction_id INTEGER REFERENCES transactions(id)
);
-- The user's payroll as 'folded concept|' (a rule_key prefix): each one starts a pay period.
CREATE TABLE IF NOT EXISTS payroll_rules (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    rule_key TEXT NOT NULL
);
-- Each user's own list (seeded with the defaults on first use); "Ropa" and "ropa" are the same.
CREATE TABLE IF NOT EXISTS categories (
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (user_id, name)
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Each request gets its own connection; FastAPI may use it from another worker thread.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# Not an argon2 hash: verify always fails until the user sets a password through a link.
UNUSABLE_PASSWORD = "!"  # noqa: S105 (a marker, not a secret)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def init_schema(conn: sqlite3.Connection) -> None:
    columns = _columns(conn, "users")
    if columns and "password_changed_at" not in columns:
        _migrate_to_password_links(conn)
    transaction_columns = _columns(conn, "transactions")
    if transaction_columns and "category_manual" not in transaction_columns:
        with conn:
            conn.execute("ALTER TABLE transactions ADD COLUMN category_manual INTEGER NOT NULL DEFAULT 0")
    if transaction_columns and "notes" not in transaction_columns:
        with conn:
            conn.execute("ALTER TABLE transactions ADD COLUMN notes TEXT NOT NULL DEFAULT ''")
    if transaction_columns and "fixed_manual" not in transaction_columns:
        with conn:
            conn.execute("ALTER TABLE transactions ADD COLUMN fixed_manual INTEGER")
    if transaction_columns and "pot_id" not in transaction_columns:
        with conn:
            conn.execute("ALTER TABLE transactions ADD COLUMN pot_id INTEGER REFERENCES pots(id)")
    conn.executescript(SCHEMA)


def _migrate_to_password_links(conn: sqlite3.Connection) -> None:
    """Databases from the temporary-password version: add the column and void unused temporary passwords."""
    with conn:
        conn.execute("ALTER TABLE users ADD COLUMN password_changed_at INTEGER NOT NULL DEFAULT 0")
        # A temporary password travelled in clear (email or screen): those users get a link instead.
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE must_change_password = 1", (UNUSABLE_PASSWORD,)
        )


def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        with conn:  # commit on success, rollback on error
            yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]
