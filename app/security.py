from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app.db import Db
from app.env import read_secret

COOKIE_NAME = "session"
TOKEN_TTL = timedelta(hours=8)
JWT_ALGORITHM = "HS256"
MIN_SECRET_LENGTH = 32
MIN_PASSWORD_LENGTH = 12

_hasher = PasswordHasher()


class LoginRequiredError(Exception):
    pass


@dataclass(frozen=True)
class User:
    id: int
    email: str
    is_admin: bool


def secret_key() -> str:
    key = read_secret("CONTABLE_SECRET_KEY")
    if len(key) < MIN_SECRET_LENGTH:
        raise RuntimeError(f"CONTABLE_SECRET_KEY must be at least {MIN_SECRET_LENGTH} characters")
    return key


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError, InvalidHashError:
        return False


def validate_new_password(new_password: str, confirm_password: str) -> str | None:
    """Error message for the user, or None if the new password is acceptable."""
    if len(new_password) < MIN_PASSWORD_LENGTH:
        return f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres."
    if new_password != confirm_password:
        return "Las contraseñas no coinciden."
    return None


def create_token(user_id: int) -> str:
    now = datetime.now(UTC)
    payload = {"sub": str(user_id), "iat": int(now.timestamp()), "exp": now + TOKEN_TTL}
    return jwt.encode(payload, secret_key(), algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> tuple[int, int] | None:
    """(user_id, issued_at) of a valid, unexpired session token."""
    try:
        payload = jwt.decode(
            token, secret_key(), algorithms=[JWT_ALGORITHM], options={"require": ["sub", "iat", "exp"]}
        )
        return int(payload["sub"]), int(payload["iat"])
    except jwt.InvalidTokenError, KeyError, ValueError:
        return None


def login_response(user_id: int, redirect_to: str = "/") -> Response:
    response = RedirectResponse(redirect_to, status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        create_token(user_id),
        max_age=int(TOKEN_TTL.total_seconds()),
        httponly=True,
        secure=True,
        samesite="strict",
    )
    return response


def current_user(request: Request, conn: Db) -> User:
    token = request.cookies.get(COOKIE_NAME)
    session = decode_token(token) if token else None
    if session is None:
        raise LoginRequiredError
    user_id, issued_at = session
    row = conn.execute(
        "SELECT id, email, is_admin, password_changed_at FROM users WHERE id = ? AND is_active = 1",
        (user_id,),
    ).fetchone()
    # Sessions issued before the last password change (or a deactivation) stop working at once.
    if row is None or issued_at < row["password_changed_at"]:
        raise LoginRequiredError
    return User(row["id"], row["email"], bool(row["is_admin"]))


def require_admin(user: Annotated[User, Depends(current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403)
    return user


CurrentUser = Annotated[User, Depends(current_user)]
AdminUser = Annotated[User, Depends(require_admin)]
