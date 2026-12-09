"""Offline tests for MVP additions: lecture plan, quiz, search, transcripts, frames, stream."""

from __future__ import annotations

import copy
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pptx import Presentation

from app.core.config import Settings
from app.core.export_service import ExportService
from app.core.frame_extractor import (
    FrameExtractor,
    make_frame_id,
    read_frame_manifest,
    write_frame_manifest,
)
from app.core.frame_index import load_frames, match_frames_for_interval
from app.core.prompts import build_system_prompt
from app.core.schemas import AnalysisDocument, LectureStage, Transcript
from app.core.storage import AnalysisStorage
from app.core.transcript import load_transcript_payload, normalize_transcript
from app.core.transcript_storage import TranscriptStorage
from app.core.video_analysis_service import VideoAnalysisService
from app.main import create_app


PROJECT = Path(__file__).resolve().parents[1]
FOCUS = "focus-value"
TRANSITION = "transition-value"


@pytest.fixture
def work_root():
    root = PROJECT / ".test-output" / "mvp-tests" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _settings(root: Path) -> Settings:
    return Settings(project_root=PROJECT, data_dir=root / "data")


def _document(payload: dict, video_id: str = "video_001") -> AnalysisDocument:
    data = copy.deepcopy(payload)
    data["video_id"] = video_id
    return AnalysisDocument.model_validate(data)


def _app(settings: Settings, storage: AnalysisStorage | None = None):
    storage = storage or AnalysisStorage(settings=settings)
    return create_app(
        settings=settings,
        storage=storage,
        export_service=ExportService(settings=settings),
        analysis_service=object(),
    )


def _word_text(path: Path) -> str:
    doc = DocxDocument(str(path))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    return "\n".join(parts)


def _ppt_text(path: Path) -> str:
    ppt = Presentation(str(path))
    parts = []
    for slide in ppt.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                parts.append(shape.text)
        if slide.has_notes_slide:
            parts.append(slide.notes_slide.notes_text_frame.text)
    return "\n".join(parts)


def _with_focus(payload: dict) -> dict:
    data = copy.deepcopy(payload)
    stage = data["content"]["lecture_plan"]["stages"][0]
    stage["focus"] = FOCUS
    stage["transition"] = TRANSITION
    return data


class TestLectureStage:
    def test_old_stage_defaults_empty(self) -> None:
        stage = LectureStage(id="st1", name="intro", duration_min=1)
        assert stage.focus == ""
        assert stage.transition == ""

    def test_prompt_requires_fields_and_quiz_source(self) -> None:
        prompt = build_system_prompt()
        assert "focus" in prompt
        assert "transition" in prompt
        assert "每道 quiz" in prompt

    def test_word_and_ppt_export_focus_transition(self, work_root, valid_document_payload) -> None:
        settings = _settings(work_root)
        document = _document(_with_focus(valid_document_payload))
        service = ExportService(settings=settings)
        word = service.export_word(document, overwrite=True)
        ppt = service.export_ppt(document, overwrite=True)
        word_text = _word_text(word)
        ppt_text = _ppt_text(ppt)
        assert FOCUS in word_text
        assert TRANSITION in word_text
        assert FOCUS in ppt_text
        assert TRANSITION in ppt_text


class TestQuizTypes:
    def _payload(self, base: dict) -> dict:
        data = copy.deepcopy(base)
        data["content"]["quiz"] = [
            {
                "id": "q_single",
                "knowledge_point_id": "kp1",
                "type": "single_choice",
                "stem": "single stem",
                "options": [{"key": "A", "text": "A"}, {"key": "B", "text": "B"}],
                "answer": "A",
                "explanation": "single-explanation",
                "difficulty": 1,
            },
            {
                "id": "q_multi",
                "knowledge_point_id": "kp2",
                "type": "multiple_choice",
                "stem": "multi stem",
                "options": [
                    {"key": "A", "text": "A"},
                    {"key": "B", "text": "B"},
                    {"key": "C", "text": "C"},
                ],
                "answer": "A,C",
                "explanation": "multi-explanation",
                "difficulty": 2,
            },
            {
                "id": "q_true",
                "knowledge_point_id": "kp1",
                "type": "true_false",
                "stem": "true stem",
                "options": [],
                "answer": "\u6b63\u786e",
                "explanation": "true-explanation",
                "difficulty": 1,
            },
            {
                "id": "q_short",
                "knowledge_point_id": "kp2",
                "type": "short_answer",
                "stem": "short stem",
                "options": [],
                "answer": "short-answer",
                "explanation": "short-explanation",
                "difficulty": 2,
            },
        ]
        return data

    def test_all_four_types_word_and_ppt(self, work_root, valid_document_payload) -> None:
        settings = _settings(work_root)
        document = _document(self._payload(valid_document_payload))
        service = ExportService(settings=settings)
        word_text = _word_text(service.export_word(document, overwrite=True))
        ppt_text = _ppt_text(service.export_ppt(document, overwrite=True))

        type_labels = [
            "\u5355\u9009\u9898",
            "\u591a\u9009\u9898",
            "\u5224\u65ad\u9898",
            "\u7b80\u7b54\u9898",
        ]
        for label in type_labels:
            assert label in word_text
            assert label in ppt_text
        for explanation in (
            "single-explanation",
            "multi-explanation",
            "true-explanation",
            "short-explanation",
        ):
            assert explanation in word_text
            assert explanation in ppt_text


class TestGlobalSearch:
    def test_global_search_two_videos_and_corrupt_skip(self, work_root, valid_document_payload) -> None:
        settings = _settings(work_root)
        storage = AnalysisStorage(settings=settings)
        storage.save(_document(valid_document_payload, "v_a"))
        storage.save(_document(valid_document_payload, "v_b"))
        (settings.analyses_dir / "bad.json").write_text("{bad", encoding="utf-8")
        frame = _write_frame(settings, "v_a", 5.0)
        write_frame_manifest(
            settings.frames_dir / "v_a",
            "v_a",
            [{"timestamp": 5.0, "relative_path": frame.relative_to(settings.data_dir).as_posix()}],
        )

        with TestClient(_app(settings, storage)) as client:
            response = client.get(
                "/api/v1/knowledge-points",
                params={"q": "\u8fdb\u7a0b", "limit": 10},
            )
            page = client.get(
                "/api/v1/knowledge-points",
                params={"q": "\u8fdb\u7a0b", "limit": 1, "offset": 0},
            )
            single = client.get(
                "/api/v1/videos/v_a/knowledge-points",
                params={"q": "\u8fdb\u7a0b"},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 4
        assert {item["video_id"] for item in body["items"]} == {"v_a", "v_b"}
        assert all(item["evidence_quote"] for item in body["items"])
        assert all(item["segment_ids"] for item in body["items"])
        assert any(item["frames"] for item in body["items"])
        assert page.status_code == 200
        assert page.json()["total"] == 4
        assert len(page.json()["items"]) == 1
        assert single.status_code == 200
        assert single.json()["video_id"] == "v_a"


class TestTranscriptPersistence:
    def test_legacy_duration_mapped_and_clipped_without_mutation(self) -> None:
        payload = {
            "video_id": "video_001",
            "duration": 5.0,
            "segments": [
                {"id": 0, "start": 0.0, "end": 3.0, "text": "a"},
                {"id": 1, "start": 4.0, "end": 6.0, "text": "b"},
            ],
        }
        before = copy.deepcopy(payload)
        transcript = load_transcript_payload(payload)
        assert transcript.duration_sec == 5.0
        assert transcript.segments[-1].end == 5.0
        assert payload == before

    def test_storage_roundtrip_and_analyze_transcript(self, work_root, valid_document_payload) -> None:
        settings = _settings(work_root)
        transcript = normalize_transcript(
            {
                "video_id": "video_001",
                "language": "zh",
                "duration_sec": 5.0,
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "a"},
                    {"start": 2.0, "end": 5.0, "text": "b"},
                ],
            }
        )
        store = TranscriptStorage(settings=settings)
        path = store.save(transcript)
        assert path == settings.transcripts_dir / "video_001.json"
        assert store.load("video_001").segments[0].text == "a"

        class FakeAI:
            def __init__(self):
                self.transcript = None
                self.source = None

            def analyze(self, value, *, source_duration_sec=None):
                self.transcript = value
                self.source = source_duration_sec
                return _document(valid_document_payload)

        ai = FakeAI()
        service = VideoAnalysisService(
            settings=settings,
            ai_service=ai,
            storage=AnalysisStorage(settings=settings),
            transcript_storage=store,
            video_processor=object(),
            frame_extractor=object(),
        )
        doc = service.analyze_transcript(transcript, overwrite=True)
        assert doc.video_id == "video_001"
        assert ai.transcript.segments[0].text == "a"
        assert ai.source == 5.0
        assert service.last_frames == []

    def test_analyze_video_persists_transcript(self, work_root, valid_document_payload) -> None:
        settings = _settings(work_root)

        class VideoProcessor:
            def get_video_info(self, path):
                return SimpleNamespace(duration=5.0, has_audio=True)

            def extract_audio(self, path, video_id):
                return work_root / "audio.wav"

        class Transcriber:
            def __init__(self):
                self.last_info = {"detected_language": "zh"}

            def transcribe(self, audio_path):
                return [
                    {"start": 0.0, "end": 2.0, "text": "a"},
                    {"start": 2.0, "end": 5.0, "text": "b"},
                ]

        class FrameExtractorStub:
            def extract(self, path, video_id, duration):
                return []

        class FakeAI:
            def analyze(self, transcript, *, source_duration_sec=None):
                return _document(valid_document_payload)

        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        service = VideoAnalysisService(
            settings=settings,
            ai_service=FakeAI(),
            storage=AnalysisStorage(settings=settings),
            video_processor=VideoProcessor(),
            transcriber_factory=Transcriber,
            frame_extractor=FrameExtractorStub(),
            transcript_storage=TranscriptStorage(settings=settings),
        )
        service.analyze_video(video, "video_001")
        stored = TranscriptStorage(settings=settings).load("video_001")
        assert [segment.text for segment in stored.segments] == ["a", "b"]
        assert service.last_transcript is not None
        assert service.last_document is not None

    def test_analyze_transcript_persists_transcript_before_ai_failure_and_retries(
        self, work_root, valid_document_payload
    ) -> None:
        settings = _settings(work_root)
        transcript = normalize_transcript(
            {
                "video_id": "video_001",
                "duration_sec": 5.0,
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "a"},
                    {"start": 2.0, "end": 5.0, "text": "b"},
                ],
            }
        )

        class FlakyAI:
            def __init__(self):
                self.fail = True

            def analyze(self, value, *, source_duration_sec=None):
                if self.fail:
                    raise RuntimeError("mock AI failure")
                return _document(valid_document_payload)

        ai = FlakyAI()
        store = TranscriptStorage(settings=settings)
        analysis = AnalysisStorage(settings=settings)
        service = VideoAnalysisService(
            settings=settings,
            ai_service=ai,
            storage=analysis,
            transcript_storage=store,
            video_processor=object(),
            frame_extractor=object(),
        )

        with pytest.raises(RuntimeError, match="mock AI failure"):
            service.analyze_transcript(transcript)
        assert store.load("video_001").segments[0].text == "a"
        assert analysis.exists("video_001") is False
        assert service.last_document is None
        assert service.last_storage_path is None

        ai.fail = False
        document = service.analyze_transcript(transcript)
        assert document.video_id == "video_001"
        assert store.load("video_001").segments[0].text == "a"
        assert analysis.exists("video_001") is True

    def test_analyze_video_persists_transcript_before_ai_failure_and_retries(
        self, work_root, valid_document_payload
    ) -> None:
        settings = _settings(work_root)

        class VideoProcessor:
            def get_video_info(self, path):
                return SimpleNamespace(duration=5.0, has_audio=True)

            def extract_audio(self, path, video_id):
                return work_root / "audio.wav"

        class Transcriber:
            def __init__(self):
                self.last_info = {"detected_language": "zh"}

            def transcribe(self, audio_path):
                return [
                    {"start": 0.0, "end": 2.0, "text": "a"},
                    {"start": 2.0, "end": 5.0, "text": "b"},
                ]

        class FrameExtractorStub:
            def extract(self, path, video_id, duration):
                return []

        class FlakyAI:
            def __init__(self):
                self.fail = True

            def analyze(self, value, *, source_duration_sec=None):
                if self.fail:
                    raise RuntimeError("mock AI failure")
                return _document(valid_document_payload)

        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        ai = FlakyAI()
        store = TranscriptStorage(settings=settings)
        analysis = AnalysisStorage(settings=settings)
        service = VideoAnalysisService(
            settings=settings,
            ai_service=ai,
            storage=analysis,
            video_processor=VideoProcessor(),
            transcriber_factory=Transcriber,
            frame_extractor=FrameExtractorStub(),
            transcript_storage=store,
        )

        with pytest.raises(RuntimeError, match="mock AI failure"):
            service.analyze_video(video, "video_001")
        assert store.load("video_001").segments[0].text == "a"
        assert analysis.exists("video_001") is False

        ai.fail = False
        document = service.analyze_video(video, "video_001")
        assert document.video_id == "video_001"
        assert store.load("video_001").segments[0].text == "a"
        assert analysis.exists("video_001") is True

    def test_segments_api_success_and_errors(self, work_root) -> None:
        settings = _settings(work_root)
        video = settings.videos_dir / "video_001.mp4"
        video.parent.mkdir(parents=True)
        video.write_bytes(b"video")
        transcript = normalize_transcript(
            {
                "video_id": "video_001",
                "segments": [
                    {"id": 0, "start": 0.0, "end": 1.0, "text": "first"},
                    {"id": 1, "start": 1.0, "end": 2.0, "text": "second"},
                ],
            }
        )
        TranscriptStorage(settings=settings).save(transcript)

        with TestClient(_app(settings)) as client:
            ok = client.get(
                "/api/v1/videos/video_001/segments", params={"ids": "1,0"}
            )
            dup = client.get(
                "/api/v1/videos/video_001/segments", params={"ids": "0,0"}
            )
            bad = client.get(
                "/api/v1/videos/video_001/segments", params={"ids": "a"}
            )
            missing = client.get(
                "/api/v1/videos/video_001/segments", params={"ids": "9"}
            )
            no_video = client.get(
                "/api/v1/videos/nope/segments", params={"ids": "0"}
            )

        assert ok.status_code == 200
        assert [item["id"] for item in ok.json()["items"]] == [1, 0]
        assert ok.json()["items"][0]["text"] == "second"
        assert dup.status_code == 422
        assert bad.status_code == 422
        assert missing.status_code == 404
        assert no_video.status_code == 404


def _write_frame(settings: Settings, video_id: str, timestamp: float) -> Path:
    folder = settings.frames_dir / video_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{int(timestamp)}.jpg"
    path.write_bytes(b"jpeg")
    return path


class TestFrames:
    def test_manifest_roundtrip_and_matching(self, work_root) -> None:
        settings = _settings(work_root)
        p5 = _write_frame(settings, "video_001", 5.0)
        p20 = _write_frame(settings, "video_001", 20.0)
        write_frame_manifest(
            settings.frames_dir / "video_001",
            "video_001",
            [
                {"timestamp": 5.25, "relative_path": p5.relative_to(settings.data_dir).as_posix()},
                {"timestamp": 20.5, "relative_path": p20.relative_to(settings.data_dir).as_posix()},
            ],
        )
        manifest = read_frame_manifest(settings.frames_dir, "video_001")
        assert manifest is not None
        assert manifest[0]["timestamp"] == 5.25
        assert ":" not in manifest[0]["relative_path"]
        frames = load_frames(settings, "video_001")
        selected, strategy = match_frames_for_interval(frames, 4.0, 6.0)
        assert strategy == "in_range"
        assert [frame["timestamp"] for frame in selected] == [5.25]
        nearest, nearest_strategy = match_frames_for_interval(frames, 100.0, 101.0)
        assert nearest_strategy == "nearest"
        assert nearest[0]["timestamp"] == 20.5

    def test_extractor_writes_manifest(self, work_root, monkeypatch) -> None:
        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        frame_root = work_root / "data" / "frames"
        extractor = FrameExtractor(frame_root=frame_root, path_root=work_root / "data")
        monkeypatch.setattr(extractor, "_collect_timestamps", lambda video, duration: [3.25])
        monkeypatch.setattr(
            extractor,
            "_grab",
            lambda video, ts, out: (out.write_bytes(b"jpeg") or True),
        )
        monkeypatch.setattr(extractor, "_dhash", lambda image: None)
        monkeypatch.setattr(extractor, "_clean", lambda out_dir: None)
        frames = extractor.extract(video, "video_001", 10.0)
        manifest = read_frame_manifest(frame_root, "video_001")
        assert frames[0]["frame_id"] == make_frame_id(3.25)
        assert manifest is not None
        assert manifest[0]["timestamp"] == 3.25
        assert not Path(manifest[0]["relative_path"]).is_absolute()

    def test_extractor_preserves_existing_frame(self, work_root, monkeypatch) -> None:
        video = work_root / "clip.mp4"
        video.write_bytes(b"video")
        frame_root = work_root / "data" / "frames"
        existing_dir = frame_root / "video_001"
        existing_dir.mkdir(parents=True)
        existing = existing_dir / "3.jpg"
        existing.write_bytes(b"old-valid-jpeg")
        extractor = FrameExtractor(frame_root=frame_root, path_root=work_root / "data")
        monkeypatch.setattr(extractor, "_collect_timestamps", lambda video, duration: [3.2])
        monkeypatch.setattr(
            extractor,
            "_grab",
            lambda video, ts, out: (_ for _ in ()).throw(AssertionError("must not overwrite")),
        )
        frames = extractor.extract(video, "video_001", 10.0)
        assert existing.read_bytes() == b"old-valid-jpeg"
        assert frames[0]["timestamp"] == 3.0
        assert read_frame_manifest(frame_root, "video_001") is not None

    def test_frames_api_and_image_safety(self, work_root) -> None:
        settings = _settings(work_root)
        (settings.videos_dir / "video_001.mp4").parent.mkdir(parents=True)
        (settings.videos_dir / "video_001.mp4").write_bytes(b"video")
        frame = _write_frame(settings, "video_001", 5.0)
        write_frame_manifest(
            settings.frames_dir / "video_001",
            "video_001",
            [{"timestamp": 5.0, "relative_path": frame.relative_to(settings.data_dir).as_posix()}],
        )
        with TestClient(_app(settings)) as client:
            listing = client.get("/api/v1/videos/video_001/frames")
            image = client.get(
                f"/api/v1/videos/video_001/frames/{make_frame_id(5.0)}"
            )
            bad = client.get("/api/v1/videos/video_001/frames/..%2Fsecret")
        assert listing.status_code == 200
        assert listing.json()["items"][0]["timestamp"] == 5.0
        assert image.status_code == 200
        assert image.content == b"jpeg"
        assert bad.status_code in {404, 422}


class TestVideoStream:
    def test_range_stream(self, work_root) -> None:
        settings = _settings(work_root)
        video = settings.videos_dir / "video_001.mp4"
        video.parent.mkdir(parents=True)
        payload = bytes(range(256)) * 16
        video.write_bytes(payload)
        with TestClient(_app(settings)) as client:
            full = client.get("/api/v1/videos/video_001/stream")
            bounded = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=0-1023"},
            )
            open_end = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=1024-"},
            )
            suffix = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=-1024"},
            )
            invalid = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=9999-10000"},
            )
            malformed = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=abc"},
            )
            multiple = client.get(
                "/api/v1/videos/video_001/stream",
                headers={"Range": "bytes=0-10,20-30"},
            )
        assert full.status_code == 200
        assert full.content == payload
        assert full.headers["accept-ranges"] == "bytes"
        assert bounded.status_code == 206
        assert bounded.content == payload[:1024]
        assert bounded.headers["content-range"] == f"bytes 0-1023/{len(payload)}"
        assert bounded.headers["content-length"] == "1024"
        assert open_end.status_code == 206
        assert open_end.content == payload[1024:]
        assert open_end.headers["content-range"] == f"bytes 1024-{len(payload) - 1}/{len(payload)}"
        assert open_end.headers["content-length"] == str(len(payload) - 1024)
        assert suffix.status_code == 206
        assert suffix.content == payload[-1024:]
        assert suffix.headers["content-range"] == f"bytes {len(payload) - 1024}-{len(payload) - 1}/{len(payload)}"
        assert suffix.headers["content-length"] == "1024"
        for response in (invalid, malformed, multiple):
            assert response.status_code == 416
            assert response.headers["content-range"] == f"bytes */{len(payload)}"
