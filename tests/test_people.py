import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.mailer import MailNotConfiguredError
from app.people import service
from tests.conftest import LoginFactory
from tests.test_web import _create_account, _import


def _person(client: TestClient, name: str, email: str = "") -> int:
    response = client.post("/people", data={"name": name, "email": email}, follow_redirects=False)
    assert response.status_code == 303
    match = re.fullmatch(r"/people/(\d+)", response.headers["location"])
    assert match
    return int(match.group(1))


def _movement(conn: sqlite3.Connection, concept: str) -> int:
    return int(conn.execute("SELECT id FROM transactions WHERE concept = ?", (concept,)).fetchone()[0])


def _balance(conn: sqlite3.Connection, person_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) FROM debt_entries WHERE person_id = ?", (person_id,)
        ).fetchone()[0]
    )


def test_the_four_cases(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    ana = _person(client, "Ana", "ana@example.com")
    dinner = _movement(conn, "Restaurante sushi tokio")  # -58,80 in the example template
    income = _movement(conn, "Transferencia recibida")  # +1.200,00

    # 1. I paid the dinner: Ana owes me half.
    client.post(f"/transactions/{dinner}/person", data={"person_id": ana, "amount": "29,40"})
    assert _balance(conn, ana) == 2940
    # A movement is never shared for more than its amount.
    over = client.post(f"/transactions/{dinner}/person", data={"person_id": ana, "amount": "30"})
    assert over.status_code == 400
    # 2. She pays me back 20 of it (part of an income).
    client.post(f"/transactions/{income}/person", data={"person_id": ana, "amount": "20"})
    assert _balance(conn, ana) == 940
    # 3. She paid the cinema for me: nothing in my bank, written by hand.
    client.post(f"/people/{ana}/entries", data={"direction": "i_owe", "amount": "12,50", "note": "Cine"})
    assert _balance(conn, ana) == 940 - 1250  # now I owe her 3,10
    # 4. I send her the 3,10 by Bizum: expense linked to her.
    bizum = _movement(conn, "Bizum")
    client.post(f"/transactions/{bizum}/person", data={"person_id": ana, "amount": "3,10"})
    assert _balance(conn, ana) == 0

    page = client.get(f"/people/{ana}").text
    assert "Estamos en paz" in page
    assert "👤 Ana · 29,40" in client.get("/transactions").text


def test_dashboard_and_statement(
    login: LoginFactory, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    ana, luis = _person(client, "Ana", "ana@example.com"), _person(client, "Luis")
    client.post(
        f"/transactions/{_movement(conn, 'Restaurante sushi tokio')}/person",
        data={"person_id": ana, "amount": "30"},
    )
    client.post(f"/people/{luis}/entries", data={"direction": "i_owe", "amount": "15", "note": "Gasolina"})

    dashboard = client.get("/").text
    assert "Te deben" in dashboard
    assert "Ana</a> · 30,00" in dashboard
    assert "Luis</a> · 15,00" in dashboard

    sent: list[tuple[str, str, str, str]] = []
    monkeypatch.setattr(
        service, "send_email", lambda *args, **kwargs: sent.append((*args, kwargs["reply_to"]))
    )
    response = client.post(f"/people/{ana}/send", follow_redirects=False)
    assert response.headers["location"] == f"/people/{ana}?sent=sent"
    [(to, _subject, body, reply_to)] = sent
    assert (to, reply_to) == ("ana@example.com", "alice@example.com")
    assert "En total me debes 30,00" in body
    assert "Restaurante sushi tokio (pagué yo)" in body
    assert "Gasolina" not in body and "Mercadona" not in body  # only what is shared with her
    assert "Extracto enviado" in client.get(response.headers["location"]).text
    # Without an email, or without SMTP, nothing is sent and the page says why.
    assert client.post(f"/people/{luis}/send").url.query == b"sent=no-email"

    def not_configured(*_: object, **__: object) -> None:
        raise MailNotConfiguredError

    monkeypatch.setattr(service, "send_email", not_configured)
    assert client.post(f"/people/{ana}/send").url.query == b"sent=not-configured"


def test_people_are_private(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice = login("alice@example.com")
    account_id = _create_account(alice, "Principal")
    _import(alice, account_id)
    ana = _person(alice, "Ana")
    dinner = _movement(conn, "Restaurante sushi tokio")
    alice.post(f"/transactions/{dinner}/person", data={"person_id": ana, "amount": "10"})

    bob = login("bob@example.com")
    bob_friend = _person(bob, "Ana")  # same name, other user: fine
    assert bob.get(f"/people/{ana}").status_code == 404
    assert bob.post(f"/people/{ana}/send").status_code == 404
    assert bob.post(f"/people/{ana}/entries", data={"direction": "i_owe", "amount": "1"}).status_code == 404
    assert (
        bob.post(f"/transactions/{dinner}/person", data={"person_id": bob_friend, "amount": "1"}).status_code
        == 404
    )
    assert alice.post("/people", data={"name": "ana"}).status_code == 400  # duplicate (case-insensitive)
    assert alice.post("/people", data={"name": "Eva", "email": "no-es-un-correo"}).status_code == 400

    # Deleting the account keeps the debt (it is still owed), without its bank movement.
    alice.post(f"/accounts/{account_id}/delete")
    assert [tuple(row) for row in conn.execute("SELECT amount_cents, transaction_id FROM debt_entries")] == [
        (1000, None)
    ]
    alice.post(f"/people/{ana}/delete")
    assert conn.execute("SELECT COUNT(*) FROM debt_entries").fetchone()[0] == 0
