from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.accounts.router import router as accounts_router
from app.admin.router import router as admin_router
from app.admin.service import sync_env_admin
from app.auth.router import router as auth_router
from app.categories.router import router as categories_router
from app.db import connect, init_schema
from app.log_redaction import configure_logging
from app.people.router import router as people_router
from app.pots.router import router as pots_router
from app.reports.router import router as reports_router
from app.security import LoginRequiredError, secret_key
from app.templating import APP_DIR
from app.transactions.router import router as transactions_router

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    secret_key()  # fail fast if the JWT secret is missing or weak
    configure_logging()  # here, not at import: uvicorn has configured its loggers by now
    with closing(connect()) as conn, conn:
        init_schema(conn)
        sync_env_admin(conn)  # CONTABLE_ADMIN_EMAIL / CONTABLE_ADMIN_PASSWORD, if defined
    yield


# No public API: disable the interactive docs.
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
for router in (
    auth_router,
    admin_router,
    accounts_router,
    categories_router,
    transactions_router,
    pots_router,
    people_router,
    reports_router,
):
    app.include_router(router)


@app.exception_handler(LoginRequiredError)
def redirect_to_login(_: Request, __: Exception) -> Response:
    return RedirectResponse("/login", status_code=303)


@app.middleware("http")
async def add_security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response
