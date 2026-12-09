import copy
import shutil
import uuid
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from pptx import Presentation

import app.core.export_service as export_module
from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.schemas import AnalysisDocument


def _settings(data_dir: Path) -> Settings:
    return Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=data_dir,
    )


def _document(payload: dict) -> AnalysisDocument:
    return AnalysisDocument.model_validate(payload)


def _word_text(document: DocxDocument) -> str:
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


@pytest.fixture
def data_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "export-tests"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def service(data_dir) -> ExportService:
    return ExportService(settings=_settings(data_dir))


@pytest.fixture
def sample_document(valid_document_payload) -> AnalysisDocument:
    return _document(copy.deepcopy(valid_document_payload))


class TestExportService:
    def test_export_word_and_reopen(
        self, service: ExportService, sample_document, data_dir
    ) -> None:
        path = service.export_word(sample_document)

        assert path == data_dir / "exports" / "video_001.docx"
        assert path.is_file()
        reopened = DocxDocument(str(path))
        text = _word_text(reopened)

        assert "进程与线程" in text
        assert "课程概要" in text
        assert "学习目标" in text
        assert "能说明进程的定义" in text
        assert "教学大纲" in text
        assert "知识点" in text
        assert "进程是程序的一次执行过程。" in text
        assert "它拥有独立的地址空间。" in text
        assert "00:03–00:12" in text
        assert "进程、操作系统" in text
        assert "教学流程" in text
        assert "导入" in text
        assert "练习题" in text
        assert "进程是什么？" in text
        assert "程序的一次执行过程" in text
        assert "答案：A" in text
        assert "进程是动态的执行实例。" in text
        assert "易错点" in text
        assert "进程就是程序" in text
        assert "进程是程序的执行实例。" in text
        assert "课程总结" in text

    def test_chinese_content_survives_reopen(
        self, service: ExportService, sample_document
    ) -> None:
        path = service.export_word(sample_document)
        text = _word_text(DocxDocument(str(path)))

        assert "本讲从进程的定义出发" in text
        assert "线程是进程内的执行单元。" in text
        assert "线程共享哪些资源？" in text

    def test_empty_optional_content_exports(
        self, service: ExportService, valid_document_payload
    ) -> None:
        data = copy.deepcopy(valid_document_payload)
        data["content"]["quiz"] = []
        data["content"]["misconceptions"] = []
        document = _document(data)

        path = service.export_word(document)
        text = _word_text(DocxDocument(str(path)))

        assert "进程与线程" in text
        assert "知识点" in text
        assert "练习题" not in text
        assert "易错点" not in text

    def test_default_refuses_word_overwrite(
        self, service: ExportService, sample_document
    ) -> None:
        path = service.export_word(sample_document)
        before = path.read_bytes()

        with pytest.raises(FileExistsError):
            service.export_word(sample_document)

        assert path.read_bytes() == before

    def test_explicit_word_overwrite(
        self, service: ExportService, sample_document
    ) -> None:
        service.export_word(sample_document)
        data = sample_document.model_dump()
        data["content"]["title"] = "覆盖后的标题"
        replacement = AnalysisDocument.model_validate(data)

        path = service.export_word(replacement, overwrite=True)
        reopened = DocxDocument(str(path))
        text = _word_text(reopened)

        assert reopened.paragraphs[0].text == "覆盖后的标题"
        assert "覆盖后的标题" in text

    def test_ppt_export_delegates_to_build_ppt(
        self,
        service: ExportService,
        sample_document,
        data_dir,
        monkeypatch,
    ) -> None:
        called = {}

        def fake_build_ppt(document, *, output_dir=None, overwrite=False):
            called["document"] = document
            called["output_dir"] = output_dir
            called["overwrite"] = overwrite
            path = Path(output_dir) / "fake.pptx"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fake")
            return path

        monkeypatch.setattr(export_module, "build_ppt", fake_build_ppt)

        path = service.export_ppt(sample_document, overwrite=True)

        assert called["document"] is sample_document
        assert called["output_dir"] == data_dir / "exports"
        assert called["overwrite"] is True
        assert path.name == "fake.pptx"

    def test_ppt_export_uses_real_builder(
        self, service: ExportService, sample_document
    ) -> None:
        path = service.export_ppt(sample_document)

        assert path.is_file()
        assert path.suffix == ".pptx"
        assert len(Presentation(str(path)).slides) == 9

    def test_word_and_ppt_share_exports_dir(
        self, sample_document, data_dir
    ) -> None:
        custom_exports = data_dir / "custom-exports"
        settings = Settings(
            project_root=Path(__file__).resolve().parents[1],
            data_dir=data_dir,
            exports_dir=custom_exports,
        )
        service = ExportService(settings=settings)

        word_path = service.export_word(sample_document)
        ppt_path = service.export_ppt(sample_document)

        assert service.exports_dir == custom_exports.resolve()
        assert word_path.parent == custom_exports.resolve()
        assert ppt_path.parent == custom_exports.resolve()

    def test_invalid_video_id_cannot_escape_exports_dir(
        self, service: ExportService, sample_document
    ) -> None:
        sample_document.video_id = "../../evil"

        with pytest.raises(ValueError):
            service.export_word(sample_document)

        with pytest.raises(ValueError):
            service.export_ppt(sample_document)

    def test_document_is_not_mutated(
        self, service: ExportService, sample_document
    ) -> None:
        before = copy.deepcopy(sample_document.model_dump())

        service.export_word(sample_document)
        service.export_ppt(sample_document)

        assert sample_document.model_dump() == before
