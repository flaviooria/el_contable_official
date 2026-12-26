import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from scripts import generate_secrets


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> None:
    replies: Iterator[str] = iter(answers)
    monkeypatch.setattr(generate_secrets.getpass, "getpass", lambda _prompt="": next(replies))


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_creates_the_three_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "secrets"
    # too short -> retry; mismatch -> retry; then OK; then SMTP password
    _answers(
        monkeypatch, "short", "long-enough-pass", "other", "long-enough-pass", "long-enough-pass", "smtp-pw"
    )
    assert generate_secrets.main(["--dir", str(folder)]) == 0

    assert (folder / "contable_admin_password.txt").read_text() == "long-enough-pass"
    assert (folder / "smtp_password.txt").read_text() == "smtp-pw"
    assert len((folder / "contable_secret_key.txt").read_text()) >= 32
    assert _mode(folder) == 0o700
    assert all(_mode(folder / name) == 0o444 for name in generate_secrets.FILES)


def test_empty_admin_password_is_generated_and_shown_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _answers(monkeypatch, "", "")
    assert generate_secrets.main(["--dir", str(tmp_path)]) == 0
    generated = (tmp_path / "contable_admin_password.txt").read_text()
    assert len(generated) >= 12
    assert generated in capsys.readouterr().out
    assert (tmp_path / "smtp_password.txt").read_text() == ""  # empty is valid (no SMTP auth)


def test_never_overwrites_without_force(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _answers(monkeypatch, "", "", "", "")
    assert generate_secrets.main(["--dir", str(tmp_path)]) == 0
    first_key = (tmp_path / "contable_secret_key.txt").read_text()
    assert generate_secrets.main(["--dir", str(tmp_path)]) == 1
    assert (tmp_path / "contable_secret_key.txt").read_text() == first_key
    assert generate_secrets.main(["--dir", str(tmp_path), "--force"]) == 0  # 0444 files are replaced
    assert (tmp_path / "contable_secret_key.txt").read_text() != first_key
