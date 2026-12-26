import sqlite3

MAX_NAME_LENGTH = 60


class AccountExistsError(Exception):
    pass


def list_accounts(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT a.id, a.name, COUNT(t.id) AS transaction_count
           FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id
           WHERE a.user_id = ? GROUP BY a.id ORDER BY a.name""",
        (user_id,),
    ).fetchall()


def get_account(conn: sqlite3.Connection, user_id: int, account_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT id, name FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
    ).fetchone()
    return row


def create_account(conn: sqlite3.Connection, user_id: int, name: str) -> None:
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"El nombre debe tener entre 1 y {MAX_NAME_LENGTH} caracteres.")
    try:
        conn.execute("INSERT INTO accounts (user_id, name) VALUES (?, ?)", (user_id, name))
    except sqlite3.IntegrityError as error:
        raise AccountExistsError(name) from error


def delete_account(conn: sqlite3.Connection, user_id: int, account_id: int) -> bool:
    """Deletes the account with its transactions and pots. False if it is not the user's."""
    if get_account(conn, user_id, account_id) is None:
        return False
    # Debts stay (they are still owed), only without their bank movement.
    conn.execute(
        """UPDATE debt_entries SET transaction_id = NULL WHERE user_id = ? AND transaction_id IN
           (SELECT id FROM transactions WHERE account_id = ? AND user_id = ?)""",
        (user_id, account_id, user_id),
    )
    conn.execute("DELETE FROM transactions WHERE account_id = ? AND user_id = ?", (account_id, user_id))
    conn.execute(
        "DELETE FROM pot_entries WHERE pot_id IN (SELECT id FROM pots WHERE account_id = ? AND user_id = ?)",
        (account_id, user_id),
    )
    conn.execute("DELETE FROM pots WHERE account_id = ? AND user_id = ?", (account_id, user_id))
    conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id))
    return True
