import copy
import shutil
import uuid
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.oxml.ns import qn
from pptx.util import Inches

from app.core.ppt_builder import (
    PptBuilder,
    build_ppt,
    default_output_name,
)
from app.core.schemas import AnalysisDocument


def _document(payload: dict) -> AnalysisDocument:
    return AnalysisDocument.model_validate(payload)


def _all_text(slide) -> str:
    parts = []
    for shape in slide.shapes:
        if shape.has_text_frame and shape.text:
            parts.append(shape.text)
    return "\n".join(parts)


def _body_text(slide) -> str:
    parts = []
    for shape in slide.shapes:
        if not shape.has_text_frame or not shape.text:
            continue
        if shape.top is not None and shape.top >= Inches(6.95):
            continue
        parts.append(shape.text)
    return "\n".join(parts)


def _notes(slide) -> str:
    try:
        return slide.notes_slide.notes_text_frame.text
    except Exception:
        return ""


def _assert_inside_canvas(prs: Presentation) -> None:
    width = prs.slide_width
    height = prs.slide_height
    for slide in prs.slides:
        for shape in slide.shapes:
            assert shape.left is not None
            assert shape.top is not None
            assert shape.width is not None
            assert shape.height is not None
            assert shape.left >= 0, (slide.slide_id, shape.name, shape.left)
            assert shape.top >= 0, (slide.slide_id, shape.name, shape.top)
            assert shape.left + shape.width <= width, (
                slide.slide_id,
                shape.name,
                shape.left + shape.width,
                width,
            )
            assert shape.top + shape.height <= height, (
                slide.slide_id,
                shape.name,
                shape.top + shape.height,
                height,
            )


def _assert_no_blank_pages(prs: Presentation) -> None:
    for slide in prs.slides:
        assert _body_text(slide).strip(), f"blank body on slide {slide.slide_id}"


@pytest.fixture
def output_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "ppt-builder"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def sample_document(valid_document_payload) -> AnalysisDocument:
    return _document(copy.deepcopy(valid_document_payload))


class TestPptBuilder:
    def test_generate_reopen_and_check_document(
        self, sample_document, output_dir
    ) -> None:
        path = build_ppt(sample_document, output_dir / "lesson.pptx")

        assert path.is_file()
        presentation = Presentation(str(path))
        assert len(presentation.slides) == 9

        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)
        assert "进程与线程" in all_text
        assert "进程" in all_text
        assert "线程" in all_text
        assert "课堂练习" in all_text
        assert "本节小结" in all_text

        # warnings、模型、token 信息不得进入学生页面。
        assert "QUOTE_DROPPED" not in all_text
        assert "deepseek-flash" not in all_text
        assert "1500" not in all_text

        _assert_inside_canvas(presentation)
        _assert_no_blank_pages(presentation)

    def test_chinese_text_survives_reopen(self, sample_document, output_dir) -> None:
        path = build_ppt(sample_document, output_dir / "chinese.pptx")
        presentation = Presentation(str(path))
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)

        assert "进程是程序的一次执行过程。" in all_text
        assert "线程是进程内的执行单元。" in all_text
        assert "本讲从进程的定义出发" in all_text

    def test_page_count_matches_plan(self, sample_document, output_dir) -> None:
        path = build_ppt(sample_document, output_dir / "count.pptx")
        presentation = Presentation(str(path))

        # cover + objectives + outline + 2 body + 2 quiz + misconception + summary
        assert len(presentation.slides) == 9

    def test_knowledge_point_timestamps(self, sample_document, output_dir) -> None:
        path = build_ppt(sample_document, output_dir / "timestamps.pptx")
        presentation = Presentation(str(path))
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)

        assert "视频 00:03–00:12" in all_text
        assert "视频 00:12–00:23" in all_text

    def test_quiz_answer_not_on_question_page(
        self, sample_document, output_dir
    ) -> None:
        path = build_ppt(sample_document, output_dir / "quiz.pptx")
        presentation = Presentation(str(path))

        quiz_pages = [
            slide
            for slide in presentation.slides
            if "课堂练习" in _all_text(slide)
        ]
        assert len(quiz_pages) == 2

        for slide in quiz_pages:
            page_text = _all_text(slide)
            assert "答案：" not in page_text
            assert "解析：" not in page_text
            notes = _notes(slide)
            assert "答案：" in notes
            assert "解析：" in notes

    def test_misconception_content(self, sample_document, output_dir) -> None:
        path = build_ppt(sample_document, output_dir / "errors.pptx")
        presentation = Presentation(str(path))
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)

        assert "进程就是程序" in all_text
        assert "进程是程序的执行实例。" in all_text

    def test_optional_pages_are_skipped_when_empty(
        self, valid_document_payload, output_dir
    ) -> None:
        data = copy.deepcopy(valid_document_payload)
        data["content"]["quiz"] = []
        data["content"]["misconceptions"] = []
        data["content"]["outline"] = [
            {
                "id": "sec1",
                "title": "进程与线程",
                "summary": "",
                "knowledge_point_ids": ["kp1", "kp2"],
            }
        ]
        data["content"]["ppt"]["slides"] = [
            {
                "no": 1,
                "title": "进程与线程",
                "bullets": ["进程与线程的基本概念"],
                "speaker_notes": "",
                "knowledge_point_ids": ["kp1", "kp2"],
                "visual_hint": "",
            }
        ]
        document = _document(data)
        path = build_ppt(document, output_dir / "optional.pptx")
        presentation = Presentation(str(path))

        # cover + objectives + one body + summary
        assert len(presentation.slides) == 4
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)
        assert "本节目录" not in all_text
        assert "课堂练习" not in all_text
        assert "易错点" not in all_text
        _assert_no_blank_pages(presentation)

    def test_formula_page_is_generated_only_with_explicit_hint(
        self, valid_document_payload, output_dir
    ) -> None:
        data = copy.deepcopy(valid_document_payload)
        data["content"]["ppt"]["slides"][0]["title"] = "公式：进程定义"
        data["content"]["ppt"]["slides"][0]["visual_hint"] = "公式"
        document = _document(data)
        path = build_ppt(document, output_dir / "formula.pptx")
        presentation = Presentation(str(path))
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)

        assert "公式/定理" in all_text
        assert "公式：进程定义" in all_text

    def test_no_picture_shapes_and_footers(
        self, sample_document, output_dir
    ) -> None:
        path = build_ppt(sample_document, output_dir / "chrome.pptx")
        presentation = Presentation(str(path))

        picture_count = 0
        for slide in presentation.slides:
            for shape in slide.shapes:
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    picture_count += 1
        assert picture_count == 0

        total = len(presentation.slides)
        for index, slide in enumerate(presentation.slides):
            if index == 0:
                assert f"1 / {total}" not in _all_text(slide)
            else:
                assert f"{index + 1} / {total}" in _all_text(slide)

    def test_default_output_name(self, sample_document) -> None:
        name = default_output_name(sample_document)
        assert name.startswith("video_001-")
        assert name.endswith(".pptx")
        assert "/" not in name
        assert "\\" not in name

    def test_save_without_explicit_path(self, sample_document, output_dir) -> None:
        builder = PptBuilder(sample_document)
        path = builder.save(output_dir=output_dir)

        assert path.is_file()
        assert path.parent == output_dir
        assert Presentation(str(path))

    def test_speaker_notes_are_persisted(
        self, sample_document, output_dir
    ) -> None:
        path = build_ppt(sample_document, output_dir / "notes.pptx")
        presentation = Presentation(str(path))
        notes = "\n".join(_notes(slide) for slide in presentation.slides)

        assert "强调动态性。" in notes
        assert "教学阶段：导入" in notes
        assert "答案：A" in notes

    def test_chinese_font_is_written_as_east_asian_typeface(
        self, sample_document, output_dir
    ) -> None:
        path = build_ppt(sample_document, output_dir / "fonts.pptx")
        presentation = Presentation(str(path))

        checked = False
        for slide in presentation.slides:
            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if not any("\u4e00" <= ch <= "\u9fff" for ch in run.text):
                            continue
                        rPr = run._r.get_or_add_rPr()
                        ea = rPr.find(qn("a:ea"))
                        latin = rPr.find(qn("a:latin"))
                        assert ea is not None
                        assert latin is not None
                        assert ea.get("typeface") == "Microsoft YaHei"
                        assert latin.get("typeface") == "Microsoft YaHei"
                        checked = True
        assert checked, "没有找到中文 run 可检查字体"

    def test_long_title_bullet_and_summary_do_not_lose_content(
        self, valid_document_payload, output_dir
    ) -> None:
        data = copy.deepcopy(valid_document_payload)
        long_title = "回顾：" + "一次函数图像与性质" * 10
        long_bullet = "LONG_BULLET_START" + ("一次函数图像与性质" * 45) + "LONG_BULLET_END"
        long_summary = "SUMMARY_START" + ("本节总结内容" * 100) + "SUMMARY_END"
        data["content"]["ppt"]["slides"][0]["title"] = long_title
        data["content"]["ppt"]["slides"][0]["bullets"] = [long_bullet]
        data["content"]["summary"] = long_summary
        document = _document(data)

        path = build_ppt(document, output_dir / "long.pptx")
        presentation = Presentation(str(path))
        all_text = "\n".join(_all_text(slide) for slide in presentation.slides)

        assert len(presentation.slides) > 9
        assert long_title in all_text
        assert "LONG_BULLET_START" in all_text
        assert "LONG_BULLET_END" in all_text
        assert "SUMMARY_START" in all_text
        assert "SUMMARY_END" in all_text
        _assert_inside_canvas(presentation)
        _assert_no_blank_pages(presentation)

    def test_existing_output_requires_explicit_overwrite(
        self, sample_document, output_dir
    ) -> None:
        path = output_dir / "overwrite.pptx"
        build_ppt(sample_document, path)

        with pytest.raises(FileExistsError):
            build_ppt(sample_document, path)

        rebuilt = build_ppt(sample_document, path, overwrite=True)
        assert Presentation(str(rebuilt))

    def test_default_name_cannot_escape_output_directory(
        self, valid_document_payload
    ) -> None:
        data = copy.deepcopy(valid_document_payload)
        data["content"]["title"] = "../../evil\\title"
        name = default_output_name(_document(data))

        assert "/" not in name
        assert "\\" not in name
        assert Path(name).name == name
