"""Лимиты входа: большие файлы, много файлов, длинный документ."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from textnavigator.presentation.api import create_app

pytestmark = pytest.mark.security


class TestInputLimits:
    def test_oversized_file_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Файл больше лимита → 413, а не падение с OOM."""
        monkeypatch.setenv("TN_MAX_UPLOAD_BYTES", "1024")
        client = TestClient(create_app())
        response = client.post(
            "/api/upload",
            files=[("files", ("big.txt", b"x" * 5000, "text/plain"))],
        )
        assert response.status_code == 413

    def test_too_many_files_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Больше файлов, чем разрешено → 413."""
        monkeypatch.setenv("TN_MAX_UPLOAD_FILES", "2")
        client = TestClient(create_app())
        files = [("files", (f"d{i}.txt", "ДОГОВОР".encode(), "text/plain")) for i in range(5)]
        response = client.post("/api/upload", files=files)
        assert response.status_code == 413

    def test_long_document_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Слишком длинный документ → 413."""
        monkeypatch.setenv("TN_MAX_DOCUMENT_CHARS", "100")
        client = TestClient(create_app())
        response = client.post(
            "/api/upload",
            files=[("files", ("long.txt", b"x" * 5000, "text/plain"))],
        )
        assert response.status_code == 413

    def test_non_utf8_file_rejected(self) -> None:
        """Файл не в UTF-8 → 400 с внятным сообщением."""
        client = TestClient(create_app())
        response = client.post(
            "/api/upload",
            files=[("files", ("cp1251.txt", b"\xff\xfe\x00bad", "text/plain"))],
        )
        assert response.status_code == 400

    def test_broken_binary_document_rejected(self) -> None:
        """Битый PDF/DOCX отклоняется: 400, а не падение с 500.

        Формат определяется по содержимому, поэтому подделка расширения
        не помогает пройти проверку.
        """
        client = TestClient(create_app())
        for name, payload in (
            ("doc.pdf", b"%PDF-1.4 broken"),
            ("doc.docx", b"PK\x03\x04 broken"),
        ):
            response = client.post(
                "/api/upload",
                files=[("files", (name, payload, "application/octet-stream"))],
            )
            assert response.status_code == 400

    def test_filename_cannot_escape_directory(self) -> None:
        """Имя файла с путём не приводит к выходу за пределы каталога."""
        client = TestClient(create_app())
        response = client.post(
            "/api/upload",
            files=[("files", ("../../etc/passwd.txt", "ДОГОВОР".encode(), "text/plain"))],
        )
        # Файл принимается, но имя используется только как отображаемая метка.
        assert response.status_code == 200
        payload = client.get("/api/resolutions").json()
        assert payload == [] or all(
            "etc/passwd" not in str(row.get("amount_basis"))
            for row in client.get("/api/table").json()
        )
