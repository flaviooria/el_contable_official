from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from app.admin import service
from app.db import Db
from app.security import AdminUser, User
from app.settings import env_admin_email
from app.templating import templates

router = APIRouter(prefix="/admin")


ENV_ADMIN_ERROR = "Este administrador se gestiona con variables de entorno (CONTABLE_ADMIN_*)."


def _render(request: Request, conn: Db, user: User, status_code: int = 200, **context: object) -> Response:
    return templates.TemplateResponse(
        request,
        "admin_users.html",
        {"user": user, "users": service.list_users(conn), "env_admin_email": env_admin_email(), **context},
        status_code=status_code,
        headers={"Cache-Control": "no-store"},  # may show a one-time link
    )


def _render_link(request: Request, conn: Db, user: User, link: service.AccessLink) -> Response:
    # Once emailed, the link is not shown: it only travels to its owner.
    shown_url = None if link.email_status is service.EmailStatus.SENT else link.url
    return _render(
        request, conn, user, link_email=link.email, link_url=shown_url, email_status=link.email_status.value
    )


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, conn: Db, user: AdminUser) -> Response:
    return _render(request, conn, user)


@router.post("/users")
def create_user(
    request: Request,
    conn: Db,
    user: AdminUser,
    email: Annotated[str, Form()],
    is_admin: Annotated[bool, Form()] = False,
) -> Response:
    try:
        user_id = service.create_user(conn, email, is_admin)
    except service.UserExistsError:
        return _render(request, conn, user, 400, error=f"Ya existe un usuario con el email {email}.")
    link = service.issue_access_link(conn, user_id)
    if link is None:  # cannot happen: created above in this same transaction
        raise HTTPException(status_code=500)
    return _render_link(request, conn, user, link)


@router.post("/users/{user_id}/send-link")
def send_link(request: Request, conn: Db, user: AdminUser, user_id: int) -> Response:
    if service.is_env_admin(conn, user_id):
        return _render(request, conn, user, 400, error=ENV_ADMIN_ERROR)
    link = service.issue_access_link(conn, user_id)
    if link is None:
        raise HTTPException(status_code=404)
    return _render_link(request, conn, user, link)


@router.post("/users/{user_id}/active")
def set_active(
    request: Request, conn: Db, user: AdminUser, user_id: int, is_active: Annotated[bool, Form()]
) -> Response:
    if user_id == user.id:
        return _render(request, conn, user, 400, error="No puedes desactivar tu propio usuario.")
    if service.is_env_admin(conn, user_id):
        return _render(request, conn, user, 400, error=ENV_ADMIN_ERROR)
    if not service.set_active(conn, user_id, is_active):
        raise HTTPException(status_code=404)
    return _render(request, conn, user)


@router.post("/users/{user_id}/delete")
def delete_user(request: Request, conn: Db, user: AdminUser, user_id: int) -> Response:
    if user_id == user.id:
        return _render(request, conn, user, 400, error="No puedes eliminar tu propio usuario.")
    if service.is_env_admin(conn, user_id):
        return _render(request, conn, user, 400, error=ENV_ADMIN_ERROR)
    if not service.delete_user(conn, user_id):
        raise HTTPException(status_code=404)
    return _render(request, conn, user)
