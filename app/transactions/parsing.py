"""Lenient parsing of the cells users paste into plantilla_movimientos (bank exports vary a lot)."""

import math
import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import pairwise

# Day-first only: an ambiguous US date like 12/24/2026 must fail instead of being silently swapped.
DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y")
# Only used to explain errors and warnings, never to import.
MONTH_FIRST_FORMATS = ("%m/%d/%Y", "%m-%d-%Y", "%m.%d.%Y", "%m/%d/%y", "%m-%d-%y")
EXCEL_EPOCH = date(1899, 12, 30)  # Excel serial day 1 = 1900-01-01 (with its 1900 leap-year bug)
MAX_EXCEL_SERIAL = 2958465  # 9999-12-31

_CURRENCY_AND_SPACES = re.compile(r"eur|€|\s", re.IGNORECASE)  # \s also matches non-breaking spaces
_THOUSANDS_WITH_DOTS = re.compile(r"\d{1,3}(\.\d{3})+")
_CENT = Decimal("0.01")


def _is_missing(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value)) or str(value) == "NaT"


def _parse_text(text: str, formats: Iterable[str]) -> date | None:
    text = text.strip().split(" ")[0]  # drop a time part: '24/12/2026 00:00:00'
    for date_format in formats:
        try:
            return datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    return None


def parse_date(value: object) -> date | None:
    """Excel date cell, Excel serial number or day-first text ('24/12/2026', '24-12-26', '2026-12-24')."""
    if _is_missing(value) or isinstance(value, bool):
        return None
    if isinstance(value, datetime):  # also pandas.Timestamp
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, int | float):
        return EXCEL_EPOCH + timedelta(days=int(value)) if 1 <= value <= MAX_EXCEL_SERIAL else None
    if isinstance(value, str):
        return _parse_text(value, DATE_FORMATS)
    return None


def parse_month_first(value: object) -> date | None:
    """Reads text as a US date ('12/24/2026'), to detect files in the wrong format."""
    return _parse_text(value, MONTH_FIRST_FORMATS) if isinstance(value, str) else None


def _is_sorted(dates: Sequence[date]) -> bool:
    pairs = list(pairwise(dates))
    return all(a <= b for a, b in pairs) or all(a >= b for a, b in pairs)


def date_warnings(raw_values: Sequence[object], dates: Sequence[date], today: date) -> list[str]:
    """Readable but suspicious dates: the user must confirm before importing."""
    warnings = []
    future = [day for day in dates if day > today]
    if future:
        warnings.append(
            f"{len(future)} movimiento(s) con fecha futura (p. ej. {min(future):%d/%m/%Y}). "
            "Revisa el año o el formato de la fecha."
        )
    # Bank exports are sorted by date: if only the US reading is sorted, the file is probably MM/DD.
    month_first = [parse_month_first(raw) or day for raw, day in zip(raw_values, dates, strict=True)]
    if month_first != list(dates) and _is_sorted(month_first) and not _is_sorted(dates):
        warnings.append(
            "Las fechas parecen estar en formato mes/día (EE. UU.): leídas así quedan ordenadas, "
            "como en un extracto bancario. La plantilla debe usar dd/mm/aaaa."
        )
    return warnings


def parse_amount_cents(value: object) -> int | None:
    """Number cell or text like '-12,34EUR', '1.013,28 €', '1,013.28', '(5,00)'. Returns cents."""
    if _is_missing(value) or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        if math.isinf(value):
            return None
        # Number cells may carry float noise (355.83999999999997): round to the cent.
        return int(Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP) * 100)
    if not isinstance(value, str):
        return None

    text = _CURRENCY_AND_SPACES.sub("", value).replace("\u2212", "-")  # Unicode minus sign
    negative = text.startswith("-") or text.endswith("-") or (text.startswith("(") and text.endswith(")"))
    text = text.strip("+-()")
    if not re.fullmatch(r"\d[\d.,]*", text):
        return None

    if "," in text and "." in text:  # the last separator is the decimal one
        decimal_separator = "," if text.rfind(",") > text.rfind(".") else "."
    elif "," in text or _THOUSANDS_WITH_DOTS.fullmatch(text):  # "1.013" = one thousand thirteen
        decimal_separator = ","
    else:
        decimal_separator = "."
    thousands_separator = "." if decimal_separator == "," else ","
    text = text.replace(thousands_separator, "").replace(decimal_separator, ".")

    try:
        amount = Decimal(text)
    except InvalidOperation:  # e.g. two decimal separators left
        return None
    if amount != amount.quantize(_CENT):  # more than 2 decimals: ambiguous ('1,234'), better to ask
        return None
    cents = int(amount * 100)
    return -cents if negative else cents
