import io
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import IO, Literal

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font

from app.categories.service import (
    add_category,
    classify,
    learn_rule,
    load_rules,
    rule_key,
    user_categories,
)
from app.transactions.parsing import date_warnings, parse_amount_cents, parse_date, parse_month_first

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_NOTES_LENGTH = 500
MIN_RECURRING_MONTHS = 3
MIN_RECURRING_AMOUNT_CENTS = 1000  # same amount alone only counts from 10 EUR: small ones repeat by chance

# Expenses repeated once a month in at least MIN_RECURRING_MONTHS months, over all the user's data:
# same concept with amounts within 25 % (rent, bills), or exactly the same amount (a transfer whose concept
# changes every month). Twice in one month means it is not a monthly payment (e.g. the supermarket).
_RECURRING_IDS = f"""
    SELECT r.id FROM transactions r WHERE r.user_id = ? AND r.amount_cents < 0 AND (
      r.rule_key IN (
        SELECT rule_key FROM (
          SELECT rule_key, COUNT(*) AS n, MIN(-amount_cents) AS amount FROM transactions
          WHERE user_id = ? AND amount_cents < 0 GROUP BY rule_key, substr(date, 1, 7))
        GROUP BY rule_key
        HAVING COUNT(*) >= {MIN_RECURRING_MONTHS} AND MAX(n) = 1 AND MAX(amount) * 4 <= MIN(amount) * 5)
      OR r.amount_cents IN (
        SELECT amount_cents FROM (
          SELECT amount_cents, COUNT(*) AS n FROM transactions
          WHERE user_id = ? AND amount_cents <= -{MIN_RECURRING_AMOUNT_CENTS}
          GROUP BY amount_cents, substr(date, 1, 7))
        GROUP BY amount_cents HAVING COUNT(*) >= {MIN_RECURRING_MONTHS} AND MAX(n) = 1))"""  # noqa: S608 (only int constants)
# Why an expense counts as fixed: 'manual' (chosen by hand) or 'recurring'; NULL = variable or income.
# Takes [user_id] * 3 as parameters.
_FIXED_BY = f"""CASE WHEN t.amount_cents >= 0 THEN NULL
                     WHEN t.fixed_manual IS NOT NULL THEN CASE WHEN t.fixed_manual THEN 'manual' END
                     WHEN t.id IN ({_RECURRING_IDS}) THEN 'recurring' END"""
TEMPLATE_COLUMNS = {
    "Fecha": "date",
    "Concepto": "concept",
    "Movimiento": "description",
    "Importe": "amount",
    "Disponible": "balance",
}


class TemplateError(ValueError):
    """The uploaded file does not follow plantilla_movimientos; message is shown to the user."""


@dataclass(frozen=True)
class TransactionFilters:
    date_from: date | None = None
    date_to: date | None = None
    account_id: int | None = None
    query: str = ""
    kind: Literal["", "fixed", "variable"] = ""  # expenses only; "" = everything, incomes included


def _clean_text(values: pd.Series) -> pd.Series:
    """Empty cells -> '' and padding spaces collapsed: 'Taxi 110      ciudad' -> 'Taxi 110 ciudad'."""
    return values.astype("string").fillna("").map(lambda text: " ".join(text.split()))  # pyright: ignore[reportAttributeAccessIssue]


def read_template(file: IO[bytes], today: date | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Reads plantilla_movimientos.xlsx into date, concept, description, amount_cents, balance_cents.

    Raises TemplateError for unreadable values; returns warnings the user must confirm.
    """
    try:
        # dtype=object keeps each cell as Excel gives it (date, number or text) for our own parsers.
        raw = pd.read_excel(file, engine="openpyxl", dtype=object)
    except Exception as error:  # openpyxl raises many unrelated types on bad files
        raise TemplateError("El fichero no es un Excel (.xlsx) válido.") from error
    raw.columns = [str(column).strip() for column in raw.columns]
    missing = [column for column in TEMPLATE_COLUMNS if column not in raw.columns]
    if missing:
        raise TemplateError(f"Faltan columnas en la plantilla: {', '.join(missing)}.")

    frame = raw[list(TEMPLATE_COLUMNS)].rename(columns=TEMPLATE_COLUMNS).dropna(how="all")
    if frame.empty:
        raise TemplateError("La plantilla no tiene movimientos.")
    parsed = {
        "date": frame["date"].map(parse_date),
        "amount_cents": frame["amount"].map(parse_amount_cents),
        "balance_cents": frame["balance"].map(parse_amount_cents),
    }
    errors = []
    for index in frame.index:
        row = index + 2  # Excel row number: header row + 1-based
        raw_date = frame.at[index, "date"]
        if parsed["date"][index] is None:
            hint = " parece formato mes/día (EE. UU.)" if parse_month_first(raw_date) else ""
            errors.append(f"fila {row}: Fecha «{raw_date!s}»{hint}")
        for column, label, key in (
            ("amount", "Importe", "amount_cents"),
            ("balance", "Disponible", "balance_cents"),
        ):
            if parsed[key][index] is None:
                errors.append(f"fila {row}: {label} «{frame.at[index, column]!s}»")
    if errors:
        shown = "; ".join(errors[:10]) + (f" y {len(errors) - 10} más" if len(errors) > 10 else "")
        raise TemplateError(
            f"Valores no válidos ({shown}). Fecha en formato dd/mm/aaaa; importes como -12,34 o 1.013,28 €."
        )

    warnings = date_warnings(frame["date"].tolist(), parsed["date"].tolist(), today or date.today())
    return pd.DataFrame(
        {
            "date": parsed["date"],
            "concept": _clean_text(frame["concept"]),
            "description": _clean_text(frame["description"]),
            "amount_cents": parsed["amount_cents"].astype("int64"),
            "balance_cents": parsed["balance_cents"].astype("int64"),
        }
    ), warnings


def import_transactions(
    conn: sqlite3.Connection, user_id: int, account_id: int, frame: pd.DataFrame
) -> tuple[int, int]:
    """Inserts new transactions and skips ones already imported. Returns (inserted, duplicates)."""
    rules = load_rules(conn, user_id)
    allowed = set(user_categories(conn, user_id))
    rows = [
        (
            user_id,
            account_id,
            row["date"].isoformat(),
            row["concept"],
            row["description"],
            row["amount_cents"],
            row["balance_cents"],
            classify(rules, allowed, row["concept"], row["description"], row["amount_cents"]),
            rule_key(row["concept"], row["description"]),
        )
        for row in frame.to_dict("records")
    ]
    cursor = conn.executemany(
        """INSERT OR IGNORE INTO transactions
           (user_id, account_id, date, concept, description, amount_cents, balance_cents, category, rule_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    return cursor.rowcount, len(rows) - cursor.rowcount


PAGE_SIZE = 10


def _where(user_id: int, filters: TransactionFilters) -> tuple[str, list[object]]:
    """WHERE clause shared by the paged list and its count, so both always see the same rows."""
    sql = "WHERE t.user_id = ?"
    params: list[object] = [user_id]
    if filters.date_from:
        sql += " AND t.date >= ?"
        params.append(filters.date_from.isoformat())
    if filters.date_to:
        sql += " AND t.date <= ?"
        params.append(filters.date_to.isoformat())
    if filters.account_id is not None:
        sql += " AND t.account_id = ?"
        params.append(filters.account_id)
    if filters.query:
        sql += (
            " AND (instr(lower(t.concept), ?) OR instr(lower(t.description), ?)"
            " OR instr(lower(t.category), ?))"
        )
        params += [filters.query.lower()] * 3
    if filters.kind == "fixed":
        sql += f" AND ({_FIXED_BY}) IS NOT NULL"
        params += [user_id] * 3
    elif filters.kind == "variable":
        sql += f" AND t.amount_cents < 0 AND ({_FIXED_BY}) IS NULL"
        params += [user_id] * 3
    return sql, params


def list_transactions(
    conn: sqlite3.Connection,
    user_id: int,
    filters: TransactionFilters,
    limit: int | None = None,
    offset: int = 0,
) -> list[sqlite3.Row]:
    """Newest first. Without limit returns every match (reports and export need them all).

    fixed_by: why an expense counts as fixed ('manual' or 'recurring'), None when it is variable.
    """
    where, where_params = _where(user_id, filters)
    params: list[object] = [user_id] * 3 + where_params
    sql = f"""SELECT t.id, t.date, t.concept, t.description, t.amount_cents, t.balance_cents,
                     t.category, t.notes, t.rule_key, t.account_id, t.pot_id, a.name AS account_name,
                     {_FIXED_BY} AS fixed_by
              FROM transactions t JOIN accounts a ON a.id = t.account_id
              {where}
              ORDER BY t.date DESC, t.id DESC"""  # noqa: S608 (where is built from fixed fragments)
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params += [limit, offset]
    return conn.execute(sql, params).fetchall()


def count_transactions(conn: sqlite3.Connection, user_id: int, filters: TransactionFilters) -> int:
    where, params = _where(user_id, filters)
    sql = f"SELECT COUNT(*) FROM transactions t {where}"  # noqa: S608 (fixed fragments)
    return int(conn.execute(sql, params).fetchone()[0])


@dataclass(frozen=True)
class CategoryChange:
    category: str
    concept: str
    similar_count: int  # other rows with the same concept the rule would change (manual ones excluded)


def set_category(
    conn: sqlite3.Connection, user_id: int, transaction_id: int, category: str
) -> CategoryChange | None:
    """Changes only this movement (marked as chosen by hand). None if it is not the user's.

    Unknown categories are created. Applying it to similar movements is a separate, explicit step.
    """
    row = conn.execute(
        "SELECT concept, rule_key FROM transactions WHERE id = ? AND user_id = ?", (transaction_id, user_id)
    ).fetchone()
    if row is None:
        return None
    category = add_category(conn, user_id, category)
    conn.execute(
        "UPDATE transactions SET category = ?, category_manual = 1 WHERE id = ?", (category, transaction_id)
    )
    similar = conn.execute(
        """SELECT COUNT(*) FROM transactions
           WHERE user_id = ? AND rule_key = ? AND id != ? AND category_manual = 0 AND category != ?""",
        (user_id, row["rule_key"], transaction_id, category),
    ).fetchone()[0]
    return CategoryChange(category, row["concept"], int(similar))


def set_notes(conn: sqlite3.Connection, user_id: int, transaction_id: int, notes: str) -> str | None:
    """Saves the movement's remark (empty clears it). None if it is not the user's."""
    notes = notes.strip()
    if len(notes) > MAX_NOTES_LENGTH:
        raise ValueError(f"Las observaciones no pueden pasar de {MAX_NOTES_LENGTH} caracteres.")
    cursor = conn.execute(
        "UPDATE transactions SET notes = ? WHERE id = ? AND user_id = ?", (notes, transaction_id, user_id)
    )
    return notes if cursor.rowcount else None


def set_fixed(conn: sqlite3.Connection, user_id: int, transaction_id: int, is_fixed: bool) -> bool:
    """Marks one expense as fixed or variable by hand. False if it is not the user's or not an expense."""
    cursor = conn.execute(
        "UPDATE transactions SET fixed_manual = ? WHERE id = ? AND user_id = ? AND amount_cents < 0",
        (int(is_fixed), transaction_id, user_id),
    )
    return cursor.rowcount > 0


def apply_to_similar(
    conn: sqlite3.Connection, user_id: int, transaction_id: int
) -> tuple[str, list[int]] | None:
    """Applies this movement's category to its concept (and future imports). Hand-picked rows are kept.

    Returns (category, ids that now have it), or None if the movement is not the user's.
    """
    row = conn.execute(
        "SELECT category, rule_key FROM transactions WHERE id = ? AND user_id = ?", (transaction_id, user_id)
    ).fetchone()
    if row is None:
        return None
    return row["category"], learn_rule(conn, user_id, row["rule_key"], row["category"])


TEMPLATE_INSTRUCTIONS = (
    "Cómo rellenar la plantilla de movimientos",
    "",
    "• Una fila por movimiento, a partir de la fila 2. No cambies los títulos de la fila 1.",
    "• Fecha: día/mes/año, por ejemplo 25/12/2026 (25 de diciembre). También vale una celda de fecha.",
    "• Concepto: el texto del banco, por ejemplo «Mercadona centro».",
    "• Movimiento: tipo o detalle, por ejemplo «Pago con tarjeta» o «Enviado: cena». Puede quedar vacío.",
    "• Importe: negativo si es un gasto y positivo si es un ingreso: -12,34 · 1.250,00 · -1.013,28 €",
    "• Disponible: el saldo de la cuenta después del movimiento, como aparece en el extracto.",
    "",
    "Al importar, los movimientos que ya existan se omiten, así que puedes volver a subir el mismo fichero.",
)


def build_blank_template() -> bytes:
    """Empty plantilla_movimientos.xlsx with the expected headers and a sheet of instructions."""
    workbook = Workbook()
    sheet = workbook.worksheets[0]
    sheet.title = "Movimientos"
    sheet.append(list(TEMPLATE_COLUMNS))
    for cell, width in zip(sheet[1], (14, 40, 30, 14, 14), strict=True):
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.freeze_panes = "A2"

    instructions = workbook.create_sheet("Instrucciones")
    instructions.column_dimensions["A"].width = 110
    for line in TEMPLATE_INSTRUCTIONS:
        instructions.append([line])
    instructions["A1"].font = Font(bold=True, size=13)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
