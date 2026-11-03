"""Сценарий закупщика в браузере: форма, вёрстка, примеры из README.

Тесты ловят то, чего не видно в API-тестах: браузер после отправки формы
должен увидеть таблицу, а не JSON; цитаты в таблице не должны налезать
друг на друга; примеры из README должны работать.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from textnavigator.presentation.api import create_app

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"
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
    return TestClient(create_app(), follow_redirects=True)


def _files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, (DOCS / name).read_bytes(), "text/plain")) for name in DOC_NAMES]


#: Комплект без базовых договоров: только ДС, письмо и проект ДС.
PARTIAL_NAMES = [
    "02_amendment_signed.txt",
    "05_supplier_email.txt",
    "06_amendment_draft.txt",
]


def _partial_files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, (DOCS / name).read_bytes(), "text/plain")) for name in PARTIAL_NAMES]


class TestBrowserForm:
    def test_form_post_returns_html_table(self, client: TestClient) -> None:
        """Отправка формы браузером приводит к странице с таблицей.

        Раньше форма шла в ``/api/upload`` и браузер оставался на JSON —
        пользовательский сценарий README §2 не работал через кнопку.
        """
        response = client.post("/upload", files=_files())
        assert response.status_code == 200
        assert "text/html" in response.headers["content-type"]
        assert "Действующие условия" in response.text
        assert "1 380 000" in response.text

    def test_form_post_without_files_returns_page(self, client: TestClient) -> None:
        """Пустая отправка не даёт 500."""
        response = client.post("/upload", files=[])
        assert response.status_code == 200

    def test_form_keeps_check_date(self, client: TestClient) -> None:
        """Дата проверки из формы применяется к загруженным документам."""
        response = client.post(
            "/upload",
            files=_files(),
            data={"check_date": "15.02.2026"},
        )
        assert "1 200 000" in response.text


class TestTableLayout:
    def test_quote_is_not_inside_nowrap_cell(self, client: TestClient) -> None:
        """Цитата не должна лежать в ячейке с ``white-space: nowrap``.

        Иначе длинная цитата вылезает за пределы ячейки и налезает на
        соседние столбцы — это видно на скриншоте таблицы.
        """
        response = client.post("/upload", files=_files())
        html = response.text
        assert "quote-line" in html
        # Цитата не должна быть внутри <td class="num">: nowrap-класс
        # растягивает ячейку. Проверяем порядок тегов.
        import re

        for cell in re.findall(r'<td class="num">(.*?)</td>', html, re.DOTALL):
            assert "quote-line" not in cell, "цитата оказалась внутри nowrap-ячейки"

    def test_quote_has_wrap_class(self, client: TestClient) -> None:
        """У цитаты есть класс переноса строк."""
        response = client.post("/upload", files=_files())
        assert "quote-line" in response.text


class TestDocumentPage:
    def test_quote_not_duplicated(self, client: TestClient) -> None:
        """Цитата показывается один раз — в подсвеченном пункте.

        Раньше она дублировалась: отдельным блоком сверху и в самом пункте.
        """
        client.post("/upload", files=_files())
        resolutions = client.get("/api/resolutions").json()
        amount = next(f for r in resolutions for f in r["fields"] if f["field"] == "amount")
        quote = amount["evidence"]["quote"]
        response = client.get(amount["evidence"]["anchor"])
        assert response.status_code == 200
        assert response.text.count(quote) == 1, "цитата дублируется на странице документа"


class TestReadmeExamples:
    def test_query_example_works(self, client: TestClient) -> None:
        """Пример из README: свободный запрос по номеру договора.

        В README пример шёл с кириллицей в URL без кодирования — такой
        запрос curl отвергает («Invalid HTTP request received»).
        """
        client.post("/upload", files=_files())
        response = client.get("/api/query", params={"q": "Какова сумма договора STN-102?"})
        assert response.status_code == 200
        assert "840 000" in response.json()["text"]

    def test_readme_curl_example_is_url_encodable(self) -> None:
        """Пример curl из README должен быть закодирован.

        Проверяем, что в README нет неэкранированной кириллицы в URL.
        """
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        for line in readme.splitlines():
            if "/api/query?q=" not in line:
                continue
            url_part = line.split("/api/query?q=", 1)[1].strip().strip('"').rstrip("'")
            assert url_part.isascii(), f"неэкранированный URL в README: {line}"


class TestBrowserDocumentRegistry:
    def test_form_post_lists_all_documents(self, client: TestClient) -> None:
        """После отправки формы видно, что обработаны все шесть файлов.

        Раньше интерфейс показывал только три строки таблицы, из-за чего
        документы выглядели «нераспознанными», хотя три из них ушли в
        применённое ДС и в панель предложений.
        """
        response = client.post("/upload", files=_files())
        assert response.status_code == 200
        for name in DOC_NAMES:
            assert name in response.text, f"файл {name} не показан после отправки формы"

    def test_form_post_shows_processed_count(self, client: TestClient) -> None:
        """Форма показывает число обработанных документов."""
        response = client.post("/upload", files=_files())
        assert "Обработано документов" in response.text


class TestBrowserPartialUpload:
    """Браузер после загрузки частичного комплекта видит реестр, а не пустоту.

    Регрессия: страница прятала весь блок с реестром, если в комплекте не
    было базовых договоров — пользователь получал «Документы не загружены».
    """

    def test_form_post_shows_registry_without_base_contracts(self, client: TestClient) -> None:
        """После отправки формы видны все загруженные файлы."""
        response = client.post("/upload", files=_partial_files())
        assert response.status_code == 200
        for name in PARTIAL_NAMES:
            assert name in response.text, f"файл {name} не показан после отправки формы"

    def test_form_post_does_not_show_empty_notice(self, client: TestClient) -> None:
        """Загруженные документы не объявляются не загруженными."""
        response = client.post("/upload", files=_partial_files())
        assert "Документы не загружены" not in response.text

    def test_form_post_explains_missing_base(self, client: TestClient) -> None:
        """Пользователю сказано, чего именно не хватает в комплекте."""
        response = client.post("/upload", files=_partial_files())
        assert "Базовые договоры не найдены" in response.text
