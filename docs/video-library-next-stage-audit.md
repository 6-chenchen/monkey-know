# 猴知了统一视频库下一阶段技术核查

> 核查时间：2026-12-09  
> 核查性质：只读源码与现有测试检查；仅用 ffprobe 读取 `video_001.mp4` 元数据，未转码、未修改视频、未调用 Whisper/DeepSeek、未修改 Python 源码或配置。  
> 本文档路径：`docs/video-library-next-stage-audit.md`

---

## 1. 核查结论

### 1.1 可以直接验证第一条预置视频

`data/videos/video_001.mp4` 可以直接进入现有分析 API，**不需要先经过上传接口**。

准确请求：

```http
POST /api/v1/videos/video_001/analyze
Content-Type: application/json
```

请求体可以省略，或：

```json
{
  "overwrite": false
}
```

成功响应：

```http
202 Accepted
```

```json
{
  "video_id": "video_001",
  "status": "pending"
}
```

原因：

- 文件名 `video_001.mp4` 的 stem 是 `video_001`；
- `video_001` 匹配现有 `VIDEO_ID_PATTERN`；
- `videos.py:73–85` 的 `_find_video()` 会在 `data/videos/` 中扫描支持的扩展名；
- 不需要上传流程生成的 `v_<uuid>` 前缀。

### 1.2 当前数据状态

实际本地：

```text
data/videos/video_001.mp4     1 个视频，26,186,809 bytes
data/transcripts/             0 个文件
data/transcripts/audio/       0 个文件
data/frames/                  0 个文件
data/analyses/                0 个文件
data/exports/                 0 个文件
data/models/                  0 个文件
```

`video_001.mp4` 的 ffprobe 元数据：

| 字段 | 值 |
|---|---|
| 时长 | 560.762993 秒 |
| 容器 | mov,mp4,m4a,3gp,3g2,mj2 |
| 视频编码 | h264 |
| 分辨率 | 1280×720 |
| 帧率 | 30/1 |
| 音频编码 | aac |
| 声道 | 2 |
| 采样率 | 44100 Hz |
| 文件大小 | 24.97 MiB |

当前还没有任何实际分析产物，因此下面关于产物的判断来自源码路径，而不是已有 JSON。

### 1.3 当前真正缺口

| 能力 | 状态 |
|---|---|
| 预置视频直接分析 | **已经实现** |
| 上传视频统一进入 `data/videos` | **已经实现** |
| AnalysisDocument JSON 落盘 | **已经实现** |
| 单视频知识点检索 | **已经实现** |
| 关键帧文件生成 | **已经实现** |
| 帧精确时间戳索引 | **未实现** |
| 帧图片 HTTP 访问 | **未实现** |
| 原视频播放/流接口 | **未实现** |
| 跨视频知识点检索 | **未实现** |
| curated/teacher_upload 来源区分 | **未实现** |
| `searchable` 显式开关 | **未实现** |

---

## 2. 涉及的真实源码文件与函数

| 文件 | 关注点 |
|---|---|
| `backend/app/api/videos.py` | 上传、`_find_video()`、analyze、单视频检索、Word/PPT |
| `backend/app/core/video_analysis_service.py` | 组件初始化、分析主流程、`last_frames`、最终 JSON 保存 |
| `backend/app/core/storage.py` | `AnalysisStorage.load/save/exists` |
| `backend/app/core/frame_extractor.py` | 抽帧、文件名、返回结构、路径校验 |
| `backend/app/core/video_processor.py` | 音频输出路径 |
| `backend/app/core/transcriber.py` | 转录片段、`last_info`、`save_json` |
| `backend/app/core/schemas.py` | KnowledgePoint 与 AnalysisDocument 字段 |
| `backend/app/main.py` | lifespan、单 worker、没有静态视频/帧路由 |
| `backend/app/api/schemas.py` | API 结果与搜索响应模型 |
| `backend/tests/test_api_videos.py` | 当前 API 行为测试 |
| `backend/tests/test_api_tasks.py` | 任务队列行为测试 |
| `.venv/Lib/site-packages/starlette/responses.py` | 已安装 Starlette 的 FileResponse Range 实现 |

---

## 3. 预置视频处理

### 3.1 `video_001.mp4` 能否直接分析

**能。**

`_find_video()`：

```python
for suffix in SUPPORTED_VIDEO_SUFFIXES:
    candidate = (Path(settings.videos_dir) / f"{video_id}{suffix}").resolve()
    if candidate.is_file():
        matches.append(candidate)
```

源码：`backend/app/api/videos.py:73–85`

当前 `settings.videos_dir` 为 `data/videos`，文件：

```text
data/videos/video_001.mp4
```

查找结果：

```text
data/videos/video_001.mp4
```

### 3.2 是否必须先经过上传 API

**不需要。**

上传 API 只负责：

- 生成新的 `v_<uuid>`；
- 写入 `settings.videos_dir`；
- 返回 video_id。

预置视频只要按同样约定放入：

```text
data/videos/{video_id}{suffix}
```

就可以直接调用 analyze。

上传和预置最终都进入同一个 `videos_dir`，因此两者在分析链路中没有目录差异。

### 3.3 准确请求

```http
POST /api/v1/videos/video_001/analyze
Content-Type: application/json
```

请求体：

```json
{
  "overwrite": false
}
```

也可以不带请求体，默认 `overwrite=false`。

成功：

```http
202 Accepted
```

```json
{
  "video_id": "video_001",
  "status": "pending"
}
```

### 3.4 风险与验收标准

**风险：**

- `video_001` 当前没有分析 JSON；如果之前有旧 JSON，默认 `overwrite=false` 会被拒绝为 `409 ANALYSIS_EXISTS`。
- 如果 `data/videos` 同时存在 `video_001.mp4` 和 `video_001.mkv`，会返回 `409 VIDEO_AMBIGUOUS`。
- 分析实际执行需要 ffmpeg、Whisper 模型和 DeepSeek API Key。
- 单 worker 串行，560 秒视频可能需要较长时间。

**验收标准：**

- analyze 返回 `202`；
- `GET /api/v1/videos/video_001/status` 能进入 `pending/processing`；
- 最终进入 `completed` 或 `failed`；
- 失败时 `status.error` 有安全 code/message。

---

## 4. 视频分析产物

### 4.1 持久化产物

#### 音频

`VideoProcessor.extract_audio()`：

源码：`backend/app/core/video_processor.py:179–184`

输出：

```text
settings.transcripts_dir/audio/{video_id}.wav
```

对于第一条视频：

```text
data/transcripts/audio/video_001.wav
```

**持久化：是。**

#### 关键帧

`FrameExtractor.extract()`：

源码：`backend/app/core/frame_extractor.py:85–150`

输出：

```text
data/frames/video_001/{int(timestamp)}.jpg
```

例如：

```text
data/frames/video_001/20.jpg
```

**持久化：是，图片文件会写入。**

#### AnalysisDocument

`VideoAnalysisService` 只有在 AI 分析成功后调用：

源码：`backend/app/core/video_analysis_service.py:162–174`

```python
document = self.ai_service.analyze(...)
storage_path = self.storage.save(document, overwrite=overwrite)
```

存储位置：

```text
settings.analyses_dir/{video_id}.json
```

对于第一条视频：

```text
data/analyses/video_001.json
```

**持久化：是，且只有分析成功后才写入。**

### 4.2 只在内存中的产物

`VideoAnalysisService` 实例字段：

源码：`video_analysis_service.py:92–96`

```python
last_video_info
last_transcript
last_frames
last_document
last_storage_path
```

这些字段只在当前服务实例中有效。

其中：

- `last_transcript` 是规范化后的 Transcript；
- `last_frames` 是 `FrameExtractor.extract()` 返回的精确时间戳列表；
- `last_document` 是 AnalysisDocument 对象；
- `last_storage_path` 是 JSON 路径。

**`last_frames` 不会随 AnalysisDocument 一起保存。**

### 4.3 原始 transcript JSON 是否会生成

**FastAPI 分析流程不会生成原始 transcript JSON。**

服务只做：

1. `transcriber.transcribe()`；
2. 得到 segments；
3. 在内存构造 `Transcript`；
4. 送入 AI。

`Transcriber.save_json()` 存在：

- `transcriber.py:115–121`

但 `VideoAnalysisService` 没有调用它。

旧 CLI pipeline 会写：

```text
data/transcripts/{video_id}.json
```

源码：`run_pipeline.py:92–96`，但这不是当前 FastAPI 服务流程。

### 4.4 分析失败时留下什么

按当前视频分析顺序：

```text
probe 视频
→ 提取音频
→ Whisper 转录
→ 提取关键帧
→ 检查 segments 非空
→ AI 分析
→ 保存 AnalysisDocument
```

源码：`video_analysis_service.py:125–174`

因此：

- **失败在 probe 阶段**：可能没有新音频、帧、JSON；
- **失败在转录阶段**：可能已留下 `.wav`，没有 JSON；
- **转录为空**：`.wav` 与关键帧可能已经写入，但不会保存 AnalysisDocument；源码 `video_analysis_service.py:144–150` 明确先抽帧，再检查空转录；
- **AI 失败**：音频、帧可能已经存在，但不会保存新 AnalysisDocument；
- **overwrite 失败**：旧 AnalysisDocument 仍保留，旧导出可能已在 API worker 覆盖前被清理；新 JSON 不会写入。

因此“有帧文件”不等于“有成功分析”，前端不能仅凭 frames 目录判断可检索。

---

## 5. 关键帧

### 5.1 返回结构

`FrameExtractor.extract()` 返回：

```python
[
    {
        "timestamp": 20.0,
        "path": "frames/video_001/20.jpg",
    }
]
```

源码：`frame_extractor.py:144–149`

`timestamp`：

```python
round(float(ts), 1)
```

源码：`frame_extractor.py:146`

`path`：

- 相对于 `path_root`；
- 在 VideoAnalysisService 中 `path_root=settings.data_dir`；
- POSIX 分隔符。

### 5.2 帧数量

- 默认 `max_frames=200`：`frame_extractor.py:38`
- 场景切换点；
- 每 30 秒兜底网格：`frame_extractor.py:190–196`
- 相邻过近时间点合并：`frame_extractor.py:162–166`
- dHash 去重：`frame_extractor.py:135–143`

因此实际帧数不固定，最多 200。

### 5.3 图像文件名与真实时间戳可能不一致

**会不一致。**

文件名：

```python
out_dir / f"{int(ts)}.jpg"
```

源码：`frame_extractor.py:117`

例如：

```text
timestamp = 20.76
filename  = 20.jpg
```

而返回列表是：

```text
20.8
```

因为时间戳使用：

```python
round(float(ts), 1)
```

所以：

- 文件名：整数截断；
- 返回 timestamp：0.1 秒精度；
- 两者可能相差接近 1 秒；
- 不能把文件名当成精确时间戳。

### 5.4 是否有根据 `start_sec` 找最近帧的函数

**没有。**

当前没有：

- `nearest_frame()`
- frame index
- frame API
- 从 KnowledgePoint 到 frame 的关联逻辑

只能扫描 `data/frames/{video_id}/*.jpg` 并从文件名反推整数秒，但会丢失精确时间。

### 5.5 路径安全

`FrameExtractor`：

- 在创建目录/写入前校验 `frame_root` 位于 `path_root`：`frame_extractor.py:70–75`
- 校验 `out_dir`：`frame_extractor.py:104–110`
- 返回路径使用 `resolve()/relative_to()`：`frame_extractor.py:77–82`

磁盘写入路径安全，但**没有 HTTP 图片访问接口**。

---

## 6. 全局检索

### 6.1 当前单视频检索

接口：

```http
GET /api/v1/videos/{video_id}/knowledge-points?q=...
```

实现：`backend/app/api/videos.py:307–355`

流程：

1. 校验 video_id；
2. `_load_document(video_id, registry, storage)`；
3. 取 `document.content.knowledge_points`；
4. 对 `name / aliases / tags / definition / explanation` 做 `normalize_for_match()`；
5. 统计 `total`；
6. 按 `offset/limit` 分页。

必须提供 `video_id`，因为路由和 `_load_document()` 都以它为入口。

### 6.2 是否可以直接扫描 `data/analyses/*.json`

**可以。**

5–10 个视频不需要数据库。最小实现：

```text
settings.analyses_dir.glob("*.json")
  → 从文件名提取 video_id
  → AnalysisStorage.load(video_id)
  → 遍历 knowledge_points
  → normalize_for_match(q)
  → 汇总
  → 分页
```

`AnalysisStorage.load()` 会做 JSON 解析、video_id 校验和 AnalysisDocument Schema 校验：`storage.py:108–138`。

### 6.3 覆盖失败时旧结果是否会被误当最新成功结果

**会存在这个风险。**

当前覆盖失败行为：

- 旧 AnalysisDocument JSON 保留；
- 新 JSON 不写入；
- 当前进程 TaskRegistry 状态为 `failed`；
- `GET result` 会返回旧文档，并标记 `is_last_successful_result=true`；
- 应用重启后，TaskRegistry 丢失，旧 JSON 被恢复为 `completed`。

如果全局检索只是：

```text
扫描 analyses/*.json
```

它会把旧 JSON 当成该视频的当前分析结果返回，无法知道：

- 最近一次覆盖是否失败；
- 当前结果是否为 last-good；
- 是否应该标记 `is_last_successful_result`。

第一版至少需要：

- 响应中标记 `is_last_successful_result`（如果能拿到当前 TaskRegistry 状态）；
- 或接受“全局检索返回最后一次成功分析”，并在前端说明；
- 或增加轻量资源索引/状态持久化。

不能在不加标记的情况下把旧结果当作“最新成功分析”。

### 6.4 最小全局接口建议

```http
GET /api/v1/library/knowledge-points?q=函数&limit=20&offset=0
```

建议响应：

```json
{
  "query": "函数",
  "total": 2,
  "items": [
    {
      "video_id": "video_001",
      "video_title": "一次函数",
      "knowledge_point_id": "kp1",
      "name": "一次函数",
      "definition": "...",
      "explanation": "...",
      "start_sec": 12.4,
      "end_sec": 35.0,
      "tags": ["函数"],
      "aliases": ["线性函数"],
      "frame_timestamp": 12.0,
      "frame_url": "/api/v1/videos/video_001/frames/12",
      "is_last_successful_result": true
    }
  ]
}
```

第一版不需要：

- 数据库；
- Redis；
- Celery；
- 向量数据库；
- 复杂 RAG。

---

## 7. 播放和图片访问

### 7.1 当前是否有原视频播放接口

**没有。**

当前 `main.py:76–83` 只挂载现有 API router：

```python
app.include_router(router)
```

没有：

- `/api/v1/videos/{video_id}/stream`
- `/download`
- `StaticFiles` 视频目录挂载

所以 `data/videos/video_001.mp4` 不能被前端直接播放。

### 7.2 当前是否有关键帧图片接口

**没有。**

`data/frames` 只是磁盘目录。

没有：

- frame route；
- frame `FileResponse`；
- `StaticFiles`；
- `frame_url` 字段。

### 7.3 FileResponse 的 HTTP Range 是否有实现

已检查当前环境：

```text
Starlette 1.10.0
```

`starlette/responses.py` 中的 `FileResponse` 确实实现了 Range：

- `accept-ranges: bytes`：`responses.py:324`
- 读取 `Range` / `If-Range`：`responses.py:367–374`
- 单 Range 返回 206 和 `Content-Range`：`responses.py:440–446`
- 多 Range 返回 206：`responses.py:459–474`
- 支持 `RangeNotSatisfiable` 416：`responses.py:296–297`、`382–383`

**结论：**

- 已安装的 Starlette `FileResponse` 有 Range 实现；
- 但当前猴知了 API **没有把视频文件交给 FileResponse**；
- 当前 Word/PPT 的 FileResponse 不会让视频播放自动可用；
- 新增视频流接口后，Range 才能被实际暴露和验证。

### 7.4 前端能否根据 `start_sec` 跳转

**当前不能，因为缺少视频 URL。**

实现视频流接口后可以：

```html
<video :src="videoUrl" controls></video>
```

```javascript
video.currentTime = start_sec;
```

验收时必须实际验证：

- 视频接口返回 `200`；
- `Range: bytes=...` 返回 `206`；
- 浏览器能拖动进度条；
- 设置 `currentTime` 能定位。

不能只凭“Starlette 支持 Range”就认为产品已支持；当前没有对应路由，必须补接口并测试。

---

## 8. 当前能力与缺口

| 能力 | 状态 | 依据 |
|---|---|---|
| 预置视频直接分析 | 已经实现 | `_find_video()`，`videos.py:73–85` |
| 上传视频和预置视频共用目录 | 已经实现 | 上传保存 `videos.py:192–193` |
| 视频分析 | 已经实现 | `VideoAnalysisService` |
| 音频落盘 | 已经实现 | `video_processor.py:183–184` |
| Whisper 转录 | 已经实现 | `transcriber.py:72` |
| 原始 transcript JSON | 未实现 | service 未调用 `save_json` |
| 关键帧图片生成 | 已经实现 | `frame_extractor.py:117` |
| 精确帧时间戳持久化 | 未实现 | 只有 `last_frames` 内存 |
| AnalysisDocument JSON | 已经实现 | `storage.py:85–106` |
| 单视频知识点检索 | 已经实现 | `videos.py:307–355` |
| 跨视频知识点检索 | 未实现 | 无全局路由/扫描 |
| 帧图片 HTTP 访问 | 未实现 | 无路由/静态挂载 |
| 原视频播放 | 未实现 | 无视频 FileResponse |
| FileResponse Range | 库已实现，API 未暴露 | Starlette `responses.py` |
| 来源区分/检索开关 | 未实现 | AnalysisDocument 无此字段 |

---

## 9. 推荐开发顺序

### 第一步：第一条视频完成真实分析

先验证现有链路，不写新业务代码：

1. 启动 API；
2. 调用 `POST /api/v1/videos/video_001/analyze`；
3. 轮询 status；
4. 获取 result；
5. 检查音频、帧、JSON 实际产物。

需要真实 ffmpeg、Whisper 模型和 DeepSeek API。  
**本轮不执行**。

### 第二步：关键帧索引

新增：

- `backend/app/core/frame_index.py`

建议 sidecar：

```text
data/frames/video_001/index.json
```

在分析成功后保存：

```json
{
  "video_id": "video_001",
  "frames": [
    {"timestamp": 12.4, "file": "12.jpg"}
  ]
}
```

不要修改 core `AnalysisDocument`。

### 第三步：关键帧图片接口

新增：

- `backend/app/api/frames.py`

接口：

```http
GET /api/v1/videos/{video_id}/frames/{timestamp}
```

返回最近 JPEG，路径必须使用 `resolve/relative_to` 限制。

### 第四步：视频流接口

新增：

- `backend/app/api/streaming.py`

接口：

```http
GET /api/v1/videos/{video_id}/stream
```

使用 `FileResponse`，验证 Range 和浏览器定位。

### 第五步：全局知识点检索

新增：

- `backend/app/api/library.py`
- 可选 `backend/app/core/library.py`

扫描 `data/analyses/*.json`，汇总、分页、关联 frame metadata。

### 第六步：可选资源索引

只有在需要以下能力时新增 `data/library.json`：

- `curated` / `teacher_upload`；
- `searchable=false`；
- 持久化 uploaded/processing/completed/failed；
- 来源、作者、许可、原始 URL；
- 公开库筛选。

### 第七步：前端联调

- 全局搜索结果；
- 关键帧缩略图；
- 跳转视频并设置 `currentTime=start_sec`；
- 失败/覆盖失败/旧结果提示。

---

## 10. 第一条视频端到端验证步骤

以下按“真实端到端”设计；本轮不执行真实 Whisper、DeepSeek 或 ffmpeg 处理。

### 步骤 1：预检

**操作：**

```text
ffprobe data/videos/video_001.mp4
```

**需要真实工具：** ffprobe（已可用）。  
**不需要：** Whisper、DeepSeek。

**验收：**

- 文件存在；
- 扩展名 `.mp4` 支持；
- `video_001` 合法；
- 时长约 560.76 秒；
- 音轨存在。

**风险：**

- 文件损坏；
- 无音轨；
- 多扩展名冲突。

### 步骤 2：启动 API

**操作：**

```text
uvicorn app.main:app --workers 1
```

**需要：**

- ffmpeg；
- 单进程部署。

**不需要：**

- 此时不一定要 DeepSeek key；
- 不需要立即加载 Whisper 模型。

**验收：**

- app 启动成功；
- `/openapi.json` 可访问；
- 默认分析服务构造未因 ffmpeg 缺失失败。

**风险：**

- ffmpeg 不在 PATH；
- 多 worker 会破坏内存任务表。

### 步骤 3：启动第一条视频分析

**请求：**

```http
POST /api/v1/videos/video_001/analyze
Content-Type: application/json

{"overwrite": false}
```

**需要真实：**

- ffmpeg（音频/关键帧）；
- Whisper 模型（转录）；
- DeepSeek API（AI 分析）。

**验收：**

- 202；
- `status=pending`；
- status 可进入 `processing`。

**风险：**

- 已有 JSON → 409；
- 队列满 → 429；
- 清理失败 → 202 后异步 failed；
- 560 秒视频耗时较长。

### 步骤 4：轮询状态

**请求：**

```http
GET /api/v1/videos/video_001/status
```

**需要：** 无额外真实调用。  
**验收：**

- 状态变化：pending → processing → completed/failed；
- completed 时 error=null；
- failed 时 error code 安全。

**风险：**

- 单 worker 导致长时间 processing；
- 没有进度百分比；
- 应用重启会丢失 pending/processing/failed 状态。

### 步骤 5：获取分析结果

**请求：**

```http
GET /api/v1/videos/video_001/result
```

**需要：** 已完成分析。  
**验收：**

- 200；
- `document.video_id == "video_001"`；
- `document.source.duration_sec` 接近 560.76；
- `content.knowledge_points` 至少 1 条；
- 每条有 `id/name/start_sec/end_sec`。

**风险：**

- 空转录；
- AI 超时/质量失败；
- JSON Schema 不兼容；
- 覆盖失败时可能返回旧结果，需看 `status` 和 `is_last_successful_result`。

### 步骤 6：单视频知识点检索

**请求：**

```http
GET /api/v1/videos/video_001/knowledge-points?q=<结果中的关键词>&limit=20&offset=0
```

**需要：** 无额外真实调用。  
**验收：**

- 200；
- `total` 与 `items` 正确；
- 每条有 `id/name/definition/explanation/start_sec/end_sec`；
- 无匹配时 `items=[]`。

**风险：**

- q 归一化为空 → 422；
- 结果不存在/未完成 → 404/409。

### 步骤 7：生成 Word/PPT

**请求：**

```http
GET /api/v1/videos/video_001/exports/word
GET /api/v1/videos/video_001/exports/ppt
```

**需要：** 已完成 AnalysisDocument；不需要再次 AI。  
**验收：**

- 200；
- content-type 正确；
- Word/PPT 文件非空；
- PPT 文件名根据标题生成。

**风险：**

- 文件生成失败；
- 覆盖分析前旧导出已被清理；
- 失败时返回 JSON 错误而不是文件。

### 步骤 8：真实播放与时间戳定位

**当前不可验证：没有视频流接口。**

后续接口补齐后再验收：

```text
GET /api/v1/videos/video_001/stream
Range: bytes=0-1023
```

验收：

- 200/206；
- `Content-Range`；
- 浏览器跳转到 `start_sec`；
- 视频关键帧和搜索结果时间一致。

**风险：**

- Range 不生效；
- 服务端路径暴露；
- 浏览器无法 seek；
- 原视频格式/编码兼容性。

---

## 11. 测试计划：真实与 Mock 的边界

### 可以 Mock 的部分

- 上传接口（TestClient）；
- `VideoAnalysisService`（Fake 服务）；
- AI 返回（Fake `AIAnalysisService`）；
- Transcriber（Fake `transcribe()`）；
- 帧提取算法（monkeypatch `_collect_timestamps`、`_grab`、`_dhash`）；
- 任务状态/队列；
- Word/PPT 导出（Fake ExportService）。

现有 API 测试已经大量采用 Fake 和 TestClient，不调用真实 AI/Whisper。

### 必须真实的部分

第一条视频的最终端到端验证需要：

- 真实视频文件 `data/videos/video_001.mp4`；
- 真实 ffmpeg/ffprobe；
- 真实 Whisper 模型和转录；
- 真实 DeepSeek API（仅正式 E2E，本轮禁止）。

**不允许**用 Mock 的转录/AI 结果声称第一条视频已经完成真实端到端验证。

### 建议分层

```text
L1 单元/接口测试：
  Fake AI / Fake Transcriber / TestClient
  不产生真实音频/帧/分析

L2 视频处理集成测试：
  真实 ffprobe/ffmpeg
  Fake Transcriber / Fake AI
  验证音频、帧、失败产物

L3 第一条视频真实验证：
  真实 ffmpeg + Whisper + DeepSeek
  验证完整 AnalysisDocument、检索、导出
```

本轮只做源码核查，不执行 L1/L2/L3 中的真实处理。

---

## 12. 风险与最终建议

### 主要风险

1. **当前没有分析 JSON**：第一条视频尚未完成真实分析。
2. **帧时间戳不精确落盘**：只有 `last_frames` 内存，重启/任务结束后丢失。
3. **没有帧/视频访问接口**：前端不能展示帧或播放。
4. **全局检索不存在**：必须新增扫描 analyses 的接口。
5. **覆盖失败旧 JSON 可能被全局检索误当最新**：需要明确 last-good 标记。
6. **来源和 searchable 无法从 AnalysisDocument 推导**：如需筛选，需要轻量索引。
7. **单 worker**：560 秒视频会阻塞后续任务。
8. **transcript 原始 JSON 不持久化**：后续若要做更细粒度证据展示，需要单独保存。

### 最终建议

按以下顺序推进：

```text
第一条视频真实分析
  → 帧索引
  → 帧图片接口
  → 视频流接口
  → 扫描 analyses 的全局检索
  → 前端关键帧/时间戳联调
```

第一条视频的真实分析是后续所有功能的基础；在它完成前，不应把静态代码检查当成端到端验证完成。
