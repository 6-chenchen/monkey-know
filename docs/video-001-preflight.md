# video_001 真实分析前运行环境预检

> 预检时间：2026-12-09  
> 测试素材：`data/videos/video_001.mp4`  
> 性质：只读预检。未调用 DeepSeek API，未启动 Whisper，未下载模型，未执行真实分析，未修改源码、配置、`.env` 或视频。  
> 本文档路径：`docs/video-001-preflight.md`

---

## 1. 预检结论

### 总体状态

```text
可以启动 API，也可以进入第一次真实分析流程；
但首次真实转录前，需要允许 Whisper 下载/加载 small 模型，否则转录阶段会失败。
```

### 关键结论

| 项目 | 结果 |
|---|---|
| `.env` | **存在**（项目根） |
| DeepSeek API Key | **存在**（true；未输出任何密钥内容） |
| ffmpeg | 可用 |
| ffprobe | 可用 |
| `video_001.mp4` | 存在、可读 |
| 视频格式/编码 | MP4 / H.264 / AAC |
| 视频是否有音轨 | **有** |
| 视频 ID 合法性 | `video_001` **合法** |
| Whisper 包 | 已安装 `faster-whisper 1.2.1` |
| Whisper 默认模型 | `small` |
| Whisper 默认设备 | `cpu` |
| Whisper 默认计算类型 | `int8` |
| Whisper 模型缓存 | **空**（`data/models` 无文件） |
| 旧分析 JSON | **不存在** |
| API Key 费用风险 | **存在**，真实分析会消耗 DeepSeek tokens |
| 是否需要模型下载 | **可能需要**，首次加载 `small` 时触发 |

**是否可以现在直接跑真实 E2E：有条件。**

- API Key：已具备；
- ffmpeg：已具备；
- 视频：已具备；
- 分析服务初始化：可满足；
- **Whisper 模型：未缓存，首次运行需要网络/下载权限**。

---

## 2. 环境配置

### 2.1 `.env`

```text
项目根 .env：存在
```

API 的 `get_settings()` 从项目根加载 `.env`。  
从 `backend` 工作目录启动 API 时，配置解析到的 `project_root` 仍是：

```text
E:\monkey-know
```

### 2.2 DeepSeek API Key

只报告存在性：

```text
effective_api_key_present = true
```

**未输出密钥、密钥片段、长度以外的任何内容。**

### 2.3 DeepSeek 配置

| 配置 | 值 |
|---|---|
| model | `deepseek-flash` |
| base_url | `https://api.deepseek.com` |
| timeout | `180.0` 秒 |
| max_retries | `2` |
| max_tokens | `16000` |
| thinking | `disabled` |
| temperature | `0.2` |

说明：

- `max_retries=2` 是 OpenAI SDK 的网络层重试；
- `AIAnalysisService` 还有应用层内容重试，空响应/坏 JSON 最多额外请求一次；
- 任何真实分析都会消耗 DeepSeek tokens。

---

## 3. 视频处理环境

### 3.1 ffmpeg / ffprobe

均已安装并可执行：

```text
ffmpeg 7.1.1-full_build-www.gyan.dev
ffprobe 7.1.1-full_build-www.gyan.dev
```

路径：

```text
C:\Users\MyPC\AppData\Local\Microsoft\WinGet\Packages\
Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\
ffmpeg-7.1.1-full_build\bin\
```

### 3.2 视频文件

```text
data/videos/video_001.mp4
26,186,809 bytes
24.97 MiB
attributes: ReadOnly, Archive
```

文件可被 ffprobe 读取。  
未修改文件，只读取元数据。

### 3.3 ffprobe 元数据

| 字段 | 值 |
|---|---|
| 时长 | 560.762993 秒（约 9 分 20.76 秒） |
| 容器 | mov,mp4,m4a,3gp,3g2,mj2 |
| 总码率 | 373,588 bps |
| 视频编码 | h264 |
| 分辨率 | 1280×720 |
| 音频编码 | aac |
| 音频声道 | 2 |
| 音频采样率 | 44,100 Hz |
| 音轨 | 有 |

视频扩展名 `.mp4` 在 `SUPPORTED_VIDEO_SUFFIXES` 中。  
`video_id = video_001` 匹配 `VIDEO_ID_PATTERN`。

---

## 4. Whisper 环境

### 4.1 默认参数

源码：`backend/app/core/transcriber.py:41–48`

```python
model_size = "small"
device = "cpu"
compute_type = "int8"
language = "zh"
model_root = settings.models_dir
```

对应实际路径：

```text
E:\monkey-know\data\models
```

### 4.2 是否已下载

当前：

```text
data/models 目录存在
文件数量 = 0
```

当前没有缓存的 Whisper 模型文件。

`Transcriber._load()` 在第一次 `transcribe()` 时调用：

```python
WhisperModel(
    self.model_size,
    device=self.device,
    compute_type=self.compute_type,
    download_root=str(self.model_root),
)
```

源码：`transcriber.py:59–70`

因此：

- 构造 `Transcriber` 不会加载模型；
- API 启动不会加载 Whisper；
- 第一次真实 `transcribe()` 会尝试加载 `small`；
- 如果本地没有缓存，可能触发模型下载；
- 本次未下载、未启动模型。

### 4.3 首次运行风险

- 需要网络访问模型源；
- 需要 `data/models` 可写；
- `small` 模型通常为数百 MB 级别；
- CPU + int8 推理可能耗时较长；
- 下载/加载失败会导致任务在转录阶段失败。

---

## 5. 分析服务初始化

### 5.1 VideoAnalysisService 初始化条件

源码：`backend/app/core/video_analysis_service.py:62–90`

默认构造会创建：

```text
AIAnalysisService
AnalysisStorage
VideoProcessor
Transcriber
FrameExtractor
```

其中：

- `VideoProcessor`/`FrameExtractor` 构造时查找 ffmpeg；
- ffmpeg 已可用；
- `Transcriber` 只设置模型路径，不加载模型；
- `AIAnalysisService` 不创建客户端，调用时才读取 Key；
- `AnalysisStorage` 只设置 analyses 目录。

因此：

```text
API 启动本身不要求 Whisper 模型已下载；
API 启动本身不要求立即产生 DeepSeek 请求；
但真实 transcribe/AI 阶段会分别需要模型和 Key。
```

### 5.2 video_001 能否直接进入 analyze_video

**能。**

`VideoAnalysisService.analyze_video(video_path, video_id, ...)` 接收：

```python
video_path = data/videos/video_001.mp4
video_id = "video_001"
```

API 的 `_find_video()`：

```text
settings.videos_dir/video_001{.mp4,.mkv,...}
```

源码：`backend/app/api/videos.py:73–85`

当前只存在：

```text
data/videos/video_001.mp4
```

没有多扩展名冲突。

`video_001` 不需要经过上传 API。

### 5.3 是否存在旧分析 JSON

```text
data/analyses/video_001.json：不存在
```

因此：

- 默认 `overwrite=false` 不会被已有结果拦截；
- 当前可以开始第一次分析；
- 尚无旧结果需要保留或覆盖。

### 5.4 当前 API 启动命令

工作目录：

```text
E:\monkey-know\backend
```

命令：

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 `
  --port 8000 `
  --workers 1
```

必须使用：

```text
--workers 1
```

原因：

- 任务注册表是进程内内存；
- 单 worker 线程池；
- 多进程会导致任务状态不一致。

---

## 6. 运行风险

### 6.1 预计产生的本地文件

真实分析成功后预计产生：

| 文件/目录 | 估算 |
|---|---|
| `data/transcripts/audio/video_001.wav` | 约 17.1 MiB |
| `data/frames/video_001/*.jpg` | 最多 200 张，约 10–40 MiB 典型 |
| `data/analyses/video_001.json` | 通常小于 1 MiB |
| `data/models/...` | 如果首次下载 small，数百 MB |
| `data/exports/video_001.docx` | 仅在下载 Word 时生成 |
| `data/exports/video_001-*.pptx` | 仅在下载 PPT 时生成 |

不会由当前 FastAPI 流程生成：

```text
data/transcripts/video_001.json
```

原始 transcript JSON 目前不落盘。

### 6.2 DeepSeek 费用

会消耗费用的步骤：

```text
VideoAnalysisService.ai_service.analyze()
```

即：

- 正常第一次分析：至少 1 次模型请求；
- 空响应/坏 JSON：应用层最多再请求 1 次；
- SDK 网络层 `max_retries=2` 可能产生额外请求；
- 用户重复提交分析：每次都会重新调用 AI；
- `overwrite=true` 重新分析：会再次调用 AI；
- `overwrite=false` 且已有 JSON：不会调用 AI，返回 409。

不会消耗 DeepSeek 费用的步骤：

- ffprobe；
- ffmpeg 提取音频；
- 关键帧提取；
- Whisper 转录；
- Word/PPT 生成；
- 状态轮询；
- 结果读取；
- 知识点搜索。

### 6.3 重复请求和重试风险

- analyze 接口本身只提交一个任务；
- 同一 video_id 在 pending/processing 时重复提交返回 409；
- 当前没有自动任务重试；
- AI 服务内部有内容重试和 SDK 网络重试；
- 任务失败后用户再次提交会再次产生 AI 费用；
- 应用重启后未完成任务不会被自动恢复。

### 6.4 运行时长风险

视频约 560.76 秒。  
CPU Whisper small 转录可能明显长于视频时长；单 worker 会阻塞后续分析。  
本次没有实际运行，无法给出准确耗时。

### 6.5 文件副作用

- 原始视频只读，不会被修改；
- 音频、关键帧、JSON 会写入 `data`；
- 不覆盖旧 JSON，因为当前不存在；
- 若中途失败，音频/帧可能已存在；
- 失败后分析 JSON 可能不存在。

---

## 7. 建议运行命令

### 7.1 只启动 API（不自动分析）

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app `
  --host 127.0.0.1 `
  --port 8000 `
  --workers 1
```

### 7.2 发起第一次分析

仅在确认 Whisper 模型可下载、且接受 DeepSeek 费用后执行：

```powershell
$body = '{"overwrite": false}'
Invoke-RestMethod `
  -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/analyze' `
  -ContentType 'application/json' `
  -Body $body
```

预期：

```json
{
  "video_id": "video_001",
  "status": "pending"
}
```

### 7.3 轮询状态

```powershell
Invoke-RestMethod `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/status'
```

### 7.4 获取结果

```powershell
Invoke-RestMethod `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/result'
```

### 7.5 搜索知识点

先用 result 中的实际关键词，例如：

```powershell
Invoke-RestMethod `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/knowledge-points?q=进程&limit=20&offset=0'
```

### 7.6 Word/PPT

```powershell
Invoke-WebRequest `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/exports/word' `
  -OutFile 'video_001.docx'

Invoke-WebRequest `
  -Uri 'http://127.0.0.1:8000/api/v1/videos/video_001/exports/ppt' `
  -OutFile 'video_001.pptx'
```

---

## 8. 验收标准

### 8.1 预检通过标准

- `.env` 存在；
- DeepSeek Key 存在；
- ffmpeg/ffprobe 可用；
- `video_001.mp4` 可读且有音轨；
- `video_001` 合法；
- `data/models` 可写；
- 旧分析 JSON 不存在；
- API 工作目录和单 worker 命令明确。

### 8.2 第一次真实分析验收

- analyze 返回 202；
- status 进入 pending/processing；
- status 最终 completed；
- `data/transcripts/audio/video_001.wav` 存在；
- `data/frames/video_001/*.jpg` 存在；
- `data/analyses/video_001.json` 存在且可被 `AnalysisStorage.load("video_001")` 读取；
- `GET result` 返回 `status=completed`；
- `document.video_id == "video_001"`；
- `document.source.duration_sec` 接近 560.76；
- `document.content.knowledge_points` 至少 1 条；
- 知识点有 `start_sec/end_sec`；
- `knowledge-points` 能按关键词返回结果；
- Word/PPT 可以生成。

### 8.3 失败验收

如果失败：

- `status=failed`；
- `error.code` 是可解释的安全错误码；
- 不出现 API Key、转写全文、traceback 或内部路径；
- 明确是 ffmpeg、模型下载、Whisper、AI Provider、AI 内容质量或存储错误。

---

## 9. 当前预检结论

### 已具备

- API Key；
- ffmpeg/ffprobe；
- 第一条视频；
- 分析服务初始化条件；
- 无旧分析 JSON；
- 单 worker 启动命令。

### 尚不具备或无缓存

- Whisper `small` 模型；
- 真实音频/关键帧/分析产物；
- 视频播放/帧图片接口；
- 跨视频检索。

### 建议

先补齐 Whisper 模型缓存/确认允许首次下载，再执行第一次真实分析。  
执行前确认接受 DeepSeek 费用，避免重复提交 analyze 或 `overwrite=true`。

本次未调用 DeepSeek、Whisper 或真实分析；只执行了 ffprobe 元数据读取。
