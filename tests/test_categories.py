import sqlite3

from tests.conftest import LoginFactory
from tests.test_web import _create_account, _import


def _names(page: str) -> list[str]:
    return [
        line.split(">")[1].split("<")[0] for line in page.splitlines() if 'href="/transactions?q=' in line
    ]


def test_categories_page_lists_the_defaults(login: LoginFactory) -> None:
    page = login("alice@example.com").get("/categories").text
    names = _names(page)
    assert "Supermercado" in names and "Otros" in names and "Ingresos" in names
    assert page.count("Necesaria") == 2  # Otros and Ingresos cannot be deleted


def test_create_category_is_per_user_and_case_insensitive(login: LoginFactory) -> None:
    alice, bob = login("alice@example.com"), login("bob@example.com")
    response = alice.post("/categories", data={"name": "  Mascotas  "}, follow_redirects=False)
    assert response.status_code == 303
    assert "Mascotas" in _names(alice.get("/categories").text)
    assert "Mascotas" not in _names(bob.get("/categories").text)  # each user has their own list

    alice.post("/categories", data={"name": "mascotas"})  # same category, different case
    assert _names(alice.get("/categories").text).count("Mascotas") == 1
    assert "mascotas" not in _names(alice.get("/categories").text)
    assert alice.post("/categories", data={"name": "x" * 41}).status_code == 400


def test_delete_category_moves_movements_to_otros(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice = login("alice@example.com")
    _import(alice, _create_account(alice, "Principal"))
    taxi = conn.execute("SELECT id FROM transactions WHERE concept LIKE 'Taxi 110%'").fetchone()["id"]
    alice.post(f"/transactions/{taxi}/apply-similar")  # learn "Transporte" for that concept

    response = alice.post("/categories/delete", data={"name": "transporte"}, follow_redirects=False)
    # Transporte: the two taxis and the Bizum "Enviado: tren".
    assert response.status_code == 303 and "moved=3" in response.headers["location"]
    taxi_categories = {
        row[0]
        for row in conn.execute("SELECT DISTINCT category FROM transactions WHERE concept LIKE 'Taxi%'")
    }
    assert taxi_categories == {"Otros"}
    assert (
        conn.execute("SELECT COUNT(*) FROM category_rules WHERE category = 'Transporte'").fetchone()[0] == 0
    )
    assert "Transporte" not in _names(alice.get("/categories").text)

    # A new import no longer assigns the deleted category by keyword.
    conn.execute("DELETE FROM transactions")
    conn.commit()
    _import(alice, _create_account(alice, "Otra"))
    taxis = {row[0] for row in conn.execute("SELECT category FROM transactions WHERE concept LIKE 'Taxi%'")}
    assert taxis == {"Otros"}


def test_protected_and_unknown_categories(login: LoginFactory) -> None:
    alice, bob = login("alice@example.com"), login("bob@example.com")
    assert alice.post("/categories/delete", data={"name": "Otros"}).status_code == 400
    assert alice.post("/categories/delete", data={"name": "ingresos"}).status_code == 400
    assert alice.post("/categories/delete", data={"name": "No existe"}).status_code == 404
    bob.post("/categories", data={"name": "Solo de Bob"})
    assert alice.post("/categories/delete", data={"name": "Solo de Bob"}).status_code == 404
    assert "Solo de Bob" in _names(bob.get("/categories").text)


def test_migration_adds_category_manual(conn: sqlite3.Connection) -> None:
    from app.db import init_schema

    conn.executescript(
        """DROP TABLE transactions;
           CREATE TABLE transactions (id INTEGER PRIMARY KEY, user_id INTEGER, account_id INTEGER, date TEXT,
               concept TEXT, description TEXT, amount_cents INTEGER, balance_cents INTEGER, category TEXT,
               rule_key TEXT);
           INSERT INTO transactions VALUES (1, 1, 1, '2026-01-01', 'a', '', -1, 1, 'Otros', 'a|');"""
    )
    init_schema(conn)
    assert tuple(
        conn.execute("SELECT category_manual, notes, fixed_manual, pot_id FROM transactions").fetchone()
    ) == (
        0,
        "",
        None,
        None,
    )
