"""Creates the Docker secrets for compose.yml / compose.prod.yml. Standard library only (runs on the VPS).

Usage: python3 scripts/generate_secrets.py [--dir secrets] [--force]

Permissions: the folder is 0700 (only you can enter it on the host) and the files 0444, so the
container user (uid 10001) can read them through the bind mount without sudo/chown.
"""

import argparse
import getpass
import secrets
import sys
from pathlib import Path

MIN_ADMIN_PASSWORD = 12
FILES = ("contable_secret_key.txt", "contable_admin_password.txt", "smtp_password.txt")


def ask_admin_password() -> tuple[str, bool]:
    """(password, generated). Empty input generates a random one."""
    while True:
        password = getpass.getpass(f"Contraseña del admin (mín. {MIN_ADMIN_PASSWORD}; vacía = generar): ")
        if not password:
            return secrets.token_urlsafe(18), True
        if len(password) < MIN_ADMIN_PASSWORD:
            print(f"Demasiado corta: mínimo {MIN_ADMIN_PASSWORD} caracteres.")
        elif password != getpass.getpass("Repítela: "):
            print("No coinciden.")
        else:
            return password, False


def write_secret(path: Path, value: str) -> None:
    path.unlink(missing_ok=True)  # a 0444 file cannot be opened for writing
    path.write_text(value, encoding="utf-8")
    path.chmod(0o444)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=Path("secrets"))
    parser.add_argument("--force", action="store_true", help="overwrite existing secrets")
    args = parser.parse_args(argv)

    folder: Path = args.dir
    existing = [name for name in FILES if (folder / name).exists()]
    if existing and not args.force:
        print(
            f"Ya existen {', '.join(existing)} en {folder}/. Usa --force para regenerarlos.", file=sys.stderr
        )
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)

    print(f"Generando secretos en {folder}/. Responde a las preguntas (lo que escribas no se muestra).")
    admin_password, generated = ask_admin_password()
    smtp_password = getpass.getpass("Contraseña SMTP (vacía si no hay o es Mailpit): ")

    write_secret(folder / "contable_secret_key.txt", secrets.token_urlsafe(48))
    write_secret(folder / "contable_admin_password.txt", admin_password)
    write_secret(folder / "smtp_password.txt", smtp_password)

    print(f"Secretos creados en {folder}/ (carpeta 0700, ficheros 0444).")
    if generated:
        # Shown once, on the terminal only: it is not stored anywhere else.
        print(f"Contraseña del admin generada (guárdala ahora): {admin_password}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
