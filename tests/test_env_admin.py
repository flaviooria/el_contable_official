import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.admin import create_admin
from app.admin.service import create_user, sync_env_admin
from app.auth.service import authenticate
from app.main import app
from tests.conftest import PASSWORD, LoginFactory

ADMIN_EMAIL = "boss@example.com"
ENV_PASSWORD = "env-admin-password-1"


@pytest.fixture
def env_admin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTABLE_ADMIN_EMAIL", " Boss@Example.com ")
    monkeypatch.setenv("CONTABLE_ADMIN_PASSWORD", ENV_PASSWORD)


def _login(email: str, password: str) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    response = client.post("/login", data={"email": email, "password": password}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return client


@pytest.mark.usefixtures("env_admin")
def test_startup_creates_the_env_admin(conn: sqlite3.Connection) -> None:
    with TestClient(app, base_url="https://testserver"):  # runs the lifespan, like a real start
        pass
    row = conn.execute("SELECT is_admin, is_active FROM users WHERE email = ?", (ADMIN_EMAIL,)).fetchone()
    assert tuple(row) == (1, 1)
    assert authenticate(conn, ADMIN_EMAIL, ENV_PASSWORD) is not None


@pytest.mark.usefixtures("env_admin")
def test_env_password_change_applies_on_restart(
    conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    sync_env_admin(conn)
    conn.commit()
    old_session = _login(ADMIN_EMAIL, ENV_PASSWORD)
    sync_env_admin(conn)  # same password: nothing changes, the session survives
    conn.commit()
    assert old_session.get("/", follow_redirects=False).status_code == 200

    monkeypatch.setenv("CONTABLE_ADMIN_PASSWORD", "a-brand-new-env-password")
    time.sleep(1.1)  # sessions and password_changed_at have 1 s resolution
    sync_env_admin(conn)
    conn.commit()
    assert authenticate(conn, ADMIN_EMAIL, ENV_PASSWORD) is None
    assert authenticate(conn, ADMIN_EMAIL, "a-brand-new-env-password") is not None
    assert old_session.get("/", follow_redirects=False).headers["location"] == "/login"


@pytest.mark.usefixtures("env_admin")
def test_env_admin_is_promoted_and_reactivated(conn: sqlite3.Connection) -> None:
    user_id = create_user(conn, ADMIN_EMAIL, is_admin=False)
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (user_id,))
    sync_env_admin(conn)
    assert tuple(conn.execute("SELECT is_admin, is_active FROM users").fetchone()) == (1, 1)


@pytest.mark.parametrize(
    "variables",
    [
        {"CONTABLE_ADMIN_EMAIL": ADMIN_EMAIL},
        {"CONTABLE_ADMIN_PASSWORD": ENV_PASSWORD},
        {"CONTABLE_ADMIN_EMAIL": ADMIN_EMAIL, "CONTABLE_ADMIN_PASSWORD": "short"},
    ],
)
def test_bad_env_admin_config_stops_startup(
    variables: dict[str, str], monkeypatch: pytest.MonkeyPatch, conn: sqlite3.Connection
) -> None:
    for key, value in variables.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError, match="CONTABLE_ADMIN"):
        sync_env_admin(conn)


def test_no_env_admin_is_fine(conn: sqlite3.Connection) -> None:
    sync_env_admin(conn)
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


@pytest.mark.usefixtures("env_admin")
def test_env_admin_cannot_be_changed_from_the_web(login: LoginFactory, conn: sqlite3.Connection) -> None:
    sync_env_admin(conn)
    conn.commit()
    env_admin_id = conn.execute("SELECT id FROM users WHERE email = ?", (ADMIN_EMAIL,)).fetchone()[0]
    boss = _login(ADMIN_EMAIL, ENV_PASSWORD)
    other_admin = login("second@example.com", is_admin=True)

    assert "CONTABLE_ADMIN_PASSWORD" in boss.get("/change-password").text
    blocked = boss.post(
        "/change-password",
        data={"current_password": ENV_PASSWORD, "new_password": PASSWORD, "confirm_password": PASSWORD},
    )
    assert blocked.status_code == 400
    assert authenticate(conn, ADMIN_EMAIL, ENV_PASSWORD) is not None

    for action, data in (("send-link", {}), ("active", {"is_active": "false"}), ("delete", {})):
        response = other_admin.post(f"/admin/users/{env_admin_id}/{action}", data=data)
        assert response.status_code == 400, action
        assert "variables de entorno" in response.text
    assert conn.execute("SELECT is_active FROM users WHERE id = ?", (env_admin_id,)).fetchone()[0] == 1
    assert "Se gestiona con CONTABLE_ADMIN_*" in other_admin.get("/admin/users").text


@pytest.mark.parametrize("environment", [None, "production", "staging", ""])
def test_create_admin_refuses_outside_development(
    environment: str | None, monkeypatch: pytest.MonkeyPatch, conn: sqlite3.Connection
) -> None:
    if environment is not None:
        monkeypatch.setenv("CONTABLE_ENV", environment)
    monkeypatch.setattr("sys.argv", ["create_admin", "intruder@example.com"])
    with pytest.raises(SystemExit, match="solo funciona en local"):
        create_admin.main()
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
