"""Excel export of the dashboard report, with the same filters the user has applied."""

import io
import sqlite3
from collections.abc import Sequence
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from app.reports.service import Report, SpendingForecast
from app.templating import format_long_month, format_short_date

EURO_FORMAT = '#,##0.00 "€"'
PERCENT_FORMAT = '0.0 "%"'
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def forecast_title(forecast: SpendingForecast) -> str:
    """'periodo del 24/12/2026 al 22/01/2027 (estimado)' or 'diciembre de 2026'."""
    if not forecast["is_period"]:
        return format_long_month(forecast["start"][:7])
    estimate = " (fin estimado)" if forecast["end_is_estimate"] else ""
    start, end = format_short_date(forecast["start"]), format_short_date(forecast["end"])
    return f"periodo del {start} al {end}{estimate}"


def _append(sheet: Worksheet, values: Sequence[object], number_formats: dict[int, str] | None = None) -> None:
    sheet.append(list(values))
    for index, cell in enumerate(sheet[sheet.max_row]):
        # openpyxl turns text starting with "=" into a formula: a bank concept must never run as one.
        if cell.data_type == "f":
            cell.data_type = "s"
        if number_formats and index in number_formats:
            cell.number_format = number_formats[index]


def _header(sheet: Worksheet, titles: Sequence[str], widths: Sequence[int]) -> None:
    sheet.append(list(titles))
    for cell, width in zip(sheet[sheet.max_row], widths, strict=True):
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width


def report_to_xlsx(
    report: Report,
    transactions: Sequence[sqlite3.Row],
    applied_filters: Sequence[tuple[str, str]],
    generated_on: date,
) -> bytes:
    workbook = Workbook()
    money = {1: EURO_FORMAT}

    summary = workbook.worksheets[0]
    summary.title = "Resumen"
    summary.column_dimensions["A"].width = 34
    summary.column_dimensions["B"].width = 26
    summary.append(["Informe El Contable"])
    summary["A1"].font = Font(bold=True, size=14)
    _append(summary, ["Generado el", generated_on.strftime("%d/%m/%Y")])
    summary.append([])
    summary.append(["Filtros aplicados"])
    summary.cell(summary.max_row, 1).font = Font(bold=True)
    for label, value in applied_filters:
        _append(summary, [label, value])
    summary.append([])
    summary.append(["Totales"])
    summary.cell(summary.max_row, 1).font = Font(bold=True)
    totals = report["totals"]
    for label, amount in (
        ("Ingresos", totals["income"]),
        ("Gastos", totals["expenses"]),
        ("Balance", totals["net"]),
    ):
        _append(summary, [label, amount], money)
    forecast = report["forecast"]
    if forecast:
        summary.append([])
        summary.append([f"Proyección de gasto · {forecast_title(forecast)}"])
        summary.cell(summary.max_row, 1).font = Font(bold=True)
        _append(summary, ["Previsión al final", forecast["projected"]], money)
        _append(summary, [f"Gastado hasta el día {forecast['day']}", forecast["spent"]], money)
        _append(summary, ["Fijos pagados", forecast["fixed"]], money)
        for pending in forecast["pending"]:
            _append(summary, [f"Fijo pendiente: {pending['concept']}", pending["amount"]], money)
        _append(summary, ["Variables", forecast["variable"]], money)
        _append(summary, ["Variables al día", forecast["daily_variable"]], money)
        if forecast["previous_average"] is not None:
            label = "periodos" if forecast["is_period"] else "meses"
            _append(summary, [f"Media de {label} anteriores", forecast["previous_average"]], money)
    ants = report["ant_summary"]
    summary.append([])
    summary.append(["Gastos hormiga"])
    summary.cell(summary.max_row, 1).font = Font(bold=True)
    _append(summary, ["Total en el periodo", ants["total"]], money)
    _append(summary, ["Al año, a este ritmo", ants["yearly"]], money)
    _append(summary, ["De todos los gastos", ants["percent"]], {1: PERCENT_FORMAT})

    months = workbook.create_sheet("Mes a mes")
    _header(months, ["Mes", "Ingresos", "Gastos", "Balance"], [22, 14, 14, 14])
    for month in report["months"]:
        _append(
            months,
            [format_long_month(month["month"]), month["income"], month["expenses"], month["net"]],
            {1: EURO_FORMAT, 2: EURO_FORMAT, 3: EURO_FORMAT},
        )

    categories = workbook.create_sheet("Categorías")
    _header(categories, ["Categoría", "Total", "% del gasto"], [26, 14, 14])
    for share in report["categories"]:
        _append(
            categories,
            [share["category"], share["total"], share["percent"]],
            {1: EURO_FORMAT, 2: PERCENT_FORMAT},
        )

    ant_sheet = workbook.create_sheet("Gastos hormiga")
    _header(ant_sheet, ["Concepto", "Veces", "Total", "Media al mes", "Al año"], [32, 8, 12, 14, 12])
    for item in report["ant_expenses"]:
        _append(
            ant_sheet,
            [
                item["concept"],
                item["count"],
                item["total"],
                item["monthly_average"],
                round(item["monthly_average"] * 12, 2),
            ],
            {2: EURO_FORMAT, 3: EURO_FORMAT, 4: EURO_FORMAT},
        )

    detail = workbook.create_sheet("Movimientos")
    _header(
        detail,
        ["Fecha", "Cuenta", "Concepto", "Movimiento", "Importe", "Disponible", "Categoría", "Observaciones"],
        [12, 16, 36, 30, 12, 12, 20, 40],
    )
    for row in transactions:
        _append(
            detail,
            [
                date.fromisoformat(row["date"]),
                row["account_name"],
                row["concept"],
                row["description"],
                row["amount_cents"] / 100,
                row["balance_cents"] / 100,
                row["category"],
                row["notes"],
            ],
            {0: "DD/MM/YYYY", 4: EURO_FORMAT, 5: EURO_FORMAT},
        )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
