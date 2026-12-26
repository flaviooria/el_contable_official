import re
import sqlite3

from fastapi.testclient import TestClient

from tests.conftest import LoginFactory
from tests.test_web import _create_account, _import


def _pot(client: TestClient, account_id: int, name: str) -> int:
    assert (
        client.post(
            "/pots", data={"account_id": account_id, "name": name}, follow_redirects=False
        ).status_code
        == 303
    )
    match = re.search(
        rf'/pots/(\d+)/delete"\s+data-confirm="¿Borrar la hucha «{name}»', client.get("/pots").text
    )
    assert match
    return int(match.group(1))


def _entry(client: TestClient, pot_id: int, amount: str, direction: str = "in") -> int:
    response = client.post(
        f"/pots/{pot_id}/entries", data={"amount": amount, "direction": direction}, follow_redirects=False
    )
    return response.status_code


def _balance(conn: sqlite3.Connection, pot_id: int) -> int:
    from app.pots.service import get_pot

    user_id = conn.execute("SELECT user_id FROM pots WHERE id = ?", (pot_id,)).fetchone()[0]
    pot = get_pot(conn, user_id, pot_id)
    assert pot
    return int(pot["balance_cents"])


def test_pot_entries_expenses_and_free_money(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    _import(client, account_id)
    savings = _pot(client, account_id, "Ahorro")
    shopping = _pot(client, account_id, "Compras")

    assert _entry(client, savings, "500") == 303
    assert _entry(client, savings, "120,50", "out") == 303
    assert _entry(client, savings, "1000", "out") == 400  # more than what is in it
    assert _entry(client, savings, "0") == 400
    assert _entry(client, savings, "abc") == 400
    assert _balance(conn, savings) == 37950

    assert _entry(client, shopping, "100") == 303
    expense_id = conn.execute("SELECT id FROM transactions WHERE amount_cents = -8300").fetchone()[0]
    response = client.post(
        f"/transactions/{expense_id}/pot",
        data={"pot_id": str(shopping)},
        headers={"Accept": "application/json"},
    )
    assert response.json() == {"pot_id": str(shopping)}
    assert _balance(conn, shopping) == 10000 - 8300  # the expense draws the pot down

    from app.pots.service import account_money

    user_id = conn.execute("SELECT id FROM users WHERE email = 'alice@example.com'").fetchone()[0]
    [money] = account_money(conn, user_id)
    assert money.in_pots_cents == 37950 + 1700
    assert money.free_cents == money.balance_cents - money.in_pots_cents  # type: ignore[operator]
    page = client.get("/pots").text
    assert "Disponible libre" in page
    assert "Gasto: Comercio xyz centro" in page  # in the pot's history

    client.post(f"/pots/{shopping}/delete")
    assert conn.execute("SELECT pot_id FROM transactions WHERE id = ?", (expense_id,)).fetchone()[0] is None


def test_pots_are_private_and_per_account(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice = login("alice@example.com")
    main_id = _create_account(alice, "Principal")
    other_id = _create_account(alice, "Ahorro")
    _import(alice, main_id)
    pot_id = _pot(alice, other_id, "Viaje")
    expense_id = conn.execute("SELECT id FROM transactions WHERE amount_cents < 0 LIMIT 1").fetchone()[0]
    # A pot only pays expenses of its own account.
    assert alice.post(f"/transactions/{expense_id}/pot", data={"pot_id": str(pot_id)}).status_code == 404

    bob = login("bob@example.com")
    assert bob.post("/pots", data={"account_id": main_id, "name": "Mía"}).status_code == 404
    assert _entry(bob, pot_id, "10") == 404
    assert bob.post(f"/pots/{pot_id}/delete").status_code == 404
    assert "Viaje" not in bob.get("/pots").text

    assert alice.post("/pots", data={"account_id": other_id, "name": "viaje"}).status_code == 400  # duplicate
    alice.post(f"/accounts/{other_id}/delete")
    assert conn.execute("SELECT COUNT(*) FROM pots").fetchone()[0] == 0


def test_leftover_goes_to_a_pot_once(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    _import(client, account_id)
    pot_id = _pot(client, account_id, "Ahorro")
    payroll = conn.execute(
        "SELECT id, amount_cents, balance_cents FROM transactions WHERE amount_cents > 0"
    ).fetchone()
    client.post(f"/transactions/{payroll['id']}/payroll")
    page = client.get("/pots").text
    assert "te sobraron" in page
    start = re.search(r'name="period_start" value="([\d-]+)"', page)
    assert start

    assert client.post(f"/pots/{pot_id}/leftover", data={"period_start": start.group(1)}).status_code == 200
    assert _balance(conn, pot_id) == payroll["balance_cents"] - payroll["amount_cents"]
    assert "te sobraron" not in client.get("/pots").text  # offered once per period
    again = client.post(f"/pots/{pot_id}/leftover", data={"period_start": start.group(1)})
    assert again.status_code == 400
    assert client.post(f"/pots/{pot_id}/leftover", data={"period_start": "2000-01-01"}).status_code == 404
