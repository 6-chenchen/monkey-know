"""把 SlideDeck 的原始页面截图生成为图片版 PPTX。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from app.core import ppt_theme as theme
from app.core.slide_schemas import SlideDeck, SlidePage


class SlidePptError(Exception):
    """图片版 PPT 生成失败。"""


def original_output_name(video_id: str) -> str:
    return f"{video_id}-original-slides.pptx"


def _fmt_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def build_original_ppt(
    deck: SlideDeck,
    *,
    project_root: str | Path,
    slides_dir: str | Path,
    output_path: str | Path | None = None,
    output_dir: str | Path | None = None,
    overwrite: bool = False,
) -> Path:
    if not deck.pages:
        raise SlidePptError("SlideDeck 没有页面")
    root = Path(project_root).resolve()
    slides_root = Path(slides_dir).resolve()
    if output_path is None:
        if output_dir is None:
            raise SlidePptError("未指定输出路径")
        path = Path(output_dir) / original_output_name(deck.video_id)
    else:
        path = Path(output_path)
    path = path.expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if path.exists() and not overwrite:
        raise FileExistsError(f"原始截图 PPT 已存在: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)

    prs = Presentation()
    prs.slide_width = Inches(theme.SLIDE_WIDTH_IN)
    prs.slide_height = Inches(theme.SLIDE_HEIGHT_IN)
    blank = prs.slide_layouts[6]
    page_w = theme.SLIDE_WIDTH_IN
    page_h = theme.SLIDE_HEIGHT_IN
    margin = 0.35
    footer_h = 0.45
    image_max_w = page_w - 2 * margin
    image_max_h = page_h - 2 * margin - footer_h

    for page in deck.pages:
        image = (root / page.image_path).resolve()
        try:
            image.relative_to(slides_root)
        except ValueError:
            raise SlidePptError(f"页面图片路径越界: {page.page_id}") from None
        if not image.is_file():
            raise SlidePptError(f"页面图片不存在: {page.page_id}")

        with Image.open(image) as im:
            img_w, img_h = im.size
        if img_w <= 0 or img_h <= 0:
            raise SlidePptError(f"页面图片尺寸无效: {page.page_id}")
        scale = min(image_max_w / img_w, image_max_h / img_h)
        width = img_w * scale
        height = img_h * scale
        left = (page_w - width) / 2
        top = margin + (image_max_h - height) / 2

        slide = prs.slides.add_slide(blank)
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = theme.BACKGROUND
        picture = slide.shapes.add_picture(
            str(image),
            Inches(left),
            Inches(top),
            width=Inches(width),
            height=Inches(height),
        )
        picture.name = f"original-slide-{page.page_index:04d}"

        _add_label(
            slide,
            "原课件截图",
            left=margin,
            top=page_h - footer_h - 0.02,
            color=theme.PRIMARY,
            bold=True,
        )
        _add_label(
            slide,
            f"视频时间 {_fmt_time(page.timestamp)} · 页面 {page.page_index}",
            left=page_w - margin - 3.2,
            top=page_h - footer_h - 0.02,
            color=theme.MUTED,
            width=3.2,
            align=PP_ALIGN.RIGHT,
        )

    prs.save(str(path))
    return path


def _add_label(
    slide,
    text: str,
    *,
    left: float,
    top: float,
    color: RGBColor,
    width: float = 2.4,
    bold: bool = False,
    align: PP_ALIGN = PP_ALIGN.LEFT,
) -> None:
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(0.3))
    box.name = "original-source-label"
    box.text_frame.clear()
    para = box.text_frame.paragraphs[0]
    para.alignment = align
    run = para.add_run()
    run.text = text
    run.font.name = theme.FONT_CN
    run.font.size = Pt(theme.FOOTER_SIZE)
    run.font.bold = bold
    run.font.color.rgb = color
