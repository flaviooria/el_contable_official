from datetime import date

from app.categories.service import DEFAULT_CATEGORIES, classify, rule_key
from app.reports.service import (
    ant_expenses,
    category_breakdown,
    monthly_summary,
    spending_forecast,
    to_frame,
)

ALL = set(DEFAULT_CATEGORIES)


def test_classify_priorities() -> None:
    assert classify({}, ALL, "Mercadona Avda", "Pago con tarjeta", -500) == "Supermercado"
    assert classify({}, ALL, "Amazon prime*123", "", -499) == "Suscripciones"  # specific before "amazon"
    assert classify({}, ALL, "Www.amazon*abc", "", -2000) == "Compras"
    assert classify({}, ALL, "La oveja negra barber", "", -1200) == "Cuidado personal"  # "barber" != "bar"
    assert classify({}, ALL, "Cafetería Sol", "", -300) == "Restauración"  # accents ignored
    assert classify({}, ALL, "Transferencia recibida", "Nómina", 150000) == "Ingresos"
    assert classify({}, ALL, "Algo raro", "", -100) == "Otros"
    learned = {rule_key("Algo raro", ""): "Hobby"}
    assert classify(learned, ALL, "ALGO RARO", "", -100) == "Hobby"


def test_classify_skips_categories_the_user_deleted() -> None:
    assert classify({}, ALL - {"Suscripciones"}, "Amazon prime*123", "", -499) == "Compras"  # next match
    assert classify({}, ALL - {"Supermercado"}, "Mercadona Avda", "", -500) == "Otros"


def _rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = [
        {"date": "2026-07-10", "concept": "Nómina", "amount_cents": 100000, "category": "Ingresos"},
        {"date": "2026-07-15", "concept": "Mercadona", "amount_cents": -30000, "category": "Supermercado"},
        {
            "date": "2026-08-01",
            "concept": "Netflix",
            "amount_cents": -1500,
            "category": "Suscripciones",
            "fixed_by": "manual",
        },
        {"date": "2026-08-20", "concept": "Mercadona", "amount_cents": -18500, "category": "Supermercado"},
    ]
    rows += [
        {"date": f"2026-08-0{day}", "concept": "Café", "amount_cents": -150, "category": "Restauración"}
        for day in range(2, 6)
    ]
    return rows


def test_monthly_summary_and_breakdown() -> None:
    frame = to_frame(_rows())  # type: ignore[arg-type]
    assert monthly_summary(frame) == [
        {"month": "2026-07", "income": 1000.0, "expenses": 300.0, "net": 700.0},
        {"month": "2026-08", "income": 0.0, "expenses": 206.0, "net": -206.0},
    ]
    breakdown = category_breakdown(frame)
    assert breakdown[0] == {"category": "Supermercado", "total": 485.0, "percent": 95.8}
    assert sum(share["total"] for share in breakdown) == 506.0


def test_ant_expenses() -> None:
    frame = to_frame(_rows())  # type: ignore[arg-type]
    assert ant_expenses(frame, max_amount_cents=1000) == [
        {"concept": "Café", "count": 4, "total": 6.0, "monthly_average": 3.0}
    ]
    assert ant_expenses(frame, max_amount_cents=100) == []


def test_spending_forecast() -> None:
    forecast = spending_forecast(to_frame(_rows()))  # type: ignore[arg-type]
    assert forecast == {
        "start": "2026-08-01",  # no payroll marked: calendar month
        "end": "2026-08-31",
        "is_period": False,
        "end_is_estimate": False,
        "day": 20,
        "days_total": 31,
        "spent": 206.0,
        "fixed": 15.0,  # Netflix: counted once, not per day
        "pending": [],
        "pending_total": 0.0,
        "variable": 191.0,
        "daily_variable": 9.55,
        "projected": round((1500 + 19100 / 20 * 31) / 100, 2),
        "previous_average": 300.0,
    }
    assert spending_forecast(to_frame([])) is None


def test_spending_forecast_by_pay_period_with_pending_fixed() -> None:
    rows = [
        {"date": "2026-07-28", "concept": "Nómina", "amount_cents": 150000, "category": "Ingresos"},
        {
            "date": "2026-07-29",
            "concept": "Alquiler",
            "amount_cents": -65000,
            "category": "Otros",
            "fixed_by": "manual",
        },
        {"date": "2026-08-10", "concept": "Mercadona", "amount_cents": -20000, "category": "Supermercado"},
        {"date": "2026-08-27", "concept": "Nómina", "amount_cents": 150000, "category": "Ingresos"},
        {"date": "2026-08-30", "concept": "Mercadona", "amount_cents": -6000, "category": "Supermercado"},
    ]
    forecast = spending_forecast(to_frame(rows), [date(2026, 7, 28), date(2026, 8, 27)])  # type: ignore[arg-type]
    assert forecast is not None
    assert (forecast["start"], forecast["end"], forecast["end_is_estimate"]) == (
        "2026-08-27",
        "2026-09-25",
        True,
    )
    assert (forecast["day"], forecast["days_total"]) == (4, 30)  # as long as the previous period
    assert forecast["pending"] == [{"concept": "Alquiler", "amount": 650.0}]  # rent not paid yet this period
    assert forecast["projected"] == round(650 + 60 / 4 * 30, 2)
    assert forecast["previous_average"] == 850.0
