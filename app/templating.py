from datetime import date
from pathlib import Path

from fastapi.templating import Jinja2Templates

APP_DIR = Path(__file__).parent


def format_eur(value: float) -> str:
    """1234.5 -> '1.234,50 €' (Spanish format, non-breaking space so € never wraps alone)."""
    return f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + "\u00a0€"


# Written out so the app does not depend on the server's locale being installed.
SPANISH_MONTHS = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def _as_date(value: date | str) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def format_percent(value: float) -> str:
    """95.8 -> '95,8 %'."""
    return f"{value:.1f}".replace(".", ",") + "\u00a0%"


def format_long_date(value: date | str) -> str:
    """2026-12-25 -> '25 de diciembre de 2026'."""
    day = _as_date(value)
    return f"{day.day} de {SPANISH_MONTHS[day.month - 1]} de {day.year}"


def format_long_month(value: str) -> str:
    """'2026-09' -> 'septiembre de 2026'."""
    year, month = value.split("-")
    return f"{SPANISH_MONTHS[int(month) - 1]} de {year}"


def format_short_date(value: date | str) -> str:
    """2026-12-25 -> '25/12/2026'."""
    return f"{_as_date(value):%d/%m/%Y}"


def static_url(path: str) -> str:
    """/static/app.js?v=<mtime>: a changed file gets a new URL, so browsers never run a stale copy."""
    version = int((APP_DIR / "static" / path).stat().st_mtime)
    return f"/static/{path}?v={version}"


# Each feature slice keeps its own templates/ folder.
templates = Jinja2Templates(directory=[APP_DIR / "templates", *sorted(APP_DIR.glob("*/templates"))])
templates.env.filters["eur"] = format_eur
templates.env.globals["static_url"] = static_url
templates.env.filters["long_date"] = format_long_date
templates.env.filters["short_date"] = format_short_date
templates.env.filters["long_month"] = format_long_month
templates.env.filters["percent"] = format_percent
