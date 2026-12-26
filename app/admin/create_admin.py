"""LOCAL ONLY. First admin, or recovery link: uv run python -m app.admin.create_admin <email>

In production the admin comes from CONTABLE_ADMIN_EMAIL / CONTABLE_ADMIN_PASSWORD, and this
script must not even be shipped in the image (an env check alone cannot stop someone with a shell).
"""

import sys
from contextlib import closing

from app.admin.service import UserExistsError, create_user, issue_access_link
from app.auth.service import PASSWORD_LINK_TTL_SECONDS, normalize_email
from app.db import connect, init_schema
from app.env import is_development


def main() -> None:
    if not is_development():
        sys.exit(
            "create_admin solo funciona en local (CONTABLE_ENV=development).\n"
            "En producción el administrador se define con CONTABLE_ADMIN_EMAIL y CONTABLE_ADMIN_PASSWORD."
        )
    if len(sys.argv) != 2:
        sys.exit("Uso: python -m app.admin.create_admin <email>")
    email = normalize_email(sys.argv[1])
    with closing(connect()) as conn, conn:
        init_schema(conn)
        try:
            user_id = create_user(conn, email, is_admin=True)
            print(f"Admin {email} creado.")
        except UserExistsError:
            user_id = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"]
            print(f"{email} ya existe: se genera un enlace para elegir una contraseña nueva.")
        link = issue_access_link(conn, user_id)
    if link:
        print(f"Abre en los próximos {PASSWORD_LINK_TTL_SECONDS // 60} minutos (un solo uso):\n{link.url}")


if __name__ == "__main__":
    main()
