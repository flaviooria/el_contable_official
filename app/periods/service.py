"""Pay periods: from one payroll to the day before the next. Computed from the movements, never stored."""

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from app.categories.service import rule_key

# A second payroll sooner than this (a paga extra with the same concept) does not start a new period.
MIN_PERIOD_DAYS = 20


@dataclass(frozen=True)
class Period:
    start: date
    end: date | None  # inclusive; None = still open (the current period)
    payroll_cents: int
    leftover_cents: int  # balance of the payroll's account just before it arrived: what was left over
    account_id: int  # where the payroll arrived


def set_payroll(conn: sqlite3.Connection, user_id: int, transaction_id: int) -> bool:
    """Remembers this income's concept as the user's payroll. False if not the user's or not an income.

    Only the concept: banks often change the description every month (company, "nomina 10/2026").
    """
    row = conn.execute(
        "SELECT concept FROM transactions WHERE id = ? AND user_id = ? AND amount_cents > 0",
        (transaction_id, user_id),
    ).fetchone()
    if row is None:
        return False
    conn.execute(
        """INSERT INTO payroll_rules (user_id, rule_key) VALUES (?, ?)
           ON CONFLICT (user_id) DO UPDATE SET rule_key = excluded.rule_key""",
        (user_id, rule_key(row["concept"], "")),
    )
    return True


def payroll_key(conn: sqlite3.Connection, user_id: int) -> str | None:
    """'concept|': a movement is a payroll when its rule_key starts with it."""
    row = conn.execute("SELECT rule_key FROM payroll_rules WHERE user_id = ?", (user_id,)).fetchone()
    return str(row["rule_key"]) if row else None


def list_periods(conn: sqlite3.Connection, user_id: int) -> list[Period]:
    """Oldest first. Empty until the user marks a payroll."""
    payrolls = conn.execute(
        """SELECT t.date, t.amount_cents, t.balance_cents, t.account_id FROM transactions t
           JOIN payroll_rules p
             ON p.user_id = t.user_id AND substr(t.rule_key, 1, length(p.rule_key)) = p.rule_key
           WHERE t.user_id = ? AND t.amount_cents > 0 ORDER BY t.date, t.id""",
        (user_id,),
    ).fetchall()
    starts: list[sqlite3.Row] = []
    for row in payrolls:
        if not starts or (date.fromisoformat(row["date"]) - date.fromisoformat(starts[-1]["date"])).days >= (
            MIN_PERIOD_DAYS
        ):
            starts.append(row)
    return [
        Period(
            start=date.fromisoformat(row["date"]),
            end=date.fromisoformat(starts[index + 1]["date"]) - timedelta(days=1)
            if index + 1 < len(starts)
            else None,
            payroll_cents=row["amount_cents"],
            leftover_cents=row["balance_cents"] - row["amount_cents"],
            account_id=row["account_id"],
        )
        for index, row in enumerate(starts)
    ]
