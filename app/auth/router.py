from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth import service
from app.db import Db
from app.security import COOKIE_NAME, CurrentUser, User, login_response
from app.settings import env_admin_email
from app.templating import templates

router = APIRouter()

# The token lives in the URL: never cache those pages (shared computers, proxies).
NO_STORE = {"Cache-Control": "no-store"}


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request) -> Response:
    return templates.TemplateResponse(request, "login.html", {"user": None})


@router.post("/login")
def login(
    request: Request, conn: Db, email: Annotated[str, Form()], password: Annotated[str, Form()]
) -> Response:
    user_id = service.authenticate(conn, email, password)
    if user_id is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"user": None, "error": "Email o contraseña incorrectos.", "email": email},
            status_code=401,
        )
    return login_response(user_id)


@router.post("/logout")
def logout() -> Response:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, httponly=True, secure=True, samesite="strict")
    return response


@router.get("/set-password/{token}", response_class=HTMLResponse)
def set_password_form(request: Request, conn: Db, token: str) -> Response:
    # GET never spends the link: mail scanners and link previews open it before the user does.
    found = service.find_password_token(conn, token)
    return templates.TemplateResponse(
        request,
        "set_password.html",
        {"user": None, "token": token, "found": found},
        status_code=200 if found else 410,
        headers=NO_STORE,
    )


@router.post("/set-password/{token}")
def set_password(
    request: Request,
    conn: Db,
    token: str,
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
) -> Response:
    user_id, error = service.redeem_password_token(conn, token, new_password, confirm_password)
    if user_id is None:
        return templates.TemplateResponse(
            request,
            "set_password.html",
            {"user": None, "token": token, "found": service.find_password_token(conn, token), "error": error},
            status_code=400,
            headers=NO_STORE,
        )
    return login_response(user_id)


def _is_env_admin(user: User) -> bool:
    return user.email == env_admin_email()


@router.get("/change-password", response_class=HTMLResponse)
def change_password_form(request: Request, user: CurrentUser) -> Response:
    return templates.TemplateResponse(
        request, "change_password.html", {"user": user, "managed_by_env": _is_env_admin(user)}
    )


@router.post("/change-password")
def change_password(
    request: Request,
    conn: Db,
    user: CurrentUser,
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
) -> Response:
    if _is_env_admin(user):  # it would be overwritten from the environment on the next restart
        return templates.TemplateResponse(
            request, "change_password.html", {"user": user, "managed_by_env": True}, status_code=400
        )
    error = service.change_password(conn, user.id, current_password, new_password, confirm_password)
    if error:
        return templates.TemplateResponse(
            request, "change_password.html", {"user": user, "error": error}, status_code=400
        )
    # Other sessions were voided by the change; this one gets a fresh cookie to stay logged in.
    return login_response(user.id)
