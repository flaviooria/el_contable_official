"""Deployment settings read from the environment."""

import os
from dataclasses import dataclass

from app.auth.service import normalize_email
from app.env import read_secret
from app.security import MIN_PASSWORD_LENGTH


@dataclass(frozen=True)
class EnvAdmin:
    email: str
    password: str


def env_admin_email() -> str | None:
    email = os.environ.get("CONTABLE_ADMIN_EMAIL", "").strip()
    return normalize_email(email) if email else None


def env_admin() -> EnvAdmin | None:
    """Admin from CONTABLE_ADMIN_EMAIL + CONTABLE_ADMIN_PASSWORD(_FILE). Raises if half-configured or weak."""
    email = env_admin_email()
    password = read_secret("CONTABLE_ADMIN_PASSWORD")
    if email is None and not password:
        return None
    if email is None or not password:
        raise RuntimeError("Define CONTABLE_ADMIN_EMAIL and CONTABLE_ADMIN_PASSWORD together (or neither)")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise RuntimeError(f"CONTABLE_ADMIN_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters")
    return EnvAdmin(email, password)
