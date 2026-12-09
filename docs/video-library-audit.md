# 猴知了视频知识库现状审计

> 审计时间：2026-12-09  
> 审计性质：只读检查。未修改 Python 源码，未新增 API，未调用 AI、Whisper 或 ffmpeg，未处理真实视频。  
> 本文档路径：`docs/video-library-audit.md`

---

## 1. 结论摘要

当前项目已经具备：

- 视频上传与本地保存；
- ffmpeg 音频提取；
- Whisper 转录；
- AI 课程分析；
- `AnalysisDocument` JSON 存储；
- Word/PPT 导出；
- 单视频知识点关键词检索；
- 视频级关键帧提取。

当前项目**尚不具备**：

- 本地教学视频库数据（当前 `data/` 为空）；
- 跨视频知识点检索；
- 关键帧的持久化索引或 HTTP 访问接口；
- 原始视频播放/下载接口；
- 根据知识点 `start_sec` 定位最近关键帧的查询能力；
- 前端可直接使用的视频 URL 与帧 URL。

因此，目标功能需要增加三块最小能力：

1. 将关键帧列表从内存/文件系统提升为可查询的持久化索引；
2. 提供安全的视频流和关键帧图片访问接口；
3. 提供扫描 `data/analyses/` 的跨视频知识点检索接口。

第一版不需要数据库、Redis、向量库或 Celery。

---

## 2. 当前实际代码能力

### 2.1 统一目录配置

`backend/app/core/config.py:169–175` 定义：

```python
data_dir: Path = Path("data")
videos_dir: Path | None = None
models_dir: Path | None = None
transcripts_dir: Path | None = None
frames_dir: Path | None = None
analyses_dir: Path | None = None
exports_dir: Path | None = None
```

未显式配置时，子目录从 `data_dir` 派生；解析逻辑在：

- `config.py:220–236`
- `frames_dir` 必须位于 `data_dir` 内：`config.py:239–245`

默认路径：

```text
data/videos
data/models
data/transcripts
data/frames
data/analyses
data/exports
```

### 2.2 视频上传

接口：

```http
POST /api/v1/videos
```

实现：`backend/app/api/videos.py:172–240`

行为：

- 生成 `v_<uuid4.hex>` 形式的 `video_id`：`videos.py:192`
- 视频保存到：

```text
settings.videos_dir/{video_id}{suffix}
```

源码：`videos.py:190–193`

- 只接受视频模块支持的扩展名；
- 最大 2 GiB：`videos.py:52`
- 原文件名只用于提取扩展名，不作为保存路径；
- 保存后没有视频播放/下载接口。

### 2.3 视频处理与转录

`VideoAnalysisService`：

- 默认 `VideoProcessor` 音频目录：

```text
settings.transcripts_dir / "audio"
```

源码：`video_analysis_service.py:76–79`

- 默认 `Transcriber` 模型目录：

```text
settings.models_dir
```

源码：`video_analysis_service.py:81–85`

- 默认 `FrameExtractor`：

```text
frame_root = settings.frames_dir
path_root  = settings.data_dir
```

源码：`video_analysis_service.py:87–90`

`VideoProcessor` 实际音频输出：

```text
settings.transcripts_dir/audio/{video_id}.wav
```

源码：`video_processor.py:179–184`

`Transcriber.transcribe()` 返回带 `start/end/text` 的片段列表：

- `transcriber.py:72`
- `last_info` 保存检测语言和实际时长：`transcriber.py:107`

### 2.4 分析结果

`AnalysisStorage`：

- 只处理 `settings.analyses_dir/{video_id}.json`：`storage.py:148–154`
- `save()`：`storage.py:85–106`
- `load()`：`storage.py:108–138`
- `exists()`：`storage.py:140–142`

`VideoAnalysisService` 在当前流程中：

1. 提取音频；
2. 转录；
3. 提取关键帧，写入 `last_frames`；
4. 只有 AI 成功后才保存 AnalysisDocument。

关键源码：

- `video_analysis_service.py:133–147`
- `video_analysis_service.py:162–174`

### 2.5 现有 API

`backend/app/api/videos.py` 当前路由：

| 接口 | 源码 |
|---|---|
| `POST /api/v1/videos` | `videos.py:172–240` |
| `POST /api/v1/videos/{video_id}/analyze` | `videos.py:246–264` |
| `GET /api/v1/videos/{video_id}/status` | `videos.py:267–279` |
| `GET /api/v1/videos/{video_id}/result` | `videos.py:285–304` |
| `GET /api/v1/videos/{video_id}/knowledge-points` | `videos.py:307–355` |
| `GET /api/v1/videos/{video_id}/exports/word` | `videos.py:361–392` |
| `GET /api/v1/videos/{video_id}/exports/ppt` | `videos.py:395–430` |

`main.py:76–83` 只挂载该 router，没有 `StaticFiles` 或视频流路由。

---

## 3. 当前本地数据情况

### 3.1 实际目录

审计时本地：

```text
E:\monkey-know\data\
  frames\       # 空
  outputs\      # 空
  transcripts\  # 空
  videos\       # 空
```

实际文件统计：

| 目录 | 是否存在 | 文件数 | 字节数 |
|---|---:|---:|---:|
| `data/videos` | 是 | 0 | 0 |
| `data/transcripts` | 是 | 0 | 0 |
| `data/frames` | 是 | 0 | 0 |
| `data/analyses` | **否** | 0 | 0 |
| `data/exports` | **否** | 0 | 0 |
| `data/models` | **否** | 0 | 0 |

### 3.2 结论

- 当前**没有原始视频**；
- 当前**没有截图、关键帧**；
- 当前**没有分析 JSON**；
- 当前**没有真实转录音频或 transcript JSON**；
- 当前无法评估 5–10 个视频的实际数据形态；
- 测试生成的 `.test-output` 属于测试临时目录，不是本地视频库数据，未计入。

因此，本报告只能依据代码能力评估目标差距，不能报告真实视频库的数量、覆盖学科或画质情况。

### 3.3 现有 ID 关联方式

如果后续按当前流程生成数据，约定关系为：

```text
data/videos/{video_id}.mp4
data/transcripts/audio/{video_id}.wav
data/frames/{video_id}/{integer_second}.jpg
data/analyses/{video_id}.json
data/exports/{video_id}.docx
data/exports/{video_id}-{title}.pptx
```

其中：

- 视频文件实际扩展名由上传文件决定；
- `analyze` 通过 `videos.py:73–85` 的 `_find_video()` 按支持的扩展名查找；
- `AnalysisDocument.video_id` 与文件名一致；
- `frames/{video_id}` 目录名与 `video_id` 一致。

**当前没有原始 transcript JSON 的稳定约定**：

- `VideoAnalysisService` 只在内存中构造 `Transcript`，不落盘原始 transcript JSON；
- `Transcriber.save_json()` 存在（`transcriber.py:115`），但服务流程没有调用；
- `run_pipeline.py:93` 会写 `data/transcripts/{video_id}.json`，但这是旧 CLI pipeline，不是 FastAPI 分析流程。

---

## 4. 关键帧提取机制

### 4.1 输入

`FrameExtractor.extract()`：

```python
extract(video_path, video_id, duration)
```

源码：`frame_extractor.py:85–87`

输入：

- 原始视频路径；
- 合法 `video_id`；
- 视频真实时长（秒）。

### 4.2 输出

返回：

```python
[
    {
        "timestamp": 20.0,
        "path": "frames/video_001/20.jpg",
    },
    ...
]
```

源码：`frame_extractor.py:144–149`

`path` 是相对于 `path_root` 的 POSIX 路径。  
在 `VideoAnalysisService` 中：

```text
frame_root = settings.frames_dir
path_root  = settings.data_dir
```

因此实际返回类似：

```text
frames/video_001/20.jpg
```

### 4.3 抽帧数量

不是固定帧数，而是：

- 场景切换点；
- 兜底定时网格；
- 合并相隔小于 1 秒的时间点；
- dHash 去重；
- 最多保留 `max_frames=200`。

源码：

- `max_frames=200`：`frame_extractor.py:38`
- 候选时间点：`frame_extractor.py:153–166`
- 场景检测：`frame_extractor.py:168–188`
- 定时回退：`frame_extractor.py:190–196`
- 去重：`frame_extractor.py:135–143`
- 最多帧数：`frame_extractor.py:130–131`

因此：

- 每个视频实际帧数不确定；
- 上限 200；
- 短视频可能只有几帧；
- 画面变化少时主要依赖每 30 秒兜底网格；
- `FrameExtractor` 构造默认 `interval=30.0`。

### 4.4 文件名与时间戳

最终图片：

```python
final = out_dir / f"{int(ts)}.jpg"
```

源码：`frame_extractor.py:117`

文件名使用**截断取整的秒数**，例如：

```text
20.7 秒 → 20.jpg
```

返回结构中的时间戳：

```python
"timestamp": round(float(ts), 1)
```

源码：`frame_extractor.py:146`

因此：

- 文件名只保留整数秒；
- 返回列表保留 0.1 秒精度；
- 图片本身没有 EXIF/嵌入时间戳；
- 没有单独的 frame JSON 或数据库记录。

### 4.5 覆盖与清理

`FrameExtractor._clean()`：

```python
for old in out_dir.glob("*.jpg"):
    old.unlink(missing_ok=True)
```

源码：`frame_extractor.py:250–253`

每次抽帧会清理该视频目录下旧的 `.jpg`，但不会删除目录本身。

### 4.6 是否能根据指定时间戳找到最近关键帧

**当前没有现成函数或 API。**

目前只能：

1. 扫描：

```text
data/frames/{video_id}/*.jpg
```

2. 从文件名解析整数秒；
3. 选择与 `start_sec` 最接近的文件名。

问题：

- 文件名只有整数秒；
- 精确时间戳列表没有持久化；
- 如果重新分析，旧帧会被清理；
- 没有 frame ID；
- 没有“最近帧”查询接口；
- 无法直接返回前端可访问的 URL。

`AnalysisDocument` 中也没有 `frames` 字段（见下一节），所以不能从 result JSON 直接拿到帧列表。

### 4.7 是否有安全的图片访问路径

**代码内部有安全路径，HTTP 层没有访问接口。**

`FrameExtractor`：

- 在创建目录/写文件前校验 `out_dir` 位于 `frame_root` 和 `path_root`：`frame_extractor.py:104–110`
- 返回路径使用 `resolve() + relative_to()`：`frame_extractor.py:77–82`
- 不允许文件名穿越。

但是：

- 没有 `/frames/...` 路由；
- 没有 `StaticFiles` 挂载；
- 没有图片 `FileResponse`；
- 前端无法通过 HTTP 访问 `data/frames`。

因此当前“安全”只意味着磁盘写入路径安全，不意味着有前端图片访问能力。

---

## 5. 知识点数据结构

### 5.1 `KnowledgePoint` 字段

真实定义位于 `backend/app/core/schemas.py`：

`KnowledgePointDraft`：`schemas.py:214–229`

字段：

```text
id
name
aliases
tags
definition
explanation
importance
difficulty
evidence
```

`KnowledgePoint` 继承后增加：

```text
start_sec
end_sec
quote_verified
```

源码：`schemas.py:232–260`

`Evidence`：

```text
quote
segment_ids
```

源码：`schemas.py:192–211`

### 5.2 `AnalysisDocument`

`AnalysisDocument`：

```python
schema_version
video_id
source
generation
warnings
content
```

源码：`schemas.py:495–501`

`content` 是 `AnalysisContent`，包含 `knowledge_points`。  
`AnalysisContent` 定义：`schemas.py:445–452`

### 5.3 是否足以关联关键帧

足以建立**时间关联**：

- `start_sec` / `end_sec` 是真实时间；
- `video_id` 可以定位 `data/frames/{video_id}`；
- `id`、`name`、`aliases`、`tags` 可用于搜索结果展示；
- `evidence.quote` 和 `evidence.segment_ids` 保留在 JSON 中（`schemas.py:192–211`）；
- 可以按 `start_sec` 查找最近帧。

不足以直接返回帧 URL：

- `AnalysisDocument` 没有 `frames` 字段；
- KnowledgePoint 没有 `frame_path` / `frame_url`；
- 没有 frame manifest；
- 没有 frame ID。

因此最小改造不是修改 core schema，而是建立“video_id + time → frame”的 sidecar 索引或查询逻辑。

---

## 6. 多视频检索现状

### 6.1 当前接口

```http
GET /api/v1/videos/{video_id}/knowledge-points?q=...&limit=...&offset=...
```

源码：`videos.py:307–355`

当前必须提供 `video_id`。

### 6.2 是否有全局搜索

**没有。**

当前：

- 没有 `/knowledge-points` 全局路由；
- 没有 `/library` 路由；
- 没有遍历 `data/analyses/` 的搜索服务；
- `AnalysisStorage` 只有 `load(video_id)` / `exists(video_id)`，没有 `list()` / `iter()`：`storage.py:74–154`；
- 搜索逻辑直接依赖当前视频的 `AnalysisDocument`：`videos.py:324–345`。

### 6.3 是否能直接遍历 `data/analyses/` 完成第一版

**可以。**

第一版数据规模为 5–10 个视频，最小实现直接扫描：

```text
data/analyses/*.json
```

即可，不需要数据库或向量库。

建议流程：

1. `analyses_dir.glob("*.json")`；
2. 从文件名提取 `video_id`；
3. 用 `AnalysisStorage.load(video_id)` 读取并校验；
4. 遍历 `document.content.knowledge_points`；
5. 对当前 API 相同的五个字段做 `normalize_for_match()` 匹配；
6. 汇总所有视频的命中项；
7. 先算 `total`，再分页；
8. 对每条命中项补充：
   - `video_id`
   - `video_title`
   - `frame_timestamp`
   - `frame_url` 或 `frame_path`

### 6.4 最少需要新增什么接口

最小建议是新增一个全局检索接口：

```http
GET /api/v1/library/knowledge-points?q=函数&limit=20&offset=0
```

建议响应字段：

```json
{
  "query": "函数",
  "total": 3,
  "items": [
    {
      "video_id": "v_...",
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
      "frame_url": "/api/v1/videos/v_.../frames/12"
    }
  ]
}
```

不需要向量数据库。

---

## 7. 视频播放能力

### 7.1 当前是否有视频下载/播放接口

**没有。**

当前 API 的 `FileResponse` 只用于：

- Word：`videos.py:388–392`
- PPT：`videos.py:426–430`

没有：

- `GET /videos/{video_id}/stream`
- `GET /videos/{video_id}/download`
- `StaticFiles` 视频目录挂载

因此原始视频虽然保存在 `data/videos`，但前端没有 HTTP 访问路径。

### 7.2 视频文件是否有稳定路径

**服务端磁盘路径稳定，HTTP 路径不稳定/不存在。**

磁盘路径由上传接口确定：

```text
{videos_dir}/{video_id}{suffix}
```

源码：`videos.py:193`

但：

- 没有路由暴露该文件；
- 没有 URL 字段；
- 扩展名可能不同；
- 前端不能直接依赖服务器磁盘路径。

### 7.3 是否支持 HTTP Range

**当前没有视频文件响应接口，因此不能从现有 API 证明视频 Range 播放能力。**

如果新增视频流接口并使用 Starlette `FileResponse`，需要实际验证 Range 行为；或者使用 `StaticFiles`/反向代理。  
在接口未实现前，不应向前端承诺支持拖动进度条。

### 7.4 前端能否根据 `start_sec` 跳转

**理论上可以，当前缺少视频 URL。**

有了视频流接口后，前端可以：

```html
<video :src="videoUrl" controls></video>
```

并设置：

```javascript
video.currentTime = start_sec
```

但当前：

- 没有 `videoUrl` 字段；
- 没有流接口；
- 没有 Range 验证。

因此这是下一阶段必须补齐的能力。

---

## 8. 与目标功能的差距

| 目标 | 当前状态 | 差距 |
|---|---|---|
| 5–10 个公开视频库 | 无视频、无数据 | 需要采集、上传、分析、元数据 |
| 跨视频知识点检索 | 只有单视频接口 | 需要全局扫描/索引接口 |
| 搜索结果带关键帧 | 帧文件存在但无索引、无 URL | 需要 frame manifest + 图片接口 |
| 点击定位原视频时间戳 | 有 `start_sec`，无视频流接口 | 需要视频流接口和 `videoUrl` |
| 视频播放 Range | 无视频响应接口 | 需要 FileResponse/StaticFiles 并验证 |
| 数据来源/版权 | 无库元数据 | 需要 library 元数据（标题、来源、许可） |
| 帧时间精度 | 文件名整数秒，返回列表 0.1 秒 | 需要持久化精确 timestamp |
| 多视频结果分页 | 单视频分页已有 | 全局分页需重新实现 |

---

## 9. 最小改造方案

### 9.1 第一步：关键帧索引

新增一个 sidecar，例如：

```text
data/frames/{video_id}/index.json
```

内容：

```json
{
  "video_id": "v_...",
  "frames": [
    {
      "timestamp": 12.4,
      "file": "12.jpg",
      "width": 1280,
      "height": 720
    }
  ]
}
```

建议在 `VideoAnalysisService` 调用 `FrameExtractor.extract()` 后，将 `last_frames` 持久化到该文件。  
注意：不要修改 core `AnalysisDocument` schema；帧索引是独立 sidecar。

最小改造点：

- `VideoAnalysisService` 保存帧索引（或在 API 层统一生成）；
- `FrameExtractor` 可以保持不变；
- 失败重跑时与 `_clean` 同步更新索引。

### 9.2 第二步：关键帧图片接口

新增：

```http
GET /api/v1/videos/{video_id}/frames/{timestamp}
```

返回：

- 最近的 JPEG；
- `image/jpeg`；
- 或返回 404 没有帧。

必须：

- 用 `Path.resolve()/relative_to()` 限制在 `settings.frames_dir/{video_id}`；
- 不接受客户端文件名；
- 根据 timestamp 选最近帧；
- 不暴露服务器绝对路径。

也可以在全局搜索响应里直接返回 `frame_url`，由该接口提供图片。

### 9.3 第三步：视频流接口

新增：

```http
GET /api/v1/videos/{video_id}/stream
```

实现建议：

- 使用 `FileResponse`；
- 通过 `settings.videos_dir` 和 `video_id` 定位文件；
- 路径校验；
- 验证 Range 支持；
- 返回正确的 video MIME；
- 不暴露绝对路径。

前端：

```javascript
video.currentTime = item.start_sec;
```

如果 Range 验证不通过，改用 StaticFiles/反向代理，或实现分段响应。

### 9.4 第四步：全局检索接口

新增：

```http
GET /api/v1/library/knowledge-points?q=...&limit=20&offset=0
```

实现：

1. 扫描 `settings.analyses_dir/*.json`；
2. 用 `AnalysisStorage.load(video_id)` 校验；
3. 汇总所有 `content.knowledge_points`；
4. 使用与单视频接口相同的 `normalize_for_match()` 和字段；
5. 结果附带 `video_id`、`video_title`、`frame_timestamp`、`frame_url`；
6. 先统计总数再分页；
7. 无命中返回空数组和 200。

第一版不需要数据库。

### 9.5 第五步：视频库元数据

新增一个轻量元数据文件，例如：

```text
data/library.json
```

建议字段：

```json
{
  "videos": [
    {
      "video_id": "v_...",
      "title": "一次函数",
      "source_url": "https://...",
      "license": "CC BY",
      "duration_sec": 1234.5,
      "subject": "数学",
      "grade_level": "初二"
    }
  ]
}
```

`AnalysisDocument` 已有 `content.title/subject/grade_level`，但缺少公开来源、许可和原始 URL；如果目标包含公开视频库，应单独保存这些元数据。

### 9.6 第六步：前端联调

前端需要：

- 视频流 URL；
- 帧图片 URL；
- `start_sec`；
- `frame_timestamp`；
- 全局搜索分页。

建议搜索结果项至少包含：

```json
{
  "video_id": "...",
  "video_title": "...",
  "knowledge_point_id": "kp1",
  "name": "...",
  "definition": "...",
  "explanation": "...",
  "start_sec": 12.4,
  "end_sec": 35.0,
  "frame_timestamp": 12.0,
  "frame_url": "/api/v1/videos/.../frames/12"
}
```

---

## 10. 建议新增或修改的文件

### 新增

| 文件 | 用途 |
|---|---|
| `backend/app/core/frame_index.py` | 帧索引的读写、最近帧查询 |
| `backend/app/api/library.py` | 全局知识点检索、视频库接口 |
| `backend/app/api/frames.py` | 关键帧图片接口 |
| `backend/app/api/streaming.py` | 视频流接口/Range |
| `backend/tests/test_library_search.py` | 跨视频检索测试 |
| `backend/tests/test_frame_api.py` | 帧查询/路径安全测试 |
| `backend/tests/test_video_stream.py` | 视频流/Range 测试 |
| `data/library.json` | 公开视频来源、许可、学科等元数据 |

### 修改

| 文件 | 修改 |
|---|---|
| `backend/app/core/video_analysis_service.py` | 分析成功后保存帧索引 |
| `backend/app/api/schemas.py` | 全局搜索结果、帧、视频 URL 模型 |
| `backend/app/main.py` | 挂载 library/frame/stream router |
| `backend/app/api/videos.py` | 可复用现有的 `AnalysisStorage`/路径校验；不要复制核心逻辑 |
| `backend/app/api/errors.py` | 新增帧/视频流安全错误码 |

不需要修改：

- `AnalysisDocument` core schema；
- `FrameExtractor` 的抽帧算法；
- `VideoProcessor`/`Transcriber` 的核心逻辑；
- 现有单视频检索接口。

---

## 11. 推荐开发顺序

1. **确认视频库数据采集规范**
   - 5–10 个公开视频；
   - 记录来源、许可、标题、学科；
   - 统一 `video_id` 与元数据。

2. **建立帧索引**
   - 先对单个已完成视频生成 `frames/{video_id}/index.json`；
   - 验证时间戳、文件路径和重跑清理。

3. **帧图片接口**
   - 实现最近帧查询；
   - 路径安全；
   - 用测试覆盖不存在、非法 ID、越界、最近帧选择。

4. **视频流接口**
   - 实现 `FileResponse`；
   - 验证 Range；
   - 测试跳转到 `start_sec`。

5. **全局知识点检索**
   - 扫描 analyses；
   - 分页；
   - 关联 frame metadata；
   - 返回 `frame_url` 和 `video_id`。

6. **前端播放/搜索联调**
   - 搜索结果跳转视频；
   - `<video>` 设置 `currentTime`；
   - 显示关键帧缩略图。

7. **视频库元数据与运维**
   - `library.json`；
   - 数据更新/清理策略；
   - 版权和来源展示。

---

## 12. 最终判断

当前项目已经具备“单视频分析 + 单视频知识点检索 + 关键帧文件生成”的基础，但还不具备“视频知识库”所需的跨视频索引、帧索引、帧访问和视频流能力。

| 能力 | 当前状态 |
|---|---|
| 原始视频 | 有目录约定，无实际文件 |
| 音频/转录 | 有生成能力，无实际文件；服务不保存原始 transcript JSON |
| 关键帧 | 有生成能力，无实际帧；无索引 |
| 分析 JSON | 有存储能力，无实际数据 |
| 单视频知识点检索 | 已实现 |
| 跨视频知识点检索 | 未实现 |
| 关键帧 HTTP 访问 | 未实现 |
| 原始视频播放 | 未实现 |
| 时间戳跳转 | 有 `start_sec`，无视频 URL/流 |
| Range 支持 | 无视频接口，无法确认 |

**最小可实现路线：**

```text
保存帧索引
  → 帧图片接口
  → 视频流接口
  → 扫描 analyses 的全局检索
  → 搜索结果附带 video_id/start_sec/frame_url
  → 前端 video.currentTime = start_sec
```

不需要数据库、Redis、Celery 或向量数据库；对于 5–10 个视频，直接扫描 JSON 和帧目录即可完成第一版。
