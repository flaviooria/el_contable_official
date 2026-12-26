from datetime import date, datetime

import pandas as pd
import pytest

from app.transactions.parsing import date_warnings, parse_amount_cents, parse_date, parse_month_first


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (-12.34, -1234),
        (355.83999999999997, 35584),  # float noise from Excel number cells
        (12, 1200),
        ("-12,34EUR", -1234),
        ("875,40EUR", 87540),
        ("1.013,28EUR", 101328),
        ("1.013,28 €", 101328),
        ("-1\u00a0013,28\u00a0€", -101328),  # non-breaking spaces
        ("1,013.28", 101328),  # English format
        ("1.013", 101300),  # dot followed by 3 digits = thousands
        ("12.5", 1250),
        ("\u22125,00", -500),  # Unicode minus
        ("(5,00)", -500),  # accounting negative
        ("5,00-", -500),
        ("+10", 1000),
        ("0,1 eur", 10),
    ],
)
def test_parse_amount_cents(value: object, expected: int) -> None:
    assert parse_amount_cents(value) == expected


@pytest.mark.parametrize(
    "value", [None, float("nan"), "", "abc", "1,234", "1.2.3,4,5", "EUR", True, float("inf")]
)
def test_parse_amount_cents_rejects(value: object) -> None:
    assert parse_amount_cents(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 12, 24, 0, 0), date(2026, 12, 24)),
        (pd.Timestamp("2026-12-24"), date(2026, 12, 24)),
        (date(2026, 12, 24), date(2026, 12, 24)),
        ("24/12/2026", date(2026, 12, 24)),
        (" 05/09/2026 ", date(2026, 9, 5)),  # day first
        ("24-12-2026", date(2026, 12, 24)),
        ("24.12.2026", date(2026, 12, 24)),
        ("2026-12-24", date(2026, 12, 24)),
        ("24/12/26", date(2026, 12, 24)),
        ("24/12/2026 00:00:00", date(2026, 12, 24)),
        (46380, date(2026, 12, 24)),  # Excel serial number
    ],
)
def test_parse_date(value: object, expected: date) -> None:
    assert parse_date(value) == expected


@pytest.mark.parametrize(
    "value", [None, float("nan"), pd.NaT, "", "12/24/2026", "31/02/2026", "mañana", 0, True]
)
def test_parse_date_rejects(value: object) -> None:
    assert parse_date(value) is None


TODAY = date(2026, 12, 25)


def test_date_warnings_future_dates() -> None:
    dates = [date(2026, 12, 24), date(2027, 1, 3)]
    warnings = date_warnings(["24/12/2026", "03/01/2027"], dates, TODAY)
    assert len(warnings) == 1
    assert "1 movimiento(s) con fecha futura (p. ej. 03/01/2027)" in warnings[0]


def test_date_warnings_detects_us_order() -> None:
    # A newest-first US export: Dec 10, Dec 5, Nov 9, Nov 2. All are valid day-first too, but unsorted.
    raw = ["12/10/2026", "12/05/2026", "11/09/2026", "11/02/2026"]
    dates = [date(2026, 10, 12), date(2026, 5, 12), date(2026, 9, 11), date(2026, 2, 11)]
    assert [parse_date(value) for value in raw] == dates
    warnings = date_warnings(raw, dates, TODAY)
    assert len(warnings) == 1
    assert "mes/día" in warnings[0]


def test_parse_month_first_explains_impossible_dates() -> None:
    assert parse_date("11/30/2026") is None
    assert parse_month_first("11/30/2026") == date(2026, 11, 30)
    assert parse_month_first("30/11/2026") is None


def test_date_warnings_quiet_for_spanish_files() -> None:
    raw = ["24/12/2026", "08/12/2026", "01/12/2026", "28/11/2026"]
    dates = [parse_date(value) for value in raw]
    assert date_warnings(raw, dates, TODAY) == []  # type: ignore[arg-type]
    excel_cells = [datetime(2026, 12, 24), datetime(2026, 12, 8)]
    assert date_warnings(excel_cells, [d.date() for d in excel_cells], TODAY) == []
