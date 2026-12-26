import hashlib
import secrets
import sqlite3
import time
from typing import Literal

from app.security import hash_password, validate_new_password, verify_password

PASSWORD_LINK_TTL_SECONDS = 15 * 60
TokenPurpose = Literal["invite", "reset"]

# Verified when the email does not exist, so response time does not reveal valid emails.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def authenticate(conn: sqlite3.Connection, email: str, password: str) -> int | None:
    row = conn.execute(
        "SELECT id, password_hash FROM users WHERE email = ? AND is_active = 1",
        (normalize_email(email),),
    ).fetchone()
    if row is None:
        verify_password(_DUMMY_HASH, password)
        return None
    return int(row["id"]) if verify_password(row["password_hash"], password) else None


def _set_password(conn: sqlite3.Connection, user_id: int, new_password: str) -> None:
    # password_changed_at = now: every session issued before (other devices, stolen cookies) is voided.
    conn.execute(
        "UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
        (hash_password(new_password), int(time.time()), user_id),
    )


def change_password(
    conn: sqlite3.Connection, user_id: int, current_password: str, new_password: str, confirm_password: str
) -> str | None:
    """Voluntary change from inside the app. Returns an error message for the user, or None."""
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or not verify_password(row["password_hash"], current_password):
        return "La contraseña actual no es correcta."
    if error := validate_new_password(new_password, confirm_password):
        return error
    if new_password == current_password:
        return "La nueva contraseña debe ser distinta de la actual."
    _set_password(conn, user_id, new_password)
    return None


def _hash_token(token: str) -> str:
    # The token has 256 random bits: a fast hash is enough (no brute force possible), unlike passwords.
    return hashlib.sha256(token.encode()).hexdigest()


def create_password_token(conn: sqlite3.Connection, user_id: int, purpose: TokenPurpose) -> str:
    """New one-time link token (valid 15 min). Earlier links of the user stop working."""
    now = int(time.time())
    conn.execute("DELETE FROM password_tokens WHERE user_id = ? OR expires_at <= ?", (user_id, now))
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO password_tokens (token_hash, user_id, purpose, expires_at) VALUES (?, ?, ?, ?)",
        (_hash_token(token), user_id, purpose, now + PASSWORD_LINK_TTL_SECONDS),
    )
    return token


def find_password_token(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    """Email and purpose of a usable token. Read-only: opening the link must not spend it."""
    row: sqlite3.Row | None = conn.execute(
        """SELECT u.email, t.purpose FROM password_tokens t JOIN users u ON u.id = t.user_id
           WHERE t.token_hash = ? AND t.used_at IS NULL AND t.expires_at > ? AND u.is_active = 1""",
        (_hash_token(token), int(time.time())),
    ).fetchone()
    return row


def redeem_password_token(
    conn: sqlite3.Connection, token: str, new_password: str, confirm_password: str
) -> tuple[int | None, str | None]:
    """Sets the password through a one-time link. Returns (user_id, None) or (None, error message)."""
    # Validate first: a typo in the form must not burn the link.
    if error := validate_new_password(new_password, confirm_password):
        return None, error
    now = int(time.time())
    # Single statement = atomic: two simultaneous submissions cannot both succeed.
    row = conn.execute(
        """UPDATE password_tokens SET used_at = ?
           WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?
             AND user_id IN (SELECT id FROM users WHERE is_active = 1)
           RETURNING user_id""",
        (now, _hash_token(token), now),
    ).fetchone()
    if row is None:
        return None, "El enlace ha caducado o ya se ha usado. Pide uno nuevo al administrador."
    user_id = int(row["user_id"])
    _set_password(conn, user_id, new_password)
    return user_id, None
