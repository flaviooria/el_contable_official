"""Reports over a user's (already filtered) transactions. Inputs in cents, outputs in euros."""

import itertools
import sqlite3
from collections.abc import Sequence
from datetime import date, timedelta
from typing import TypedDict

import pandas as pd


class MonthSummary(TypedDict):
    month: str
    income: float
    expenses: float
    net: float


class CategoryShare(TypedDict):
    category: str
    total: float
    percent: float


class AntExpense(TypedDict):
    concept: str
    count: int
    total: float
    monthly_average: float


class PendingFixed(TypedDict):
    concept: str
    amount: float


class SpendingForecast(TypedDict):
    start: str  # ISO dates of the window: a pay period, or a calendar month without payroll
    end: str
    is_period: bool
    end_is_estimate: bool  # open period: assumed as long as the previous one
    day: int
    days_total: int
    spent: float
    fixed: float
    pending: list[PendingFixed]  # last window's fixed expenses not paid yet in this one
    pending_total: float
    variable: float
    daily_variable: float
    projected: float
    previous_average: float | None


def to_frame(rows: Sequence[sqlite3.Row]) -> pd.DataFrame:
    frame = pd.DataFrame(
        [dict(row) for row in rows], columns=["date", "concept", "amount_cents", "category", "fixed_by"]
    )
    frame["date"] = pd.to_datetime(frame["date"])
    frame["amount_cents"] = frame["amount_cents"].astype("int64")
    frame["month"] = frame["date"].dt.to_period("M")
    frame["expense_cents"] = (-frame["amount_cents"]).clip(lower=0)
    frame["income_cents"] = frame["amount_cents"].clip(lower=0)
    frame["is_fixed"] = frame["fixed_by"].notna()
    return frame


def monthly_summary(frame: pd.DataFrame) -> list[MonthSummary]:
    grouped = frame.groupby("month")[["income_cents", "expense_cents"]].sum().sort_index()
    return [
        MonthSummary(
            month=str(month),
            income=float(income) / 100,
            expenses=float(expenses) / 100,
            net=float(income - expenses) / 100,
        )
        for month, income, expenses in grouped.itertuples()
    ]


def category_breakdown(frame: pd.DataFrame) -> list[CategoryShare]:
    totals = frame[frame["expense_cents"] > 0].groupby("category")["expense_cents"].sum()
    grand_total = totals.sum()
    return [
        CategoryShare(
            category=str(category),
            total=float(total) / 100,
            percent=round(100 * float(total) / grand_total, 1),
        )
        for category, total in totals.sort_values(ascending=False).items()
    ]


def ant_expenses(frame: pd.DataFrame, max_amount_cents: int = 1000, min_count: int = 3) -> list[AntExpense]:
    """Small, repeated expenses: each one <= max_amount, same concept at least min_count times."""
    small = frame[(frame["expense_cents"] > 0) & (frame["expense_cents"] <= max_amount_cents)]
    grouped = small.groupby(small["concept"].str.lower()).agg(
        concept=("concept", "first"), count=("expense_cents", "size"), total=("expense_cents", "sum")
    )
    grouped = grouped[grouped["count"] >= min_count].sort_values("total", ascending=False)
    months = max(frame["month"].nunique(), 1)
    return [
        AntExpense(
            concept=str(row["concept"]),
            count=int(row["count"]),
            total=float(row["total"]) / 100,
            monthly_average=round(float(row["total"]) / 100 / months, 2),
        )
        for row in grouped.to_dict("records")
    ]


Window = tuple[date, date]  # inclusive


def _windows(reference: date, period_starts: Sequence[date]) -> tuple[Window, list[Window], bool, bool]:
    """(current window, previous ones newest first, is a pay period, end is an estimate)."""
    starts = sorted(start for start in period_starts if start <= reference)
    if not starts:
        first = reference.replace(day=1)
        months = [first]
        for _ in range(3):
            months.append((months[-1] - timedelta(days=1)).replace(day=1))
        windows = [
            (month, (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)) for month in months
        ]
        return windows[0], windows[1:], False, False
    later = sorted(start for start in period_starts if start > reference)
    windows = [(start, following - timedelta(days=1)) for start, following in itertools.pairwise(starts)]
    current_start = starts[-1]
    if later:
        return (current_start, later[0] - timedelta(days=1)), windows[::-1], True, False
    length = (windows[-1][1] - windows[-1][0]).days + 1 if windows else 30
    return (current_start, current_start + timedelta(days=length - 1)), windows[::-1], True, True


def spending_forecast(frame: pd.DataFrame, period_starts: Sequence[date] = ()) -> SpendingForecast | None:
    """Forecast for the window (pay period, or month) of the latest movement: fixed expenses as they are,
    plus the previous window's fixed ones still to come, plus variable ones extrapolated per day.

    Extrapolating everything per day would turn a 650 EUR rent paid on day 3 into ~6.500 EUR a month.
    """
    if frame.empty:
        return None
    reference = frame["date"].max().date()
    (start, end), previous, is_period, end_is_estimate = _windows(reference, period_starts)
    dates = frame["date"].dt.date

    def window(bounds: Window) -> pd.DataFrame:
        selected: pd.DataFrame = frame[
            (dates >= bounds[0]) & (dates <= bounds[1]) & (frame["expense_cents"] > 0)
        ]
        return selected

    current = window((start, end))
    is_fixed = current["is_fixed"]
    fixed = int(current.loc[is_fixed, "expense_cents"].sum())
    variable = int(current.loc[~is_fixed, "expense_cents"].sum())
    pending: list[PendingFixed] = []
    if previous:
        paid_concepts = set(current["concept"].str.lower())
        paid_amounts = set(current["expense_cents"])
        last = window(previous[0])
        for row in last[last["is_fixed"]].to_dict("records"):
            # Paid already if the same concept or the same amount shows up (a transfer may change its text).
            if row["concept"].lower() not in paid_concepts and row["expense_cents"] not in paid_amounts:
                pending.append(PendingFixed(concept=str(row["concept"]), amount=row["expense_cents"] / 100))
    pending_cents = round(sum(item["amount"] for item in pending) * 100)
    first_day = frame["date"].min().date()
    # Only windows the data covers: a month before the first import is unknown, not 0 EUR.
    totals = [int(window(bounds)["expense_cents"].sum()) for bounds in previous[:3] if bounds[1] >= first_day]
    days_total = (end - start).days + 1
    day = min((reference - start).days + 1, days_total)
    return SpendingForecast(
        start=start.isoformat(),
        end=end.isoformat(),
        is_period=is_period,
        end_is_estimate=end_is_estimate,
        day=day,
        days_total=days_total,
        spent=(fixed + variable) / 100,
        fixed=fixed / 100,
        pending=pending,
        pending_total=pending_cents / 100,
        variable=variable / 100,
        daily_variable=round(variable / day / 100, 2),
        projected=round((fixed + pending_cents + variable / day * days_total) / 100, 2),
        previous_average=round(sum(totals) / len(totals) / 100, 2) if totals else None,
    )


class Totals(TypedDict):
    income: float
    expenses: float
    net: float


class AntSummary(TypedDict):
    total: float
    monthly: float
    yearly: float
    percent: float


class Report(TypedDict):
    months: list[MonthSummary]
    totals: Totals
    categories: list[CategoryShare]
    ant_expenses: list[AntExpense]
    ant_summary: AntSummary
    forecast: SpendingForecast | None


def build_report(frame: pd.DataFrame, ant_max_cents: int, period_starts: Sequence[date] = ()) -> Report:
    """Everything the dashboard and the Excel export show, computed once."""
    months = monthly_summary(frame)
    income = sum(month["income"] for month in months)
    expenses = sum(month["expenses"] for month in months)
    ants = ant_expenses(frame, ant_max_cents)
    ant_total = sum(item["total"] for item in ants)
    ant_monthly = round(sum(item["monthly_average"] for item in ants), 2)
    return Report(
        months=months,
        totals=Totals(income=income, expenses=expenses, net=round(income - expenses, 2)),
        categories=category_breakdown(frame),
        ant_expenses=ants,
        ant_summary=AntSummary(
            total=ant_total,
            monthly=ant_monthly,
            yearly=round(ant_monthly * 12, 2),
            percent=round(100 * ant_total / expenses, 1) if expenses else 0,
        ),
        forecast=spending_forecast(frame, period_starts),
    )
