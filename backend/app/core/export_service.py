"""AnalysisDocument 导出服务。

本模块只负责：
- 将 AnalysisDocument 导出为可编辑 Word；
- 复用 ppt_builder.build_ppt 导出 PPTX。

不调用 AI，不修改 AnalysisDocument，不实现路由或存储。
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document as DocxDocument
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from app.core.config import Settings, get_settings
from app.core.ppt_builder import build_ppt
from app.core.schemas import AnalysisDocument, VIDEO_ID_PATTERN


FONT_CN = "Microsoft YaHei"
WORD_PRIMARY = RGBColor(0x17, 0x4A, 0x7E)
WORD_TEAL = RGBColor(0x0F, 0x76, 0x6E)
WORD_MUTED = RGBColor(0x5F, 0x6B, 0x73)


class ExportService:
    """AnalysisDocument 的 Word/PPT 导出服务。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.exports_dir = self.settings.exports_dir

    # ------------------------------------------------------------------
    # 公开接口
    # ------------------------------------------------------------------

    def export_word(
        self,
        document: AnalysisDocument,
        *,
        overwrite: bool = False,
    ) -> Path:
        """导出教师版 Word，默认不覆盖已有文件。"""
        _require_document(document)
        path = self.exports_dir / f"{document.video_id}.docx"
        if path.exists() and not overwrite:
            raise FileExistsError(f"Word 文件已存在: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)

        word = self._build_word(document)
        word.save(str(path))
        return path

    def export_ppt(
        self,
        document: AnalysisDocument,
        *,
        overwrite: bool = False,
    ) -> Path:
        """直接复用 ppt_builder.build_ppt 导出 PPTX。"""
        _require_document(document)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        return build_ppt(
            document,
            output_dir=self.exports_dir,
            overwrite=overwrite,
        )

    # ------------------------------------------------------------------
    # Word 结构
    # ------------------------------------------------------------------

    def _build_word(self, document: AnalysisDocument) -> DocxDocument:
        content = document.content
        word = DocxDocument()
        self._configure_page(word)
        self._configure_styles(word)

        title = content.title.strip()
        word.add_heading(title, level=0)

        meta = content.subject
        if content.grade_level.strip():
            meta += f"  ·  {content.grade_level.strip()}"
        meta_p = word.add_paragraph(meta)
        meta_p.style = word.styles["Subtitle"]
        meta_p.alignment = WD_ALIGN_PARAGRAPH.LEFT

        info = (
            f"视频 ID：{document.video_id}    "
            f"视频时长：{_fmt_duration(document.source.duration_sec)}"
        )
        if document.source.language:
            info += f"    语言：{document.source.language}"
        info_p = word.add_paragraph(info)
        info_p.runs[0].font.size = Pt(9)
        info_p.runs[0].font.color.rgb = WORD_MUTED

        self._add_section_heading(word, "课程概要")
        word.add_paragraph(content.summary)

        self._add_section_heading(word, "学习目标")
        for objective in content.learning_objectives:
            paragraph = word.add_paragraph(style="List Bullet")
            run = paragraph.add_run(f"【{objective.level}】{objective.text}")
            self._set_run_font(run)

        self._add_section_heading(word, "教学大纲")
        for index, section in enumerate(content.outline, start=1):
            word.add_heading(f"{index}. {section.title}", level=2)
            if section.summary.strip():
                word.add_paragraph(section.summary)
            linked = [
                point.name
                for point in content.knowledge_points
                if point.id in section.knowledge_point_ids
            ]
            if linked:
                self._add_labeled_paragraph(word, "知识点", "、".join(linked))

        self._add_section_heading(word, "知识点")
        for index, point in enumerate(content.knowledge_points, start=1):
            word.add_heading(f"{index}. {point.name}", level=2)
            self._add_labeled_paragraph(word, "定义", point.definition)
            if point.explanation.strip():
                self._add_labeled_paragraph(word, "解释", point.explanation)
            self._add_labeled_paragraph(
                word,
                "视频时间戳",
                f"{_fmt_time(point.start_sec)}–{_fmt_time(point.end_sec)}",
            )
            if point.tags:
                self._add_labeled_paragraph(word, "标签", "、".join(point.tags))
            if point.aliases:
                self._add_labeled_paragraph(word, "别名", "、".join(point.aliases))
            self._add_labeled_paragraph(
                word,
                "重要性 / 难度",
                f"{point.importance}/5  ·  {point.difficulty}/5",
            )
            if point.evidence.quote.strip():
                self._add_labeled_paragraph(
                    word,
                    "视频证据",
                    point.evidence.quote.strip(),
                    small=True,
                )

        self._add_lecture_plan(word, document)
        self._add_quiz(word, document)
        self._add_misconceptions(word, document)

        self._add_section_heading(word, "课程总结")
        word.add_paragraph(content.summary)
        return word

    def _add_lecture_plan(
        self, word: DocxDocument, document: AnalysisDocument
    ) -> None:
        plan = document.content.lecture_plan
        self._add_section_heading(word, "教学流程")
        word.add_paragraph(f"总时长：{plan.total_minutes} 分钟")

        table = word.add_table(rows=1, cols=7)
        table.style = "Table Grid"
        headers = [
            "阶段",
            "时长",
            "教师动作",
            "学生动作",
            "关键提问",
            "讲解重点",
            "教学衔接",
        ]
        for index, header in enumerate(headers):
            self._set_cell_text(table.rows[0].cells[index], header, bold=True)
        for stage in plan.stages:
            row = table.add_row().cells
            values = [
                stage.name,
                f"{stage.duration_min} 分钟",
                "；".join(stage.teacher_actions),
                "；".join(stage.student_actions),
                "；".join(stage.key_questions),
                stage.focus,
                stage.transition,
            ]
            for index, value in enumerate(values):
                self._set_cell_text(row[index], value)

    def _add_quiz(self, word: DocxDocument, document: AnalysisDocument) -> None:
        quizzes = document.content.quiz
        if not quizzes:
            return
        self._add_section_heading(word, "练习题")
        for index, quiz in enumerate(quizzes, start=1):
            word.add_heading(
                f"第 {index} 题（{_quiz_type_label(quiz.type)}，难度 {quiz.difficulty}/5）",
                level=2,
            )
            word.add_paragraph(quiz.stem)
            if quiz.options:
                for option in quiz.options:
                    p = word.add_paragraph(style="List Bullet")
                    run = p.add_run(f"{option.key}. {option.text}")
                    self._set_run_font(run)
            self._add_labeled_paragraph(word, "答案", quiz.answer)
            if quiz.explanation.strip():
                self._add_labeled_paragraph(word, "解析", quiz.explanation)

    def _add_misconceptions(
        self, word: DocxDocument, document: AnalysisDocument
    ) -> None:
        pairs = document.content.misconceptions
        if not pairs:
            return
        self._add_section_heading(word, "易错点")
        table = word.add_table(rows=1, cols=2)
        table.style = "Table Grid"
        self._set_cell_text(table.rows[0].cells[0], "错误理解", bold=True)
        self._set_cell_text(table.rows[0].cells[1], "正确理解", bold=True)
        for pair in pairs:
            row = table.add_row().cells
            self._set_cell_text(row[0], pair.misconception)
            self._set_cell_text(row[1], pair.correction)

    # ------------------------------------------------------------------
    # 基础排版
    # ------------------------------------------------------------------

    @staticmethod
    def _configure_page(word: DocxDocument) -> None:
        section = word.sections[0]
        section.orientation = WD_ORIENT.PORTRAIT
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        section.top_margin = Cm(2.2)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.4)
        section.right_margin = Cm(2.2)

    @staticmethod
    def _configure_styles(word: DocxDocument) -> None:
        _set_style_font(word.styles["Normal"], FONT_CN, 10.5)
        _set_style_font(word.styles["Title"], FONT_CN, 22, bold=True, color=WORD_PRIMARY)
        _set_style_font(word.styles["Subtitle"], FONT_CN, 11, color=WORD_MUTED)
        _set_style_font(word.styles["Heading 1"], FONT_CN, 15, bold=True, color=WORD_PRIMARY)
        _set_style_font(word.styles["Heading 2"], FONT_CN, 12, bold=True, color=WORD_TEAL)
        _set_style_font(word.styles["List Bullet"], FONT_CN, 10.5)

    @staticmethod
    def _add_section_heading(word: DocxDocument, text: str) -> None:
        word.add_heading(text, level=1)

    def _add_labeled_paragraph(
        self,
        word: DocxDocument,
        label: str,
        text: str,
        *,
        small: bool = False,
    ) -> None:
        paragraph = word.add_paragraph()
        label_run = paragraph.add_run(f"{label}：")
        label_run.bold = True
        self._set_run_font(label_run, size=9 if small else None)
        value_run = paragraph.add_run(text)
        self._set_run_font(value_run, size=9 if small else None)

    @staticmethod
    def _set_run_font(run, *, size: float | None = None) -> None:
        run.font.name = FONT_CN
        if size is not None:
            run.font.size = Pt(size)
        rPr = run._r.get_or_add_rPr()
        rFonts = rPr.get_or_add_rFonts()
        rFonts.set(qn("w:eastAsia"), FONT_CN)

    @staticmethod
    def _set_cell_text(cell, text: str, *, bold: bool = False) -> None:
        cell.text = text
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.name = FONT_CN
                run.font.size = Pt(9)
                run.font.bold = bold
                rPr = run._r.get_or_add_rPr()
                rFonts = rPr.get_or_add_rFonts()
                rFonts.set(qn("w:eastAsia"), FONT_CN)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def _set_style_font(
    style,
    name: str,
    size: float,
    *,
    bold: bool | None = None,
    color: RGBColor | None = None,
) -> None:
    style.font.name = name
    style.font.size = Pt(size)
    if bold is not None:
        style.font.bold = bold
    if color is not None:
        style.font.color.rgb = color
    rPr = style.element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:eastAsia"), name)


def _require_document(document: AnalysisDocument) -> None:
    if not isinstance(document, AnalysisDocument):
        raise TypeError("document 必须是 AnalysisDocument")
    if not isinstance(document.video_id, str) or re.fullmatch(
        VIDEO_ID_PATTERN, document.video_id
    ) is None:
        raise ValueError("video_id 不合法")


def _fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _fmt_duration(seconds: float) -> str:
    return f"{_fmt_time(seconds)}（{seconds:.1f} 秒）"


def _quiz_type_label(quiz_type: str) -> str:
    return {
        "single_choice": "单选题",
        "multiple_choice": "多选题",
        "true_false": "判断题",
        "short_answer": "简答题",
    }.get(quiz_type, "练习题")
