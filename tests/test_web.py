import io
import re
import smtplib
import sqlite3
from email.message import EmailMessage
from typing import ClassVar

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.main import app
from app.reports.export import XLSX_MEDIA_TYPE
from app.transactions.router import page_window
from app.transactions.service import TemplateError, read_template
from tests.conftest import PASSWORD, TEMPLATE_PATH, LoginFactory


def _create_account(client: TestClient, name: str) -> int:
    client.post("/accounts", data={"name": name})
    match = re.search(r'account_id=(\d+)">' + name, client.get("/accounts").text)
    assert match
    return int(match.group(1))


def _import(client: TestClient, account_id: int) -> int:
    with TEMPLATE_PATH.open("rb") as file:
        return client.post(
            "/transactions/import",
            data={"account_id": str(account_id)},
            files={"file": ("plantilla_movimientos.xlsx", file)},
            follow_redirects=False,
        ).status_code


def test_anonymous_is_redirected_to_login() -> None:
    client = TestClient(app, base_url="https://testserver")
    for path in ("/", "/transactions", "/accounts", "/admin/users"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_admin_routes_require_admin(login: LoginFactory) -> None:
    assert login("user@example.com").get("/admin/users").status_code == 403
    admin = login("admin@example.com", is_admin=True)
    response = admin.post("/admin/users", data={"email": "other@example.com"})
    assert response.status_code == 200
    assert "Enlace de acceso de" in response.text  # SMTP not configured: the admin gets the link


def test_deactivated_user_loses_access(login: LoginFactory, conn: sqlite3.Connection) -> None:
    user = login("user@example.com")
    admin = login("admin@example.com", is_admin=True)
    user_id = conn.execute("SELECT id FROM users WHERE email = 'user@example.com'").fetchone()["id"]
    admin.post(f"/admin/users/{user_id}/active", data={"is_active": "false"})
    assert user.get("/", follow_redirects=False).headers["location"] == "/login"


def test_users_cannot_see_or_touch_each_other(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice, bob = login("alice@example.com"), login("bob@example.com", is_admin=True)
    alice_account = _create_account(alice, "Principal")
    assert _import(alice, alice_account) == 303
    alice_transaction = conn.execute("SELECT id FROM transactions LIMIT 1").fetchone()["id"]

    # Bob (even as admin) sees nothing of Alice.
    assert f"account_id={alice_account}" not in bob.get("/accounts").text
    assert "Taxi" not in bob.get("/transactions").text
    assert "Taxi" not in bob.get(f"/transactions?account_id={alice_account}").text
    assert "No hay movimientos" in bob.get("/").text
    # ...and cannot write into her data.
    assert _import(bob, alice_account) == 404
    assert (
        bob.post(f"/transactions/{alice_transaction}/category", data={"category": "Hack"}).status_code == 404
    )
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE category = 'Hack'").fetchone()[0] == 0

    # Alice sees her own data and reports.
    assert "Taxi" in alice.get("/transactions").text
    dashboard = alice.get("/")
    assert dashboard.status_code == 200
    assert "Proyección de gasto</h2>" in dashboard.text and "<p>septiembre de 2026</p>" in dashboard.text
    assert "¿Qué cuenta como gasto hormiga?" in dashboard.text
    assert "Content-Security-Policy" in dashboard.headers


def test_category_change_from_web(login: LoginFactory) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    _import(client, account_id)
    match = re.search(r"/transactions/(\d+)/category", client.get("/transactions?q=xyz").text)
    assert match
    response = client.post(
        f"/transactions/{match.group(1)}/category",
        data={"category": "Ropa", "return_query": "q=xyz"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/transactions?q=xyz"
    assert 'value="Ropa"' in client.get("/transactions?q=xyz").text


def test_import_asks_confirmation_on_date_warnings(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    frame = pd.DataFrame(
        {
            "Fecha": ["12/10/2026", "12/05/2026", "11/09/2026", "11/02/2026"],  # US MM/DD export
            "Concepto": ["a", "b", "c", "d"],
            "Movimiento": [""] * 4,
            "Importe": ["-1,00EUR"] * 4,
            "Disponible": ["10,00", "11,00", "12,00", "13,00"],
        }
    )
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)

    def upload(**extra: str) -> httpx.Response:
        return client.post(
            "/transactions/import",
            data={"account_id": str(account_id), **extra},
            files={"file": ("plantilla.xlsx", buffer.getvalue())},
            follow_redirects=False,
        )

    warned = upload()
    assert warned.status_code == 200
    assert "No se ha importado nada" in warned.text and "mes/día" in warned.text
    assert "del <strong>11 de febrero de 2026</strong>" in warned.text  # 11/02/2026 read day-first
    assert "al <strong>12 de octubre de 2026</strong>" in warned.text
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0

    assert upload(confirm="true").status_code == 303
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 4


def test_import_banner_spells_out_dates(login: LoginFactory) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    with TEMPLATE_PATH.open("rb") as file:
        page = client.post(
            "/transactions/import", data={"account_id": str(account_id)}, files={"file": ("p.xlsx", file)}
        )
    assert "Importados 19 movimientos nuevos" in page.text
    assert "del <strong>14 de septiembre de 2026</strong>" in page.text
    assert "al <strong>28 de septiembre de 2026</strong>" in page.text
    assert "28/09/2026" in page.text  # table uses dd/mm/aaaa


def test_user_deletes_own_account_only(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice, bob = login("alice@example.com"), login("bob@example.com")
    alice_account = _create_account(alice, "Principal")
    _import(alice, alice_account)
    assert bob.post(f"/accounts/{alice_account}/delete", follow_redirects=False).status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 19

    assert alice.post(f"/accounts/{alice_account}/delete", follow_redirects=False).status_code == 303
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0


def test_admin_deletes_user_with_all_data(login: LoginFactory, conn: sqlite3.Connection) -> None:
    alice, admin = login("alice@example.com"), login("admin@example.com", is_admin=True)
    account_id = _create_account(alice, "Principal")
    _import(alice, account_id)
    alice_id = conn.execute("SELECT id FROM users WHERE email = 'alice@example.com'").fetchone()["id"]
    admin_id = conn.execute("SELECT id FROM users WHERE email = 'admin@example.com'").fetchone()["id"]

    assert alice.post(f"/admin/users/{admin_id}/delete").status_code == 403
    assert admin.post(f"/admin/users/{admin_id}/delete").status_code == 400  # not yourself
    assert admin.post(f"/admin/users/{alice_id}/delete").status_code == 200
    for table in ("transactions", "accounts", "category_rules"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
    assert alice.get("/", follow_redirects=False).headers["location"] == "/login"


class FakeSmtp:
    sent: ClassVar[list[EmailMessage]] = []
    fail = False

    def __init__(self, host: str, port: int, timeout: float) -> None:
        assert (host, port) == ("smtp.example.com", 587)

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def starttls(self, context: object) -> None:
        pass

    def login(self, username: str, password: str) -> None:
        assert (username, password) == ("mailer", "smtp-secret")

    def send_message(self, message: EmailMessage) -> None:
        if self.fail:
            raise smtplib.SMTPException("boom")
        self.sent.append(message)


def test_invitation_email(login: LoginFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "SMTP_HOST": "smtp.example.com",
        "SMTP_USERNAME": "mailer",
        "SMTP_PASSWORD": "smtp-secret",
        "SMTP_FROM": "El Contable <no-reply@example.com>",
        "APP_BASE_URL": "https://contable.example.com/",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    FakeSmtp.sent.clear()
    admin = login("admin@example.com", is_admin=True)

    page = admin.post("/admin/users", data={"email": "New@Example.com"})
    assert "Hemos enviado a" in page.text
    assert "/set-password/" not in page.text  # not shown once emailed
    message = FakeSmtp.sent[0]
    assert message["To"] == "new@example.com"
    body = message.get_content()
    assert "Contraseña" not in body.split("\n")[0] and "contraseña temporal" not in body.lower()
    assert "Caduca en 15 minutos" in body
    link = re.search(r"https://contable\.example\.com(/set-password/\S+)", body)
    assert link

    # The emailed link lets the user choose a password and logs them in.
    client = TestClient(app, base_url="https://testserver")
    assert "Bienvenido/a" in client.get(link.group(1)).text
    response = client.post(
        link.group(1), data={"new_password": PASSWORD, "confirm_password": PASSWORD}, follow_redirects=False
    )
    assert response.headers["location"] == "/"
    assert client.get("/", follow_redirects=False).status_code == 200

    monkeypatch.setattr(FakeSmtp, "fail", True)
    page = admin.post("/admin/users", data={"email": "other@example.com"})
    assert "No se pudo enviar el correo" in page.text
    assert "https://contable.example.com/set-password/" in page.text  # fallback: admin passes it on
    assert page.headers["cache-control"] == "no-store"


def test_download_blank_template_matches_the_importer(login: LoginFactory) -> None:
    client = login("alice@example.com")
    assert "Descargar plantilla" in client.get("/transactions/import").text
    response = client.get("/transactions/template.xlsx")
    assert response.status_code == 200
    assert "plantilla_movimientos.xlsx" in response.headers["content-disposition"]
    with pytest.raises(TemplateError, match="no tiene movimientos"):  # right columns, just empty
        read_template(io.BytesIO(response.content))
    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["Movimientos", "Instrucciones"]


def test_export_report_uses_filters(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    account_id = _create_account(client, "Principal")
    _import(client, account_id)

    dashboard = client.get("/?q=taxi")
    assert 'href="/report.xlsx?q=taxi"' in dashboard.text
    response = client.get("/report.xlsx?q=taxi&ant_max=5")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(XLSX_MEDIA_TYPE)
    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["Resumen", "Mes a mes", "Categorías", "Gastos hormiga", "Movimientos"]
    summary = {row[0]: row[1] for row in workbook["Resumen"].iter_rows(values_only=True) if row and row[0]}
    assert summary["Texto"] == "taxi"
    assert summary["Cuenta"] == "Todas"
    assert summary["Gasto hormiga: pagos de hasta"] == "5,00\u00a0€"
    assert summary["Gastos"] == pytest.approx(13.69)  # only the two taxis: 6,60 + 7,09
    assert len(list(workbook["Movimientos"].iter_rows(min_row=2))) == 2


def test_export_never_writes_formulas(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    evil = '=HYPERLINK("http://evil.example","clic")'
    conn.execute("UPDATE transactions SET concept = ? WHERE concept = 'Comercio xyz centro'", (evil,))
    conn.commit()
    workbook = load_workbook(io.BytesIO(client.get("/report.xlsx").content))
    cells = [cell for row in workbook["Movimientos"].iter_rows() for cell in row if cell.value == evil]
    assert cells
    assert all(cell.data_type == "s" for cell in cells)  # stored as text, Excel will not run it


def test_category_change_without_reload(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    # Same file in two accounts: every concept appears twice, so learning must update both rows.
    _import(client, _create_account(client, "Principal"))
    _import(client, _create_account(client, "Ahorro"))
    ids = [
        row["id"] for row in conn.execute("SELECT id FROM transactions WHERE concept = 'Comercio xyz centro'")
    ]
    assert len(ids) == 2

    response = client.post(
        f"/transactions/{ids[0]}/category",
        data={"category": "  Ropa   y calzado "},
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert response.json() == {
        "category": "Ropa y calzado",
        "transaction_ids": [ids[0]],  # only this movement
        "concept": "Comercio xyz centro",
        "similar_count": 1,  # the copy in the other account is offered, not changed
    }
    other_row = conn.execute("SELECT category FROM transactions WHERE id = ?", (ids[1],)).fetchone()[0]
    assert other_row == "Otros"

    applied = client.post(f"/transactions/{ids[0]}/apply-similar", headers={"Accept": "application/json"})
    assert applied.json() == {"category": "Ropa y calzado", "transaction_ids": sorted(ids)}
    assert "Ropa y calzado" in client.get("/categories").text  # created in the user's list

    error = client.post(
        f"/transactions/{ids[0]}/category",
        data={"category": "x" * 41},
        headers={"Accept": "application/json"},
    )
    assert error.status_code == 400 and "categoría" in error.json()["detail"]
    other = login("bob@example.com")
    assert (
        other.post(
            f"/transactions/{ids[0]}/category",
            data={"category": "Hack"},
            headers={"Accept": "application/json"},
        ).status_code
        == 404
    )


def test_transactions_are_paged_by_10(login: LoginFactory) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))  # 19 rows

    first = client.get("/transactions")
    assert first.text.count("data-category-form") == 10
    assert "Mostrando 1–10 de 19 movimientos" in first.text
    assert 'href="/transactions?page=2"' in first.text

    second = client.get("/transactions?page=2")
    assert second.text.count("data-category-form") == 9
    assert "Mostrando 11–19 de 19 movimientos" in second.text
    assert 'aria-current="page">2</span>' in second.text

    assert "Mostrando 11–19" in client.get("/transactions?page=99").text  # clamped to the last page
    assert "Mostrando 1–10" in client.get("/transactions?page=abc").text

    filtered = client.get("/transactions?q=taxi")  # 2 rows: one page, no pagination bar
    assert filtered.text.count("data-category-form") == 2
    assert "Páginas de movimientos" not in filtered.text
    # Category fallback returns to the same filters and page.
    assert 'name="return_query" value="page=2"' in second.text


def test_page_window() -> None:
    assert page_window(1, 1) == [1]
    assert page_window(1, 3) == [1, 2, 3]
    assert page_window(1, 10) == [1, 2, 3, None, 10]
    assert page_window(6, 12) == [1, None, 4, 5, 6, 7, 8, None, 12]
    assert page_window(12, 12) == [1, None, 10, 11, 12]


def test_category_is_a_select_with_the_current_value(login: LoginFactory) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    page = client.get("/transactions?q=xyz").text
    assert "data-category-select" in page and "<datalist" not in page
    assert '<option value="Otros" selected>Otros</option>' in page
    assert '<option value="Supermercado" >Supermercado</option>' in page
    assert "tom-select" not in page  # plain native select: new categories are created in Categorías


def test_notes_saved_shown_and_exported(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    transaction_id = conn.execute("SELECT id FROM transactions ORDER BY id LIMIT 1").fetchone()[0]
    response = client.post(
        f"/transactions/{transaction_id}/notes",
        data={"notes": " Cena <b>cumple</b> "},
        headers={"Accept": "application/json"},
    )
    assert response.json() == {"notes": "Cena <b>cumple</b>"}
    page = client.get("/transactions").text
    assert "Cena &lt;b&gt;cumple&lt;/b&gt;" in page  # escaped, never rendered as HTML
    redirect = client.post(
        f"/transactions/{transaction_id}/notes",
        data={"notes": "", "return_query": "q=x"},
        follow_redirects=False,
    )
    assert redirect.headers["location"] == "/transactions?q=x"
    client.post(f"/transactions/{transaction_id}/notes", data={"notes": "=1+1"})
    sheet = load_workbook(io.BytesIO(client.get("/report.xlsx").content))["Movimientos"]
    assert sheet.cell(1, 8).value == "Observaciones"
    assert "=1+1" in [cell.value for cell in sheet["H"]]
    assert (
        login("bob@example.com")
        .post(f"/transactions/{transaction_id}/notes", data={"notes": "x"})
        .status_code
        == 404
    )


def test_mark_expense_fixed_from_web(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    expense_id = conn.execute("SELECT id FROM transactions WHERE amount_cents < 0 LIMIT 1").fetchone()[0]
    response = client.post(
        f"/transactions/{expense_id}/fixed", data={"kind": "fixed"}, headers={"Accept": "application/json"}
    )
    assert response.json() == {"kind": "fixed"}
    assert (
        conn.execute("SELECT fixed_manual FROM transactions WHERE id = ?", (expense_id,)).fetchone()[0] == 1
    )
    assert client.post(f"/transactions/{expense_id}/fixed", data={"kind": "otro"}).status_code == 422
    bob = login("bob@example.com")
    assert bob.post(f"/transactions/{expense_id}/fixed", data={"kind": "variable"}).status_code == 404


def test_kind_filter_in_the_page(login: LoginFactory) -> None:
    client = login("alice@example.com")
    _import(client, _create_account(client, "Principal"))
    page = client.get("/transactions?kind=variable").text
    assert '<option value="variable" selected>' in page
    assert "Nomina empresa ejemplo" not in page  # incomes are neither fixed nor variable
    assert client.get("/transactions?kind=otro").status_code == 200  # unknown value: no filter
