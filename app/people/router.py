from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.db import Db
from app.people import service
from app.security import CurrentUser, User
from app.templating import templates
from app.transactions.parsing import parse_amount_cents

router = APIRouter(prefix="/people")

SEND_MESSAGES = {
    service.SendStatus.SENT: "Extracto enviado.",
    service.SendStatus.NO_EMAIL: "Añade su correo para poder enviarle el extracto.",
    service.SendStatus.NOT_CONFIGURED: (
        "El envío de correos no está configurado (SMTP_*). Copia el extracto y mándalo tú."
    ),
    service.SendStatus.FAILED: "No se pudo enviar el correo. Inténtalo más tarde o copia el extracto.",
}


def _positive_cents(amount: str) -> int:
    cents = parse_amount_cents(amount)
    if cents is None or cents <= 0:
        raise ValueError("Escribe un importe positivo, p. ej. 30 o 12,50.")
    return cents


def _list(request: Request, conn: Db, user: User, status_code: int = 200, **context: object) -> Response:
    return templates.TemplateResponse(
        request,
        "people.html",
        {"user": user, "people": service.list_people(conn, user.id), **context},
        status_code=status_code,
    )


def _detail(
    request: Request, conn: Db, user: User, person_id: int, status_code: int = 200, **context: object
) -> Response:
    person = service.get_person(conn, user.id, person_id)
    if person is None:
        raise HTTPException(status_code=404)
    entries = service.history(conn, user.id, person_id)
    return templates.TemplateResponse(
        request,
        "person.html",
        {
            "user": user,
            "person": person,
            "entries": entries,
            "statement": service.statement(person, entries, user.email),
            "today": date.today().isoformat(),
            **context,
        },
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def people_page(request: Request, conn: Db, user: CurrentUser) -> Response:
    return _list(request, conn, user)


@router.post("")
def create_person(
    request: Request,
    conn: Db,
    user: CurrentUser,
    name: Annotated[str, Form()],
    email: Annotated[str, Form()] = "",
) -> Response:
    try:
        person_id = service.create_person(conn, user.id, name, email)
    except ValueError as error:
        return _list(request, conn, user, 400, error=str(error))
    return RedirectResponse(f"/people/{person_id}", status_code=303)


@router.get("/{person_id}", response_class=HTMLResponse)
def person_page(request: Request, conn: Db, user: CurrentUser, person_id: int, sent: str = "") -> Response:
    message = SEND_MESSAGES.get(service.SendStatus(sent)) if sent in service.SendStatus else None
    return _detail(request, conn, user, person_id, message=message, sent=sent)


@router.post("/{person_id}/email")
def set_email(
    request: Request, conn: Db, user: CurrentUser, person_id: int, email: Annotated[str, Form()] = ""
) -> Response:
    try:
        updated = service.set_email(conn, user.id, person_id, email)
    except ValueError as error:
        return _detail(request, conn, user, person_id, 400, error=str(error))
    if not updated:
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/people/{person_id}", status_code=303)


@router.post("/{person_id}/entries")
def add_entry(
    request: Request,
    conn: Db,
    user: CurrentUser,
    person_id: int,
    direction: Annotated[Literal["owes_me", "i_owe"], Form()],
    amount: Annotated[str, Form()],
    note: Annotated[str, Form()] = "",
    entry_date: Annotated[str, Form()] = "",
) -> Response:
    try:
        cents = _positive_cents(amount)
        when = date.fromisoformat(entry_date) if entry_date else None
        added = service.add_manual_entry(
            conn, user.id, person_id, cents if direction == "owes_me" else -cents, note, when
        )
    except ValueError as error:  # also a malformed date
        return _detail(request, conn, user, person_id, 400, error=str(error))
    if not added:
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/people/{person_id}", status_code=303)


@router.post("/{person_id}/entries/{entry_id}/delete")
def delete_entry(conn: Db, user: CurrentUser, person_id: int, entry_id: int) -> Response:
    if not service.delete_entry(conn, user.id, person_id, entry_id):
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/people/{person_id}", status_code=303)


@router.post("/{person_id}/send")
def send_statement(conn: Db, user: CurrentUser, person_id: int) -> Response:
    status = service.send_statement(conn, user.id, user.email, person_id)
    if status is None:
        raise HTTPException(status_code=404)
    return RedirectResponse(f"/people/{person_id}?sent={status}", status_code=303)


@router.post("/{person_id}/delete")
def delete_person(conn: Db, user: CurrentUser, person_id: int) -> Response:
    if not service.delete_person(conn, user.id, person_id):
        raise HTTPException(status_code=404)
    return RedirectResponse("/people", status_code=303)
