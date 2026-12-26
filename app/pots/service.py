"""Pots (huchas): money the user sets aside inside one bank account. Nothing moves in the bank.

A pot's balance = what the user put in or took out (entries) + the expenses paid from it (negative).
Free money of an account = its balance (last movement's "Disponible") - what is still in its pots.
"""

import sqlite3
from dataclasses import dataclass
from datetime import date

from app.accounts.service import get_account

MAX_POT_NAME_LENGTH = 40
MAX_NOTE_LENGTH = 200

_BALANCE = """(SELECT COALESCE(SUM(amount_cents), 0) FROM pot_entries WHERE pot_id = p.id)
            + (SELECT COALESCE(SUM(amount_cents), 0) FROM transactions WHERE pot_id = p.id)"""


class PotExistsError(ValueError):
    pass


@dataclass(frozen=True)
class AccountMoney:
    account_id: int
    name: str
    balance_cents: int | None  # None: no movements imported yet
    in_pots_cents: int  # only pots with money count: an overspent pot does not add free money
    free_cents: int | None


def list_pots(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        f"""SELECT p.id, p.account_id, p.name, {_BALANCE} AS balance_cents
            FROM pots p WHERE p.user_id = ? ORDER BY p.name""",  # noqa: S608 (fixed fragment)
        (user_id,),
    ).fetchall()


def get_pot(conn: sqlite3.Connection, user_id: int, pot_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        f"""SELECT p.id, p.account_id, p.name, {_BALANCE} AS balance_cents
            FROM pots p WHERE p.id = ? AND p.user_id = ?""",  # noqa: S608 (fixed fragment)
        (pot_id, user_id),
    ).fetchone()
    return row


def create_pot(conn: sqlite3.Connection, user_id: int, account_id: int, name: str) -> int | None:
    """Returns the new pot's id, or None if the account is not the user's."""
    name = " ".join(name.split())
    if not name or len(name) > MAX_POT_NAME_LENGTH:
        raise ValueError(f"El nombre debe tener entre 1 y {MAX_POT_NAME_LENGTH} caracteres.")
    if get_account(conn, user_id, account_id) is None:
        return None
    try:
        cursor = conn.execute(
            "INSERT INTO pots (user_id, account_id, name) VALUES (?, ?, ?)", (user_id, account_id, name)
        )
    except sqlite3.IntegrityError as error:
        raise PotExistsError(f"Ya tienes una hucha «{name}» en esa cuenta.") from error
    return int(cursor.lastrowid or 0)


def add_entry(
    conn: sqlite3.Connection,
    user_id: int,
    pot_id: int,
    amount_cents: int,
    note: str = "",
    entry_date: date | None = None,
    leftover_of: date | None = None,
) -> bool:
    """Puts money in (+) or takes it out (-). False if the pot is not the user's."""
    pot = get_pot(conn, user_id, pot_id)
    if pot is None:
        return False
    note = note.strip()
    if amount_cents == 0:
        raise ValueError("El importe no puede ser 0.")
    if len(note) > MAX_NOTE_LENGTH:
        raise ValueError(f"La nota no puede pasar de {MAX_NOTE_LENGTH} caracteres.")
    if amount_cents < 0 and pot["balance_cents"] + amount_cents < 0:
        raise ValueError("No puedes sacar más de lo que hay en la hucha.")
    if leftover_of and leftover_sent(conn, user_id, pot["account_id"], leftover_of):
        raise ValueError("El sobrante de ese periodo ya está en una hucha.")
    conn.execute(
        """INSERT INTO pot_entries (user_id, pot_id, date, amount_cents, note, leftover_of)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            pot_id,
            (entry_date or date.today()).isoformat(),
            amount_cents,
            note,
            leftover_of.isoformat() if leftover_of else None,
        ),
    )
    return True


def leftover_sent(conn: sqlite3.Connection, user_id: int, account_id: int, period_start: date) -> bool:
    row = conn.execute(
        """SELECT 1 FROM pot_entries e JOIN pots p ON p.id = e.pot_id
           WHERE e.user_id = ? AND p.account_id = ? AND e.leftover_of = ?""",
        (user_id, account_id, period_start.isoformat()),
    ).fetchone()
    return row is not None


def delete_pot(conn: sqlite3.Connection, user_id: int, pot_id: int) -> bool:
    """Deletes the pot and its entries; its expenses stay, no longer paid from a pot."""
    if get_pot(conn, user_id, pot_id) is None:
        return False
    conn.execute("UPDATE transactions SET pot_id = NULL WHERE pot_id = ? AND user_id = ?", (pot_id, user_id))
    conn.execute("DELETE FROM pot_entries WHERE pot_id = ? AND user_id = ?", (pot_id, user_id))
    conn.execute("DELETE FROM pots WHERE id = ? AND user_id = ?", (pot_id, user_id))
    return True


def assign_expense(conn: sqlite3.Connection, user_id: int, transaction_id: int, pot_id: int | None) -> bool:
    """Pays this expense from a pot of its own account (None: from no pot). False if not allowed."""
    if pot_id is not None:
        pot = get_pot(conn, user_id, pot_id)
        if pot is None:
            return False
        cursor = conn.execute(
            """UPDATE transactions SET pot_id = ?
               WHERE id = ? AND user_id = ? AND account_id = ? AND amount_cents < 0""",
            (pot_id, transaction_id, user_id, pot["account_id"]),
        )
    else:
        cursor = conn.execute(
            "UPDATE transactions SET pot_id = NULL WHERE id = ? AND user_id = ? AND amount_cents < 0",
            (transaction_id, user_id),
        )
    return cursor.rowcount > 0


def pot_history(conn: sqlite3.Connection, user_id: int, pot_id: int, limit: int = 20) -> list[sqlite3.Row]:
    """Newest first: entries and the expenses paid from the pot."""
    return conn.execute(
        """SELECT date, amount_cents, note AS text, 'entry' AS kind FROM pot_entries
           WHERE pot_id = ? AND user_id = ?
           UNION ALL
           SELECT date, amount_cents, concept AS text, 'expense' AS kind FROM transactions
           WHERE pot_id = ? AND user_id = ?
           ORDER BY date DESC LIMIT ?""",
        (pot_id, user_id, pot_id, user_id, limit),
    ).fetchall()


def account_money(conn: sqlite3.Connection, user_id: int) -> list[AccountMoney]:
    accounts = conn.execute(
        f"""SELECT a.id, a.name,
                   (SELECT balance_cents FROM transactions WHERE account_id = a.id
                    ORDER BY date DESC, id DESC LIMIT 1) AS balance_cents,
                   (SELECT COALESCE(SUM(MAX(b, 0)), 0) FROM
                      (SELECT {_BALANCE} AS b FROM pots p WHERE p.account_id = a.id)) AS in_pots_cents
            FROM accounts a WHERE a.user_id = ? ORDER BY a.name""",  # noqa: S608 (fixed fragment)
        (user_id,),
    ).fetchall()
    return [
        AccountMoney(
            account_id=row["id"],
            name=row["name"],
            balance_cents=row["balance_cents"],
            in_pots_cents=row["in_pots_cents"],
            free_cents=None if row["balance_cents"] is None else row["balance_cents"] - row["in_pots_cents"],
        )
        for row in accounts
    ]
