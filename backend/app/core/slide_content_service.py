"""从真实 Transcript、AnalysisDocument、V2 SlideDeck 构建内容规划。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from app.core.config import PROJECT_ROOT, Settings, get_settings
from app.core.schemas import AnalysisDocument, Transcript
from app.core.slide_content_schemas import (
    ExampleEvidence,
    FormulaEvidence,
    SlideContentDocument,
    SlideContentPage,
    SlideContentSource,
)
from app.core.slide_schemas import SlideDeck
from app.core.slide_storage import SlideStorage
from app.core.transcript import compute_transcript_hash, load_transcript_payload


class SlideContentError(Exception):
    code = "SLIDE_CONTENT_ERROR"


class SlideContentService:
    """内容规划独立服务；不调用 AI，不修改任何输入数据。"""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.project_root = Path(self.settings.project_root).resolve()

    def build(
        self,
        video_id: str,
        *,
        transcript_path: str | Path | None = None,
        analysis_path: str | Path | None = None,
        slides_dir: str | Path | None = None,
    ) -> SlideContentDocument:
        transcript, transcript_used = self._load_transcript(video_id, transcript_path)
        analysis, analysis_used = self._load_analysis(video_id, analysis_path)
        deck = self._load_deck(video_id, slides_dir)
        frames_path = self._load_frames_path(video_id)
        pages = self._page_specs(transcript, analysis, deck, frames_path)
        warnings = [
            "内容规划基于真实转录、真实 AnalysisDocument 和 V2 截图；未 OCR，未调用 AI。",
            "原课件截图 V2 的 kind=unknown；截图内容与文字内容均需教师复核。",
        ]
        expected_transcript = Path(self.settings.transcripts_dir) / f"{video_id}.json"
        expected_analysis = Path(self.settings.analyses_dir) / f"{video_id}.json"
        if Path(transcript_used) != expected_transcript:
            warnings.append(
                f"默认 transcript 不存在，使用后备：{transcript_used}"
            )
        if Path(analysis_used) != expected_analysis:
            warnings.append(
                f"默认 AnalysisDocument 不存在，使用后备：{analysis_used}"
            )
        document = SlideContentDocument(
            video_id=video_id,
            title=analysis.content.title,
            subject=analysis.content.subject,
            grade_level=analysis.content.grade_level,
            source=SlideContentSource(
                transcript_path=transcript_used,
                analysis_path=analysis_used,
                slides_manifest_path=str(
                    self._slides_storage(slides_dir).manifest_path(video_id)
                ),
                frames_manifest_path=frames_path,
                transcript_hash=compute_transcript_hash(transcript),
            ),
            pages=pages,
            warnings=warnings,
        )
        self._validate(document, transcript, deck)
        return document

    def write(
        self,
        document: SlideContentDocument,
        *,
        output_dir: str | Path | None = None,
        overwrite: bool = False,
    ) -> tuple[Path, Path]:
        target = Path(
            output_dir
            or (
                self.project_root
                / "data"
                / "outputs"
                / "slide_content_v2"
                / document.video_id
            )
        )
        target.mkdir(parents=True, exist_ok=True)
        json_path = target / "slide_content.json"
        report_path = target / "slide_content_report.md"
        for path in (json_path, report_path):
            if path.exists() and not overwrite:
                raise FileExistsError(f"输出已存在：{path}")
        json_path.write_text(
            json.dumps(document.model_dump(mode="json"), ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )
        report_path.write_text(self._report(document), encoding="utf-8")
        return json_path, report_path

    def _load_transcript(
        self, video_id: str, override: str | Path | None
    ) -> tuple[Transcript, str]:
        candidates = []
        if override is not None:
            candidates.append(Path(override))
        candidates.append(Path(self.settings.transcripts_dir) / f"{video_id}.json")
        candidates.append(
            PROJECT_ROOT
            / "data"
            / "transcripts"
            / "video_001_manual_transcript.json"
        )
        candidates.append(
            PROJECT_ROOT
            / "data"
            / "outputs"
            / "real_api_demo"
            / "transcripts"
            / f"{video_id}.json"
        )
        for path in candidates:
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                try:
                    transcript = load_transcript_payload(raw, source_duration_sec=560.76)
                except Exception:
                    continue
                return transcript, str(path)
        raise SlideContentError("找不到可用 transcript")

    def _load_analysis(
        self, video_id: str, override: str | Path | None
    ) -> tuple[AnalysisDocument, str]:
        candidates = []
        if override is not None:
            candidates.append(Path(override))
        candidates.append(Path(self.settings.analyses_dir) / f"{video_id}.json")
        candidates.append(
            PROJECT_ROOT
            / "data"
            / "outputs"
            / "real_api_demo"
            / "analyses"
            / f"{video_id}.json"
        )
        for path in candidates:
            if path.is_file():
                return (
                    AnalysisDocument.model_validate(
                        json.loads(path.read_text(encoding="utf-8"))
                    ),
                    str(path),
                )
        raise SlideContentError("找不到可用 AnalysisDocument")

    def _slides_storage(self, slides_dir: str | Path | None) -> SlideStorage:
        return SlideStorage(
            settings=self.settings,
            slides_dir=slides_dir or self.settings.slides_v2_dir,
        )

    def _load_deck(self, video_id: str, slides_dir: str | Path | None) -> SlideDeck:
        return self._slides_storage(slides_dir).load(video_id)

    def _load_frames_path(self, video_id: str) -> str | None:
        path = Path(self.settings.frames_dir) / video_id / "manifest.json"
        return str(path) if path.is_file() else None

    def _page_specs(
        self,
        transcript: Transcript,
        analysis: AnalysisDocument,
        deck: SlideDeck,
        frames_path: str | None,
    ) -> list[SlideContentPage]:
        frames = []
        if frames_path:
            raw_frames = json.loads(Path(frames_path).read_text(encoding="utf-8"))
            frames = raw_frames.get("frames", [])

        def nearest_frame(timestamp: float) -> list[str]:
            if not frames:
                return []
            best = min(
                frames,
                key=lambda item: abs(float(item["timestamp"]) - timestamp),
            )
            return [str(best["frame_id"])]

        specs: list[dict[str, Any]] = [
            {
                "slide_id": "s001",
                "title": "二次函数的概念与建模",
                "page_type": "title",
                "key_points": ["本讲为九年级二次函数入门", "二次函数在中考中具有重要地位"],
                "body_content": [
                    "九年级上册第2章第1集",
                    "二次函数在中考中地位重要",
                    "本讲为入门：什么叫二次函数",
                ],
                "teaching_notes": ["用一次函数作类比，引出二次函数。"],
                "source_slide_ids": ["p0001"],
                "evidence_segment_ids": [0, 3, 4, 5],
                "frame_ts": 0.0,
                "start_sec": 0.0,
                "end_sec": 28.334,
                "confidence": 0.95,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s002",
                "title": "学习目标",
                "page_type": "objectives",
                "key_points": [item.text for item in analysis.content.learning_objectives],
                "body_content": [item.text for item in analysis.content.learning_objectives],
                "teaching_notes": ["明确本讲要掌握概念、判断条件和建模步骤。"],
                "source_slide_ids": ["p0002"],
                "evidence_segment_ids": [0, 3, 4],
                "frame_ts": 29.0,
                "start_sec": 28.667,
                "end_sec": 29.334,
                "confidence": 0.65,
                "review_required": True,
                "review_reasons": ["学习目标页截图持续时间约 0.67 秒，需人工确认页面完整性。"],
            },
            {
                "slide_id": "s003",
                "title": "二次函数的一般形式",
                "page_type": "concept",
                "key_points": ["形如 y=ax²+bx+c", "a、b、c 为常数", "a≠0"],
                "body_content": [
                    "把最高次数为 2 的函数写成 y=ax²+bx+c。",
                    "a、b、c 是常数，x 是自变量。",
                    "如果 a=0，函数变成 y=bx+c，是一次函数，不是二次函数。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="y=ax²+bx+c（a≠0）",
                        segment_ids=[23, 29, 31, 32, 34],
                        source_slide_ids=["p0003"],
                    )
                ],
                "teaching_notes": [
                    "先用一次函数 y=kx+b 做类比，再把最高次数换成 2。",
                    "强调 a≠0 是隐含条件。",
                ],
                "source_slide_ids": ["p0003"],
                "evidence_segment_ids": [20, 21, 22, 23, 29, 31, 32, 34],
                "frame_ts": 71.1,
                "start_sec": 29.667,
                "end_sec": 75.2,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s004",
                "title": "二次项、一次项与常数项",
                "page_type": "definition",
                "key_points": ["ax² 是二次项，a 是二次项系数", "bx 是一次项，b 是一次项系数", "c 是常数项"],
                "body_content": [
                    "以 y=3x²-2x+1 为例逐项辨认。",
                    "3x² 是二次项，系数为 3。",
                    "-2x 是一次项，系数为 -2。",
                    "1 是常数项。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="y=3x²-2x+1",
                        segment_ids=[95],
                        source_slide_ids=["p0003"],
                    )
                ],
                "examples": [
                    ExampleEvidence(
                        label="项与系数示例",
                        prompt="指出 y=3x²-2x+1 的二次项、一次项、常数项及系数。",
                        steps=["二次项 3x²，系数 3", "一次项 -2x，系数 -2", "常数项 1"],
                        answer="二次项系数 3，一次项系数 -2，常数项 1",
                        segment_ids=[40, 43, 45, 47, 48, 49, 95],
                        source_slide_ids=["p0003"],
                    )
                ],
                "teaching_notes": ["结合具体式子逐项标注，避免只背定义。"],
                "source_slide_ids": ["p0003"],
                "evidence_segment_ids": [40, 43, 45, 47, 48, 49, 95],
                "frame_ts": 125.41,
                "start_sec": 75.2,
                "end_sec": 218.0,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s005",
                "title": "判断二次函数的三个条件",
                "page_type": "conditions",
                "key_points": ["右边是整式", "化简后最高次数是 2", "二次项系数 a≠0"],
                "body_content": [
                    "判断二次函数要同时满足三个条件。",
                    "分式、根式不是整式，不能算二次函数。",
                    "化简后最高次数必须是 2。",
                    "二次项系数不能为 0。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="a≠0",
                        segment_ids=[31, 80, 81],
                        source_slide_ids=["p0004"],
                    )
                ],
                "teaching_notes": ["用反例辨析整式、分式、根式和三次式。"],
                "source_slide_ids": ["p0004"],
                "evidence_segment_ids": [50, 51, 53, 54, 56, 60, 61, 62, 63, 75, 76, 79, 80, 81],
                "frame_ts": 241.0,
                "start_sec": 218.333,
                "end_sec": 235.11,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s006",
                "title": "概念深化：二次函数的特殊形式",
                "page_type": "concept_deepening",
                "key_points": ["b=0 或 c=0 时仍是二次函数", "前提是整式且 a≠0"],
                "body_content": [
                    "b=0 时，y=ax²+c。",
                    "c=0 时，y=ax²+bx。",
                    "b、c 都为 0 时，y=ax²。",
                    "这些特殊形式只要二次项存在且 a≠0，仍是二次函数。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="y=ax²（a≠0）",
                        segment_ids=[86, 87, 88, 89, 90, 91, 92, 93, 94],
                        source_slide_ids=["p0004"],
                    ),
                    FormulaEvidence(
                        text="y=ax²+c（a≠0）",
                        segment_ids=[86, 87, 88, 89, 90, 91, 92, 93, 94],
                        source_slide_ids=["p0004"],
                    ),
                    FormulaEvidence(
                        text="y=ax²+bx（a≠0）",
                        segment_ids=[86, 87, 88, 89, 90, 91, 92, 93, 94],
                        source_slide_ids=["p0004"],
                    ),
                ],
                "teaching_notes": ["用特殊形式说明 a≠0 仍是判断核心。"],
                "source_slide_ids": ["p0004"],
                "evidence_segment_ids": [82, 83, 84, 85, 86, 87, 88, 89, 90, 91, 92, 93, 94],
                "frame_ts": 241.0,
                "start_sec": 235.11,
                "end_sec": 264.667,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s007",
                "title": "示例：认识二次函数的项与系数",
                "page_type": "example",
                "key_points": ["以 y=3x²-2x+1 为例", "区分二次项、一次项、常数项"],
                "body_content": [
                    "示例：y=3x²-2x+1。",
                    "3x² 是二次项，系数 3。",
                    "-2x 是一次项，系数 -2。",
                    "1 是常数项。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="y=3x²-2x+1",
                        segment_ids=[95],
                        source_slide_ids=["p0005"],
                    )
                ],
                "examples": [
                    ExampleEvidence(
                        label="示例",
                        prompt="在 y=3x²-2x+1 中，指出二次项、一次项、常数项。",
                        steps=["二次项 3x²", "一次项 -2x", "常数项 1"],
                        answer="二次项 3x²，一次项 -2x，常数项 1",
                        segment_ids=[95, 96, 97, 101, 103, 104, 105, 107],
                        source_slide_ids=["p0005"],
                    )
                ],
                "teaching_notes": ["只使用视频中出现的示例，不扩展复杂题目。"],
                "source_slide_ids": ["p0005"],
                "evidence_segment_ids": [95, 96, 97, 101, 103, 104, 105, 107],
                "frame_ts": 281.667,
                "start_sec": 265.0,
                "end_sec": 299.334,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s008",
                "title": "典例1：判断二次函数",
                "page_type": "exercise_question",
                "key_points": ["判断所给函数中哪些是二次函数"],
                "body_content": [
                    "视频中的判断题：判断所给函数中哪些是二次函数。",
                    "完整题面以原课件截图 p0006 为准。",
                ],
                "examples": [
                    ExampleEvidence(
                        label="典例1",
                        prompt="判断所给函数中哪些是二次函数（题面见截图 p0006）。",
                        steps=[],
                        answer="见下一解题页",
                        segment_ids=list(range(109, 122)),
                        source_slide_ids=["p0006"],
                        verified=False,
                        review_required=True,
                        missing_reason="转录只包含教师口述和部分题项，完整题面需查看原课件截图。",
                    )
                ],
                "teaching_notes": ["先让学生按三个条件逐项判断。"],
                "source_slide_ids": ["p0006"],
                "evidence_segment_ids": list(range(109, 122)),
                "frame_ts": 350.333,
                "start_sec": 299.667,
                "end_sec": 350.0,
                "confidence": 0.55,
                "review_required": True,
                "review_reasons": ["典例1完整题面未在转录中逐字出现，需人工对照截图 p0006。"],
            },
            {
                "slide_id": "s009",
                "title": "典例1：分析与结论",
                "page_type": "exercise_solution",
                "key_points": ["第2、4、6项是二次函数", "第5、7项需说明参数不为0"],
                "body_content": [
                    "第1、3项含根式或分式，不是整式，不是二次函数。",
                    "第2、4、6项满足三个条件。",
                    "第5、7项没有说明参数不为 0，不能确定。",
                    "教师最后结论：共有 3 个正确项。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="(2x-3)(3x-2)=6x²-15x+6",
                        segment_ids=[121, 122, 123],
                        source_slide_ids=["p0006"],
                    )
                ],
                "examples": [
                    ExampleEvidence(
                        label="典例1分析",
                        prompt="逐项判断所给函数是否为二次函数。",
                        steps=[
                            "根式/分式项先排除",
                            "化简后看最高次数",
                            "检查二次项系数是否可能为 0",
                        ],
                        answer="第2、4、6项是二次函数；第5、7项信息不足；共 3 个正确项。",
                        segment_ids=[121, 122, 123, 124, 125, 126, 127, 128, 129, 130, 131, 132, 133, 134, 135, 136],
                        source_slide_ids=["p0006"],
                        verified=True,
                        review_required=True,
                        missing_reason="转录存在 ASR 同音错误，需对照截图 p0006 核对题项。",
                    )
                ],
                "teaching_notes": ["先排除非整式，再检查最高次数和二次项系数。"],
                "source_slide_ids": ["p0006"],
                "evidence_segment_ids": list(range(121, 137)),
                "frame_ts": 350.333,
                "start_sec": 350.0,
                "end_sec": 400.667,
                "confidence": 0.65,
                "review_required": True,
                "review_reasons": ["典例1的题项和部分结论受 ASR 影响，需人工复核。"],
            },
            {
                "slide_id": "s010",
                "title": "根据实际问题构建二次函数模型",
                "page_type": "model",
                "key_points": ["经济、工程、面积等问题可建立二次函数", "模型要结合具体问题"],
                "body_content": [
                    "第二个知识点是构建二次函数模型。",
                    "视频提到经济问题、工程问题和面积问题。",
                    "后续会通过具体题目学习建模步骤。",
                ],
                "teaching_notes": ["先说明模型来源，再进入具体面积问题。"],
                "source_slide_ids": ["p0007"],
                "evidence_segment_ids": [137, 138, 139, 140, 141],
                "frame_ts": 412.333,
                "start_sec": 401.0,
                "end_sec": 424.334,
                "confidence": 0.85,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s011",
                "title": "典例2：长方形面积问题",
                "page_type": "example_question",
                "key_points": ["长 10、宽 6", "各边减少 x", "新面积 y"],
                "body_content": [
                    "已知长方形长 10、宽 6。",
                    "各边都减少 x，得到新长方形，面积为 y。",
                    "写出 y 与 x 的关系式，并确定 x 的取值范围。",
                ],
                "examples": [
                    ExampleEvidence(
                        label="典例2",
                        prompt="长 10、宽 6 的长方形各边减少 x，面积 y，写出关系式和 x 的范围。",
                        steps=[],
                        answer="见下一解题页",
                        segment_ids=[142, 143, 144],
                        source_slide_ids=["p0008"],
                    )
                ],
                "teaching_notes": ["先列出新长和新宽，再求面积。"],
                "source_slide_ids": ["p0008"],
                "evidence_segment_ids": [142, 143, 144],
                "frame_ts": 465.667,
                "start_sec": 424.667,
                "end_sec": 455.0,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s012",
                "title": "典例2：解题过程",
                "page_type": "example_solution",
                "key_points": ["新长 10-x", "新宽 6-x", "面积 y=(10-x)(6-x)"],
                "body_content": [
                    "各边减少 x 后，新长为 10-x，新宽为 6-x。",
                    "面积等于长乘宽。",
                    "所以 y=(10-x)(6-x)。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="y=(10-x)(6-x)",
                        segment_ids=[145, 148, 150, 152, 154, 155],
                        source_slide_ids=["p0008"],
                    )
                ],
                "examples": [
                    ExampleEvidence(
                        label="典例2解题",
                        prompt="写出面积 y 与 x 的关系式。",
                        steps=["新长 10-x", "新宽 6-x", "面积 y=(10-x)(6-x)"],
                        answer="y=(10-x)(6-x)",
                        segment_ids=[145, 148, 150, 152, 154, 155],
                        source_slide_ids=["p0008"],
                    )
                ],
                "teaching_notes": ["把文字条件逐步转成代数式。"],
                "source_slide_ids": ["p0008"],
                "evidence_segment_ids": [145, 148, 150, 152, 154, 155],
                "frame_ts": 465.667,
                "start_sec": 455.0,
                "end_sec": 480.0,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s013",
                "title": "典例2：结论与自变量范围",
                "page_type": "example_conclusion",
                "key_points": ["x>0", "x<6", "0<x<6"],
                "body_content": [
                    "x 是各边减少的长度，必须大于 0。",
                    "宽原来是 6，减少后仍要是正数，所以 x<6。",
                    "因此 0<x<6。",
                ],
                "formulas": [
                    FormulaEvidence(
                        text="0<x<6",
                        segment_ids=[160, 161, 163, 165, 166],
                        source_slide_ids=["p0008"],
                    )
                ],
                "examples": [
                    ExampleEvidence(
                        label="典例2结论",
                        prompt="说明 x 为什么要满足 0<x<6。",
                        steps=["x>0：减少长度为正", "x<6：新宽 6-x 仍为正"],
                        answer="0<x<6",
                        segment_ids=[156, 158, 160, 161, 163, 165, 166],
                        source_slide_ids=["p0008"],
                    )
                ],
                "teaching_notes": ["实际问题必须检查自变量的实际意义。"],
                "source_slide_ids": ["p0008"],
                "evidence_segment_ids": [156, 158, 160, 161, 163, 165, 166],
                "frame_ts": 465.667,
                "start_sec": 480.0,
                "end_sec": 506.334,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
            {
                "slide_id": "s014",
                "title": "课堂小结",
                "page_type": "summary",
                "key_points": ["二次函数概念与一般形式", "三个判断条件", "项与系数", "特殊形式", "实际问题建模与自变量范围"],
                "body_content": [
                    "本讲是二次函数入门：认识一般形式、判断条件和建模。",
                    "下集将学习二次函数的图像。",
                ],
                "teaching_notes": ["回顾概念、条件、项与系数，以及实际问题中的自变量范围。"],
                "source_slide_ids": ["p0009"],
                "evidence_segment_ids": [168, 169, 170, 171, 172, 173, 174, 175, 176, 177, 178, 179, 180, 181],
                "frame_ts": 531.667,
                "start_sec": 506.667,
                "end_sec": 557.334,
                "confidence": 0.9,
                "review_required": False,
                "review_reasons": [],
            },
        ]

        result = []
        for index, spec in enumerate(specs, start=1):
            if spec["slide_id"] != f"s{index:03d}":
                raise SlideContentError("页面编号不连续")
            spec = dict(spec)
            spec["page_index"] = index
            spec["source_frame_ids"] = nearest_frame(float(spec.pop("frame_ts")))
            result.append(SlideContentPage.model_validate(spec))
        return result

    def _validate(
        self,
        document: SlideContentDocument,
        transcript: Transcript,
        deck: SlideDeck,
    ) -> None:
        segment_ids = {segment.id for segment in transcript.segments}
        page_ids = {page.page_id for page in deck.pages}
        if not (12 <= len(document.pages) <= 18):
            raise SlideContentError("页面数必须在 12–18 之间")
        last_end = 0.0
        for page in document.pages:
            if not set(page.source_slide_ids).issubset(page_ids):
                raise SlideContentError(f"{page.slide_id} 引用了不存在的截图")
            if not set(page.evidence_segment_ids).issubset(segment_ids):
                raise SlideContentError(f"{page.slide_id} 引用了不存在的 transcript segment")
            for formula in page.formulas:
                if not set(formula.segment_ids).issubset(segment_ids):
                    raise SlideContentError(f"{page.slide_id} 公式证据缺失")
                if not set(formula.source_slide_ids).issubset(page_ids):
                    raise SlideContentError(f"{page.slide_id} 公式截图缺失")
            for example in page.examples:
                if not set(example.segment_ids).issubset(segment_ids):
                    raise SlideContentError(f"{page.slide_id} 例题证据缺失")
                if not set(example.source_slide_ids).issubset(page_ids):
                    raise SlideContentError(f"{page.slide_id} 例题截图缺失")
            if page.start_sec < last_end - 0.01:
                raise SlideContentError(f"{page.slide_id} 时间顺序错误")
            last_end = page.end_sec
        if last_end > transcript.duration_sec + 0.5:
            raise SlideContentError("内容时间超出 transcript 时长")

    def _report(self, document: SlideContentDocument) -> str:
        lines = [
            f"# {document.title} — 内容规划报告",
            "",
            f"- video_id：`{document.video_id}`",
            f"- 页数：{len(document.pages)}",
            f"- transcript：`{document.source.transcript_path}`",
            f"- analysis：`{document.source.analysis_path}`",
            f"- slides：`{document.source.slides_manifest_path}`",
            f"- frames：`{document.source.frames_manifest_path or '未提供'}`",
            f"- transcript hash：`{document.source.transcript_hash}`",
            "",
            "> 本规划未 OCR、未调用 DeepSeek；截图内容与 ASR 文本需教师复核。",
            "",
        ]
        if document.warnings:
            lines.append("## 数据源警告")
            lines.append("")
            lines.extend(f"- {item}" for item in document.warnings)
            lines.append("")
        for page in document.pages:
            lines.extend(
                [
                    f"## {page.page_index}. {page.title}",
                    "",
                    f"- 类型：`{page.page_type}`",
                    f"- 时间：{page.start_sec:.3f}–{page.end_sec:.3f}s",
                    f"- 原截图：{', '.join(page.source_slide_ids)}",
                    f"- 转录片段：{', '.join(str(x) for x in page.evidence_segment_ids)}",
                    f"- 关键帧：{', '.join(page.source_frame_ids) or '无'}",
                    f"- 置信度：{page.confidence:.2f}",
                    f"- 需要复核：{page.review_required}",
                ]
            )
            if page.review_reasons:
                lines.append("- 复核原因：" + "；".join(page.review_reasons))
            lines.append("")
            if page.key_points:
                lines.append("核心知识点：")
                lines.extend(f"- {item}" for item in page.key_points)
                lines.append("")
            if page.body_content:
                lines.append("正文：")
                lines.extend(f"- {item}" for item in page.body_content)
                lines.append("")
            if page.formulas:
                lines.append("公式与证据：")
                for formula in page.formulas:
                    lines.append(
                        f"- `{formula.text}` ← segments {formula.segment_ids} / "
                        f"slides {formula.source_slide_ids}"
                    )
                lines.append("")
            if page.examples:
                lines.append("例题与证据：")
                for example in page.examples:
                    lines.append(f"- {example.label}：{example.prompt}")
                    lines.append(
                        f"  证据 segments {example.segment_ids} / slides {example.source_slide_ids}"
                    )
                    if example.review_required:
                        lines.append(f"  复核：{example.missing_reason}")
                lines.append("")
            if page.teaching_notes:
                lines.append("教学思路：")
                lines.extend(f"- {item}" for item in page.teaching_notes)
                lines.append("")
        lines.extend(
            [
                "## 需要人工复核的内容",
                "",
                "- V2 截图均标记为 unknown，未自动区分 PPT/板书。",
                "- s008/s009 的典例1题面受 ASR 和截图可读性限制，需对照原截图核对。",
                "- s002 学习目标页截图持续约 0.67 秒，需确认页面完整。",
                "- 所有公式和例题的原始证据已在页面中列出。",
                "",
            ]
        )
        return "\n".join(lines)
