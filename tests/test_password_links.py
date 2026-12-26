import sqlite3
import time
from contextlib import closing

import jwt
import pytest
from fastapi.testclient import TestClient

from app import db
from app.admin import create_admin
from app.admin.service import create_user
from app.auth.service import authenticate, create_password_token
from app.main import app
from app.security import COOKIE_NAME, JWT_ALGORITHM, secret_key
from tests.conftest import PASSWORD, LoginFactory

NEW_PASSWORD = {"new_password": PASSWORD, "confirm_password": PASSWORD}


def _client() -> TestClient:
    return TestClient(app, base_url="https://testserver")


def _invite(conn: sqlite3.Connection, email: str = "new@example.com") -> tuple[int, str]:
    user_id = create_user(conn, email, is_admin=False)
    token = create_password_token(conn, user_id, "invite")
    conn.commit()
    return user_id, token


def test_invited_user_has_no_usable_password(conn: sqlite3.Connection) -> None:
    _invite(conn)
    assert authenticate(conn, "new@example.com", "!") is None
    assert authenticate(conn, "new@example.com", "") is None


def test_link_is_single_use_and_opening_it_does_not_spend_it(conn: sqlite3.Connection) -> None:
    _, token = _invite(conn)
    client = _client()
    for _ in range(2):  # mail scanners / previews open the link first
        page = client.get(f"/set-password/{token}")
        assert page.status_code == 200 and "new@example.com" in page.text
        assert page.headers["cache-control"] == "no-store"

    typo = client.post(f"/set-password/{token}", data={"new_password": PASSWORD, "confirm_password": "other"})
    assert typo.status_code == 400 and "no coinciden" in typo.text
    weak = client.post(f"/set-password/{token}", data={"new_password": "short", "confirm_password": "short"})
    assert weak.status_code == 400  # form errors do not burn the link

    response = client.post(f"/set-password/{token}", data=NEW_PASSWORD, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert client.get("/", follow_redirects=False).status_code == 200  # logged in

    reused = _client().post(f"/set-password/{token}", data=NEW_PASSWORD)
    assert reused.status_code == 400 and "caducado o ya se ha usado" in reused.text
    assert _client().get(f"/set-password/{token}").status_code == 410
    assert authenticate(conn, "new@example.com", PASSWORD) is not None


def test_link_expires(conn: sqlite3.Connection) -> None:
    _, token = _invite(conn)
    conn.execute("UPDATE password_tokens SET expires_at = ?", (int(time.time()) - 1,))
    conn.commit()
    assert _client().get(f"/set-password/{token}").status_code == 410
    assert _client().post(f"/set-password/{token}", data=NEW_PASSWORD).status_code == 400


def test_link_lasts_15_minutes(conn: sqlite3.Connection) -> None:
    before = int(time.time())
    _invite(conn)
    expires_at = conn.execute("SELECT expires_at FROM password_tokens").fetchone()[0]
    assert before + 15 * 60 <= expires_at <= int(time.time()) + 15 * 60


def test_new_link_voids_the_previous_one(conn: sqlite3.Connection) -> None:
    user_id, old = _invite(conn)
    new = create_password_token(conn, user_id, "reset")
    conn.commit()
    assert _client().get(f"/set-password/{old}").status_code == 410
    assert _client().get(f"/set-password/{new}").status_code == 200


def test_only_the_token_hash_is_stored(conn: sqlite3.Connection) -> None:
    _, token = _invite(conn)
    stored = conn.execute("SELECT token_hash FROM password_tokens").fetchone()[0]
    assert token not in stored and len(stored) == 64


def test_deactivated_user_cannot_use_link(conn: sqlite3.Connection) -> None:
    user_id, token = _invite(conn)
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
    conn.commit()
    assert _client().post(f"/set-password/{token}", data=NEW_PASSWORD).status_code == 400


def test_password_change_logs_out_older_sessions(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    user_id = conn.execute("SELECT id FROM users").fetchone()[0]
    # A session from another device, issued before the change.
    old_session = _client()
    issued = int(time.time()) - 60
    old_session.cookies.set(
        COOKIE_NAME,
        jwt.encode({"sub": str(user_id), "iat": issued, "exp": issued + 3600}, secret_key(), JWT_ALGORITHM),
    )
    conn.execute("UPDATE users SET password_changed_at = ?", (issued - 1,))
    conn.commit()
    assert old_session.get("/", follow_redirects=False).status_code == 200

    new_password = PASSWORD + "-2"
    response = client.post(
        "/change-password",
        data={"current_password": PASSWORD, "new_password": new_password, "confirm_password": new_password},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert client.get("/", follow_redirects=False).status_code == 200  # fresh cookie for this device
    assert old_session.get("/", follow_redirects=False).headers["location"] == "/login"


def test_session_without_issued_at_is_rejected(login: LoginFactory, conn: sqlite3.Connection) -> None:
    login("alice@example.com")
    forged = _client()
    forged.cookies.set(
        COOKIE_NAME, jwt.encode({"sub": "1", "exp": int(time.time()) + 3600}, secret_key(), JWT_ALGORITHM)
    )
    assert forged.get("/", follow_redirects=False).headers["location"] == "/login"


def test_migration_from_temporary_passwords(tmp_path: object, monkeypatch: pytest.MonkeyPatch) -> None:
    with closing(db.connect()) as conn:
        conn.executescript(
            """DROP TABLE IF EXISTS password_tokens; DROP TABLE IF EXISTS transactions;
               DROP TABLE IF EXISTS category_rules; DROP TABLE IF EXISTS accounts; DROP TABLE users;
               CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE,
                   password_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
                   is_active INTEGER NOT NULL DEFAULT 1,
                   must_change_password INTEGER NOT NULL DEFAULT 1);
               INSERT INTO users (email, password_hash, must_change_password) VALUES
                   ('pending@example.com', 'argon-temp', 1), ('active@example.com', 'argon-real', 0);"""
        )
        db.init_schema(conn)
        rows = dict(conn.execute("SELECT email, password_hash FROM users").fetchall())
        assert rows == {"pending@example.com": db.UNUSABLE_PASSWORD, "active@example.com": "argon-real"}
        assert "password_changed_at" in {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        db.init_schema(conn)  # idempotent


def test_create_admin_cli_prints_a_link(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONTABLE_ENV", "development")
    monkeypatch.setattr("sys.argv", ["create_admin", "Boss@Example.com"])
    create_admin.main()
    first = capsys.readouterr().out
    assert "Admin boss@example.com creado." in first and "/set-password/" in first
    create_admin.main()  # existing user: recovery link instead of an error
    second = capsys.readouterr().out
    assert "ya existe" in second and "/set-password/" in second
