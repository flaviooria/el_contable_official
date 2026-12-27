import re
import sqlite3
from datetime import date

import pandas as pd

from app.accounts.service import create_account
from app.categories.service import rule_key
from app.periods.service import Period, list_periods, payroll_key, set_payroll
from app.transactions.service import import_transactions, read_template
from tests.conftest import LoginFactory
from tests.test_transactions import _xlsx

EMAIL = "periods@example.com"


def _import(conn: sqlite3.Connection, rows: list[tuple[str, str, float, float]]) -> int:
    """Imports into a new account of the (already logged in) EMAIL user."""
    user_id = conn.execute("SELECT id FROM users WHERE email = ?", (EMAIL,)).fetchone()["id"]
    create_account(conn, user_id, "Principal")
    account_id = conn.execute("SELECT id FROM accounts WHERE user_id = ?", (user_id,)).fetchone()["id"]
    frame = pd.DataFrame(rows, columns=["Fecha", "Concepto", "Importe", "Disponible"])
    frame["Fecha"] = pd.to_datetime(frame["Fecha"])
    frame["Movimiento"] = ""
    import_transactions(conn, user_id, account_id, read_template(_xlsx(frame))[0])
    return user_id


def test_periods_from_marked_payroll(login: LoginFactory, conn: sqlite3.Connection) -> None:
    client = login(EMAIL)
    user_id = _import(
        conn,
        [
            ("2026-10-28", "NOMINA", 1500, 1600),  # 100 left over before it
            ("2026-11-05", "Alquiler", -650, 950),
            ("2026-11-27", "NOMINA", 1500, 1700),  # 200 left over
            ("2026-12-15", "NOMINA", 700, 1900),  # paga extra 18 days later: same period
            ("2026-12-24", "NOMINA", 1500, 2000),
            ("2026-12-25", "Bizum recibido", 20, 2020),
        ],
    )
    assert list_periods(conn, user_id) == []  # nothing until the payroll is marked
    conn.commit()

    page = client.get("/transactions").text
    bizum = re.search(r'/transactions/(\d+)/payroll"', page)
    assert bizum  # every income offers "Es mi nómina"
    payroll_id = conn.execute("SELECT id FROM transactions WHERE concept = 'NOMINA' LIMIT 1").fetchone()[0]
    assert client.post(f"/transactions/{payroll_id}/payroll", follow_redirects=False).status_code == 303
    assert payroll_key(conn, user_id) == "nomina|"

    account_id = conn.execute("SELECT id FROM accounts WHERE user_id = ?", (user_id,)).fetchone()["id"]
    assert list_periods(conn, user_id) == [
        Period(date(2026, 10, 28), date(2026, 11, 26), 150000, 10000, account_id),
        Period(date(2026, 11, 27), date(2026, 12, 23), 150000, 20000, account_id),
        Period(date(2026, 12, 24), None, 150000, 50000, account_id),
    ]
    page = client.get("/transactions").text
    assert "Nómina</span>" in page
    assert "?date_from=2026-11-27&amp;date_to=2026-12-23" in page  # period shortcut
    dashboard = client.get("/?date_from=2026-11-27").text
    assert "Periodo del 24/12/2026 al 19/01/2027" in dashboard  # open: as long as the previous one
    assert "que te sobraron del anterior" in dashboard
    assert "Pendiente: Alquiler" not in dashboard  # the previous period is outside the filter


def test_payroll_only_for_own_income(login: LoginFactory, conn: sqlite3.Connection) -> None:
    owner = login(EMAIL)
    user_id = _import(conn, [("2026-11-27", "NOMINA", 1500, 1600), ("2026-11-28", "Alquiler", -650, 950)])
    conn.commit()
    expense_id, income_id = (
        conn.execute("SELECT id FROM transactions WHERE concept = ?", (concept,)).fetchone()[0]
        for concept in ("Alquiler", "NOMINA")
    )
    assert owner.post(f"/transactions/{expense_id}/payroll").status_code == 404  # an expense is no payroll
    assert login("bob@example.com").post(f"/transactions/{income_id}/payroll").status_code == 404
    assert payroll_key(conn, user_id) is None


def test_payroll_matches_by_concept_even_if_description_changes(
    login: LoginFactory, conn: sqlite3.Connection
) -> None:
    login(EMAIL)
    user_id = _import(
        conn,
        [
            ("2026-09-29", "Abono de nómina", 1500, 2100),
            ("2026-10-28", "Abono de nómina", 1500, 1550),
            ("2026-11-27", "Abono de nómina", 1400, 2900),
            ("2026-12-14", "Abono de nómina", 700, 2800),  # paga extra
        ],
    )
    # The bank changes the description every month.
    for (row_id,), description in zip(
        conn.execute("SELECT id FROM transactions ORDER BY date").fetchall(),
        ["Empresa uno s.l.", "Nomina octubre", "Empresa dos s.l.", "Empresa dos s.l."],
        strict=True,
    ):
        conn.execute(
            "UPDATE transactions SET description = ?, rule_key = ? WHERE id = ?",
            (description, rule_key("Abono de nómina", description), row_id),
        )
    first = conn.execute("SELECT id FROM transactions ORDER BY date LIMIT 1").fetchone()[0]
    assert set_payroll(conn, user_id, first)
    assert [period.start for period in list_periods(conn, user_id)] == [
        date(2026, 9, 29),
        date(2026, 10, 28),
        date(2026, 11, 27),  # the paga extra 17 days later stays inside this period
    ]
