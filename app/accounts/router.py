from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.accounts import service
from app.db import Db
from app.security import CurrentUser
from app.templating import templates

router = APIRouter(prefix="/accounts")


@router.get("", response_class=HTMLResponse)
def accounts_page(request: Request, conn: Db, user: CurrentUser) -> Response:
    return templates.TemplateResponse(
        request, "accounts.html", {"user": user, "accounts": service.list_accounts(conn, user.id)}
    )


@router.post("")
def create_account(request: Request, conn: Db, user: CurrentUser, name: Annotated[str, Form()]) -> Response:
    try:
        service.create_account(conn, user.id, name)
    except service.AccountExistsError:
        error = f"Ya tienes una cuenta llamada «{name}»."
    except ValueError as exc:
        error = str(exc)
    else:
        return RedirectResponse("/accounts", status_code=303)
    return templates.TemplateResponse(
        request,
        "accounts.html",
        {"user": user, "accounts": service.list_accounts(conn, user.id), "error": error},
        status_code=400,
    )


@router.post("/{account_id}/delete")
def delete_account(conn: Db, user: CurrentUser, account_id: int) -> Response:
    if not service.delete_account(conn, user.id, account_id):
        raise HTTPException(status_code=404)
    return RedirectResponse("/accounts", status_code=303)
