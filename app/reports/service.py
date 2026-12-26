"""Reports over a user's (already filtered) transactions. Inputs in cents, outputs in euros."""

import sqlite3
from collections.abc import Sequence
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


class SpendingForecast(TypedDict):
    month: str
    day: int
    days_in_month: int
    spent: float
    fixed: float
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


def spending_forecast(frame: pd.DataFrame) -> SpendingForecast | None:
    """Forecast for the latest month with data: fixed expenses as they are + variable ones extrapolated.

    Extrapolating everything per day would turn a 650 EUR rent paid on day 3 into ~6.500 EUR a month.
    """
    if frame.empty:
        return None
    reference = frame["date"].max()
    month = reference.to_period("M")
    day, days_in_month = int(reference.day), int(reference.days_in_month)
    current = frame[frame["month"] == month]
    is_fixed = current["is_fixed"]
    fixed = int(current.loc[is_fixed, "expense_cents"].sum())
    variable = int(current.loc[~is_fixed, "expense_cents"].sum())
    by_month = frame.groupby("month")["expense_cents"].sum().sort_index()
    previous = by_month[by_month.index < month].tail(3)
    return SpendingForecast(
        month=str(month),
        day=day,
        days_in_month=days_in_month,
        spent=(fixed + variable) / 100,
        fixed=fixed / 100,
        variable=variable / 100,
        daily_variable=round(variable / day / 100, 2),
        projected=round((fixed + variable / day * days_in_month) / 100, 2),
        previous_average=round(float(previous.mean()) / 100, 2) if len(previous) else None,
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


def build_report(frame: pd.DataFrame, ant_max_cents: int) -> Report:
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
        forecast=spending_forecast(frame),
    )
