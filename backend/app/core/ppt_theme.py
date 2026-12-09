"""猴知了 PPTX 视觉主题。

只放视觉 token，不放页面逻辑。所有颜色、字号、间距以这里为准。
"""

from pptx.dml.color import RGBColor


# ---------------------------------------------------------------------------
# 画布
# ---------------------------------------------------------------------------

SLIDE_WIDTH_IN = 13.333
SLIDE_HEIGHT_IN = 7.5

MARGIN_X_IN = 0.65
MARGIN_TOP_IN = 0.40
MARGIN_BOTTOM_IN = 0.35

TITLE_Y_IN = 0.62
TITLE_H_IN = 0.72
KICKER_Y_IN = 0.36
KICKER_H_IN = 0.24
RULE_Y_IN = 1.38
CONTENT_Y_IN = 1.60
CONTENT_BOTTOM_IN = 6.78
FOOTER_Y_IN = 7.02
FOOTER_H_IN = 0.28

CONTENT_WIDTH_IN = SLIDE_WIDTH_IN - 2 * MARGIN_X_IN
CONTENT_HEIGHT_IN = CONTENT_BOTTOM_IN - CONTENT_Y_IN


# ---------------------------------------------------------------------------
# 颜色
# ---------------------------------------------------------------------------

PRIMARY = RGBColor(0x17, 0x4A, 0x7E)
PRIMARY_DARK = RGBColor(0x0F, 0x2F, 0x52)
TEAL = RGBColor(0x0F, 0x76, 0x6E)
AMBER = RGBColor(0xB4, 0x53, 0x09)
RED = RGBColor(0xB4, 0x23, 0x18)
PURPLE = RGBColor(0x6D, 0x5B, 0xD0)
GREEN = RGBColor(0x15, 0x80, 0x3D)

TEXT = RGBColor(0x1F, 0x29, 0x33)
MUTED = RGBColor(0x5F, 0x6B, 0x73)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BACKGROUND = RGBColor(0xFF, 0xFF, 0xFF)
SURFACE = RGBColor(0xF7, 0xFA, 0xF9)
MINT = RGBColor(0xE8, 0xF5, 0xEF)
BLUE_SOFT = RGBColor(0xE8, 0xF1, 0xF9)
AMBER_SOFT = RGBColor(0xFE, 0xF3, 0xC7)
RED_SOFT = RGBColor(0xFE, 0xEC, 0xEA)
PURPLE_SOFT = RGBColor(0xEE, 0xEC, 0xFB)
BORDER = RGBColor(0xD8, 0xE3, 0xDF)


# ---------------------------------------------------------------------------
# 字体
# ---------------------------------------------------------------------------

FONT_CN = "Microsoft YaHei"
FONT_MATH = "Cambria Math"

TITLE_SIZE = 28
COVER_TITLE_SIZE = 40
SECTION_NUMBER_SIZE = 84
KICKER_SIZE = 13
BODY_SIZE = 21
BODY_SMALL_SIZE = 18
DEFINITION_SIZE = 22
FORMULA_SIZE = 30
LABEL_SIZE = 14
FOOTER_SIZE = 10
NOTE_SIZE = 12


# ---------------------------------------------------------------------------
# 排版约束
# ---------------------------------------------------------------------------

MAX_BULLETS_PER_PAGE = 6
MAX_BODY_CHARS_PER_PAGE = 420
MAX_OBJECTIVES_PER_PAGE = 4
MAX_OUTLINE_ROWS_PER_PAGE = 6
MAX_MISCONCEPTIONS_PER_PAGE = 3
CARD_RADIUS_IN = 0.08
LINE_WIDTH_PT = 0.75
TEXT_MARGIN_IN = 0.16

PAGE_TYPE_LABELS = {
    "cover": "封面",
    "objectives": "学习目标",
    "outline": "目录",
    "knowledge": "知识点讲解",
    "formula": "公式/定理",
    "practice": "课堂练习",
    "misconception": "易错点",
    "summary": "本节小结",
}
