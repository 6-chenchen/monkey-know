import copy
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.core.video_analysis_service as video_service_module
from app.core.config import Settings
from app.core.schemas import AnalysisDocument
from app.core.storage import StorageConflictError, StorageIOError
from app.core.video_analysis_service import (
    VideoAnalysisService,
    VideoInputError,
    VideoTranscriptEmptyError,
)


class FakeVideoProcessor:
    def __init__(self, info=None, info_error=None):
        self.info = info or SimpleNamespace(duration=35.0, has_audio=True)
        self.info_error = info_error
        self.info_calls = 0
        self.audio_calls = 0

    def get_video_info(self, path):
        self.info_calls += 1
        if self.info_error is not None:
            raise self.info_error
        return self.info

    def extract_audio(self, path, video_id):
        self.audio_calls += 1
        return Path("fake-audio.wav")


class FakeTranscriber:
    def __init__(self, segments, last_info=None, error=None):
        self.segments = segments
        self.last_info = last_info
        self.error = error
        self.calls = 0

    def transcribe(self, audio_path):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.segments


class FakeFrameExtractor:
    def __init__(self, frames=None, error=None):
        self.frames = frames if frames is not None else [{"timestamp": 3.0, "path": "data/frames/v/3.jpg"}]
        self.error = error
        self.calls = 0

    def extract(self, path, video_id, duration):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.frames


class FakeAIService:
    def __init__(self, document, error=None):
        self.document = document
        self.error = error
        self.calls = 0
        self.transcript = None
        self.source_duration_sec = None
        self.kwargs = None

    def analyze(self, transcript, *, source_duration_sec=None):
        self.calls += 1
        self.transcript = transcript
        self.source_duration_sec = source_duration_sec
        self.kwargs = {"source_duration_sec": source_duration_sec}
        if self.error is not None:
            raise self.error
        return self.document


class FakeStorage:
    def __init__(self, error=None, exists=False):
        self.error = error
        self.exists_value = exists
        self.exists_calls = 0
        self.calls = 0
        self.document = None
        self.overwrite = None

    def exists(self, video_id):
        self.exists_calls += 1
        return self.exists_value

    def save(self, document, *, overwrite=False):
        self.calls += 1
        self.document = document
        self.overwrite = overwrite
        if self.error is not None:
            raise self.error
        return Path("saved.json")


def _settings(data_dir: Path) -> Settings:
    return Settings(
        project_root=Path(__file__).resolve().parents[1],
        data_dir=data_dir,
    )


def _document(payload: dict) -> AnalysisDocument:
    return AnalysisDocument.model_validate(payload)


@pytest.fixture
def work_dir():
    root = (
        Path(__file__).resolve().parents[1]
        / ".test-output"
        / "video-analysis-tests"
        / uuid.uuid4().hex
    )
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def video_path(work_dir) -> Path:
    path = work_dir / "clip.mp4"
    path.write_bytes(b"fake-video")
    return path


@pytest.fixture
def sample_document(valid_document_payload) -> AnalysisDocument:
    return _document(copy.deepcopy(valid_document_payload))


def _build_service(
    work_dir,
    sample_document,
    *,
    segments=None,
    info=None,
    transcriber_last_info=None,
    ai_error=None,
    storage_error=None,
    storage_exists=False,
    transcriber_factory=None,
    use_default_transcriber=False,
):
    vp = FakeVideoProcessor(info=info)
    tr = FakeTranscriber(
        segments
        if segments is not None
        else [
            {"start": 0.0, "end": 5.0, "text": "进程是程序的一次执行过程"},
            {"start": 5.0, "end": 10.0, "text": "线程是进程内的执行单元"},
        ],
        last_info=transcriber_last_info
        if transcriber_last_info is not None
        else {"detected_language": "zh", "duration": 35.0, "segment_count": 2},
    )
    fe = FakeFrameExtractor()
    ai = FakeAIService(sample_document, error=ai_error)
    storage = FakeStorage(error=storage_error, exists=storage_exists)
    kwargs = {}
    if not use_default_transcriber:
        kwargs["transcriber_factory"] = transcriber_factory or (lambda: tr)
    service = VideoAnalysisService(
        settings=_settings(work_dir),
        ai_service=ai,
        storage=storage,
        video_processor=vp,
        frame_extractor=fe,
        **kwargs,
    )
    return service, vp, tr, fe, ai, storage


class TestVideoAnalysisService:
    def test_normal_flow(self, work_dir, sample_document, video_path) -> None:
        service, vp, tr, fe, ai, storage = _build_service(work_dir, sample_document)

        result = service.analyze_video(video_path, "video_001")

        assert result is sample_document
        assert vp.info_calls == 1
        assert vp.audio_calls == 1
        assert tr.calls == 1
        assert fe.calls == 1
        assert ai.calls == 1
        assert storage.calls == 1
        assert storage.document is sample_document
        assert storage.overwrite is False
        assert service.last_frames == fe.frames
        assert service.last_document is sample_document
        assert service.last_storage_path == Path("saved.json")

    def test_invalid_video_id_before_video_processing(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, vp, tr, fe, ai, storage = _build_service(work_dir, sample_document)

        with pytest.raises(VideoInputError):
            service.analyze_video(video_path, "../evil")

        assert vp.info_calls == 0
        assert vp.audio_calls == 0
        assert tr.calls == 0
        assert fe.calls == 0
        assert ai.calls == 0
        assert storage.calls == 0

    def test_missing_file(self, work_dir, sample_document) -> None:
        service, vp, _tr, _fe, ai, storage = _build_service(work_dir, sample_document)

        with pytest.raises(VideoInputError):
            service.analyze_video(work_dir / "missing.mp4", "video_001")

        assert vp.info_calls == 0
        assert ai.calls == 0
        assert storage.calls == 0

    def test_unsupported_extension(self, work_dir, sample_document) -> None:
        path = work_dir / "clip.txt"
        path.write_text("not a video", encoding="utf-8")
        service, vp, _tr, _fe, ai, storage = _build_service(work_dir, sample_document)

        with pytest.raises(VideoInputError):
            service.analyze_video(path, "video_001")

        assert vp.info_calls == 0
        assert ai.calls == 0
        assert storage.calls == 0

    def test_no_audio(self, work_dir, sample_document, video_path) -> None:
        service, vp, _tr, _fe, ai, storage = _build_service(
            work_dir,
            sample_document,
            info=SimpleNamespace(duration=35.0, has_audio=False),
        )

        with pytest.raises(VideoInputError):
            service.analyze_video(video_path, "video_001")

        assert vp.info_calls == 1
        assert vp.audio_calls == 0
        assert ai.calls == 0
        assert storage.calls == 0

    def test_empty_transcript_does_not_call_ai(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, vp, tr, fe, ai, storage = _build_service(
            work_dir, sample_document, segments=[]
        )

        with pytest.raises(VideoTranscriptEmptyError):
            service.analyze_video(video_path, "video_001")

        assert vp.info_calls == 1
        assert tr.calls == 1
        assert fe.calls == 1
        assert ai.calls == 0
        assert storage.calls == 0
        assert service.last_frames == fe.frames

    def test_real_duration_and_language_are_passed(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, _vp, _tr, _fe, ai, _storage = _build_service(
            work_dir,
            sample_document,
            info=SimpleNamespace(duration=42.5, has_audio=True),
            transcriber_last_info={"detected_language": "zh", "duration": 42.5},
        )

        service.analyze_video(video_path, "video_001")

        assert ai.source_duration_sec == 42.5
        assert ai.transcript is not None
        assert ai.transcript.duration_sec == 42.5
        assert ai.transcript.language == "zh"
        assert ai.kwargs == {"source_duration_sec": 42.5}

    def test_transcript_is_normalized(self, work_dir, sample_document, video_path) -> None:
        service, _vp, _tr, _fe, ai, _storage = _build_service(
            work_dir, sample_document
        )

        service.analyze_video(video_path, "video_001")

        assert [segment.id for segment in ai.transcript.segments] == [0, 1]
        assert ai.transcript.video_id == "video_001"
        assert ai.transcript.segments[0].text == "进程是程序的一次执行过程"

    def test_ai_success_is_saved(self, work_dir, sample_document, video_path) -> None:
        service, _vp, _tr, _fe, ai, storage = _build_service(
            work_dir, sample_document
        )

        service.analyze_video(video_path, "video_001")

        assert ai.calls == 1
        assert storage.calls == 1
        assert storage.document is sample_document

    def test_storage_failure_propagates(
        self, work_dir, sample_document, video_path
    ) -> None:
        error = StorageIOError("disk unavailable")
        service, _vp, _tr, _fe, ai, storage = _build_service(
            work_dir, sample_document, storage_error=error
        )

        with pytest.raises(StorageIOError) as excinfo:
            service.analyze_video(video_path, "video_001")

        assert excinfo.value is error
        assert ai.calls == 1
        assert storage.calls == 1
        assert service.last_document is None
        assert service.last_storage_path is None

    def test_ai_failure_does_not_save(
        self, work_dir, sample_document, video_path
    ) -> None:
        error = RuntimeError("AI unavailable")
        service, _vp, _tr, _fe, ai, storage = _build_service(
            work_dir, sample_document, ai_error=error
        )

        with pytest.raises(RuntimeError) as excinfo:
            service.analyze_video(video_path, "video_001")

        assert excinfo.value is error
        assert ai.calls == 1
        assert storage.calls == 0
        assert service.last_document is None

    def test_overwrite_is_passed_to_storage(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, _vp, _tr, _fe, _ai, storage = _build_service(
            work_dir, sample_document, storage_exists=True
        )

        service.analyze_video(video_path, "video_001", overwrite=True)

        assert storage.exists_calls == 0
        assert storage.overwrite is True
        assert storage.calls == 1

    def test_existing_result_rejected_before_processing(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, vp, tr, fe, ai, storage = _build_service(
            work_dir, sample_document, storage_exists=True
        )

        with pytest.raises(StorageConflictError):
            service.analyze_video(video_path, "video_001")

        assert storage.exists_calls == 1
        assert storage.calls == 0
        assert vp.info_calls == 0
        assert vp.audio_calls == 0
        assert tr.calls == 0
        assert fe.calls == 0
        assert ai.calls == 0
        assert service.last_video_info is None
        assert service.last_transcript is None
        assert service.last_frames == []
        assert service.last_document is None
        assert service.last_storage_path is None

    def test_second_call_failure_does_not_expose_previous_state(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, vp, tr, fe, ai, _storage = _build_service(
            work_dir, sample_document
        )
        service.analyze_video(video_path, "video_001")
        assert service.last_document is not None

        second_info = SimpleNamespace(duration=50.0, has_audio=True)
        second_segments = [
            {"start": 0.0, "end": 8.0, "text": "第二次转录内容"},
        ]
        second_frames = [{"timestamp": 1.0, "path": "data/frames/v2/1.jpg"}]
        vp.info = second_info
        tr.segments = second_segments
        tr.last_info = {"detected_language": "en", "duration": 50.0}
        fe.frames = second_frames
        ai.error = RuntimeError("second AI failure")

        with pytest.raises(RuntimeError):
            service.analyze_video(video_path, "video_001")

        assert service.last_video_info is second_info
        assert service.last_transcript is not None
        assert service.last_transcript.duration_sec == 50.0
        assert service.last_transcript.language == "en"
        assert service.last_frames == second_frames
        assert service.last_document is None
        assert service.last_storage_path is None

    def test_default_transcriber_is_reused(
        self, work_dir, sample_document, video_path, monkeypatch
    ) -> None:
        created = []

        class DefaultFakeTranscriber(FakeTranscriber):
            def __init__(self, model_root=None):
                super().__init__(
                    [
                        {"start": 0.0, "end": 5.0, "text": "默认转录内容"},
                    ],
                    last_info={"detected_language": "zh", "duration": 35.0},
                )
                self.model_root = model_root
                created.append(self)

        monkeypatch.setattr(
            video_service_module, "Transcriber", DefaultFakeTranscriber
        )
        vp = FakeVideoProcessor()
        fe = FakeFrameExtractor()
        ai = FakeAIService(sample_document)
        storage = FakeStorage()
        service = VideoAnalysisService(
            settings=_settings(work_dir),
            ai_service=ai,
            storage=storage,
            video_processor=vp,
            frame_extractor=fe,
        )

        second_video = work_dir / "clip2.mp4"
        second_video.write_bytes(b"fake-video-2")
        service.analyze_video(video_path, "video_001")
        service.analyze_video(second_video, "video_002")

        assert len(created) == 1
        assert created[0].calls == 2

    def test_explicit_factory_is_called_each_analysis(
        self, work_dir, sample_document, video_path
    ) -> None:
        tr = FakeTranscriber(
            [{"start": 0.0, "end": 5.0, "text": "工厂转录内容"}],
            last_info={"detected_language": "zh", "duration": 35.0},
        )
        factory_calls = 0

        def factory():
            nonlocal factory_calls
            factory_calls += 1
            return tr

        service, _vp, _tr, _fe, _ai, _storage = _build_service(
            work_dir,
            sample_document,
            transcriber_factory=factory,
        )

        service.analyze_video(video_path, "video_001")
        service.analyze_video(video_path, "video_001")

        assert factory_calls == 2
        assert tr.calls == 2

    def test_video_processing_error_propagates(
        self, work_dir, sample_document, video_path
    ) -> None:
        error = RuntimeError("ffprobe failed")
        service, vp, tr, fe, ai, storage = _build_service(
            work_dir, sample_document
        )
        vp.info_error = error

        with pytest.raises(RuntimeError) as excinfo:
            service.analyze_video(video_path, "video_001")

        assert excinfo.value is error
        assert vp.info_calls == 1
        assert tr.calls == 0
        assert fe.calls == 0
        assert ai.calls == 0
        assert storage.calls == 0

    def test_frames_are_not_passed_to_ai(
        self, work_dir, sample_document, video_path
    ) -> None:
        service, _vp, _tr, fe, ai, _storage = _build_service(
            work_dir, sample_document
        )

        service.analyze_video(video_path, "video_001")

        assert fe.calls == 1
        assert service.last_frames == fe.frames
        assert "frames" not in ai.kwargs

    def test_default_components_use_settings_paths(
        self, work_dir, sample_document, monkeypatch
    ) -> None:
        created = {"vp": [], "tr": [], "fe": []}

        class DefaultVideoProcessor:
            def __init__(self, audio_out_dir=None):
                self.audio_out_dir = audio_out_dir
                created["vp"].append(self)

        class DefaultTranscriber:
            def __init__(self, model_root=None):
                self.model_root = model_root
                self.last_info = None
                created["tr"].append(self)

        class DefaultFrameExtractor:
            def __init__(self, frame_root=None, path_root=None):
                self.frame_root = frame_root
                self.path_root = path_root
                created["fe"].append(self)

        monkeypatch.setattr(
            video_service_module, "VideoProcessor", DefaultVideoProcessor
        )
        monkeypatch.setattr(
            video_service_module, "Transcriber", DefaultTranscriber
        )
        monkeypatch.setattr(
            video_service_module, "FrameExtractor", DefaultFrameExtractor
        )

        settings = _settings(work_dir)
        ai = FakeAIService(sample_document)
        storage = FakeStorage()
        VideoAnalysisService(
            settings=settings,
            ai_service=ai,
            storage=storage,
        )

        assert created["vp"][0].audio_out_dir == (
            settings.transcripts_dir / "audio"
        )
        assert created["tr"][0].model_root == settings.models_dir
        assert created["fe"][0].frame_root == settings.frames_dir
        assert created["fe"][0].path_root == settings.data_dir

    def test_custom_data_dir_propagates_to_default_components(
        self, work_dir, sample_document, monkeypatch
    ) -> None:
        captured = {}

        class DefaultVideoProcessor:
            def __init__(self, audio_out_dir=None):
                captured["audio"] = audio_out_dir

        class DefaultTranscriber:
            def __init__(self, model_root=None):
                captured["models"] = model_root
                self.last_info = None

        class DefaultFrameExtractor:
            def __init__(self, frame_root=None, path_root=None):
                captured["frames"] = frame_root
                captured["path_root"] = path_root

        monkeypatch.setattr(
            video_service_module, "VideoProcessor", DefaultVideoProcessor
        )
        monkeypatch.setattr(
            video_service_module, "Transcriber", DefaultTranscriber
        )
        monkeypatch.setattr(
            video_service_module, "FrameExtractor", DefaultFrameExtractor
        )

        custom = work_dir / "custom-data"
        settings = Settings(
            project_root=Path(__file__).resolve().parents[1],
            data_dir=custom,
        )
        VideoAnalysisService(
            settings=settings,
            ai_service=FakeAIService(sample_document),
            storage=FakeStorage(),
        )

        assert captured["audio"] == custom / "transcripts" / "audio"
        assert captured["models"] == custom / "models"
        assert captured["frames"] == custom / "frames"
        assert captured["path_root"] == custom

    def test_explicit_components_are_not_overwritten(
        self, work_dir, sample_document, monkeypatch
    ) -> None:
        vp = FakeVideoProcessor()
        fe = FakeFrameExtractor()
        tr = FakeTranscriber(
            [{"start": 0.0, "end": 5.0, "text": "显式组件"}],
            last_info={"detected_language": "zh", "duration": 35.0},
        )

        def fail_default(*args, **kwargs):
            raise AssertionError("显式注入时不应创建默认组件")

        monkeypatch.setattr(video_service_module, "VideoProcessor", fail_default)
        monkeypatch.setattr(video_service_module, "Transcriber", fail_default)
        monkeypatch.setattr(video_service_module, "FrameExtractor", fail_default)

        service = VideoAnalysisService(
            settings=_settings(work_dir),
            ai_service=FakeAIService(sample_document),
            storage=FakeStorage(),
            video_processor=vp,
            transcriber_factory=lambda: tr,
            frame_extractor=fe,
        )

        assert service.video_processor is vp
        assert service.frame_extractor is fe
        assert service.transcriber_factory is not None
