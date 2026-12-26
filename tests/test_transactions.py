import io
import sqlite3
from datetime import date, datetime

import pandas as pd
import pytest

from app.accounts.service import create_account
from app.admin.service import create_user
from app.templating import format_long_date, format_long_month, format_percent, format_short_date
from app.transactions.service import (
    TemplateError,
    TransactionFilters,
    apply_to_similar,
    import_transactions,
    list_transactions,
    read_template,
    set_category,
    set_notes,
)
from tests.conftest import TEMPLATE_PATH


def _xlsx(frame: pd.DataFrame) -> io.BytesIO:
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)
    buffer.seek(0)
    return buffer


def _user_with_account(conn: sqlite3.Connection, email: str) -> tuple[int, int]:
    create_user(conn, email, is_admin=False)
    user_id = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]
    create_account(conn, user_id, "Principal")
    account_id = conn.execute("SELECT id FROM accounts WHERE user_id = ?", (user_id,)).fetchone()["id"]
    return user_id, account_id


def test_read_template_parses_example_file() -> None:
    frame = read_template(TEMPLATE_PATH.open("rb"))[0]
    assert len(frame) == 19
    first = frame.iloc[0]
    assert first["date"].isoformat() == "2026-09-28"
    assert first["concept"] == "Taxi 110 ciudad es"  # padding spaces collapsed
    assert first["amount_cents"] == -660
    assert first["balance_cents"] == 99694


def test_read_template_rejects_missing_columns() -> None:
    with pytest.raises(TemplateError, match="Disponible"):
        read_template(
            _xlsx(
                pd.DataFrame(
                    {"Fecha": ["01/01/2026"], "Concepto": ["x"], "Movimiento": ["y"], "Importe": [1]}
                )
            )
        )


def test_read_template_reports_bad_rows() -> None:
    frame = pd.DataFrame(
        {
            "Fecha": ["01/02/2026", "no-date"],
            "Concepto": ["a", "b"],
            "Movimiento": ["", ""],
            "Importe": [-1, -2],
            "Disponible": [10, 8],
        }
    )
    with pytest.raises(TemplateError, match="fila 3: Fecha «no-date»"):
        read_template(_xlsx(frame))


def test_read_template_is_day_first() -> None:
    frame = pd.DataFrame(
        {"Fecha": ["05/09/2026"], "Concepto": ["a"], "Movimiento": [""], "Importe": [-1], "Disponible": [10]}
    )
    assert read_template(_xlsx(frame))[0].iloc[0]["date"].isoformat() == "2026-09-05"


def test_read_template_rejects_non_excel() -> None:
    with pytest.raises(TemplateError):
        read_template(io.BytesIO(b"not an excel file"))


def test_import_skips_duplicates(conn: sqlite3.Connection) -> None:
    user_id, account_id = _user_with_account(conn, "a@example.com")
    frame = read_template(TEMPLATE_PATH.open("rb"))[0]
    assert import_transactions(conn, user_id, account_id, frame) == (19, 0)
    assert import_transactions(conn, user_id, account_id, frame) == (0, 19)


def test_filters_and_learning(conn: sqlite3.Connection) -> None:
    user_id, account_id = _user_with_account(conn, "a@example.com")
    import_transactions(conn, user_id, account_id, read_template(TEMPLATE_PATH.open("rb"))[0])

    taxis = list_transactions(conn, user_id, TransactionFilters(query="TAXI"))
    assert {row["category"] for row in taxis} == {"Transporte"}

    xyz = list_transactions(conn, user_id, TransactionFilters(query="xyz"))[0]
    assert xyz["category"] == "Otros"
    assert set_category(conn, user_id, xyz["id"], "  Ropa  ")
    assert list_transactions(conn, user_id, TransactionFilters(query="xyz"))[0]["category"] == "Ropa"

    september_14 = TransactionFilters(
        date_from=pd.Timestamp("2026-09-14").date(), date_to=pd.Timestamp("2026-09-14").date()
    )
    assert len(list_transactions(conn, user_id, september_14)) == 4


def test_learned_rule_applies_on_next_import(conn: sqlite3.Connection) -> None:
    user_id, account_id = _user_with_account(conn, "a@example.com")
    frame = read_template(TEMPLATE_PATH.open("rb"))[0]
    import_transactions(conn, user_id, account_id, frame.iloc[:10])
    xyz = list_transactions(conn, user_id, TransactionFilters(query="xyz"))[0]
    set_category(conn, user_id, xyz["id"], "Ropa")
    apply_to_similar(conn, user_id, xyz["id"])  # explicit: remember it for this concept
    conn.execute("DELETE FROM transactions")
    import_transactions(conn, user_id, account_id, frame)
    assert list_transactions(conn, user_id, TransactionFilters(query="xyz"))[0]["category"] == "Ropa"


def test_set_category_ignores_other_users(conn: sqlite3.Connection) -> None:
    owner_id, account_id = _user_with_account(conn, "owner@example.com")
    intruder_id, _ = _user_with_account(conn, "intruder@example.com")
    import_transactions(conn, owner_id, account_id, read_template(TEMPLATE_PATH.open("rb"))[0])
    transaction_id = list_transactions(conn, owner_id, TransactionFilters())[0]["id"]
    assert not set_category(conn, intruder_id, transaction_id, "Hack")
    assert list_transactions(conn, intruder_id, TransactionFilters()) == []


def test_read_template_sanitizes_bank_style_cells() -> None:
    # Same shape as a real export: date cells, amounts as text with "EUR" suffix.
    frame = pd.DataFrame(
        {
            "Fecha": [datetime(2026, 12, 24), datetime(2026, 12, 24), datetime(2026, 12, 24)],
            "Concepto": ["SUPERMERCADO EJEMPLO", "TIENDA 0001", "NOMINA"],
            "Movimiento": ["Pago con tarjeta"] * 3,
            "Importe": ["-12,34EUR", "-5,60EUR", "875,40EUR"],
            "Disponible": ["987,66EUR", "982,06EUR", "1.857,46EUR"],
        }
    )
    parsed, warnings = read_template(_xlsx(frame))
    assert warnings == []
    assert [day.isoformat() for day in parsed["date"]] == ["2026-12-24"] * 3
    assert parsed["amount_cents"].tolist() == [-1234, -560, 87540]
    assert parsed["balance_cents"].tolist() == [98766, 98206, 185746]


def test_read_template_lists_every_bad_cell() -> None:
    frame = pd.DataFrame(
        {
            "Fecha": ["12/24/2026"],
            "Concepto": ["a"],
            "Movimiento": [""],
            "Importe": ["abc"],
            "Disponible": [1],
        }
    )
    expected = r"fila 2: Fecha «12/24/2026» parece formato mes/día \(EE. UU.\); fila 2: Importe «abc»"
    with pytest.raises(TemplateError, match=expected):
        read_template(_xlsx(frame))


def test_read_template_rejects_empty_file() -> None:
    empty = pd.DataFrame(columns=["Fecha", "Concepto", "Movimiento", "Importe", "Disponible"])
    with pytest.raises(TemplateError, match="no tiene movimientos"):
        read_template(_xlsx(empty))


def test_spanish_date_filters() -> None:
    assert format_long_date("2026-12-25") == "25 de diciembre de 2026"
    assert format_long_date(date(2026, 1, 5)) == "5 de enero de 2026"
    assert format_short_date("2026-12-25") == "25/12/2026"


def test_long_month_filter() -> None:
    assert format_long_month("2026-09") == "septiembre de 2026"
    assert format_percent(95.84) == "95,8\u00a0%"


def _categories_of(conn: sqlite3.Connection, user_id: int, query: str) -> dict[int, str]:
    rows = list_transactions(conn, user_id, TransactionFilters(query=query))
    return {row["id"]: row["category"] for row in rows}


def test_change_is_single_row_until_applied_and_manual_rows_are_kept(conn: sqlite3.Connection) -> None:
    user_id, first_account = _user_with_account(conn, "a@example.com")
    create_account(conn, user_id, "Ahorro")
    second_account = conn.execute("SELECT id FROM accounts WHERE name = 'Ahorro'").fetchone()["id"]
    frame = read_template(TEMPLATE_PATH.open("rb"))[0]
    import_transactions(conn, user_id, first_account, frame)
    import_transactions(conn, user_id, second_account, frame)
    import_transactions(conn, user_id, second_account, frame.assign(balance_cents=frame["balance_cents"] + 1))
    taxis = sorted(_categories_of(conn, user_id, "Taxi 110"))
    assert len(taxis) == 3

    # 1) Only that row changes; the other two are offered.
    change = set_category(conn, user_id, taxis[0], "Trabajo")
    assert change is not None and change.category == "Trabajo" and change.similar_count == 2
    assert _categories_of(conn, user_id, "Taxi 110") == {
        taxis[0]: "Trabajo",
        taxis[1]: "Transporte",
        taxis[2]: "Transporte",
    }

    # 2) A different hand-picked choice on another row is kept when the concept rule is applied.
    set_category(conn, user_id, taxis[1], "Ocio")
    assert apply_to_similar(conn, user_id, taxis[0]) == ("Trabajo", [taxis[0], taxis[2]])
    assert _categories_of(conn, user_id, "Taxi 110") == {
        taxis[0]: "Trabajo",
        taxis[1]: "Ocio",
        taxis[2]: "Trabajo",
    }
    assert apply_to_similar(conn, user_id, 999_999) is None


def test_set_notes_only_for_owner(conn: sqlite3.Connection) -> None:
    owner_id, account_id = _user_with_account(conn, "owner@example.com")
    intruder_id, _ = _user_with_account(conn, "intruder@example.com")
    import_transactions(conn, owner_id, account_id, read_template(TEMPLATE_PATH.open("rb"))[0])
    first, second = list_transactions(conn, owner_id, TransactionFilters())[:2]
    assert first["notes"] == ""
    assert set_notes(conn, owner_id, first["id"], "  regalo de Ana  ") == "regalo de Ana"
    assert set_notes(conn, intruder_id, first["id"], "hack") is None
    with pytest.raises(ValueError, match="500"):
        set_notes(conn, owner_id, first["id"], "x" * 501)
    notes = {row["id"]: row["notes"] for row in list_transactions(conn, owner_id, TransactionFilters())}
    assert notes[first["id"]] == "regalo de Ana"
    assert notes[second["id"]] == ""  # only that movement
