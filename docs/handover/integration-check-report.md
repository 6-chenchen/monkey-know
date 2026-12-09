# 猴知了交接前环境与端到端集成检查报告

生成时间：2026-12-09（Asia/Shanghai）
项目根目录：`E:\monkey-know`

> 本报告只使用离线检查、Mock AI 和本地文件验证。  
> 未调用真实 DeepSeek API，未重新运行 Whisper，未重新下载模型，未用 FFmpeg 重新提取音频，未修改 `.env`，未输出任何密钥。

> **修正说明（本轮）**：上一轮交接产物错误地使用了 `backend/tests/conftest.py` 中硬编码的
> `valid_ai_payload`（标题「进程与线程」、学科「操作系统」）。本轮改用
> `docs/handover/generate_math_artifacts.py` 的数学专用 Mock 数据，以真实
> `video_001_manual_transcript.json` 为唯一内容依据重新生成产物；旧的操作系统 PPT 已移除。
> 这些产物是离线 Mock 演示，不是真实 DeepSeek AI 生成结果。

---

## 1. 环境检查结果

### 1.1 Python 与虚拟环境

| 项目 | 实际结果 |
|---|---|
| Python | `3.14.6` |
| 解释器 | `E:\monkey-know\.venv\Scripts\python.exe` |
| 虚拟环境 | 正确，`sys.prefix = E:\monkey-know\.venv` |
| 平台 | `win-amd64` |

### 1.2 requirements 与关键依赖

`requirements.txt` 共 47 个固定版本依赖。逐项核对结果：

```text
missing= []
mismatches= []
pip check: No broken requirements found.
```

关键版本：

```text
fastapi==0.165.2
uvicorn==0.55.0
pydantic==2.14.4
openai==3.65.0
faster-whisper==1.2.1
ctranslate2==4.9.2
python-docx==1.2.0
python-pptx==1.0.2
pytest==9.2.0
```

导入检查：

```text
faster_whisper OK 1.2.1
ctranslate2 OK 4.9.2
fastapi OK
uvicorn OK
docx OK
pptx OK
pytest OK
```

### 1.3 FFmpeg / FFprobe

已找到：

```text
ffmpeg  C:\Users\MyPC\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-7.1.1-full_build\bin\ffmpeg.exe
ffprobe C:\Users\MyPC\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-7.1.1-full_build\bin\ffprobe.exe
版本：7.1.1-full_build
```

只执行了 `-version` 可用性检查，没有使用 FFmpeg 处理或重新提取音频。

### 1.4 本地模型目录

目录：

```text
E:\monkey-know\data\models\manual-small
```

四个核心文件均存在：

| 文件 | 大小 |
|---|---:|
| `config.json` | 2,370 bytes |
| `model.bin` | 483,546,902 bytes |
| `tokenizer.json` | 2,203,239 bytes |
| `vocabulary.txt` | 459,861 bytes |

未加载模型，未验证 CTranslate2 运行时加载结果。

### 1.5 `.env`

```text
.env 存在：true
DEEPSEEK_API_KEY 已配置：true
```

只检查了是否存在和非空，未读取、未输出任何密钥内容。

### 1.6 真实视频与音频

| 文件 | 状态 |
|---|---|
| `data/videos/video_001.mp4` | 存在，26,186,809 bytes |
| `data/transcripts/audio/video_001.wav` | 存在，17,944,506 bytes |

没有重新运行 FFmpeg 提取音频。

---

## 2. 真实转录数据验证结果

文件：

```text
E:\monkey-know\data\transcripts\video_001_manual_transcript.json
```

实际 JSON 顶层字段：

```text
duration
language
segment_count
segments
video_id
```

实际内容：

```text
video_id = video_001
language = zh
segments = 185
duration = 560.76
segment_count = 185
first segment id/start/end = 0 / 0.21 / 5.59
last segment id/start/end = 184 / 559.4 / 561.4
```

### 2.1 Schema 校验

使用真实 `backend/app/core/schemas.py` 的 `Transcript.model_validate()`：

```text
schema_validation=OK
validated_segments=185
validated_language=zh
validated_duration=561.4
first_segment_id=0
last_segment_id=184
```

### 2.2 数据不一致点

该 JSON 使用：

```json
"duration": 560.76
```

但项目 `Transcript` Schema 的字段是：

```text
duration_sec
```

`Transcript` 使用 `extra="ignore"`，所以 `duration` 被忽略，随后由最后一个片段的 `end=561.4` 推导出：

```text
duration_sec=561.4
```

而视频时长为 560.76 秒，最后片段结束时间比视频时长多约 0.64 秒。

结论：

- Schema 可以通过；
- 但建议后续把该 JSON 的顶层字段改为 `duration_sec`，或在 AI 分析时显式传入真实视频时长；
- 本轮没有修改该数据文件。

### 2.3 现有 VideoAnalysisService 是否支持复用 Transcript

不支持直接复用。

`video_analysis_service.py:98–175` 的 `analyze_video()` 固定执行：

```text
视频校验
→ get_video_info
→ extract_audio
→ transcriber.transcribe
→ frame_extractor.extract
→ normalize_transcript
→ AI analyze
→ storage.save
```

没有 `transcript` 或 `transcript_path` 参数。

`video_analysis_service.py:134–141`：

```python
audio_path = self.video_processor.extract_audio(path, video_id)
transcriber = (
    self.transcriber_factory()
    if self.transcriber_factory is not None
    else self._transcriber
)
segments = transcriber.transcribe(audio_path)
```

即使注入返回手工转录的 `transcriber_factory`，仍会先执行 `extract_audio()`，不能算真正的“复用已有 Transcript”。

### 2.4 最小改造方案（本轮未修改）

建议优先增加一个独立入口，不要改动现有视频处理主流程：

```python
def analyze_transcript(
    self,
    transcript: Transcript,
    *,
    overwrite: bool = False,
) -> AnalysisDocument:
    ...
```

内部直接调用：

```python
document = self.ai_service.analyze(
    transcript,
    source_duration_sec=transcript.duration_sec,
)
storage_path = self.storage.save(document, overwrite=overwrite)
```

如果必须继续使用 `analyze_video()`，可增加可选参数：

```python
transcript: Transcript | None = None
```

当 `transcript` 非空时跳过：

- `extract_audio()`
- `transcriber.transcribe()`
- `normalize_transcript()`

但仍保留视频 probe、视频 ID 校验和必要的 keyframe 逻辑。

---

## 3. AI 分析链路验证结果

### 3.1 源码确认

`AIAnalysisService.analyze()`：

```text
backend/app/core/ai_service.py:153–220
```

主要步骤：

1. 检查 Key 非空；
2. `build_messages(transcript)`；
3. 调用注入 client；
4. JSON 解析和 `validate_ai_payload()`；
5. 证据回填和引用清理；
6. 构建 `SourceInfo`、`GenerationInfo`；
7. 返回 `AnalysisDocument`。

Prompt 构建入口：

```text
backend/app/core/prompts.py:399
def build_messages(transcript: Transcript) -> list[dict[str, str]]:
```

### 3.2 Mock AI 实际集成（数学专用）

上一轮错误的来源已定位：

```text
backend/tests/conftest.py:36
def valid_ai_payload() -> dict[str, Any]:
```

该测试 fixture 固定使用：

```text
title: 进程与线程
subject: 操作系统
```

本轮没有修改该 fixture（它仍用于既有测试），而是新增测试脚本：

```text
docs/handover/generate_math_artifacts.py
```

脚本以真实 manual transcript 为唯一内容依据，根据以下可确认内容构建数学 Mock：

- 二次函数的一般形式；
- 判断二次函数的三个条件；
- 二次项、一次项、常数项及其系数；
- 长方形各边减少 x 的面积模型与自变量范围。

使用的 client 是本地 fake client：

```text
AIAnalysisService(settings=..., client=FakeClient)
```

没有创建真实 OpenAI/DeepSeek 客户端，没有网络请求。

实际结果：

```text
transcript_validation=OK
ai_document=OK
video_id=video_001
source_segment_count=185
source_duration=560.76
knowledge_points=4
quotes_verified=True
warnings=0
```

结论：

- `Transcript` → AI messages → 数学 Mock JSON → `AnalysisDocument` 链路通过；
- 4 个知识点的 evidence quote 均能在真实转录片段中找到；
- 使用真实转录的 185 段；
- 该结果不是真实 AI 内容，只是基于真实数学转录的离线链路演示。

---

## 4. Word/PPT 生成与实际保存位置

### 4.1 本轮实际生成文件

```text
E:\monkey-know\docs\handover\artifacts\video_001.docx
E:\monkey-know\docs\handover\artifacts\video_001-二次函数.pptx
```

验证结果：

| 文件 | 大小 | 打开验证 | 内容 |
|---|---:|---|---|
| `video_001.docx` | 39,238 bytes | `python-docx` 打开成功 | 73 段落，1,550 个正文字符，非空 |
| `video_001-二次函数.pptx` | 62,450 bytes | `python-pptx` 打开成功 | 12 页，1,908 个文本字符，非空 |

内容检查：

```text
出现「进程」/「线程」/「操作系统」：False
包含「二次函数」：True
包含一般形式 y=ax²+bx+c：True
包含整式/最高次数判断条件：True
包含 (10-x)(6-x) 面积模型：True
```

### 4.2 默认保存目录

`ExportService`：

```text
backend/app/core/export_service.py:37
self.exports_dir = self.settings.exports_dir
```

默认：

```text
E:\monkey-know\data\exports
```

Word 路径：

```python
exports_dir / f"{document.video_id}.docx"
```

PPT 路径：

```python
default_output_name(document)
```

`default_output_name()`：`backend/app/core/ppt_builder.py:48–52`

```text
{video_id}-{清理后的标题，最多40字符}.pptx
```

无标题时：

```text
{video_id}.pptx
```

### 4.3 实际 API 下载验证

使用真实 `ExportService` + `AnalysisStorage` + FastAPI `TestClient`，没有启动服务器，也没有调用 AI：

```text
GET /api/v1/videos/video_001/exports/word
→ 200
→ 39,238 bytes
→ Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document
→ Content-Disposition: attachment; filename="video_001.docx"

GET /api/v1/videos/video_001/exports/ppt
→ 200
→ 62,450 bytes
→ Content-Type: application/vnd.openxmlformats-officedocument.presentationml.presentation
→ Content-Disposition: attachment; filename*=utf-8''video_001-二次函数.pptx
```

路由：

```text
backend/app/api/videos.py:361  GET /videos/{video_id}/exports/word
backend/app/api/videos.py:395  GET /videos/{video_id}/exports/ppt
```

Router 前缀：

```text
backend/app/api/videos.py:50
router = APIRouter(prefix="/api/v1", tags=["videos"])
```

完整 URL：

```text
http://127.0.0.1:8000/api/v1/videos/{video_id}/exports/word
http://127.0.0.1:8000/api/v1/videos/{video_id}/exports/ppt
```

### 4.4 前端访问风险

项目根目录中没有 `frontend/` 源码，因此不能验证具体前端调用。

已确认：

- `data/exports` 没有作为静态目录挂载；
- 文件只能通过上述 API 路由下载；
- FastAPI `main.py` 没有配置 CORS middleware；
- 如果前端跨域直接请求 API，浏览器可能被 CORS 拦截；
- 如果前端拼接 `/data/exports/...` 静态 URL，则无法访问。

**结论：生成成功不等于前端一定可访问。**  
需要队友确认前端使用上述 `/api/v1/.../exports/...` 路由，并确认同源代理或 CORS 配置。

---

## 5. 可用启动命令与 API

### 5.1 启动后端

从项目根目录：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

或：

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 5.2 主要接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/videos` | 上传视频 |
| POST | `/api/v1/videos/{video_id}/analyze` | 启动视频分析任务 |
| GET | `/api/v1/tasks/{task_id}` | 查询任务状态 |
| GET | `/api/v1/videos/{video_id}/analysis` | 获取分析结果 |
| GET | `/api/v1/videos/{video_id}/knowledge-points` | 搜索知识点 |
| GET | `/api/v1/videos/{video_id}/exports/word` | 下载/生成 Word |
| GET | `/api/v1/videos/{video_id}/exports/ppt` | 下载/生成 PPT |

导出接口行为：

- 文件已存在：直接返回；
- 文件不存在：调用 `ExportService` 生成后返回；
- 生成失败：统一返回 `EXPORT_FAILED`；
- 不会自动修改前端代码。

---

## 6. 本轮测试结果

执行命令（从 `backend` 目录）：

```powershell
..\.venv\Scripts\python.exe -m pytest -q
```

实际结果：

```text
385 passed, 2 skipped in 5.95s
```

两个 skip 均与 Windows 符号链接权限有关：

- `tests/test_config.py:473`
- `tests/test_frame_extractor.py:137`

不是业务逻辑失败。

额外验证：

- 真实 manual transcript Schema 校验：通过；
- Mock AI 生成 `AnalysisDocument`：通过；
- 真实 `ExportService` 生成 Word/PPT：通过；
- `python-docx` / `python-pptx` 重新打开：通过；
- FastAPI `TestClient` 实际下载 Word/PPT：均返回 200。

---

## 7. 当前已完成能力

- 视频上传与任务调度；
- 视频 probe、音频提取、关键帧提取；
- faster-whisper 转录封装；
- 本地模型目录路径可直接传给 `Transcriber(model_size=...)`；
- Transcript Schema 校验；
- AI 分析编排（真实 API 和可注入 fake client）；
- AnalysisDocument Schema 校验与 JSON 存储；
- Word 导出；
- PPT 导出；
- Word/PPT 下载 API；
- 385 个后端测试通过。

---

## 8. 未完成能力与已知问题

### 8.1 未完成

- `VideoAnalysisService` 没有直接复用已有 Transcript 的入口；
- 没有“跳过视频处理、只对 Transcript 做 AI 分析”的正式服务方法；
- 没有真实前端源码可验证下载交互；
- 没有实际执行本地 `manual-small` 的 CTranslate2 加载测试；
- 没有真实 DeepSeek API 集成测试（本轮按限制不调用）。

### 8.2 已知问题

1. **Transcript 字段名不一致**  
   `video_001_manual_transcript.json` 使用 `duration`，Schema 使用 `duration_sec`；  
   `duration` 被忽略，Schema 由最后片段推导 `561.4`，视频实际 `560.76`。

2. **最后片段超出视频时长约 0.64 秒**  
   需要确认音频/转录时间轴是否允许该偏差。

3. **前端下载路径未验证**  
   项目没有前端源码；必须使用 `/api/v1/videos/{video_id}/exports/...`，不能直接访问 `data/exports`。

4. **CORS 未配置**  
   如果前端独立域名/端口直连 API，可能被浏览器拦截。

5. **已有 Transcript 复用未实现**  
   目前标准视频分析路径仍会重新提取音频并调用 Whisper。

---

## 9. 队友接手时需要做的事情

### 优先

1. 确认前端下载按钮使用：
   - `/api/v1/videos/{video_id}/exports/word`
   - `/api/v1/videos/{video_id}/exports/ppt`
2. 确认前端与后端同源代理，或补充 CORS 配置。
3. 决定是否增加 `VideoAnalysisService.analyze_transcript()` 或可选 `transcript` 参数。
4. 修正 manual transcript 的顶层 `duration` / `duration_sec` 字段，或分析时显式传真实视频时长。

### 模型

5. 使用本地模型时，必须把目录传给 `model_size`：

   ```python
   Transcriber(model_size=r"E:\monkey-know\data\models\manual-small")
   ```

   仅设置 `model_root` 不会使用该目录。

6. 首次真实加载本地模型前，确认 CTranslate2 接受 `manual-small` 文件集。

### 数据

7. 不要删除：
   - `data/videos/video_001.mp4`
   - `data/transcripts/audio/video_001.wav`
   - `data/transcripts/video_001_manual_transcript.json`
   - `data/models/manual-small`
8. 本轮生成的测试产物：
   - `docs/handover/artifacts/video_001.docx`
   - `docs/handover/artifacts/video_001-二次函数.pptx`
   - 生成脚本：`docs/handover/generate_math_artifacts.py`

### 测试

9. 修改 `VideoAnalysisService` 后，至少补充：
   - 复用已有 Transcript 不调用 Whisper/FFmpeg 的测试；
   - source duration 使用视频真实时长；
   - 导出 API 的 200 和错误路径测试。
10. 再运行完整测试：

    ```powershell
    ..\.venv\Scripts\python.exe -m pytest -q
    ```

---

## 10. 验证状态汇总

| 项目 | 状态 |
|---|---|
| Python / venv | 已实际验证 |
| requirements 完整性 | 已实际验证 |
| FFmpeg / FFprobe 可用 | 已实际验证（仅版本） |
| faster-whisper / CTranslate2 导入 | 已实际验证 |
| 本地模型四文件 | 已实际验证 |
| `.env` 与 Key 是否配置 | 已实际验证（不输出内容） |
| real Transcript Schema | 已实际验证 |
| Transcript → AIAnalysisPayload | 已通过 Mock 验证 |
| AnalysisDocument | 已通过 Mock 验证 |
| 数学专用 Mock 内容 | 已实际验证（4 个知识点，evidence quote 通过） |
| Word/PPT 实际生成 | 已实际验证 |
| Word/PPT 可重新打开 | 已实际验证 |
| Word/PPT 无操作系统内容 | 已实际检查（关键字不存在） |
| Word/PPT API 下载 | 已通过 TestClient 验证 |
| 真实 DeepSeek 调用 | 未执行，按限制禁止 |
| Whisper 重新运行 | 未执行 |
| 模型重新下载 | 未执行 |
| FFmpeg 重新提取音频 | 未执行 |
| 前端实际访问 | 无法验证，项目无前端源码 |
| 本地 manual-small 运行时加载 | 未验证 |
| Transcript 复用入口 | 尚未实现 |

---

## 附：关键源码位置

```text
backend/app/core/transcriber.py:38–70           Transcriber 构造与懒加载
backend/app/core/transcriber.py:72–112          transcribe()
backend/app/core/transcriber.py:114–122         save_json()
backend/app/core/video_analysis_service.py:98–175  analyze_video()
backend/app/core/video_analysis_service.py:134–141 音频/转录
backend/app/core/ai_service.py:153–220          AI analyze()
backend/app/core/prompts.py:399                 build_messages()
backend/app/core/export_service.py:43–72        Word/PPT 导出
backend/app/core/ppt_builder.py:48–52           PPT 默认文件名
backend/app/api/videos.py:361–390               Word 下载路由
backend/app/api/videos.py:395–430               PPT 下载路由
backend/app/core/schemas.py:154–184             Transcript Schema
```
