import re
import sqlite3
import unicodedata
from collections.abc import Collection

INCOME = "Ingresos"
OTHER = "Otros"
MAX_CATEGORY_LENGTH = 40

# First match wins: specific keywords go before generic ones ("amazon prime" before "amazon").
KEYWORD_RULES: dict[str, tuple[str, ...]] = {
    "Préstamos y recibos": ("adeudo", "recibo", "prestamo"),
    "Suscripciones": ("netflix", "amazon prime", "spotify", "hbo", "disney"),
    "Supermercado": (
        "mercadona",
        "carrefour",
        "lidl",
        "aldi",
        "dia",
        "minimarket",
        "fruta",
        "panaderia",
    ),
    "Restauración": (
        "cafe",
        "cafeteria",
        "bar",
        "restaurante",
        "sushi",
        "heladeria",
        "pizza",
        "burger",
    ),
    "Transporte": ("taxi", "renfe", "tren", "alsa", "gasolinera", "repsol", "cepsa", "parking"),
    "Ocio": ("yelmo", "cine", "teatro", "concierto"),
    "Cuidado personal": ("barber", "peluqueria", "farmacia"),
    "Compras": ("amazon", "bazar", "zara", "commerce"),
    "Transferencias": ("bizum", "transferencia", "transf", "traspaso"),
}

_KEYWORD_PATTERNS = {
    category: re.compile(r"\b(" + "|".join(map(re.escape, keywords)) + r")\b")
    for category, keywords in KEYWORD_RULES.items()
}

DEFAULT_CATEGORIES = [*KEYWORD_RULES, INCOME, OTHER]
# Paid once a month: the forecast counts them as they are instead of extrapolating them per day.
FIXED_CATEGORIES = frozenset({"Préstamos y recibos", "Suscripciones"})
PROTECTED_CATEGORIES = frozenset({INCOME, OTHER})


def _fold(text: str) -> str:
    """Lowercase without accents: 'Cafetería' -> 'cafeteria'."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def rule_key(concept: str, description: str) -> str:
    return _fold(f"{concept}|{description}")


def load_rules(conn: sqlite3.Connection, user_id: int) -> dict[str, str]:
    rows = conn.execute("SELECT key, category FROM category_rules WHERE user_id = ?", (user_id,))
    return {row["key"]: row["category"] for row in rows}


def classify(
    rules: dict[str, str], allowed: Collection[str], concept: str, description: str, amount_cents: int
) -> str:
    """Learned rule > income > keyword (only categories the user still has) > Otros."""
    if learned := rules.get(rule_key(concept, description)):
        return learned
    if amount_cents > 0:
        return INCOME
    text = _fold(f"{concept} {description}")
    return next(
        (
            category
            for category, pattern in _KEYWORD_PATTERNS.items()
            if category in allowed and pattern.search(text)
        ),
        OTHER,
    )


def normalize_category(category: str) -> str:
    category = " ".join(category.split())
    if not category or len(category) > MAX_CATEGORY_LENGTH:
        raise ValueError(f"La categoría debe tener entre 1 y {MAX_CATEGORY_LENGTH} caracteres.")
    return category


def learn_rule(conn: sqlite3.Connection, user_id: int, key: str, category: str) -> list[int]:
    """Remembers category for this concept and applies it to the user's rows with the same key,
    except rows whose category was chosen by hand. Returns the ids that now have this category.
    """
    conn.execute(
        """INSERT INTO category_rules (user_id, key, category) VALUES (?, ?, ?)
           ON CONFLICT (user_id, key) DO UPDATE SET category = excluded.category""",
        (user_id, key, category),
    )
    conn.execute(
        "UPDATE transactions SET category = ? WHERE user_id = ? AND rule_key = ? AND category_manual = 0",
        (category, user_id, key),
    )
    rows = conn.execute(
        "SELECT id FROM transactions WHERE user_id = ? AND rule_key = ? AND category = ? ORDER BY id",
        (user_id, key, category),
    )
    return [row["id"] for row in rows]


class ProtectedCategoryError(ValueError):
    """Otros and Ingresos are needed by the app (fallback and income)."""


def ensure_categories(conn: sqlite3.Connection, user_id: int) -> None:
    """First use: the user's list starts with the defaults plus anything already in their data."""
    if conn.execute("SELECT 1 FROM categories WHERE user_id = ? LIMIT 1", (user_id,)).fetchone():
        return
    used = conn.execute(
        "SELECT category FROM transactions WHERE user_id = ?"
        " UNION SELECT category FROM category_rules WHERE user_id = ?",
        (user_id, user_id),
    )
    names = {*DEFAULT_CATEGORIES, *(row["category"] for row in used)}
    conn.executemany(
        "INSERT OR IGNORE INTO categories (user_id, name) VALUES (?, ?)", [(user_id, name) for name in names]
    )


def user_categories(conn: sqlite3.Connection, user_id: int) -> list[str]:
    ensure_categories(conn, user_id)
    rows = conn.execute("SELECT name FROM categories WHERE user_id = ?", (user_id,))
    return sorted((row["name"] for row in rows), key=_fold)


def add_category(conn: sqlite3.Connection, user_id: int, name: str) -> str:
    """Creates the category if new. Returns the stored name ("ropa" finds an existing "Ropa")."""
    name = normalize_category(name)
    ensure_categories(conn, user_id)
    conn.execute("INSERT OR IGNORE INTO categories (user_id, name) VALUES (?, ?)", (user_id, name))
    row = conn.execute(
        "SELECT name FROM categories WHERE user_id = ? AND name = ?", (user_id, name)
    ).fetchone()
    return str(row["name"])


def category_usage(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Each category with how many of the user's movements use it."""
    ensure_categories(conn, user_id)
    rows = conn.execute(
        """SELECT c.name, COUNT(t.id) AS transaction_count
           FROM categories c LEFT JOIN transactions t ON t.user_id = c.user_id AND t.category = c.name
           WHERE c.user_id = ? GROUP BY c.name""",
        (user_id,),
    ).fetchall()
    return sorted(rows, key=lambda row: _fold(row["name"]))


def delete_category(conn: sqlite3.Connection, user_id: int, name: str) -> int | None:
    """Deletes a category: its movements go to Otros and its learned rules are forgotten.

    Returns how many movements were moved, or None if the user has no such category.
    """
    ensure_categories(conn, user_id)
    row = conn.execute(
        "SELECT name FROM categories WHERE user_id = ? AND name = ?", (user_id, name)
    ).fetchone()
    if row is None:
        return None
    category = row["name"]
    if _fold(category) in {_fold(protected) for protected in PROTECTED_CATEGORIES}:
        raise ProtectedCategoryError(category)
    moved = conn.execute(
        "UPDATE transactions SET category = ?, category_manual = 0 WHERE user_id = ? AND category = ?",
        (OTHER, user_id, category),
    ).rowcount
    conn.execute("DELETE FROM category_rules WHERE user_id = ? AND category = ?", (user_id, category))
    conn.execute("DELETE FROM categories WHERE user_id = ? AND name = ?", (user_id, category))
    return moved
