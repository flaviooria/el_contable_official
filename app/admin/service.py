import logging
import smtplib
import sqlite3
import time
from dataclasses import dataclass
from enum import StrEnum

from app.auth.service import PASSWORD_LINK_TTL_SECONDS, TokenPurpose, create_password_token, normalize_email
from app.db import UNUSABLE_PASSWORD
from app.mailer import MailNotConfiguredError, app_base_url, send_email
from app.security import hash_password, verify_password
from app.settings import env_admin, env_admin_email

logger = logging.getLogger(__name__)


class UserExistsError(Exception):
    pass


class EmailStatus(StrEnum):
    SENT = "sent"
    NOT_CONFIGURED = "not_configured"
    FAILED = "failed"


@dataclass(frozen=True)
class AccessLink:
    email: str
    url: str
    email_status: EmailStatus


def sync_env_admin(conn: sqlite3.Connection) -> None:
    """Creates or updates the admin defined in the environment. The environment always wins."""
    admin = env_admin()
    if admin is None:
        return
    now = int(time.time())
    row = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (admin.email,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO users (email, password_hash, is_admin, is_active, password_changed_at)"
            " VALUES (?, ?, 1, 1, ?)",
            (admin.email, hash_password(admin.password), now),
        )
        logger.info("Created the admin defined in CONTABLE_ADMIN_EMAIL")
        return
    conn.execute("UPDATE users SET is_admin = 1, is_active = 1 WHERE id = ?", (row["id"],))
    if not verify_password(row["password_hash"], admin.password):
        # New password in the environment: old sessions of this admin stop working.
        conn.execute(
            "UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
            (hash_password(admin.password), now, row["id"]),
        )
        logger.info("Updated the password of the admin defined in CONTABLE_ADMIN_EMAIL")


def is_env_admin(conn: sqlite3.Connection, user_id: int) -> bool:
    email = env_admin_email()
    row = conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
    return email is not None and row is not None and row["email"] == email


def list_users(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, email, is_admin, is_active, password_hash = ? AS is_pending FROM users ORDER BY email",
        (UNUSABLE_PASSWORD,),
    ).fetchall()


def create_user(conn: sqlite3.Connection, email: str, is_admin: bool) -> int:
    """Creates the user without a usable password: they choose it through a one-time link."""
    try:
        cursor = conn.execute(
            "INSERT INTO users (email, password_hash, is_admin, password_changed_at) VALUES (?, ?, ?, ?)",
            (normalize_email(email), UNUSABLE_PASSWORD, int(is_admin), int(time.time())),
        )
    except sqlite3.IntegrityError as error:
        raise UserExistsError(email) from error
    return int(cursor.lastrowid or 0)


def set_active(conn: sqlite3.Connection, user_id: int, is_active: bool) -> bool:
    cursor = conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (int(is_active), user_id))
    return cursor.rowcount > 0


def delete_user(conn: sqlite3.Connection, user_id: int) -> bool:
    """Deletes the user and all their data (children first: foreign keys are enforced)."""
    for table in (
        "debt_entries",
        "people",
        "transactions",
        "pot_entries",
        "pots",
        "category_rules",
        "payroll_rules",
        "categories",
        "accounts",
        "password_tokens",
    ):
        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))  # noqa: S608 (fixed table names)
    return conn.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount > 0


def issue_access_link(conn: sqlite3.Connection, user_id: int) -> AccessLink | None:
    """New one-time link for the user (invitation if they never set a password), emailed if possible."""
    row = conn.execute(
        "SELECT email, password_hash = ? AS is_pending FROM users WHERE id = ?", (UNUSABLE_PASSWORD, user_id)
    ).fetchone()
    if row is None:
        return None
    purpose: TokenPurpose = "invite" if row["is_pending"] else "reset"
    url = f"{app_base_url()}/set-password/{create_password_token(conn, user_id, purpose)}"
    return AccessLink(row["email"], url, send_access_email(row["email"], url, purpose))


def send_access_email(email: str, url: str, purpose: TokenPurpose) -> EmailStatus:
    """Never raises: the admin sees the outcome and can pass the link on by hand."""
    minutes = PASSWORD_LINK_TTL_SECONDS // 60
    intro = (
        "Te han dado acceso a El Contable."
        if purpose == "invite"
        else "Te han enviado un enlace para elegir una nueva contraseña de El Contable."
    )
    body = (
        f"Hola,\n\n{intro}\n\n"
        f"Abre este enlace para elegir tu contraseña:\n{url}\n\n"
        f"Caduca en {minutes} minutos y solo funciona una vez. Si caduca, pide otro al administrador.\n"
        f"Tu email de acceso es {email}.\n\n"
        "Si no esperabas este correo, ignóralo: nadie podrá entrar sin el enlace.\n"
    )
    subject = "Tu acceso a El Contable" if purpose == "invite" else "Elige tu nueva contraseña de El Contable"
    try:
        send_email(email, subject, body)
    except MailNotConfiguredError:
        return EmailStatus.NOT_CONFIGURED
    except smtplib.SMTPException, OSError:
        logger.exception("Could not send access email")  # the link is never logged
        return EmailStatus.FAILED
    return EmailStatus.SENT
