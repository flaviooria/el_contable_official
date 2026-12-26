from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.accounts.service import list_accounts
from app.db import Db
from app.periods.service import list_periods
from app.pots import service
from app.security import CurrentUser, User
from app.templating import templates
from app.transactions.parsing import parse_amount_cents

router = APIRouter(prefix="/pots")


def _render(request: Request, conn: Db, user: User, status_code: int = 200, **context: object) -> Response:
    pots = service.list_pots(conn, user.id)
    periods = list_periods(conn, user.id)
    current = periods[-1] if periods else None
    leftover = None
    # The current period's leftover (what was left before its payroll), until it is sent to a pot.
    if (
        current
        and current.leftover_cents > 0
        and not service.leftover_sent(conn, user.id, current.account_id, current.start)
    ):
        leftover = current
    return templates.TemplateResponse(
        request,
        "pots.html",
        {
            "user": user,
            "accounts": list_accounts(conn, user.id),
            "money": service.account_money(conn, user.id),
            "pots": pots,
            "history": {pot["id"]: service.pot_history(conn, user.id, pot["id"]) for pot in pots},
            "leftover": leftover,
            "today": date.today().isoformat(),
            **context,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def pots_page(request: Request, conn: Db, user: CurrentUser) -> Response:
    return _render(request, conn, user)


@router.post("")
def create_pot(
    request: Request,
    conn: Db,
    user: CurrentUser,
    account_id: Annotated[int, Form()],
    name: Annotated[str, Form()],
) -> Response:
    try:
        created = service.create_pot(conn, user.id, account_id, name)
    except ValueError as error:
        return _render(request, conn, user, 400, error=str(error))
    if created is None:
        raise HTTPException(status_code=404)
    return RedirectResponse("/pots", status_code=303)


@router.post("/{pot_id}/entries")
def add_entry(
    request: Request,
    conn: Db,
    user: CurrentUser,
    pot_id: int,
    amount: Annotated[str, Form()],
    direction: Annotated[Literal["in", "out"], Form()],
    note: Annotated[str, Form()] = "",
) -> Response:
    cents = parse_amount_cents(amount)
    if cents is None or cents <= 0:
        return _render(request, conn, user, 400, error="Escribe un importe positivo, p. ej. 500 o 120,50.")
    try:
        added = service.add_entry(conn, user.id, pot_id, cents if direction == "in" else -cents, note)
    except ValueError as error:
        return _render(request, conn, user, 400, error=str(error))
    if not added:
        raise HTTPException(status_code=404)
    return RedirectResponse("/pots", status_code=303)


@router.post("/{pot_id}/leftover")
def send_leftover(
    request: Request, conn: Db, user: CurrentUser, pot_id: int, period_start: Annotated[str, Form()]
) -> Response:
    """Moves the leftover of that pay period into the pot. The amount comes from the data, not the form."""
    pot = service.get_pot(conn, user.id, pot_id)
    period = next((p for p in list_periods(conn, user.id) if p.start.isoformat() == period_start), None)
    if pot is None or period is None or period.account_id != pot["account_id"] or period.leftover_cents <= 0:
        raise HTTPException(status_code=404)
    try:
        service.add_entry(
            conn,
            user.id,
            pot_id,
            period.leftover_cents,
            f"Sobrante antes de la nómina del {period.start:%d/%m/%Y}",
            entry_date=period.start,
            leftover_of=period.start,
        )
    except ValueError as error:
        return _render(request, conn, user, 400, error=str(error))
    return RedirectResponse("/pots", status_code=303)


@router.post("/{pot_id}/delete")
def delete_pot(conn: Db, user: CurrentUser, pot_id: int) -> Response:
    if not service.delete_pot(conn, user.id, pot_id):
        raise HTTPException(status_code=404)
    return RedirectResponse("/pots", status_code=303)
