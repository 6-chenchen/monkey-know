# -*- coding: utf-8 -*-
"""串起完整流程：读取视频 -> 提取音频 -> 中文转录 -> 抽关键帧 -> 输出统一 JSON。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

try:  # 作为包导入
    from .video_processor import VideoProcessor, PROJECT_ROOT
    from .transcriber import Transcriber
    from .frame_extractor import FrameExtractor
except ImportError:  # 直接运行脚本
    from video_processor import VideoProcessor, PROJECT_ROOT
    from transcriber import Transcriber
    from frame_extractor import FrameExtractor


def apply_term_corrections(segments: list[dict], term_map: dict[str, str] | None) -> int:
    """按术语表纠正转录文本中的同音错字，返回被修改的段数。

    term_map 形如 {"外星": "外心", "三角型": "三角形"}，由调用方按课程领域提供。
    只改 text 字段，不动 start/end，不改变 JSON 契约。
    """
    if not term_map:
        return 0
    changed = 0
    for seg in segments:
        text = seg.get("text", "")
        new = text
        for wrong, right in term_map.items():
            if wrong and wrong in new:
                new = new.replace(wrong, right)
        if new != text:
            seg["text"] = new
            changed += 1
    return changed


def process_video(
    video_path: str,
    video_id: str,
    interval: float = 30.0,
    model_size: str = "small",
    scene_threshold: float = 0.25,
    detect_scene: bool = True,
    initial_prompt: str | None = None,
    term_map: dict[str, str] | None = None,
) -> dict:
    vp = VideoProcessor()

    # 1. 基本信息
    info = vp.get_video_info(video_path)
    print(
        f"[1/4] 时长 {info.duration:.1f}s  分辨率 {info.width}x{info.height}  "
        f"帧率 {info.fps}  音轨 {'有' if info.has_audio else '无'}"
    )
    if not info.has_audio:
        raise RuntimeError("该视频没有音轨，无法做语音转录")

    # 2. 提取音频
    audio_path = vp.extract_audio(video_path, video_id)
    print(f"[2/4] 音频输出 {audio_path}")

    # 3. 语音转录
    tr = Transcriber(model_size=model_size, initial_prompt=initial_prompt)
    segments = tr.transcribe(audio_path)
    if segments:
        fixed = apply_term_corrections(segments, term_map)
        extra = f"，术语纠正 {fixed} 段" if fixed else ""
        print(f"[3/4] 转录 {len(segments)} 段（语言 {tr.last_info['detected_language']}{extra}）")
    else:
        print(
            "[3/4] ⚠ 未检测到人声，segments 为空。"
            "该视频可能只有背景音乐或无人讲话，请按纯课件视频处理。"
        )

    # 4. 关键帧
    fe = FrameExtractor(
        interval=interval,
        scene_threshold=scene_threshold,
        detect_scene=detect_scene,
    )
    frames = fe.extract(video_path, video_id, info.duration)
    mode = "场景检测" if detect_scene else "定时"
    print(f"[4/4] 关键帧 {len(frames)} 张（{mode} + 兜底 {interval:g}s + 去重）")

    doc = {"video_id": video_id, "segments": segments, "frames": frames}
    out = PROJECT_ROOT / "data" / "transcripts" / f"{video_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    print(f"结果已写入 {out}")
    return doc


def main():
    ap = argparse.ArgumentParser(description="猴知了·教学视频处理流水线")
    ap.add_argument("--video", required=True, help="视频路径")
    ap.add_argument("--id", required=True, help="视频唯一标识，如 video_001")
    ap.add_argument(
        "--interval",
        type=float,
        default=30.0,
        help="兜底抽帧间隔（秒），画面长时间不动时至少保证这个间隔有一帧",
    )
    ap.add_argument("--model", default="small", help="whisper 模型：tiny/base/small/medium")
    ap.add_argument(
        "--scene-threshold",
        type=float,
        default=0.25,
        help="场景切换灵敏度，越小越敏感（建议 0.2~0.4）",
    )
    ap.add_argument(
        "--no-scene",
        action="store_true",
        help="关闭场景检测，退化为纯定时抽帧",
    )
    ap.add_argument(
        "--prompt",
        default=None,
        help="术语提示，把课程领域词写进去可降低专业名词错字，例如："
        "「以下是初中数学几何课程，涉及外接圆、内接三角形、外心、垂直平分线」",
    )
    ap.add_argument(
        "--term-file",
        default=None,
        help="术语纠正表（JSON，形如 {\"外星\":\"外心\"}），可选，只改 text 不改时间戳",
    )
    args = ap.parse_args()

    term_map = None
    if args.term_file:
        term_map = json.loads(Path(args.term_file).read_text(encoding="utf-8"))
        print(f"已加载术语纠正表 {args.term_file}（{len(term_map)} 条）")

    process_video(
        args.video,
        args.id,
        interval=args.interval,
        model_size=args.model,
        scene_threshold=args.scene_threshold,
        detect_scene=not args.no_scene,
        initial_prompt=args.prompt,
        term_map=term_map,
    )


if __name__ == "__main__":
    main()