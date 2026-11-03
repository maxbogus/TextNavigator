"""Тесты HTTP-слоя: пользовательский сценарий закупщика.

Сценарий проверки: загрузить несколько TXT → получить таблицу по трём
договорам → перейти к абзацу-основанию → получить ответы на вопросы.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from textnavigator.presentation.api import create_app

DOCS = Path(__file__).resolve().parents[1] / "docs"
DOC_NAMES = [
    "01_contract.txt",
    "02_amendment_signed.txt",
    "03_contract.txt",
    "04_contract.txt",
    "05_supplier_email.txt",
    "06_amendment_draft.txt",
]

pytestmark = pytest.mark.integration


@pytest.fixture
def client() -> TestClient:
    """Клиент тестового приложения.

    Returns:
        Тестовый HTTP-клиент.
    """
    return TestClient(create_app())


def _files() -> list[tuple[str, tuple[str, bytes, str]]]:
    """Собрать загружаемые файлы из учебного комплекта.

    Returns:
        Список кортежей для загрузки в формате httpx.
    """
    return [
        (
            "files",
            (name, (DOCS / name).read_bytes(), "text/plain"),
        )
        for name in DOC_NAMES
    ]


class TestUpload:
    def test_upload_returns_three_contracts(self, client: TestClient) -> None:
        response = client.post("/api/upload", files=_files())
        assert response.status_code == 200
        payload = response.json()
        assert payload["documents"] == 6
        assert payload["contracts"] == 3

    def test_table_has_correct_values(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        by_contract = {row["contract_no"]: row for row in rows}

        assert by_contract["STN-101"]["amount"] == "1 380 000 ₽"
        assert by_contract["STN-101"]["deadline"] == "30.04.2026"
        assert by_contract["STN-102"]["amount"] == "840 000 ₽"
        assert by_contract["STN-102"]["deadline"] == "20.03.2026"
        assert by_contract["STN-103"]["amount"] == "нет данных"
        assert by_contract["STN-103"]["deadline"] == "30.04.2026"

    def test_table_shows_basis_file(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        rows = {row["contract_no"]: row for row in client.get("/api/table").json()}
        assert rows["STN-101"]["amount_basis"] == "02_amendment_signed.txt"
        assert rows["STN-102"]["amount_basis"] == "03_contract.txt"

    def test_upload_with_custom_check_date(self, client: TestClient) -> None:
        """Смена даты проверки меняет действующие условия."""
        response = client.post(
            "/api/upload",
            files=_files(),
            data={"check_date": "15.02.2026"},
        )
        assert response.status_code == 200
        rows = {row["contract_no"]: row for row in client.get("/api/table").json()}
        assert rows["STN-101"]["amount"] == "1 200 000 ₽"

    def test_broken_pdf_rejected(self, client: TestClient) -> None:
        """Битый PDF — 400 с внятным сообщением, а не 500."""
        response = client.post(
            "/api/upload",
            files=[("files", ("doc.pdf", b"%PDF-1.4 broken", "application/pdf"))],
        )
        assert response.status_code == 400
        assert "PDF" in response.json()["detail"]

    def test_oversized_file_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Файл больше лимита отклоняется с 413, а не падает с OOM."""
        monkeypatch.setenv("TN_MAX_UPLOAD_BYTES", "100")
        limited = TestClient(create_app())
        response = limited.post(
            "/api/upload",
            files=[("files", ("big.txt", b"x" * 5000, "text/plain"))],
        )
        assert response.status_code == 413

    def test_too_many_files_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Больше файлов, чем разрешено, отклоняется с 413."""
        monkeypatch.setenv("TN_MAX_UPLOAD_FILES", "2")
        limited = TestClient(create_app())
        response = limited.post("/api/upload", files=_files())
        assert response.status_code == 413


class TestUploadPdfAndDocx:
    """Загрузка PDF и DOCX: те же значения, что из TXT."""

    def test_pdf_upload_produces_same_row(self, client: TestClient) -> None:
        """PDF-контракт попадает в таблицу как обычный договор."""
        response = client.post(
            "/api/upload",
            files=[
                (
                    "files",
                    (
                        "sample_contract.pdf",
                        (DOCS / "fixtures" / "sample_contract.pdf").read_bytes(),
                        "application/pdf",
                    ),
                )
            ],
        )
        assert response.status_code == 200
        rows = client.get("/api/table").json()
        assert len(rows) == 1
        row = rows[0]
        assert row["contract_no"] == "STN-102"
        assert row["amount"] == "840 000 ₽"
        assert row["deadline"] == "20.03.2026"
        assert row["penalty"] == "0,05%"

    def test_docx_upload_produces_same_row(self, client: TestClient) -> None:
        """DOCX-контракт попадает в таблицу как обычный договор."""
        response = client.post(
            "/api/upload",
            files=[
                (
                    "files",
                    (
                        "sample_contract.docx",
                        (DOCS / "fixtures" / "sample_contract.docx").read_bytes(),
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ),
                )
            ],
        )
        assert response.status_code == 200
        rows = client.get("/api/table").json()
        assert rows[0]["amount"] == "840 000 ₽"

    def test_pdf_evidence_anchor_opens_document(self, client: TestClient) -> None:
        """Переход к абзацу работает и для PDF."""
        client.post(
            "/api/upload",
            files=[
                (
                    "files",
                    (
                        "sample_contract.pdf",
                        (DOCS / "fixtures" / "sample_contract.pdf").read_bytes(),
                        "application/pdf",
                    ),
                )
            ],
        )
        rows = client.get("/api/table").json()
        anchor = rows[0]["amount_anchor"]
        page = client.get(anchor)
        assert page.status_code == 200
        assert "840 000" in page.text

    def test_pdf_appears_in_document_registry(self, client: TestClient) -> None:
        """PDF виден в реестре загруженных документов."""
        client.post(
            "/api/upload",
            files=[
                (
                    "files",
                    (
                        "sample_contract.pdf",
                        (DOCS / "fixtures" / "sample_contract.pdf").read_bytes(),
                        "application/pdf",
                    ),
                )
            ],
        )
        reports = client.get("/api/documents").json()
        assert any(item["filename"] == "sample_contract.pdf" for item in reports)

    def test_mixed_txt_and_pdf_upload(self, client: TestClient) -> None:
        """TXT и PDF в одной загрузке обрабатываются вместе."""
        response = client.post(
            "/api/upload",
            files=[
                (
                    "files",
                    ("01_contract.txt", (DOCS / "01_contract.txt").read_bytes(), "text/plain"),
                ),
                (
                    "files",
                    (
                        "sample_contract.pdf",
                        (DOCS / "fixtures" / "sample_contract.pdf").read_bytes(),
                        "application/pdf",
                    ),
                ),
            ],
        )
        assert response.status_code == 200
        rows = client.get("/api/table").json()
        assert {row["contract_no"] for row in rows} == {"STN-101", "STN-102"}


class TestPenaltyRate:
    """Ставка неустойки видна в таблице вместе с цитатой."""

    def test_table_shows_penalty_rate(self, client: TestClient) -> None:
        """У каждого договора с неустойкой показан размер ставки."""
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        by_contract = {row["contract_no"]: row for row in rows}
        assert by_contract["STN-101"]["penalty"] == "0,1%"
        assert by_contract["STN-102"]["penalty"] == "0,05%"

    def test_penalty_has_basis_and_anchor(self, client: TestClient) -> None:
        """У ставки есть основание и ссылка для перехода к абзацу."""
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        row = next(r for r in rows if r["contract_no"] == "STN-101")
        assert row["penalty_basis"] == "01_contract.txt"
        assert row["penalty_anchor"].startswith("/document/")
        assert "неустойка" in row["penalty_quote"].lower()

    def test_missing_penalty_is_not_data(self, client: TestClient) -> None:
        """Там, где ставка не установлена, — «нет данных» с причиной."""
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        row = next(r for r in rows if r["contract_no"] == "STN-103")
        assert row["penalty"] == "нет данных"
        assert row["penalty_status"] == "missing"
        assert row["penalty_reason"] is not None

    def test_rejected_limit_is_visible(self, client: TestClient) -> None:
        """Потолок «не более 10%» виден как отклонённый кандидат."""
        client.post("/api/upload", files=_files())
        rows = client.get("/api/table").json()
        row = next(r for r in rows if r["contract_no"] == "STN-101")
        rejected = {item["value"] for item in row["rejected"]}
        assert any("10%" in value for value in rejected)

    def test_penalty_in_resolutions_with_evidence(self, client: TestClient) -> None:
        """В полных итогах ставка идёт с цитатой и номером пункта."""
        client.post("/api/upload", files=_files())
        payload = client.get("/api/resolutions").json()
        resolution = next(r for r in payload if r["contract_no"] == "STN-101")
        penalty = next(f for f in resolution["fields"] if f["field"] == "penalty_rate")
        assert penalty["value"] == "0.1"
        assert penalty["status"] == "accepted"
        assert penalty["evidence"] is not None
        assert penalty["evidence"]["clause_no"] == "4.1"


class TestEvidenceNavigation:
    def test_resolution_contains_anchor(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        assert amount["evidence"]["anchor"].startswith("/document/")
        assert amount["evidence"]["paragraph_index"] >= 0

    def test_anchor_opens_document_with_highlight(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        anchor = amount["evidence"]["anchor"]
        response = client.get(anchor)
        assert response.status_code == 200
        assert "clause target" in response.text
        assert amount["evidence"]["filename"] in response.text

    def test_anchor_page_contains_quote(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        response = client.get(amount["evidence"]["anchor"])
        assert amount["evidence"]["quote"][:40] in response.text.replace("&quot;", '"')

    def test_unknown_document_returns_404(self, client: TestClient) -> None:
        assert client.get("/document/nonexistent/paragraph/0").status_code == 404


class TestQuestions:
    def test_four_questions_answered(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        payload = client.get("/api/questions").json()
        assert len(payload) == 4

    def test_answer_contains_basis(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        payload = client.get("/api/questions").json()
        assert "02_amendment_signed.txt" in payload["deadline_stn101"]["text"]

    def test_free_text_query(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/api/query", params={"q": "Какова сумма договора STN-102?"})
        assert response.status_code == 200
        assert "840 000" in response.json()["text"]

    def test_unrecognised_query_returns_404(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/api/query", params={"q": "какая погода"})
        assert response.status_code == 404


class TestPages:
    def test_index_renders(self, client: TestClient) -> None:
        response = client.get("/")
        assert response.status_code == 200
        assert "Условия договоров поставки" in response.text

    def test_index_shows_table_after_upload(self, client: TestClient) -> None:
        client.post("/api/upload", files=_files())
        response = client.get("/")
        assert "STN-101" in response.text
        assert "1 380 000" in response.text

    def test_health_reports_state(self, client: TestClient) -> None:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
