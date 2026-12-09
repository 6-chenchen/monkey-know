"""把 AnalysisDocument 导出为可编辑 PPTX。

设计约束：
- 只使用 AnalysisDocument 中的内容，不编造知识点/例题/公式；
- 所有页面文字、卡片、线条、表格均由 python-pptx 形状生成；
- 第一版优先实现封面、目标、目录、知识点、公式/定理、练习、易错点、小结。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from app.core import ppt_theme as theme
from app.core.schemas import (
    AnalysisDocument,
    KnowledgePoint,
    PptSlide,
    QuizItem,
)


@dataclass(frozen=True)
class _Page:
    slide: object
    kind: str


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------


#: 默认输出到项目根目录的 data/exports，而不是依赖进程当前目录。
DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "data" / "exports"


def default_output_name(document: AnalysisDocument) -> str:
    """生成稳定、安全的默认文件名。"""
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", document.content.title)
    title = re.sub(r"\s+", " ", title).strip()[:40]
    return f"{document.video_id}-{title}.pptx" if title else f"{document.video_id}.pptx"


def build_ppt(
    document: AnalysisDocument,
    output_path: str | Path | None = None,
    *,
    output_dir: str | Path | None = None,
    overwrite: bool = False,
) -> Path:
    """生成 PPTX 并返回实际文件路径。"""
    return PptBuilder(document).save(
        output_path,
        output_dir=output_dir,
        overwrite=overwrite,
    )


class PptBuilder:
    """把一个 AnalysisDocument 构建成 PPTX。"""

    def __init__(self, document: AnalysisDocument) -> None:
        self.document = document
        self.content = document.content
        self.prs: Presentation | None = None
        self._pages: list[_Page] = []
        self._covered_kp_ids: set[str] = set()
        self._has_practice_slide = False
        self._has_misconception_slide = False
        self._built = False

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def build_presentation(self) -> Presentation:
        self.prs = Presentation()
        self.prs.slide_width = Inches(theme.SLIDE_WIDTH_IN)
        self.prs.slide_height = Inches(theme.SLIDE_HEIGHT_IN)
        self._pages = []
        self._covered_kp_ids = set()
        self._has_practice_slide = False
        self._has_misconception_slide = False

        self._add_cover()
        self._add_objectives()
        self._add_outline()
        self._add_body_slides()
        self._add_fallback_knowledge_pages()
        self._add_quiz_pages()
        self._add_misconception_pages()
        self._add_summary_pages()
        self._finalize_footers()
        self._built = True
        return self.prs

    def save(
        self,
        output_path: str | Path | None = None,
        *,
        output_dir: str | Path | None = None,
        overwrite: bool = False,
    ) -> Path:
        if output_path is None:
            base = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
            path = base / default_output_name(self.document)
        else:
            path = Path(output_path)
        path = path.expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if path.exists() and not overwrite:
            raise FileExistsError(f"输出文件已存在: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)

        presentation = self.prs if self._built and self.prs is not None else self.build_presentation()
        presentation.save(str(path))
        return path

    # ------------------------------------------------------------------
    # 页面基础
    # ------------------------------------------------------------------

    def _new_page(self, kind: str):
        assert self.prs is not None
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[6])
        self._pages.append(_Page(slide, kind))
        return slide

    def _linked_points(self, point_ids: Sequence[str]) -> list[KnowledgePoint]:
        by_id = {point.id: point for point in self.content.knowledge_points}
        return [by_id[point_id] for point_id in point_ids if point_id in by_id]

    def _add_title(self, slide, title: str, kind: str) -> None:
        kicker = f"{self.content.subject}"
        if self.content.grade_level.strip():
            kicker += f" · {self.content.grade_level.strip()}"
        self._add_text(
            slide,
            theme.MARGIN_X_IN,
            theme.KICKER_Y_IN,
            theme.CONTENT_WIDTH_IN,
            theme.KICKER_H_IN,
            kicker,
            size=theme.KICKER_SIZE,
            color=theme.TEAL,
            bold=True,
        )
        title_size = theme.TITLE_SIZE if len(title) <= 30 else 24
        title_y = theme.TITLE_Y_IN
        title_h = theme.TITLE_H_IN
        rule_y = theme.RULE_Y_IN
        if len(title) > 30:
            title_size = 24
            title_y = 0.56
            title_h = 0.84
            rule_y = 1.46
        if len(title) > 55:
            title_size = 20
            title_y = 0.50
            title_h = 1.00
            rule_y = 1.56
        if len(title) > 80:
            title_size = 18
            title_y = 0.46
            title_h = 1.08
            rule_y = 1.62
        self._add_text(
            slide,
            theme.MARGIN_X_IN,
            title_y,
            theme.CONTENT_WIDTH_IN,
            title_h,
            title,
            size=title_size,
            color=theme.PRIMARY,
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        self._add_line(
            slide,
            theme.MARGIN_X_IN,
            rule_y,
            theme.CONTENT_WIDTH_IN,
        )

    def _add_footer(self, slide, page_no: int, total: int, kind: str) -> None:
        self._add_line(
            slide,
            theme.MARGIN_X_IN,
            theme.FOOTER_Y_IN,
            theme.CONTENT_WIDTH_IN,
        )
        left = f"猴知了 · {self.content.subject}"
        if self.content.grade_level.strip():
            left += f" · {self.content.grade_level.strip()}"
        self._add_text(
            slide,
            theme.MARGIN_X_IN,
            theme.FOOTER_Y_IN + 0.06,
            4.8,
            theme.FOOTER_H_IN,
            left,
            size=theme.FOOTER_SIZE,
            color=theme.MUTED,
        )
        self._add_text(
            slide,
            5.7,
            theme.FOOTER_Y_IN + 0.06,
            2.0,
            theme.FOOTER_H_IN,
            f"{page_no} / {total}",
            size=theme.FOOTER_SIZE,
            color=theme.MUTED,
            align=PP_ALIGN.CENTER,
        )
        self._add_text(
            slide,
            9.8,
            theme.FOOTER_Y_IN + 0.06,
            2.9,
            theme.FOOTER_H_IN,
            theme.PAGE_TYPE_LABELS.get(kind, kind),
            size=theme.FOOTER_SIZE,
            color=theme.MUTED,
            align=PP_ALIGN.RIGHT,
        )

    def _finalize_footers(self) -> None:
        total = len(self._pages)
        for index, page in enumerate(self._pages):
            if page.kind == "cover":
                continue
            self._add_footer(page.slide, index + 1, total, page.kind)

    # ------------------------------------------------------------------
    # 封面 / 目标 / 目录
    # ------------------------------------------------------------------

    def _add_cover(self) -> None:
        slide = self._new_page("cover")
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = theme.SURFACE

        self._add_rect(
            slide, 0, 0, 0.22, theme.SLIDE_HEIGHT_IN, theme.PRIMARY_DARK, line=False
        )
        self._add_text(
            slide,
            0.78,
            0.42,
            4.0,
            0.32,
            "猴知了",
            size=16,
            color=theme.PRIMARY,
            bold=True,
        )
        cover_title = self.content.ppt.deck_title or self.content.title
        if len(cover_title) <= 24:
            cover_size, cover_y, cover_h = 40, 1.45, 1.55
            line_y, meta_y = 3.18, 3.38
        elif len(cover_title) <= 50:
            cover_size, cover_y, cover_h = 34, 1.35, 1.80
            line_y, meta_y = 3.30, 3.50
        elif len(cover_title) <= 80:
            cover_size, cover_y, cover_h = 26, 1.25, 2.00
            line_y, meta_y = 3.42, 3.62
        else:
            cover_size, cover_y, cover_h = 20, 1.15, 2.20
            line_y, meta_y = 3.55, 3.75
        self._add_text(
            slide,
            0.84,
            cover_y,
            11.2,
            cover_h,
            cover_title,
            size=cover_size,
            color=theme.PRIMARY_DARK,
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        self._add_line(slide, 0.9, line_y, 4.6, color=theme.TEAL, width=2.0)
        meta = self.content.subject
        if self.content.grade_level.strip():
            meta += f"  ·  {self.content.grade_level.strip()}"
        self._add_text(
            slide,
            0.9,
            meta_y,
            9.8,
            0.45,
            meta,
            size=22,
            color=theme.MUTED,
        )
        self._add_text(
            slide,
            0.9,
            6.82,
            9.0,
            0.28,
            "AI 辅助生成 · 教师复核",
            size=11,
            color=theme.MUTED,
        )

    def _add_objectives(self) -> None:
        objectives = list(self.content.learning_objectives)
        if not objectives:
            return
        for page_index, chunk in enumerate(_chunks(objectives, theme.MAX_OBJECTIVES_PER_PAGE)):
            slide = self._new_page("objectives")
            title = "学习目标" if page_index == 0 else "学习目标（续）"
            self._add_title(slide, title, "objectives")
            positions = [
                (0.65, 1.78, 5.75, 1.65),
                (6.93, 1.78, 5.75, 1.65),
                (0.65, 3.68, 5.75, 1.65),
                (6.93, 3.68, 5.75, 1.65),
            ]
            for index, objective in enumerate(chunk):
                x, y, w, h = positions[index]
                fill = theme.SURFACE if index % 2 == 0 else theme.MINT
                self._add_card(slide, x, y, w, h, fill=fill)
                self._add_rect(
                    slide, x, y, 0.07, h, theme.PRIMARY if index % 2 == 0 else theme.TEAL, line=False
                )
                self._add_text(
                    slide,
                    x + 0.22,
                    y + 0.22,
                    0.5,
                    0.35,
                    f"{page_index * theme.MAX_OBJECTIVES_PER_PAGE + index + 1:02d}",
                    size=14,
                    color=theme.PRIMARY,
                    bold=True,
                )
                self._add_text(
                    slide,
                    x + 0.82,
                    y + 0.20,
                    w - 1.05,
                    0.32,
                    objective.level,
                    size=13,
                    color=theme.TEAL,
                    bold=True,
                )
                self._add_text(
                    slide,
                    x + 0.82,
                    y + 0.60,
                    w - 1.05,
                    h - 0.75,
                    objective.text,
                    size=20,
                    color=theme.TEXT,
                )

    def _add_outline(self) -> None:
        outline = list(self.content.outline)
        if len(outline) < 2:
            return
        for page_index, chunk in enumerate(_chunks(outline, theme.MAX_OUTLINE_ROWS_PER_PAGE)):
            slide = self._new_page("outline")
            title = "本节目录" if page_index == 0 else "本节目录（续）"
            self._add_title(slide, title, "outline")
            base_y = 1.78
            for index, section in enumerate(chunk):
                y = base_y + index * 0.70
                number = page_index * theme.MAX_OUTLINE_ROWS_PER_PAGE + index + 1
                self._add_text(
                    slide,
                    0.70,
                    y,
                    0.62,
                    0.40,
                    f"{number:02d}",
                    size=18,
                    color=theme.TEAL,
                    bold=True,
                )
                self._add_text(
                    slide,
                    1.35,
                    y - 0.02,
                    4.1,
                    0.40,
                    section.title,
                    size=21,
                    color=theme.TEXT,
                    bold=True,
                )
                if section.summary.strip():
                    self._add_text(
                        slide,
                        5.55,
                        y,
                        7.0,
                        0.38,
                        section.summary,
                        size=15,
                        color=theme.MUTED,
                    )
                self._add_line(slide, 0.70, y + 0.53, 11.9, color=theme.BORDER)

    # ------------------------------------------------------------------
    # 正文：ppt.slides 优先
    # ------------------------------------------------------------------

    def _add_body_slides(self) -> None:
        for source_slide in self.content.ppt.slides:
            title = source_slide.title.strip()
            if not title or _is_structural_title(title):
                continue

            linked = self._linked_points(source_slide.knowledge_point_ids)
            has_content = bool(source_slide.bullets) or bool(linked)

            if _is_practice_title(title) or _is_practice_hint(source_slide.visual_hint):
                if has_content:
                    self._add_knowledge_page(
                        source_slide,
                        linked,
                        kind="practice",
                    )
                    self._has_practice_slide = True
                    self._covered_kp_ids.update(p.id for p in linked)
                continue

            if _is_misconception_title(title) or _is_misconception_hint(source_slide.visual_hint):
                if has_content:
                    self._add_knowledge_page(
                        source_slide,
                        linked,
                        kind="misconception",
                    )
                    self._has_misconception_slide = True
                    self._covered_kp_ids.update(p.id for p in linked)
                continue

            if not has_content:
                continue

            if _is_formula(source_slide):
                self._add_formula_page(source_slide, linked)
            else:
                self._add_knowledge_page(source_slide, linked)
            self._covered_kp_ids.update(p.id for p in linked)

    def _add_knowledge_page(
        self,
        source_slide: PptSlide,
        kps: Sequence[KnowledgePoint],
        *,
        kind: str = "knowledge",
    ) -> None:
        title = source_slide.title.strip()
        bullets = [item.strip() for item in source_slide.bullets if item.strip()]
        if not bullets:
            bullets = _points_as_bullets(kps)
        if not bullets and not kps:
            return

        definition = kps[0].definition.strip() if len(kps) == 1 else ""
        if len(kps) == 1:
            definition_norm = _normalize_title(definition)
            bullets = [
                bullet
                for bullet in bullets
                if _normalize_title(bullet) not in definition_norm
            ]
            explanation = kps[0].explanation.strip()
            if explanation:
                current = _normalize_title(" ".join(bullets))
                if _normalize_title(explanation) not in current:
                    bullets.append(explanation)
        per_page = 4 if definition else theme.MAX_BULLETS_PER_PAGE
        chunks = _chunk_bullets(
            bullets,
            max_bullets=per_page,
            max_chars=theme.MAX_BODY_CHARS_PER_PAGE,
        )
        if not chunks:
            return

        for page_index, chunk in enumerate(chunks):
            slide = self._new_page(kind)
            page_title = title if page_index == 0 else f"{title}（续）"
            self._add_title(slide, page_title, kind)

            body_y = 1.78
            if page_index == 0 and definition:
                self._add_card(
                    slide,
                    theme.MARGIN_X_IN + 0.20,
                    1.70,
                    theme.CONTENT_WIDTH_IN - 0.40,
                    1.38,
                    fill=theme.BLUE_SOFT,
                )
                self._add_rect(
                    slide,
                    theme.MARGIN_X_IN + 0.20,
                    1.70,
                    0.07,
                    1.38,
                    theme.PRIMARY,
                    line=False,
                )
                self._add_text(
                    slide,
                    theme.MARGIN_X_IN + 0.42,
                    1.84,
                    1.1,
                    0.30,
                    "定义",
                    size=13,
                    color=theme.PRIMARY,
                    bold=True,
                )
                self._add_text(
                    slide,
                    theme.MARGIN_X_IN + 0.42,
                    2.12,
                    theme.CONTENT_WIDTH_IN - 1.05,
                    0.82,
                    definition,
                    size=theme.DEFINITION_SIZE,
                    color=theme.TEXT,
                )
                body_y = 3.35

            self._add_bullets(
                slide,
                theme.MARGIN_X_IN + 0.20,
                body_y,
                theme.CONTENT_WIDTH_IN - 0.40,
                6.10 - body_y,
                chunk,
            )
            self._add_timestamp_chips(slide, kps, y=6.30)
            notes = self._notes_for_slide(source_slide, kps)
            self._add_notes(slide, notes)

    def _add_formula_page(
        self,
        source_slide: PptSlide,
        kps: Sequence[KnowledgePoint],
    ) -> None:
        lines = [item.strip() for item in source_slide.bullets if item.strip()]
        if not lines:
            lines = _points_as_bullets(kps)
        if not lines:
            return

        slide = self._new_page("formula")
        self._add_title(slide, source_slide.title.strip(), "formula")
        self._add_card(
            slide,
            theme.MARGIN_X_IN + 0.70,
            1.78,
            theme.CONTENT_WIDTH_IN - 1.40,
            2.10,
            fill=theme.WHITE,
            line=theme.PRIMARY,
        )
        self._add_text(
            slide,
            theme.MARGIN_X_IN + 0.95,
            1.98,
            theme.CONTENT_WIDTH_IN - 1.90,
            1.70,
            lines[0],
            size=theme.FORMULA_SIZE,
            color=theme.PRIMARY_DARK,
            font=theme.FONT_MATH,
            anchor=MSO_ANCHOR.MIDDLE,
            align=PP_ALIGN.CENTER,
        )
        rest = lines[1:]
        if rest:
            self._add_card(
                slide,
                theme.MARGIN_X_IN + 0.20,
                4.10,
                theme.CONTENT_WIDTH_IN - 0.40,
                1.95,
                fill=theme.SURFACE,
            )
            self._add_text(
                slide,
                theme.MARGIN_X_IN + 0.45,
                4.24,
                theme.CONTENT_WIDTH_IN - 0.90,
                1.65,
                "\n".join(rest),
                size=19,
                color=theme.TEXT,
            )
        self._add_timestamp_chips(slide, kps, y=6.30)
        self._add_notes(slide, self._notes_for_slide(source_slide, kps))

    # ------------------------------------------------------------------
    # 未被 ppt.slides 覆盖的知识点
    # ------------------------------------------------------------------

    def _add_fallback_knowledge_pages(self) -> None:
        remaining = [
            point
            for point in self.content.knowledge_points
            if point.id not in self._covered_kp_ids
        ]
        if not remaining:
            return

        by_id = {point.id: point for point in remaining}
        consumed: set[str] = set()
        for section in self.content.outline:
            ids = [kid for kid in section.knowledge_point_ids if kid in by_id]
            pending = [by_id[kid] for kid in ids if kid not in consumed]
            if not pending:
                continue
            for chunk in _chunks(pending, 2):
                self._add_kp_group_page(
                    chunk,
                    title=section.title if len(chunk) > 1 else chunk[0].name,
                    section_summary=section.summary if len(chunk) > 1 else "",
                )
                consumed.update(point.id for point in chunk)

        for point in remaining:
            if point.id in consumed:
                continue
            self._add_kp_group_page([point], title=point.name)
            consumed.add(point.id)

    def _add_kp_group_page(
        self,
        points: Sequence[KnowledgePoint],
        *,
        title: str,
        section_summary: str = "",
    ) -> None:
        slide = self._new_page("knowledge")
        self._add_title(slide, title, "knowledge")
        if section_summary.strip():
            self._add_text(
                slide,
                theme.MARGIN_X_IN + 0.20,
                1.68,
                theme.CONTENT_WIDTH_IN - 0.40,
                0.42,
                section_summary,
                size=17,
                color=theme.MUTED,
            )
            card_y = 2.18
        else:
            card_y = 1.75

        if len(points) == 1:
            point = points[0]
            self._add_card(
                slide,
                theme.MARGIN_X_IN + 0.20,
                card_y,
                theme.CONTENT_WIDTH_IN - 0.40,
                1.35,
                fill=theme.BLUE_SOFT,
            )
            self._add_text(
                slide,
                theme.MARGIN_X_IN + 0.44,
                card_y + 0.16,
                1.1,
                0.28,
                "定义",
                size=13,
                color=theme.PRIMARY,
                bold=True,
            )
            self._add_text(
                slide,
                theme.MARGIN_X_IN + 0.44,
                card_y + 0.46,
                theme.CONTENT_WIDTH_IN - 1.10,
                0.78,
                point.definition,
                size=21,
                color=theme.TEXT,
            )
            if point.explanation.strip():
                self._add_text(
                    slide,
                    theme.MARGIN_X_IN + 0.44,
                    card_y + 1.62,
                    theme.CONTENT_WIDTH_IN - 1.10,
                    2.2,
                    point.explanation,
                    size=20,
                    color=theme.TEXT,
                )
            self._add_timestamp_chips(slide, [point], y=6.30)
            self._add_notes(slide, _evidence_notes([point]))
            return

        # 两个关联知识点并排，避免机械地“一知识点一页”。
        card_w = (theme.CONTENT_WIDTH_IN - 0.45) / 2
        for index, point in enumerate(points[:2]):
            x = theme.MARGIN_X_IN + 0.20 + index * (card_w + 0.25)
            self._add_card(slide, x, card_y, card_w, 4.1, fill=theme.SURFACE)
            self._add_rect(slide, x, card_y, 0.06, 4.1, theme.TEAL, line=False)
            self._add_text(
                slide,
                x + 0.22,
                card_y + 0.18,
                card_w - 0.44,
                0.55,
                point.name,
                size=21,
                color=theme.TEAL,
                bold=True,
            )
            self._add_text(
                slide,
                x + 0.22,
                card_y + 0.82,
                card_w - 0.44,
                1.0,
                point.definition,
                size=18,
                color=theme.TEXT,
            )
            if point.explanation.strip():
                self._add_text(
                    slide,
                    x + 0.22,
                    card_y + 1.92,
                    card_w - 0.44,
                    1.75,
                    point.explanation,
                    size=18,
                    color=theme.TEXT,
                )
        self._add_timestamp_chips(slide, points, y=6.30)
        self._add_notes(slide, _evidence_notes(points))

    # ------------------------------------------------------------------
    # 练习 / 易错 / 小结
    # ------------------------------------------------------------------

    def _add_quiz_pages(self) -> None:
        if not self.content.quiz or self._has_practice_slide:
            return
        for quiz in self.content.quiz:
            self._add_quiz_page(quiz)

    def _add_quiz_page(self, quiz: QuizItem) -> None:
        slide = self._new_page("practice")
        self._add_title(slide, "课堂练习", "practice")
        type_label = _quiz_type_label(quiz.type)
        self._add_text(
            slide,
            theme.MARGIN_X_IN + 0.20,
            1.64,
            6.0,
            0.30,
            f"{type_label} · 难度 {quiz.difficulty}/5",
            size=14,
            color=theme.PURPLE,
            bold=True,
        )
        self._add_text(
            slide,
            theme.MARGIN_X_IN + 0.20,
            2.02,
            theme.CONTENT_WIDTH_IN - 0.40,
            1.05,
            quiz.stem,
            size=22,
            color=theme.TEXT,
        )

        options = list(quiz.options)
        if options:
            columns = 2
            rows = (len(options) + columns - 1) // columns
            start_y = 3.20
            row_h = min(0.72, 3.2 / max(rows, 1))
            option_w = (theme.CONTENT_WIDTH_IN - 0.40) / 2 - 0.15
            for index, option in enumerate(options):
                col = index % columns
                row = index // columns
                x = theme.MARGIN_X_IN + 0.20 + col * (option_w + 0.30)
                y = start_y + row * row_h
                self._add_card(slide, x, y, option_w, 0.52, fill=theme.SURFACE)
                self._add_text(
                    slide,
                    x + 0.12,
                    y + 0.08,
                    0.42,
                    0.34,
                    option.key,
                    size=16,
                    color=theme.PRIMARY,
                    bold=True,
                )
                self._add_text(
                    slide,
                    x + 0.55,
                    y + 0.06,
                    option_w - 0.67,
                    0.40,
                    option.text,
                    size=18,
                    color=theme.TEXT,
                )
        else:
            self._add_card(
                slide,
                theme.MARGIN_X_IN + 0.20,
                3.20,
                theme.CONTENT_WIDTH_IN - 0.40,
                1.40,
                fill=theme.SURFACE,
            )
            self._add_text(
                slide,
                theme.MARGIN_X_IN + 0.44,
                3.40,
                theme.CONTENT_WIDTH_IN - 1.0,
                0.42,
                "请在课堂完成作答。",
                size=18,
                color=theme.MUTED,
            )

        linked = self._linked_points([quiz.knowledge_point_id])
        self._add_timestamp_chips(slide, linked, y=6.30)
        answer_notes = f"答案：{quiz.answer}"
        if quiz.explanation.strip():
            answer_notes += f"\n解析：{quiz.explanation.strip()}"
        self._add_notes(slide, answer_notes)

    def _add_misconception_pages(self) -> None:
        pairs = list(self.content.misconceptions)
        if not pairs or self._has_misconception_slide:
            return
        for page_index, chunk in enumerate(
            _chunks(pairs, theme.MAX_MISCONCEPTIONS_PER_PAGE)
        ):
            slide = self._new_page("misconception")
            title = "易错点" if page_index == 0 else "易错点（续）"
            self._add_title(slide, title, "misconception")
            self._add_text(
                slide,
                0.85,
                1.68,
                5.5,
                0.32,
                "错误理解",
                size=16,
                color=theme.RED,
                bold=True,
            )
            self._add_text(
                slide,
                7.05,
                1.68,
                5.4,
                0.32,
                "正确理解",
                size=16,
                color=theme.TEAL,
                bold=True,
            )
            for index, pair in enumerate(chunk):
                y = 2.08 + index * 1.50
                self._add_card(
                    slide,
                    0.65,
                    y,
                    5.75,
                    1.20,
                    fill=theme.RED_SOFT,
                    line=theme.RED,
                )
                self._add_text(
                    slide,
                    0.86,
                    y + 0.16,
                    5.30,
                    0.88,
                    pair.misconception,
                    size=18,
                    color=theme.TEXT,
                )
                self._add_card(
                    slide,
                    6.93,
                    y,
                    5.75,
                    1.20,
                    fill=theme.MINT,
                    line=theme.TEAL,
                )
                self._add_text(
                    slide,
                    7.14,
                    y + 0.16,
                    5.30,
                    0.88,
                    pair.correction,
                    size=18,
                    color=theme.TEXT,
                )

    def _add_summary_pages(self) -> None:
        summary = self.content.summary.strip()
        if not summary:
            return
        chunks = _chunk_text(summary, 200)
        for page_index, chunk in enumerate(chunks):
            slide = self._new_page("summary")
            title = "本节小结" if page_index == 0 else "本节小结（续）"
            self._add_title(slide, title, "summary")
            self._add_card(
                slide,
                0.65,
                1.78,
                7.55,
                4.35,
                fill=theme.MINT,
                line=theme.TEAL,
            )
            self._add_text(
                slide,
                0.92,
                1.98,
                7.0,
                3.9,
                chunk,
                size=21,
                color=theme.TEXT,
            )
            if page_index == 0:
                self._add_text(
                    slide,
                    8.55,
                    1.80,
                    4.2,
                    0.34,
                    "知识清单",
                    size=16,
                    color=theme.PRIMARY,
                    bold=True,
                )
                for index, point in enumerate(self.content.knowledge_points[:7]):
                    y = 2.25 + index * 0.52
                    self._add_text(
                        slide,
                        8.55,
                        y,
                        0.35,
                        0.32,
                        "•",
                        size=16,
                        color=theme.TEAL,
                        bold=True,
                    )
                    self._add_text(
                        slide,
                        8.85,
                        y,
                        3.65,
                        0.38,
                        point.name,
                        size=17,
                        color=theme.TEXT,
                    )

    # ------------------------------------------------------------------
    # 基础绘制工具
    # ------------------------------------------------------------------

    @staticmethod
    def _set_run_font(
        run,
        *,
        size: int,
        color: RGBColor,
        bold: bool = False,
        font: str = theme.FONT_CN,
    ) -> None:
        run.font.name = font
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
        rPr = run._r.get_or_add_rPr()
        ea = rPr.find(qn("a:ea"))
        if ea is None:
            ea = etree.SubElement(rPr, qn("a:ea"))
        ea.set("typeface", font)

    def _add_text(
        self,
        slide,
        x: float,
        y: float,
        w: float,
        h: float,
        text: str,
        *,
        size: int,
        color: RGBColor,
        bold: bool = False,
        font: str = theme.FONT_CN,
        align=PP_ALIGN.LEFT,
        anchor=MSO_ANCHOR.TOP,
        line_spacing: float = 1.22,
    ):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.auto_size = MSO_AUTO_SIZE.NONE
        tf.vertical_anchor = anchor
        tf.margin_left = Inches(0)
        tf.margin_right = Inches(0)
        tf.margin_top = Inches(0)
        tf.margin_bottom = Inches(0)
        tf.clear()
        p = tf.paragraphs[0]
        p.alignment = align
        p.line_spacing = line_spacing
        run = p.add_run()
        run.text = text
        self._set_run_font(run, size=size, color=color, bold=bold, font=font)
        return box

    def _add_bullets(
        self,
        slide,
        x: float,
        y: float,
        w: float,
        h: float,
        bullets: Sequence[str],
    ) -> None:
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.auto_size = MSO_AUTO_SIZE.NONE
        tf.vertical_anchor = MSO_ANCHOR.TOP
        tf.margin_left = Inches(0)
        tf.margin_right = Inches(0)
        tf.margin_top = Inches(0)
        tf.margin_bottom = Inches(0)
        tf.clear()
        for index, bullet in enumerate(bullets):
            p = tf.paragraphs[0] if index == 0 else tf.add_paragraph()
            p.alignment = PP_ALIGN.LEFT
            p.line_spacing = 1.22
            p.space_after = Pt(7)
            run = p.add_run()
            run.text = f"• {bullet}"
            self._set_run_font(
                run,
                size=20 if len(bullet) <= 45 else 18,
                color=theme.TEXT,
            )

    def _add_card(
        self,
        slide,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        fill: RGBColor,
        line: RGBColor = theme.BORDER,
    ) -> None:
        shape = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(x),
            Inches(y),
            Inches(w),
            Inches(h),
        )
        self._strip_shape_style(shape)
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
        shape.line.color.rgb = line
        shape.line.width = Pt(theme.LINE_WIDTH_PT)
        shape.shadow.inherit = False

    def _add_rect(
        self,
        slide,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: RGBColor,
        *,
        line: bool = False,
    ) -> None:
        shape = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(x),
            Inches(y),
            Inches(w),
            Inches(h),
        )
        self._strip_shape_style(shape)
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
        if line:
            shape.line.color.rgb = fill
        else:
            shape.line.fill.background()
        shape.shadow.inherit = False

    def _add_line(
        self,
        slide,
        x: float,
        y: float,
        w: float,
        *,
        color: RGBColor = theme.BORDER,
        width: float = theme.LINE_WIDTH_PT,
    ) -> None:
        shape = slide.shapes.add_shape(
            MSO_SHAPE.RECTANGLE,
            Inches(x),
            Inches(y),
            Inches(w),
            Inches(0.012),
        )
        self._strip_shape_style(shape)
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()
        shape.shadow.inherit = False

    @staticmethod
    def _strip_shape_style(shape) -> None:
        """移除主题样式引用，避免渲染器回退到默认阴影/3D 效果。"""
        style = shape._element.find(qn("p:style"))
        if style is not None:
            shape._element.remove(style)

    def _add_timestamp_chips(
        self,
        slide,
        points: Sequence[KnowledgePoint],
        *,
        y: float,
    ) -> None:
        if not points:
            return
        x = theme.MARGIN_X_IN + 0.20
        for point in points[:3]:
            text = f"视频 {_fmt_time(point.start_sec)}–{_fmt_time(point.end_sec)}"
            width = min(2.3, 0.30 + len(text) * 0.115)
            if x + width > theme.SLIDE_WIDTH_IN - theme.MARGIN_X_IN:
                break
            self._add_card(
                slide,
                x,
                y,
                width,
                0.32,
                fill=theme.SURFACE,
                line=theme.BORDER,
            )
            self._add_text(
                slide,
                x + 0.12,
                y + 0.07,
                width - 0.24,
                0.20,
                text,
                size=11,
                color=theme.MUTED,
            )
            x += width + 0.12

    def _notes_for_slide(
        self,
        source_slide: PptSlide,
        kps: Sequence[KnowledgePoint],
    ) -> str:
        parts: list[str] = []
        if source_slide.speaker_notes.strip():
            parts.append(source_slide.speaker_notes.strip())
        for point in kps:
            if point.evidence.quote.strip():
                parts.append(
                    f"{point.name} 证据：{point.evidence.quote.strip()}"
                )
        for stage in self.content.lecture_plan.stages:
            if not stage.knowledge_point_ids:
                continue
            if any(point.id in stage.knowledge_point_ids for point in kps):
                stage_parts = [f"教学阶段：{stage.name}（{stage.duration_min} 分钟）"]
                if stage.teacher_actions:
                    stage_parts.append("教师：" + "；".join(stage.teacher_actions))
                if stage.student_actions:
                    stage_parts.append("学生：" + "；".join(stage.student_actions))
                if stage.key_questions:
                    stage_parts.append("提问：" + "；".join(stage.key_questions))
                if stage.focus:
                    stage_parts.append("讲解重点：" + stage.focus)
                if stage.transition:
                    stage_parts.append("教学衔接：" + stage.transition)
                parts.append("\n".join(stage_parts))
        return "\n\n".join(parts)

    @staticmethod
    def _add_notes(slide, text: str) -> None:
        if text.strip():
            slide.notes_slide.notes_text_frame.text = text[:4000]


# ---------------------------------------------------------------------------
# 纯函数辅助
# ---------------------------------------------------------------------------


def _chunks(items: Sequence, size: int) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


def _chunk_bullets(
    bullets: Sequence[str],
    *,
    max_bullets: int,
    max_chars: int,
) -> list[list[str]]:
    result: list[list[str]] = []
    current: list[str] = []
    chars = 0
    for raw_bullet in bullets:
        raw_bullet = raw_bullet.strip()
        if not raw_bullet:
            continue
        for bullet in _split_long_text(raw_bullet, limit=180):
            if current and (len(current) >= max_bullets or chars + len(bullet) > max_chars):
                result.append(current)
                current = []
                chars = 0
            current.append(bullet)
            chars += len(bullet)
    if current:
        result.append(current)
    return result


def _split_long_text(text: str, *, limit: int) -> list[str]:
    """把超长单条文本切成仍可读的片段，不丢弃任何字符。"""
    text = text.strip()
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for char in text:
        current += char
        hard_limit = len(current) >= int(limit * 1.5)
        if len(current) >= limit and (char in "。！？；，、\n" or hard_limit):
            parts.append(current.strip())
            current = ""
    if current.strip():
        parts.append(current.strip())
    return parts


def _chunk_text(text: str, max_chars: int) -> list[str]:
    text = text.strip()
    if not text:
        return []
    max_chars = max(40, max_chars)
    parts: list[str] = []
    current = ""
    for char in text:
        current += char
        hard_limit = len(current) >= int(max_chars * 1.3)
        if len(current) >= max_chars and (char in "。！？；\n" or hard_limit):
            parts.append(current.strip())
            current = ""
    if current.strip():
        parts.append(current.strip())
    return parts or [text]


def _fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _normalize_title(title: str) -> str:
    return re.sub(r"\s+", "", title)


_STRUCTURAL_TITLES = {
    "封面",
    "学习目标",
    "教学目标",
    "课程目标",
    "目录",
    "教学大纲",
    "本节目录",
    "小结",
    "总结",
    "课堂总结",
    "回顾",
}


def _is_structural_title(title: str) -> bool:
    """只把完整的结构页标题视为结构页，避免误伤“回顾：xx”等正文。"""
    normalized = _normalize_title(title)
    return normalized in _STRUCTURAL_TITLES or any(
        normalized == f"{token}（续）" for token in _STRUCTURAL_TITLES
    )


def _is_practice_title(title: str) -> bool:
    normalized = _normalize_title(title)
    return any(token in normalized for token in ("课堂练习", "练习", "习题", "测验"))


def _is_practice_hint(hint: str) -> bool:
    return any(token in hint for token in ("练习", "习题", "测验", "作答"))


def _is_misconception_title(title: str) -> bool:
    normalized = _normalize_title(title)
    return any(token in normalized for token in ("易错", "常见错误", "错误辨析"))


def _is_misconception_hint(hint: str) -> bool:
    return any(token in hint for token in ("易错", "常见错误", "错误辨析"))


def _is_formula(slide: PptSlide) -> bool:
    text = f"{slide.title} {slide.visual_hint}"
    return any(token in text for token in ("公式", "定理", "法则"))


def _points_as_bullets(points: Sequence[KnowledgePoint]) -> list[str]:
    bullets: list[str] = []
    for point in points:
        if point.definition.strip():
            bullets.append(f"{point.name}：{point.definition.strip()}")
        if point.explanation.strip():
            bullets.append(point.explanation.strip())
    return bullets


def _evidence_notes(points: Sequence[KnowledgePoint]) -> str:
    parts: list[str] = []
    for point in points:
        if point.evidence.quote.strip():
            parts.append(f"{point.name} 证据：{point.evidence.quote.strip()}")
    return "\n\n".join(parts)


def _quiz_type_label(quiz_type: str) -> str:
    return {
        "single_choice": "单选题",
        "multiple_choice": "多选题",
        "true_false": "判断题",
        "short_answer": "简答题",
    }.get(quiz_type, "课堂练习")
