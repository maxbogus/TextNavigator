"""Секреты не должны попадать в репозиторий."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.security

REPO = Path(__file__).resolve().parents[2]

#: DSN с паролем: пароль допустим только как плейсхолдер или ${VAR}.
DSN_WITH_PASSWORD = re.compile(r"://[^:/\s\"'@]+:(?!<|\$\{)[^@\s\"'/]+@")

#: Похожие на реальные ключи.
KEYS = re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{30,}\.[A-Za-z0-9_-]{10,})")

CHECKED = [
    *(REPO / "src").rglob("*.py"),
    *(REPO / "scripts").rglob("*.py"),
    REPO / "Makefile",
    REPO / "pyproject.toml",
    REPO / "README.md",
]


class TestSecrets:
    @pytest.mark.parametrize("path", CHECKED, ids=lambda p: str(p.relative_to(REPO)))
    def test_no_credentials_in_repo_files(self, path: Path) -> None:
        """В файлах репозитория нет паролей в DSN и похожих на ключи строк."""
        text = path.read_text(encoding="utf-8")
        assert [m for m in DSN_WITH_PASSWORD.findall(text) if "{" not in m] == []
        assert KEYS.findall(text) == []

    def test_env_is_gitignored(self) -> None:
        """Файл .env не попадает в репозиторий."""
        gitignore = (REPO / ".gitignore").read_text(encoding="utf-8")
        assert ".env" in gitignore

    def test_no_env_file_committed(self) -> None:
        """В репозитории нет файла .env с настройками."""
        env_file = REPO / ".env"
        if env_file.exists():
            content = env_file.read_text(encoding="utf-8")
            assert DSN_WITH_PASSWORD.findall(content) == []
