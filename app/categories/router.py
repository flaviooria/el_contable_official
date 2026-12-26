from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.categories import service
from app.db import Db
from app.security import CurrentUser, User
from app.templating import templates

router = APIRouter(prefix="/categories")


def _render(request: Request, conn: Db, user: User, status_code: int = 200, **context: object) -> Response:
    return templates.TemplateResponse(
        request,
        "categories.html",
        {
            "user": user,
            "categories": service.category_usage(conn, user.id),
            "protected": service.PROTECTED_CATEGORIES,
            **context,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def categories_page(
    request: Request, conn: Db, user: CurrentUser, created: str = "", deleted: str = "", moved: int = 0
) -> Response:
    return _render(request, conn, user, created=created, deleted=deleted, moved=moved)


@router.post("")
def create_category(request: Request, conn: Db, user: CurrentUser, name: Annotated[str, Form()]) -> Response:
    try:
        created = service.add_category(conn, user.id, name)
    except ValueError as error:
        return _render(request, conn, user, 400, error=str(error))
    return RedirectResponse(f"/categories?created={quote(created)}", status_code=303)


@router.post("/delete")
def delete_category(conn: Db, user: CurrentUser, name: Annotated[str, Form()]) -> Response:
    try:
        moved = service.delete_category(conn, user.id, name)
    except service.ProtectedCategoryError as error:
        raise HTTPException(status_code=400, detail=f"«{error}» no se puede borrar.") from error
    if moved is None:
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/categories?deleted={quote(name)}&moved={moved}", status_code=303)
