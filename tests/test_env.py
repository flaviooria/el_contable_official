from pathlib import Path

import pytest

from app.env import read_secret
from app.mailer import smtp_settings
from app.security import secret_key
from app.settings import env_admin


def _secret_file(tmp_path: Path, content: str) -> str:
    path = tmp_path / "secret.txt"
    path.write_text(content, encoding="utf-8")
    return str(path)


def test_read_secret_from_file_strips_trailing_newline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOME_SECRET_FILE", _secret_file(tmp_path, " s3cr3t with spaces \n"))
    assert read_secret("SOME_SECRET") == " s3cr3t with spaces "  # only the newline goes


def test_read_secret_from_variable_or_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert read_secret("SOME_SECRET", "fallback") == "fallback"
    monkeypatch.setenv("SOME_SECRET", "plain")
    assert read_secret("SOME_SECRET") == "plain"


def test_read_secret_rejects_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_SECRET", "plain")
    monkeypatch.setenv("SOME_SECRET_FILE", _secret_file(tmp_path, "file"))
    with pytest.raises(RuntimeError, match="not both"):
        read_secret("SOME_SECRET")


def test_read_secret_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_SECRET_FILE", str(tmp_path / "nope.txt"))
    with pytest.raises(RuntimeError, match="SOME_SECRET_FILE"):
        read_secret("SOME_SECRET")


def test_app_secrets_can_come_from_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = "k" * 48
    (tmp_path / "key").write_text(key + "\n")
    (tmp_path / "admin").write_text("admin-password-from-file\n")
    (tmp_path / "smtp").write_text("smtp-password-from-file")
    monkeypatch.delenv("CONTABLE_SECRET_KEY", raising=False)  # set by conftest for the whole suite
    monkeypatch.setenv("CONTABLE_SECRET_KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setenv("CONTABLE_ADMIN_EMAIL", "boss@example.com")
    monkeypatch.setenv("CONTABLE_ADMIN_PASSWORD_FILE", str(tmp_path / "admin"))
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PASSWORD_FILE", str(tmp_path / "smtp"))

    assert secret_key() == key
    admin = env_admin()
    assert admin is not None and admin.password == "admin-password-from-file"
    settings = smtp_settings()
    assert settings is not None and settings.password == "smtp-password-from-file"
