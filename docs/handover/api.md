# 猴知了后端 API 对接文档

Base URL：

```text
http://127.0.0.1:8000/api/v1
```

所有错误统一返回：

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "可读错误信息"
  }
}
```

---

## 1. 视频上传

```text
POST /videos
Content-Type: multipart/form-data
```

字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | file | 是 | mp4/mkv/mov/avi/flv/webm/ts/m4v |

成功：

```text
201 Created
```

```json
{
  "video_id": "v_ab12...",
  "filename": "lecture.mp4",
  "size_bytes": 123456,
  "status": "uploaded"
}
```

错误：

- `400 EMPTY_UPLOAD`
- `409 VIDEO_ALREADY_EXISTS`
- `413 VIDEO_TOO_LARGE`
- `415 UNSUPPORTED_VIDEO_TYPE`
- `500 UPLOAD_FAILED`
- `500 VIDEO_CATALOG_IO`
- `500 VIDEO_CATALOG_ERROR`

---

## 2. 启动分析

```text
POST /videos/{video_id}/analyze
Content-Type: application/json
```

Body：

```json
{"overwrite": false}
```

成功：

```text
202 Accepted
```

```json
{"video_id": "video_001", "status": "pending"}
```

错误：

- `404 VIDEO_NOT_FOUND`
- `409 ANALYSIS_IN_PROGRESS`
- `409 ANALYSIS_EXISTS`
- `429 TASK_QUEUE_FULL`

后台分析成功后，会保存：

```text
data/analyses/{video_id}.json
data/transcripts/{video_id}.json
data/frames/{video_id}/manifest.json
```

---

## 3. 查询任务状态

```text
GET /videos/{video_id}/status
```

成功：

```json
{
  "video_id": "video_001",
  "status": "pending|processing|completed|failed",
  "error": null,
  "created_at": "...",
  "started_at": "...",
  "finished_at": "..."
}
```

---

## 4. 获取分析结果

```text
GET /videos/{video_id}/result
```

成功：

```json
{
  "video_id": "video_001",
  "status": "completed",
  "document": {"schema_version": "1.0", "...": "..."},
  "is_last_successful_result": false,
  "error": null
}
```

`document` 是完整 `AnalysisDocument`，包含：

- `content.lecture_plan.stages[].focus`
- `content.lecture_plan.stages[].transition`
- `content.quiz`
- `content.knowledge_points`
- `content.ppt`

错误：

- `404 ANALYSIS_NOT_FOUND`
- `409 ANALYSIS_NOT_READY`
- `500 ANALYSIS_CORRUPT`
- `500 ANALYSIS_SCHEMA_INVALID`

---

## 5. 单视频知识点检索

```text
GET /videos/{video_id}/knowledge-points?q=进程&limit=20&offset=0
```

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `q` | 是 | 1–100 字符 |
| `limit` | 否 | 1–50，默认 20 |
| `offset` | 否 | >=0，默认 0 |

成功：

```json
{
  "video_id": "video_001",
  "query": "进程",
  "total": 2,
  "items": [
    {
      "id": "kp1",
      "knowledge_point_id": "kp1",
      "video_id": "video_001",
      "name": "进程的定义",
      "definition": "...",
      "explanation": "...",
      "start_sec": 3.2,
      "end_sec": 12.4,
      "tags": ["进程"],
      "aliases": ["Process"],
      "evidence_quote": "...",
      "segment_ids": [1, 2],
      "frames": [
        {
          "frame_id": "f000005000",
          "timestamp": 5.0,
          "image_url": "/api/v1/videos/video_001/frames/f000005000"
        }
      ],
      "match_strategy": "in_range"
    }
  ],
  "skipped": 0
}
```

错误：

- `404 ANALYSIS_NOT_FOUND`
- `422 INVALID_QUERY`
- `422 INVALID_VIDEO_ID`

---

## 6. 全局知识点检索

```text
GET /knowledge-points?q=进程&limit=20&offset=0
```

跨 `data/analyses/*.json` 检索，字段与单视频接口相同，但：

- `video_id` 在响应顶层为 `null`；
- 每个 `items[]` 都包含对应 `video_id`；
- 单个损坏分析文件会被跳过，不会导致接口 500；
- 没有数据库/索引依赖。

成功：

```json
{
  "video_id": null,
  "query": "进程",
  "total": 4,
  "items": [
    {
      "video_id": "v_a",
      "knowledge_point_id": "kp1",
      "name": "进程的定义",
      "...": "..."
    }
  ],
  "skipped": 0
}
```

---

## 7. Transcript segments 回查

```text
GET /videos/{video_id}/segments?ids=1,2,3
```

成功：

```json
{
  "video_id": "video_001",
  "items": [
    {"id": 1, "start": 3.2, "end": 7.8, "text": "..."},
    {"id": 2, "start": 7.8, "end": 12.4, "text": "..."}
  ]
}
```

错误：

| 状态 | code | 场景 |
|---|---|---|
| 404 | `VIDEO_NOT_FOUND` | 视频文件不存在 |
| 404 | `TRANSCRIPT_NOT_FOUND` | `data/transcripts/{video_id}.json` 不存在 |
| 422 | `INVALID_SEGMENT_IDS` | ID 不是非负整数 |
| 422 | `DUPLICATE_SEGMENT_IDS` | ID 重复 |
| 404 | `SEGMENT_NOT_FOUND` | 转录中没有该 ID |
| 500 | `TRANSCRIPT_CORRUPT` | 转录文件损坏 |

说明：

- 返回顺序与请求 `ids` 顺序一致；
- Transcript 在视频分析成功后写入；
- 手工转录可通过 `VideoAnalysisService.analyze_transcript(...)` 进入分析流程。

---

## 8. 关键帧列表

```text
GET /videos/{video_id}/frames?start_sec=0&end_sec=30
```

参数均可选：

| 参数 | 说明 |
|---|---|
| `start_sec` | 起始秒，>=0 |
| `end_sec` | 结束秒，>=0，且不能小于 start_sec |

成功：

```json
{
  "video_id": "video_001",
  "items": [
    {
      "frame_id": "f000005000",
      "timestamp": 5.0,
      "image_url": "/api/v1/videos/video_001/frames/f000005000"
    }
  ]
}
```

说明：

- 优先读取 `data/frames/{video_id}/manifest.json`；
- 没有 manifest 时兼容扫描 `{int}.jpg`；
- 只返回图片文件实际存在的帧；
- 不存在图片的 manifest 条目会被跳过。

错误：

- `422 INVALID_FRAME_RANGE`

说明：帧列表按帧目录读取，不要求视频文件仍在磁盘；帧图片接口同样只要求帧文件存在。

---

## 9. 关键帧图片

```text
GET /videos/{video_id}/frames/{frame_id}
```

成功：

```text
200 image/jpeg
```

安全：

- `video_id` 必须匹配项目 ID 规则；
- `frame_id` 只允许字母、数字、下划线和连字符；
- 只解析 `frames/{video_id}` 下的文件；
- 不允许 `../` 或绝对路径读取项目外文件。

错误：

- `404 FRAME_NOT_FOUND`
- `422 INVALID_FRAME_ID`

---

## 10. 视频播放（Range）

```text
GET /videos/{video_id}/stream
```

无 Range：

```text
200
Accept-Ranges: bytes
Content-Length: <size>
Content-Type: video/mp4 或实际类型
```

带 Range：

```text
Range: bytes=0-1048575
```

响应：

```text
206 Partial Content
Content-Range: bytes 0-1048575/<size>
Content-Length: 1048576
Accept-Ranges: bytes
```

越界：

```text
416 Range Not Satisfiable
Content-Range: bytes */<size>
```

前端 HTML5 video：

```html
<video id="player" src="/api/v1/videos/video_001/stream" controls></video>
```

跳转：

```javascript
const player = document.getElementById("player");
player.currentTime = 12.4;
player.play();
```

---

## 11. Word 下载

```text
GET /videos/{video_id}/exports/word
```

成功：

```text
200
Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document
```

文件不存在时会自动调用 `ExportService.export_word()` 生成。  
默认保存位置：

```text
data/exports/{video_id}.docx
```

错误：

- `404 ANALYSIS_NOT_FOUND`
- `500 EXPORT_FAILED`

---

## 12. PPT 下载

```text
GET /videos/{video_id}/exports/ppt
```

成功：

```text
200
Content-Type: application/vnd.openxmlformats-officedocument.presentationml.presentation
```

文件名规则：

```text
默认（AI 总结）：{video_id}-{清理后的标题}.pptx
mode=original：{video_id}-original-slides.pptx
```

原课件模式：

```text
GET /videos/{video_id}/exports/ppt?mode=original
```

- 不带 `mode` 或 `mode=ai` 时保持原有 AI 总结 PPT 行为；
- `mode=original` 需要先完成 `/slides/detect`；
- 原课件 PPT 使用独立文件名，不覆盖 AI PPT；
- 原课件页面只包含视频截图和「原课件截图」/时间戳，不生成可编辑文本；
- 缺少页面数据、图片或 manifest 损坏时返回明确错误。

错误：

- `404 SLIDES_NOT_FOUND`
- `500 SLIDES_CORRUPT`
- `500 SLIDE_PPT_FAILED`
- `404 ANALYSIS_NOT_FOUND`（默认 AI 模式）

---

## 13. 原课件页面检测与截图

### 13.1 检测页面

```text
POST /videos/{video_id}/slides/detect?overwrite=false
```

- 只使用本地 FFmpeg，不调用 DeepSeek；
- 从视频识别页面候选；
- 输出 `data/slides/{video_id}/manifest.json` 和页面截图；
- 已有数据时默认 `409 SLIDES_EXIST`；
- `overwrite=true` 才允许重新检测。

成功响应：

```json
{
  "video_id": "video_001",
  "detection_mode": "local",
  "warnings": ["页面类型未自动分类，需人工复核"],
  "pages": [
    {
      "page_id": "p0001",
      "page_index": 1,
      "start_sec": 0.0,
      "end_sec": 30.0,
      "timestamp": 2.0,
      "image_url": "/api/v1/videos/video_001/slides/p0001/image",
      "kind": "unknown",
      "source": "video_frame",
      "confidence": 0.85,
      "review_required": true
    }
  ]
}
```

### 13.2 读取页面列表

```text
GET /videos/{video_id}/slides
```

返回结构与检测接口相同。

错误：

- `404 SLIDES_NOT_FOUND`
- `500 SLIDES_CORRUPT`
- `500 SLIDES_IO_ERROR`

### 13.3 页面截图

```text
GET /videos/{video_id}/slides/{page_id}/image
```

成功：

```text
200 image/jpeg
```

安全：

- `page_id` 只允许字母、数字、下划线和连字符；
- 图片必须位于 `data/slides/{video_id}`；
- 不允许 `../` 或项目外绝对路径。

错误：

- `404 SLIDE_IMAGE_NOT_FOUND`
- `422 INVALID_PAGE_ID`
- `500 SLIDES_IO_ERROR`

---

## 14. 第二版原课件页面检测（独立输出）

第二版使用独立目录，不覆盖第一版：

```text
data/slides_v2/{video_id}/manifest.json
data/slides_v2/{video_id}/page_0001.jpg
```

### 14.1 检测

```text
POST /videos/{video_id}/slides/v2/detect?overwrite=false
```

- 3 FPS 本地采样；
- 场景过渡候选 + 稳定帧重锚定；
- 保留约 0.5–0.67 秒的稳定短页面；
- 不调用 DeepSeek；
- 已有 V2 数据时默认 `409 SLIDES_EXIST`。

响应结构与第一版相同，但：

```json
{
  "video_id": "video_001",
  "detection_mode": "local_v2",
  "pages": []
}
```

### 14.2 读取 V2 页面列表

```text
GET /videos/{video_id}/slides/v2
```

### 14.3 V2 页面截图

```text
GET /videos/{video_id}/slides/v2/{page_id}/image
```

V2 页面目前只支持检测和预览，不参与 `mode=original` PPT 生成；第一版 PPT 行为保持不变。

---

## 15. 视频目录与管理

视频目录保存在：

```text
data/videos/index.json
```

该文件是本地运行数据，已被 `.gitignore` 忽略。已有 `data/videos/*.mp4` 会在首次读取时被扫描并补齐基础元数据；不会自动运行 Whisper 或 AI。

### 15.1 视频列表

```text
GET /videos
```

返回：

```json
{
  "items": [
    {
      "video_id": "v_xxx",
      "filename": "lesson.mp4",
      "size_bytes": 123456,
      "uploaded_at": "2026-12-10T08:00:00Z",
      "duration_seconds": 560.763,
      "format": "mp4",
      "status": "available",
      "has_transcript": true,
      "has_frames": true,
      "has_analysis": false,
      "has_exports": false
    }
  ],
  "total": 1,
  "warnings": []
}
```

- 默认按 `uploaded_at` 倒序，再按 `video_id` 稳定排序；
- `status = available`：原视频文件存在；
- `status = missing`：目录记录存在但原视频文件已缺失；
- `status = deleting`：该 video_id 正在删除，存在 `data/videos/deletions/{video_id}.json` 删除任务；
- `has_transcript`：标准 `{video_id}.json` 或明确匹配的 `{video_id}_manual_transcript.json` 存在；
- `has_frames`：对应帧目录的 manifest 或 jpg 存在；
- `has_analysis`：`data/analyses/{video_id}.json` 存在；
- `has_exports`：该 video_id 的精确导出或可确认归属的标题导出存在；
- 派生状态按实际文件计算，不使用历史任务状态猜测。
- `status=deleting` 的视频不会显示为 available；详情可返回该状态，重复 DELETE 会继续清理。

目录损坏或单条元数据损坏时：

- 列表仍可返回；
- 会扫描视频文件补齐；
- `warnings` 记录损坏/跳过/重建信息；
- 不会因为一个坏条目导致整个列表失败。

### 15.2 视频详情

```text
GET /videos/{video_id}
```

返回单个视频的基础元数据与派生数据状态。

- `status=deleting` 时仍可返回详情，用于前端展示删除中状态；
- 删除完成后再次调用详情返回 `404 VIDEO_NOT_FOUND`。

错误：

- `404 VIDEO_NOT_FOUND`
- `422 INVALID_VIDEO_ID`
- `500 VIDEO_CATALOG_IO`
- `500 VIDEO_CATALOG_ERROR`

### 15.3 删除视频

```text
DELETE /videos/{video_id}
```

删除前校验：

- `video_id` 合法；
- 目标视频实际存在，或已存在同一 video_id 的删除任务；
- 同一 `video_id` 不能存在多个视频扩展名；否则返回 `409 VIDEO_AMBIGUOUS`。

删除任务：

```text
data/videos/deletions/{video_id}.json
```

- 删除开始前先原子写入 tombstone；
- 先删派生数据，最后删原视频；
- 删除失败时保留 tombstone，后续 DELETE 可继续；
- 服务重启后仍然可以继续；
- 全部目标清除且目录记录删除后，才删除 tombstone；
- 删除完成后再次调用 DELETE 返回 `404 VIDEO_NOT_FOUND`（已不存在）。

导出归属规则：

- 精确文件名可清理：

```text
data/exports/{video_id}.docx
data/exports/{video_id}.pptx
data/exports/{video_id}-original-slides.pptx
```

- 标题式 AI PPT 只有能从当前 video_id 的 AnalysisDocument 计算出唯一默认文件名时才清理；
- 无 AnalysisDocument、无法确认归属、或与其他 video_id 名称冲突的 `{video_id}-*.pptx` 不删除；
- 这类文件会进入 `preserved`，不会因为前缀相似误删。

级联删除仅限该 `video_id` 的精确路径：

```text
原视频：data/videos/{video_id}.*
音频：data/transcripts/audio/{video_id}.wav
标准转录：data/transcripts/{video_id}.json
手工转录：data/transcripts/{video_id}_manual_transcript.json
关键帧：data/frames/{video_id}/
分析：data/analyses/{video_id}.json
精确导出：data/exports/{video_id}.docx
          data/exports/{video_id}.pptx
          data/exports/{video_id}-original-slides.pptx
V1 截图：data/slides/{video_id}/
V2 截图：data/slides_v2/{video_id}/
```

不会删除：

- `data/videos/` 父目录；
- 其他 video_id 的目录或文件；
- `data/models/`、全局配置、共享缓存；
- 无法确认归属的导出文件；
- 符号链接。

成功响应：

```json
{
  "video_id": "video_001",
  "status": "deleted",
  "deleted": ["video:data/videos/video_001.mp4"],
  "not_deleted": [],
  "errors": [],
  "preserved": []
}
```

删除部分失败时返回 HTTP `500`，但 body 仍包含：

```json
{
  "video_id": "video_001",
  "status": "partial",
  "deleted": [],
  "not_deleted": [],
  "errors": ["export:OSError"],
  "preserved": ["data/exports/video_001-old-title.pptx"]
}
```

- `deleted`：本次已删除的项目；
- `not_deleted`：本次未删除的项目；
- `errors`：失败原因；
- `preserved`：由于无法确认归属而有意保留的导出；
- 客户端应同时读取 `deleted` / `not_deleted` / `errors` / `preserved`；
- `status=partial` 时 HTTP 为 500，前端不能因为 `response.ok` 为 false 就丢弃 body；
- 再次 DELETE 同一 video_id 会读取 tombstone 继续清理，而不是因原视频已删而返回 404。

错误：

- `404 VIDEO_NOT_FOUND`
- `409 VIDEO_AMBIGUOUS`
- `409 VIDEO_DELETING`（删除期间拒绝新的分析/导出/slides 派生操作）
- `422 INVALID_VIDEO_ID`
- `500 VIDEO_CATALOG_IO`
- `500 VIDEO_CATALOG_ERROR`

删除期间：

- `POST /videos/{video_id}/analyze`、导出下载生成、`slides/detect`、`slides/v2/detect` 会返回 `409 VIDEO_DELETING`；
- 已有 tombstone 的重复 DELETE 会继续清理；
- tombstone 丢失/损坏但仍有精确派生数据时，会按白名单目标重建删除任务；
- 不明归属的标题导出不会触发自动恢复删除；
- `index.json` 损坏时 finalize 返回 `partial`，保留 tombstone，不会用空索引覆盖现有 metadata；修复 index 后可继续 DELETE。

### 15.4 删除接口的安全部署要求

当前后端没有登录、用户角色或权限中间件；本轮不临时发明不完整身份系统。

因此：

- 删除接口不得直接暴露在公网；
- 部署时必须在反向代理、VPN、内网网关或上层管理系统中限制访问；
- 前端不得内置静态 API Key 作为可靠鉴权；
- 生产环境应在上层网关记录管理员操作审计日志；
- 本地开发可保留无鉴权工作流，但不得把该配置直接用于公网部署。

这是当前部署限制，不是已完成的鉴权实现。

---

## 前端对接示例

### 1. 展示全局搜索结果

```javascript
const res = await fetch(
  `/api/v1/knowledge-points?q=${encodeURIComponent(keyword)}&limit=20&offset=0`
);
const data = await res.json();

data.items.forEach((item) => {
  // item.video_id
  // item.knowledge_point_id
  // item.name / definition / explanation
  // item.evidence_quote / segment_ids
  // item.frames
});
```

### 2. 展示关键帧缩略图

```javascript
item.frames.forEach((frame) => {
  const img = document.createElement("img");
  img.src = frame.image_url;
  img.alt = `关键帧 ${frame.timestamp}s`;
  img.onclick = () => seekTo(frame.timestamp);
  container.appendChild(img);
});
```

### 3. 点击关键帧后播放并跳转

```javascript
const player = document.getElementById("player");

function seekTo(timestamp) {
  if (player.readyState >= 1) {
    player.currentTime = timestamp;
  } else {
    player.addEventListener("loadedmetadata", () => {
      player.currentTime = timestamp;
    }, { once: true });
  }
  player.play();
}
```

### 4. 下载 Word/PPT

```javascript
window.location.href = `/api/v1/videos/${videoId}/exports/word`;
window.location.href = `/api/v1/videos/${videoId}/exports/ppt`;
```

如果前端跨域部署，需要后端增加 CORS 或使用同源反向代理；当前仓库没有 `frontend/` 源码，未验证具体 UI。

---

## 数据结构补充

### LectureStage

```text
id
name
duration_min
teacher_actions
student_actions
key_questions
knowledge_point_ids
focus
transition
```

旧 AnalysisDocument 没有 `focus` / `transition` 时，默认空字符串。

### Frame

```text
frame_id
timestamp
relative_path
video_id
```

API 响应中 `FrameSummary`：

```text
frame_id
timestamp
image_url
```
