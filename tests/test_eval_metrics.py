"""Метрики должны быть измеримыми: тавтологии не считаются прогрессом.

M4.3 «Rejected-candidate visibility» проверяет, что отклонённые кандидаты
**доходят до пользователя** (через presentation-слой), а не просто лежат
в домене. M5.2 «Деградация без LLM» сравнивает результаты с включённой и
выключенной моделью, а не декларирует константу.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
EVAL_PATH = REPO / "scripts" / "eval.py"


def _load_eval() -> object:
    """Загрузить модуль eval.py как библиотеку.

    Returns:
        Модуль скрипта метрик.
    """
    spec = importlib.util.spec_from_file_location("tn_eval", EVAL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["tn_eval"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def eval_module() -> object:
    return _load_eval()


class TestRejectedVisibilityMetric:
    def test_metric_is_computed_from_presentation(
        self, eval_module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """M4.3 падает, если отклонённые кандидаты не доходят до интерфейса."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]
        resolutions = eval_module.resolve_all(  # type: ignore[attr-defined]
            documents,
            check_date=eval_module.date(2026, 3, 10),  # type: ignore[attr-defined]
        )

        eval_module._m4_no_data(metrics, resolutions, gold, documents)  # type: ignore[attr-defined]
        value = metrics.values["M4.3 Rejected-candidate visibility"]
        assert value > 0.0, "метрика не может быть нулевой: отклонённые кандидаты есть"

        # Убираем показ отклонённых кандидатов — метрика обязана упасть.
        original = eval_module._rejected_visible  # type: ignore[attr-defined]
        monkeypatch.setattr(eval_module, "_rejected_visible", lambda *a, **k: 0)
        broken = eval_module.Metrics()  # type: ignore[attr-defined]
        eval_module._m4_no_data(broken, resolutions, gold, documents)  # type: ignore[attr-defined]
        assert broken.values["M4.3 Rejected-candidate visibility"] == 0.0
        assert original is not None


class TestDegradationMetric:
    def test_metric_compares_llm_on_and_off(self, eval_module: object) -> None:
        """M5.2 считается сравнением двух прогонов, а не литералом."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]

        eval_module._m5_control(metrics, documents, gold)  # type: ignore[attr-defined]
        value = metrics.values["M5.2 Деградация без LLM"]
        assert 0.0 <= value <= 1.0

    def test_metric_drops_when_llm_changes_value(self, eval_module: object) -> None:
        """Если модель меняет действующее значение — деградация обнаружена."""
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]

        stable = eval_module._compare_without_llm(documents)  # type: ignore[attr-defined]
        tampered = eval_module._compare_without_llm(documents, tamper=True)  # type: ignore[attr-defined]
        assert stable != tampered, "подмена значения должна быть обнаружена"

        score = eval_module._degradation_score(stable, tampered)  # type: ignore[attr-defined]
        assert score < 1.0

        # Без подмены срез совпадает сам с собой — метрика даёт 1.0.
        assert eval_module._degradation_score(stable, stable) == 1.0  # type: ignore[attr-defined]


class TestNoLostDocumentsMetric:
    def test_metric_counts_documents_without_losses(self, eval_module: object) -> None:
        """M3.5 показывает долю документов, для которых есть явный отчёт."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]
        eval_module._m3_status(metrics, documents, gold)  # type: ignore[attr-defined]
        value = metrics.values["M3.5 Документы без потерь"]
        assert value == 1.0, "ни один документ не должен теряться"

    def test_metric_drops_when_document_is_dropped(
        self, eval_module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Если документ выпал из реестра — метрика обязана упасть."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]
        original = eval_module.analyze_all  # type: ignore[attr-defined]

        def _drop_last(*args: object, **kwargs: object) -> object:
            analysis = original(*args, **kwargs)  # type: ignore[arg-type]
            analysis.documents = analysis.documents[:-1]
            return analysis

        monkeypatch.setattr(eval_module, "analyze_all", _drop_last)
        broken = eval_module.Metrics()  # type: ignore[attr-defined]
        eval_module._m3_status(broken, documents, gold)  # type: ignore[attr-defined]
        assert broken.values["M3.5 Документы без потерь"] < 1.0


class TestPartialRegistryMetric:
    """M3.6: реестр виден даже тогда, когда базовых договоров нет.

    Регрессия: при загрузке частичного комплекта страница прятала реестр
    целиком — метрика обязана ловить именно этот случай.
    """

    def test_metric_is_one_for_partial_upload(self, eval_module: object) -> None:
        """Частичный комплект: все документы попали в реестр."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]
        partial = [item for item in documents if item[0] != "01_contract.txt"]

        eval_module._m3_status(metrics, partial, gold)  # type: ignore[attr-defined]
        value = metrics.values["M3.6 Реестр виден при частичном комплекте"]
        assert value == 1.0

    def test_metric_drops_when_registry_hidden(
        self, eval_module: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Если реестр не доходит до интерфейса — метрика падает."""
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        documents = eval_module._load_documents(REPO / "docs")  # type: ignore[attr-defined]
        partial = [item for item in documents if item[0] != "01_contract.txt"]

        original = eval_module.analyze_all  # type: ignore[attr-defined]

        def _no_reports(*args: object, **kwargs: object) -> object:
            analysis = original(*args, **kwargs)  # type: ignore[arg-type]
            analysis.documents = []
            return analysis

        monkeypatch.setattr(eval_module, "analyze_all", _no_reports)
        eval_module._m3_status(metrics, partial, gold)  # type: ignore[attr-defined]
        assert metrics.values["M3.6 Реестр виден при частичном комплекте"] < 1.0


class TestEvalGateFailsOnBrokenMetrics:
    """Гейт метрик обязан ломать сборку при регрессии качества.

    Найденный дефект: `scripts/eval.py` завершался кодом 0 даже при
    упавших метриках — `make check` оставался зелёным на выдуманных
    значениях.
    """

    def test_broken_gold_makes_eval_return_nonzero(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Испорченный эталон → ненулевой код возврата."""
        eval_module = _load_eval()
        gold_path = REPO / "docs" / "fixtures" / "eval_gold.yaml"
        broken = gold_path.read_text(encoding="utf-8").replace(
            'amount: "1380000"', 'amount: "9999999"'
        )
        broken_path = tmp_path / "broken_gold.yaml"
        broken_path.write_text(broken, encoding="utf-8")

        exit_code = eval_module.main(  # type: ignore[attr-defined]
            ["--docs", str(REPO / "docs"), "--out", str(tmp_path), "--gold", str(broken_path)]
        )
        assert exit_code != 0, "eval обязан возвращать ненулевой код при провале метрик"

    def test_correct_gold_makes_eval_return_zero(self, tmp_path: Path) -> None:
        """Верный эталон → нулевой код возврата."""
        eval_module = _load_eval()
        exit_code = eval_module.main(  # type: ignore[attr-defined]
            ["--docs", str(REPO / "docs"), "--out", str(tmp_path)]
        )
        assert exit_code == 0


class TestFalseApplyMetricCoversAllFilters:
    """M3.3 должна ловить не только неподписанные документы.

    Найденный дефект: письмо, ошибочно принятое за допсоглашение, проходило
    проверку «подписан и есть дата вступления» — метрика показывала 0.0 %
    при реальном нарушении правила задания.
    """

    letter_text = (
        "Уведомляем вас, что дополнительное соглашение № 2 к договору "
        "STN-101 подписано обеими сторонами и вступает в силу 05.03.2026.\n"
        "Пункт 3.1 договора изложить в следующей редакции: «Поставщик "
        "обязуется поставить оборудование не позднее 10.05.2026»."
    )

    def test_letter_is_not_applied_as_amendment(self) -> None:
        """Письмо не применяется — и метрика это подтверждает."""
        eval_module = _load_eval()
        documents = [
            ("pismo.txt", self.letter_text),
            (
                "01_contract.txt",
                (REPO / "docs" / "01_contract.txt").read_text(encoding="utf-8"),
            ),
        ]
        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        eval_module._m3_status(metrics, documents, gold)  # type: ignore[attr-defined]

        value = metrics.values["M3.3 False-apply rate (неподписанных применено)"]
        assert value == 0.0, "письмо не должно применяться как изменение условий"

    def test_non_amendment_in_applied_list_is_counted_as_false_apply(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Если письмо всё-таки попало в применённые — метрика это видит.

        Проверяется подменой классификатора: так имитируется тот самый дефект,
        когда письмо ошибочно считалось допсоглашением.
        """
        eval_module = _load_eval()
        documents = [
            ("pismo.txt", self.letter_text),
            (
                "01_contract.txt",
                (REPO / "docs" / "01_contract.txt").read_text(encoding="utf-8"),
            ),
        ]

        # Резолвер импортирует классификатор напрямую, поэтому подменять
        # нужно именно в модуле ``resolve``.
        from dataclasses import replace

        from textnavigator.application import resolve as resolve_module
        from textnavigator.domain.entities import DocumentKind

        original = resolve_module.classify_document

        def _fake_classify(text: str, source_name: str) -> object:
            """Принять письмо за допсоглашение — как в найденном дефекте."""
            meta = original(text, source_name=source_name)
            if source_name == "pismo.txt":
                return replace(meta, kind=DocumentKind.AMENDMENT)
            return meta

        monkeypatch.setattr(resolve_module, "classify_document", _fake_classify)

        metrics = eval_module.Metrics()  # type: ignore[attr-defined]
        gold = eval_module._load_gold(eval_module.GOLD_PATH)  # type: ignore[attr-defined]
        eval_module._m3_status(metrics, documents, gold)  # type: ignore[attr-defined]

        value = metrics.values["M3.3 False-apply rate (неподписанных применено)"]
        assert value > 0.0, "применённое письмо должно считаться нарушением"
