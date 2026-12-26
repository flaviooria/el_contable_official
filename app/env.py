"""Environment access without app dependencies (imported by security, settings, mailer...)."""

import os
from pathlib import Path


def is_development() -> bool:
    """Unset means production: dangerous local-only tools stay off unless explicitly enabled."""
    return os.environ.get("CONTABLE_ENV", "production").strip().lower() == "development"


def read_secret(name: str, default: str = "") -> str:
    """Value of NAME, or the content of the file in NAME_FILE (Docker secrets: /run/secrets/...)."""
    file_variable = f"{name}_FILE"
    path = os.environ.get(file_variable, "").strip()
    if not path:
        return os.environ.get(name, default)
    if os.environ.get(name):
        raise RuntimeError(f"Define {name} or {file_variable}, not both")
    try:
        # Files written with echo end in a newline that is not part of the secret.
        return Path(path).read_text(encoding="utf-8").rstrip("\r\n")
    except OSError as error:
        raise RuntimeError(f"{file_variable} points to an unreadable file: {path}") from error
