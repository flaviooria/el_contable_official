from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, Response

from app.accounts.service import list_accounts
from app.db import Db
from app.people.service import list_people
from app.periods.service import list_periods
from app.reports import export, service
from app.security import CurrentUser
from app.templating import format_eur, format_long_month, format_short_date, templates
from app.transactions.router import Filters
from app.transactions.service import TransactionFilters, list_transactions

router = APIRouter()

AntMax = Annotated[float, Query(gt=0, le=1000)]


@router.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request, conn: Db, user: CurrentUser, filters: Filters, ant_max: AntMax = 10
) -> Response:
    frame = service.to_frame(list_transactions(conn, user.id, filters))
    periods = list_periods(conn, user.id)
    report = service.build_report(frame, round(ant_max * 100), [period.start for period in periods])
    forecast = report["forecast"]
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "user": user,
            "filters": filters,
            "accounts": list_accounts(conn, user.id),
            "ant_max": ant_max,
            "periods": periods,
            "debtors": [p for p in list_people(conn, user.id) if p["balance_cents"] > 0],
            "creditors": [p for p in list_people(conn, user.id) if p["balance_cents"] < 0],
            # The pay period the forecast is about: its payroll and what was left over from the previous one.
            "period": next(
                (
                    p
                    for p in periods
                    if forecast and forecast["is_period"] and p.start.isoformat() == forecast["start"]
                ),
                None,
            ),
            **report,
            "chart_data": {
                "months": [format_long_month(month["month"]) for month in report["months"]],
                "income": [month["income"] for month in report["months"]],
                "expenses": [month["expenses"] for month in report["months"]],
                "categories": [share["category"] for share in report["categories"]],
                "category_totals": [share["total"] for share in report["categories"]],
            },
        },
    )


def _describe_filters(
    conn: Db, user_id: int, filters: TransactionFilters, ant_max: float
) -> list[tuple[str, str]]:
    account_names = {row["id"]: row["name"] for row in list_accounts(conn, user_id)}
    return [
        ("Desde", format_short_date(filters.date_from) if filters.date_from else "Sin límite"),
        ("Hasta", format_short_date(filters.date_to) if filters.date_to else "Sin límite"),
        ("Cuenta", account_names.get(filters.account_id, "Todas") if filters.account_id else "Todas"),
        ("Texto", filters.query or "—"),
        ("Tipo", {"fixed": "Gastos fijos", "variable": "Gastos variables"}.get(filters.kind, "Todos")),
        ("Gasto hormiga: pagos de hasta", format_eur(ant_max)),
    ]


@router.get("/report.xlsx")
def export_report(conn: Db, user: CurrentUser, filters: Filters, ant_max: AntMax = 10) -> Response:
    """Same data as the dashboard, with the same filters, as an Excel file."""
    transactions = list_transactions(conn, user.id, filters)
    period_starts = [period.start for period in list_periods(conn, user.id)]
    report = service.build_report(service.to_frame(transactions), round(ant_max * 100), period_starts)
    today = date.today()
    content = export.report_to_xlsx(
        report, transactions, _describe_filters(conn, user.id, filters, ant_max), today
    )
    return Response(
        content,
        media_type=export.XLSX_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="informe-el-contable-{today}.xlsx"'},
    )
