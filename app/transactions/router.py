import io
import math
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.accounts.service import get_account, list_accounts
from app.categories.service import user_categories
from app.db import Db
from app.people.service import link_transaction, links_by_transaction, list_people
from app.periods.service import list_periods, payroll_key
from app.periods.service import set_payroll as set_payroll_rule
from app.pots.service import assign_expense, list_pots
from app.security import CurrentUser, User
from app.templating import templates
from app.transactions import service
from app.transactions.parsing import parse_amount_cents
from app.transactions.service import TransactionFilters

router = APIRouter(prefix="/transactions")


def _parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def parse_filters(
    date_from: str = "", date_to: str = "", account_id: str = "", q: str = "", kind: str = ""
) -> TransactionFilters:
    """HTML forms send empty strings for blank fields, so parse leniently instead of returning 422."""
    return TransactionFilters(
        date_from=_parse_date(date_from),
        date_to=_parse_date(date_to),
        account_id=int(account_id) if account_id.isdigit() else None,
        query=q.strip(),
        kind="fixed" if kind == "fixed" else "variable" if kind == "variable" else "",
    )


Filters = Annotated[TransactionFilters, Depends(parse_filters)]


def page_window(page: int, pages: int, radius: int = 2) -> list[int | None]:
    """Page numbers to show: first, last and current±radius; None marks a gap (…)."""
    shown = sorted({1, pages, *range(max(1, page - radius), min(pages, page + radius) + 1)})
    window: list[int | None] = []
    for number in shown:
        if window and number - (window[-1] or 0) > 1:
            window.append(None)
        window.append(number)
    return window


@router.get("", response_class=HTMLResponse)
def transactions_page(
    request: Request,
    conn: Db,
    user: CurrentUser,
    filters: Filters,
    imported: int | None = None,
    duplicates: int | None = None,
    page: str = "1",
) -> Response:
    total = service.count_transactions(conn, user.id, filters)
    pages = max(1, math.ceil(total / service.PAGE_SIZE))
    current = min(max(int(page) if page.isdigit() else 1, 1), pages)  # out of range -> nearest page
    offset = (current - 1) * service.PAGE_SIZE
    transactions = service.list_transactions(conn, user.id, filters, limit=service.PAGE_SIZE, offset=offset)
    # Filters only: page links add their own page, and the import banner is shown once.
    filters_query = urlencode(
        [
            (key, value)
            for key, value in request.query_params.multi_items()
            if key not in ("imported", "duplicates", "page")
        ]
    )
    return templates.TemplateResponse(
        request,
        "transactions.html",
        {
            "user": user,
            "filters": filters,
            "accounts": list_accounts(conn, user.id),
            "transactions": transactions,
            "people": list_people(conn, user.id),
            "debt_links": links_by_transaction(conn, user.id, [row["id"] for row in transactions]),
            "pagination": {
                "page": current,
                "pages": pages,
                "total": total,
                "first": offset + 1,
                "last": offset + service.PAGE_SIZE if current < pages else total,
                "window": page_window(current, pages),
                "filters_query": filters_query,
            },
            "categories": user_categories(conn, user.id),
            "notes_max_length": service.MAX_NOTES_LENGTH,
            "payroll_key": payroll_key(conn, user.id),
            "periods": list_periods(conn, user.id),
            "pots": list_pots(conn, user.id),
            "imported": imported,
            "duplicates": duplicates,
            # After a full-page category save (no-JS fallback), come back to the same filters and page.
            "return_query": "&".join(filter(None, [filters_query, f"page={current}"])),
        },
    )


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


@router.post("/{transaction_id}/category")
def set_category(
    request: Request,
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    category: Annotated[str, Form()],
    return_query: Annotated[str, Form()] = "",
) -> Response:
    try:
        change = service.set_category(conn, user.id, transaction_id, category)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if change is None:
        raise HTTPException(status_code=404)
    if _wants_json(request):
        # Saved from app.js without reloading; it offers "apply to the other N" when similar_count > 0.
        return JSONResponse(
            {
                "category": change.category,
                "transaction_ids": [transaction_id],
                "concept": change.concept,
                "similar_count": change.similar_count,
            }
        )
    # Fixed path prefix: return_query can only change filters, never redirect elsewhere.
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/notes")
def set_notes(
    request: Request,
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    notes: Annotated[str, Form()] = "",
    return_query: Annotated[str, Form()] = "",
) -> Response:
    try:
        saved = service.set_notes(conn, user.id, transaction_id, notes)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if saved is None:
        raise HTTPException(status_code=404)
    if _wants_json(request):
        return JSONResponse({"notes": saved})
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/fixed")
def set_fixed(
    request: Request,
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    kind: Annotated[Literal["fixed", "variable"], Form()],
    return_query: Annotated[str, Form()] = "",
) -> Response:
    if not service.set_fixed(conn, user.id, transaction_id, kind == "fixed"):
        raise HTTPException(status_code=404)
    if _wants_json(request):
        return JSONResponse({"kind": kind})
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/pot")
def set_pot(
    request: Request,
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    pot_id: Annotated[str, Form()] = "",
    return_query: Annotated[str, Form()] = "",
) -> Response:
    """Pays this expense from a pot of its account (empty: from no pot)."""
    if pot_id and not pot_id.isdigit():
        raise HTTPException(status_code=400)
    if not assign_expense(conn, user.id, transaction_id, int(pot_id) if pot_id else None):
        raise HTTPException(status_code=404)
    if _wants_json(request):
        return JSONResponse({"pot_id": pot_id})
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/person")
def link_person(
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    person_id: Annotated[int, Form()],
    amount: Annotated[str, Form()],
    return_query: Annotated[str, Form()] = "",
) -> Response:
    """Part of this movement is with a person: an expense paid for them / a payment from or to them."""
    cents = parse_amount_cents(amount)
    if cents is None or cents <= 0:
        raise HTTPException(status_code=400, detail="Escribe un importe positivo, p. ej. 30 o 12,50.")
    try:
        linked = link_transaction(conn, user.id, person_id, transaction_id, cents)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not linked:
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/payroll")
def set_payroll(
    conn: Db, user: CurrentUser, transaction_id: int, return_query: Annotated[str, Form()] = ""
) -> Response:
    """This income is the payroll: its concept starts each pay period (replaces any previous choice)."""
    if not set_payroll_rule(conn, user.id, transaction_id):
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


@router.post("/{transaction_id}/apply-similar")
def apply_to_similar(
    request: Request,
    conn: Db,
    user: CurrentUser,
    transaction_id: int,
    return_query: Annotated[str, Form()] = "",
) -> Response:
    """Applies the movement's category to its whole concept and remembers it for future imports."""
    result = service.apply_to_similar(conn, user.id, transaction_id)
    if result is None:
        raise HTTPException(status_code=404)
    category, updated_ids = result
    if _wants_json(request):
        return JSONResponse({"category": category, "transaction_ids": updated_ids})
    return RedirectResponse(f"/transactions?{return_query}", status_code=303)


def _render_import(
    request: Request,
    conn: Db,
    user: User,
    error: str | None = None,
    warnings: list[str] | None = None,
    account_id: int | None = None,
    date_range: tuple[date, date] | None = None,
) -> Response:
    return templates.TemplateResponse(
        request,
        "import.html",
        {
            "user": user,
            "accounts": list_accounts(conn, user.id),
            "error": error,
            "warnings": warnings or [],
            "selected_account_id": account_id,
            "date_range": date_range,
        },
        status_code=400 if error else 200,
    )


@router.get("/template.xlsx")
def download_template(user: CurrentUser) -> Response:
    return Response(
        service.build_blank_template(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="plantilla_movimientos.xlsx"'},
    )


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request, conn: Db, user: CurrentUser) -> Response:
    return _render_import(request, conn, user)


@router.post("/import")
async def import_file(
    request: Request,
    conn: Db,
    user: CurrentUser,
    account_id: Annotated[int, Form()],
    file: UploadFile,
    confirm: Annotated[bool, Form()] = False,
) -> Response:
    if get_account(conn, user.id, account_id) is None:
        raise HTTPException(status_code=404)
    content = await file.read(service.MAX_UPLOAD_BYTES + 1)
    if len(content) > service.MAX_UPLOAD_BYTES:
        return _render_import(request, conn, user, "El fichero supera los 5 MB.", account_id=account_id)
    try:
        frame, warnings = service.read_template(io.BytesIO(content))
    except service.TemplateError as error:
        return _render_import(request, conn, user, str(error), account_id=account_id)
    first_date, last_date = min(frame["date"]), max(frame["date"])
    if warnings and not confirm:  # nothing is imported until the user reviews the warnings
        return _render_import(
            request, conn, user, warnings=warnings, account_id=account_id, date_range=(first_date, last_date)
        )
    inserted, duplicates = service.import_transactions(conn, user.id, account_id, frame)
    # Show exactly the imported period; the banner spells out how the dates were read.
    return RedirectResponse(
        f"/transactions?account_id={account_id}&date_from={first_date}&date_to={last_date}"
        f"&imported={inserted}&duplicates={duplicates}",
        status_code=303,
    )
