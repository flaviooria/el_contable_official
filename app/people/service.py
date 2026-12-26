"""People the user shares expenses with, and what each one owes (or is owed).

Entries: + when the user paid for the person or lent them money, - when the person paid for the user or
paid the user back. A person's balance is the sum: > 0 they owe the user, < 0 the user owes them.
"""

import logging
import re
import smtplib
import sqlite3
from collections import defaultdict
from datetime import date
from enum import StrEnum

from app.mailer import MailNotConfiguredError, send_email
from app.templating import format_eur, format_short_date

logger = logging.getLogger(__name__)

MAX_PERSON_NAME_LENGTH = 40
MAX_NOTE_LENGTH = 200
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

_BALANCE = "(SELECT COALESCE(SUM(amount_cents), 0) FROM debt_entries WHERE person_id = p.id)"


class PersonExistsError(ValueError):
    pass


class SendStatus(StrEnum):
    SENT = "sent"
    NO_EMAIL = "no-email"
    NOT_CONFIGURED = "not-configured"
    FAILED = "failed"


def _clean_email(email: str) -> str:
    email = email.strip().lower()
    if email and not _EMAIL.fullmatch(email):
        raise ValueError("El correo no parece válido.")
    return email


def _clean_note(note: str) -> str:
    note = " ".join(note.split())
    if len(note) > MAX_NOTE_LENGTH:
        raise ValueError(f"La nota no puede pasar de {MAX_NOTE_LENGTH} caracteres.")
    return note


def create_person(conn: sqlite3.Connection, user_id: int, name: str, email: str = "") -> int:
    name = " ".join(name.split())
    if not name or len(name) > MAX_PERSON_NAME_LENGTH:
        raise ValueError(f"El nombre debe tener entre 1 y {MAX_PERSON_NAME_LENGTH} caracteres.")
    try:
        cursor = conn.execute(
            "INSERT INTO people (user_id, name, email) VALUES (?, ?, ?)", (user_id, name, _clean_email(email))
        )
    except sqlite3.IntegrityError as error:
        raise PersonExistsError(f"Ya tienes a «{name}».") from error
    return int(cursor.lastrowid or 0)


def set_email(conn: sqlite3.Connection, user_id: int, person_id: int, email: str) -> bool:
    cursor = conn.execute(
        "UPDATE people SET email = ? WHERE id = ? AND user_id = ?", (_clean_email(email), person_id, user_id)
    )
    return cursor.rowcount > 0


def list_people(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        f"SELECT p.id, p.name, p.email, {_BALANCE} AS balance_cents FROM people p WHERE p.user_id = ? ORDER BY p.name",  # noqa: S608, E501 (fixed fragment)
        (user_id,),
    ).fetchall()


def get_person(conn: sqlite3.Connection, user_id: int, person_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        f"SELECT p.id, p.name, p.email, {_BALANCE} AS balance_cents FROM people p WHERE p.id = ? AND p.user_id = ?",  # noqa: S608, E501 (fixed fragment)
        (person_id, user_id),
    ).fetchone()
    return row


def delete_person(conn: sqlite3.Connection, user_id: int, person_id: int) -> bool:
    if get_person(conn, user_id, person_id) is None:
        return False
    conn.execute("DELETE FROM debt_entries WHERE person_id = ? AND user_id = ?", (person_id, user_id))
    conn.execute("DELETE FROM people WHERE id = ? AND user_id = ?", (person_id, user_id))
    return True


def add_manual_entry(
    conn: sqlite3.Connection,
    user_id: int,
    person_id: int,
    amount_cents: int,
    note: str,
    entry_date: date | None = None,
) -> bool:
    """Something with no bank movement (they paid for the user, cash...). False if not the user's person."""
    if amount_cents == 0:
        raise ValueError("El importe no puede ser 0.")
    note = _clean_note(note)
    if get_person(conn, user_id, person_id) is None:
        return False
    conn.execute(
        "INSERT INTO debt_entries (user_id, person_id, date, amount_cents, note) VALUES (?, ?, ?, ?, ?)",
        (user_id, person_id, (entry_date or date.today()).isoformat(), amount_cents, note),
    )
    return True


def link_transaction(
    conn: sqlite3.Connection, user_id: int, person_id: int, transaction_id: int, amount_cents: int
) -> bool:
    """Part (or all) of a bank movement is with this person. An expense the user paid for them, or a payment
    back to them: they owe more / the user owes less (+). An income from them: the opposite (-).

    A movement can be shared among several people, never for more than its own amount.
    """
    if amount_cents <= 0:
        raise ValueError("Escribe un importe positivo.")
    movement = conn.execute(
        "SELECT date, concept, amount_cents FROM transactions WHERE id = ? AND user_id = ?",
        (transaction_id, user_id),
    ).fetchone()
    if movement is None or get_person(conn, user_id, person_id) is None:
        return False
    assigned = conn.execute(
        """SELECT COALESCE(SUM(ABS(amount_cents)), 0) FROM debt_entries
           WHERE transaction_id = ? AND user_id = ?""",
        (transaction_id, user_id),
    ).fetchone()[0]
    if assigned + amount_cents > abs(movement["amount_cents"]):
        available = format_eur((abs(movement["amount_cents"]) - assigned) / 100)
        raise ValueError(f"Ese movimiento solo tiene {available} sin asignar a nadie.")
    conn.execute(
        """INSERT INTO debt_entries (user_id, person_id, date, amount_cents, note, transaction_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            user_id,
            person_id,
            movement["date"],
            amount_cents if movement["amount_cents"] < 0 else -amount_cents,
            movement["concept"],
            transaction_id,
        ),
    )
    return True


def delete_entry(conn: sqlite3.Connection, user_id: int, person_id: int, entry_id: int) -> bool:
    cursor = conn.execute(
        "DELETE FROM debt_entries WHERE id = ? AND person_id = ? AND user_id = ?",
        (entry_id, person_id, user_id),
    )
    return cursor.rowcount > 0


def history(conn: sqlite3.Connection, user_id: int, person_id: int) -> list[sqlite3.Row]:
    """Newest first."""
    return conn.execute(
        """SELECT id, date, amount_cents, note, transaction_id IS NOT NULL AS from_bank FROM debt_entries
           WHERE person_id = ? AND user_id = ? ORDER BY date DESC, id DESC""",
        (person_id, user_id),
    ).fetchall()


def links_by_transaction(
    conn: sqlite3.Connection, user_id: int, transaction_ids: list[int]
) -> dict[int, list[sqlite3.Row]]:
    """For the movements list: who each movement is shared with, and how much."""
    if not transaction_ids:
        return {}
    marks = ",".join("?" * len(transaction_ids))
    rows = conn.execute(
        f"""SELECT e.transaction_id, p.id AS person_id, p.name, ABS(e.amount_cents) AS amount_cents
            FROM debt_entries e JOIN people p ON p.id = e.person_id
            WHERE e.user_id = ? AND e.transaction_id IN ({marks}) ORDER BY e.id""",  # noqa: S608 (only ?)
        (user_id, *transaction_ids),
    )
    links: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        links[row["transaction_id"]].append(row)
    return links


def statement(person: sqlite3.Row, entries: list[sqlite3.Row], sender: str) -> str:
    """Plain-text statement written for the person: only what is shared with them, oldest first."""
    lines = [f"Hola {person['name']}:", "", f"Este es el resumen de cuentas pendientes con {sender}:", ""]
    for entry in reversed(entries):
        who = "pagué yo" if entry["amount_cents"] > 0 else "pagaste tú"
        amount = format_eur(abs(entry["amount_cents"]) / 100)
        lines.append(f"  {format_short_date(entry['date'])}  {amount:>12}  {entry['note'] or '—'} ({who})")
    balance = person["balance_cents"]
    lines.append("")
    if balance > 0:
        lines.append(f"En total me debes {format_eur(balance / 100)}.")
    elif balance < 0:
        lines.append(f"En total te debo {format_eur(-balance / 100)}.")
    else:
        lines.append("Estamos en paz: no nos debemos nada.")
    lines += ["", f"Si algo no cuadra, responde a este correo ({sender}).", "", "Enviado con El Contable."]
    return "\n".join(lines)


def send_statement(conn: sqlite3.Connection, user_id: int, sender: str, person_id: int) -> SendStatus | None:
    """Emails the statement to the person, with Reply-To the user. None if the person is not the user's."""
    person = get_person(conn, user_id, person_id)
    if person is None:
        return None
    if not person["email"]:
        return SendStatus.NO_EMAIL
    body = statement(person, history(conn, user_id, person_id), sender)
    try:
        send_email(person["email"], f"Cuentas pendientes con {sender}", body, reply_to=sender)
    except MailNotConfiguredError:
        return SendStatus.NOT_CONFIGURED
    except smtplib.SMTPException, OSError:
        logger.exception("Could not send a statement email")  # the body (amounts, notes) is never logged
        return SendStatus.FAILED
    return SendStatus.SENT
