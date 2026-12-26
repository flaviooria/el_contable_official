import os

os.environ.setdefault("CONTABLE_SECRET_KEY", "test-secret-key-only-for-pytest-0123456789")

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.admin.service import create_user
from app.auth.service import create_password_token
from app.main import app

TEMPLATE_PATH = Path(__file__).parents[1] / "assets" / "plantilla_movimientos.xlsx"
PASSWORD = "a-strong-password-123"


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """mise loads the developer's .env: tests must never use the real SMTP server or URLs."""
    for key in ("SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    for key in (
        "CONTABLE_LOG_SECRET_LINKS",
        "CONTABLE_ENV",
        "CONTABLE_ADMIN_EMAIL",
        "CONTABLE_ADMIN_PASSWORD",
        "CONTABLE_SECRET_KEY_FILE",
        "CONTABLE_ADMIN_PASSWORD_FILE",
        "SMTP_PASSWORD_FILE",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    with closing(db.connect()) as conn:
        db.init_schema(conn)


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    with closing(db.connect()) as connection, connection:
        yield connection


LoginFactory = Callable[..., TestClient]


@pytest.fixture
def login() -> LoginFactory:
    """Creates a user who sets their password through a one-time link (and is then logged in)."""

    def _login(email: str, is_admin: bool = False) -> TestClient:
        with closing(db.connect()) as connection, connection:
            token = create_password_token(connection, create_user(connection, email, is_admin), "invite")
        # https so the Secure session cookie is sent back.
        client = TestClient(app, base_url="https://testserver")
        response = client.post(
            f"/set-password/{token}",
            data={"new_password": PASSWORD, "confirm_password": PASSWORD},
            follow_redirects=False,
        )
        assert response.status_code == 303
        return client

    return _login
