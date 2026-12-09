# 猴知了后端 MVP 功能补全报告

完成时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`

> 产品定位与后续 PPT 生成原则以 [猴知了产品定位与教学资源生成原则](ppt-content-design-principles.md) 为准。本报告记录的是早期 MVP 技术补全，不定义最终课件形态。

> 本轮直接完成后端模块开发与测试。未调用真实 DeepSeek API，未重新运行 Whisper，未重新下载模型，未重新提取音频，未修改 `.env`，未执行 Git add/commit/push。

> 后续原课件截图第一阶段见 `docs/handover/slide-phase1-report.md`（当前测试 412 passed, 2 skipped）。

---

## 1. 实际修改文件

### 源码

```text
backend/app/core/schemas.py
backend/app/core/prompts.py
backend/app/core/export_service.py
backend/app/core/ppt_builder.py
backend/app/core/frame_extractor.py
backend/app/core/frame_index.py                 [新增]
backend/app/core/storage.py
backend/app/core/transcript.py
backend/app/core/transcript_storage.py          [新增]
backend/app/core/video_analysis_service.py
backend/app/api/schemas.py
backend/app/api/videos.py
```

### 测试

```text
backend/tests/test_mvp_features.py              [新增]
```

### 文档

```text
docs/handover/api.md                            [新增]
docs/handover/mvp-completion-report.md          [本文件]
docs/handover/remaining-features-audit.md       [补全前审计状态标注]
```

已有 docs、tools、视频、模型、音频、手工转录和测试产物均保留。

### 本轮验收实际修改

```text
backend/app/core/video_analysis_service.py
  调整 analyze_video / analyze_transcript：先保存 Transcript，再调用 AI。

backend/tests/test_mvp_features.py
  新增 AI 失败保留 Transcript、AnalysisDocument 不写入、重试成功测试；
  补齐 Range 0-1023、1024-、-1024、非法/越界 416 测试。

docs/handover/mvp-completion-report.md
  记录本轮验收结果。
```

本轮未修改 API 路由契约，也未新增功能。

---

## 2. 模块实现情况

### A. 讲课思路

实现：

- `LectureStage` 新增：
  - `focus: str = ""`
  - `transition: str = ""`
- 旧 AnalysisDocument 缺少这两个字段时自动使用空字符串。
- Prompt 明确要求每阶段填写讲解重点和教学衔接。
- Prompt 的 JSON 示例同步增加字段。
- AI 输出仍经过现有 `AIAnalysisPayload` 校验和组装流程。
- Word 教学流程表增加“讲解重点”“教学衔接”两列。
- PPT 主讲页面不直接堆叠长文，重点/衔接进入对应页面的 speaker notes。
- 新增 Schema、Prompt、Word、PPT 测试。

涉及：

```text
backend/app/core/schemas.py:339
backend/app/core/prompts.py:327
backend/app/core/export_service.py:163
backend/app/core/ppt_builder.py:1206
```

### B. 小测

现有四种题型保留：

```text
single_choice
multiple_choice
true_false
short_answer
```

完善：

- Prompt 增加严格约束：每道题必须直接考查已定义知识点，题干/选项/答案/解析不得引入转录外内容。
- 题目仍必须关联有效 `knowledge_point_id`。
- `cleanup_dangling_references` 会删除引用无效知识点的题目。
- Word 导出题干、选项、答案、解析。
- PPT 题目页不显示答案/解析，答案与解析进入 speaker notes。
- 新增四种题型离线测试。

涉及：

```text
backend/app/core/schemas.py:291
backend/app/core/prompts.py:319
backend/app/core/ai_analyzer.py:315
backend/app/core/export_service.py:187
backend/app/core/ppt_builder.py:768
```

### C. 全局知识点检索

新增：

```text
GET /api/v1/knowledge-points?q=...&limit=...&offset=...
```

实现：

- 遍历 `data/analyses/*.json`；
- 对每个可读取的 AnalysisDocument 复用单视频字段匹配逻辑；
- 跨视频返回结果；
- 每个结果包含：
  - `video_id`
  - `knowledge_point_id`
  - `name`
  - `definition`
  - `explanation`
  - `start_sec`
  - `end_sec`
  - `tags`
  - `aliases`
  - `evidence_quote`
  - `segment_ids`
  - `frames`
  - `match_strategy`
- 支持 `limit` / `offset`；
- 单个损坏 JSON 被跳过，不导致整个接口失败；
- 原单视频接口保留。

涉及：

```text
backend/app/api/videos.py:446
backend/app/core/storage.py:140
backend/app/api/schemas.py:53
```

### D. Transcript 持久化与回查

新增：

```text
backend/app/core/transcript_storage.py
GET /api/v1/videos/{video_id}/segments?ids=1,2,3
```

实现：

- `VideoAnalysisService` 在调用 AI **之前**先保存：
  ```text
  data/transcripts/{video_id}.json
  ```
  因此 AI 失败时 Transcript 仍然存在，后续重试不需要 Whisper。
- 不覆盖音频文件，不修改 `video_001_manual_transcript.json`。
- 新增 `TranscriptStorage`：
  - 原子写入；
  - Schema 校验；
  - 路径安全；
  - 明确的 not found / schema / IO 异常。
- `VideoAnalysisService.analyze_transcript(transcript, overwrite=False)`：
  - 跳过视频解码、音频提取、Whisper 和关键帧；
  - 校验/归一化 Transcript；
  - **立即保存 Transcript**；
  - AI 分析；
  - AI 成功后保存 AnalysisDocument。
- `analyze_video()` 同样改为 AI 前保存 Transcript。
- 失败重试验证：
  - Mock AI 抛错后 Transcript 可读取且有效；
  - AnalysisDocument 未写入；
  - 再次调用成功，Transcript 可复用。
- 兼容手工转录：
  - 显式把顶层 `duration` 映射为 `duration_sec`；
  - 最后一段超过视频时长时，在分析副本中裁剪，不修改原文件；
  - 真实 `video_001_manual_transcript.json` 可加载为 185 段、`duration_sec=560.76`、最后 end 裁剪到 560.76。
- segments 接口返回：
  ```text
  id / start / end / text
  ```
- 覆盖非法 ID、重复 ID、视频不存在、转录缺失。

涉及：

```text
backend/app/core/transcript_storage.py
backend/app/core/transcript.py:136
backend/app/core/video_analysis_service.py:177
backend/app/api/videos.py:479
```

### E. 关键帧 manifest

新增：

```text
data/frames/{video_id}/manifest.json
```

每帧字段：

```json
{
  "frame_id": "f000005000",
  "timestamp": 5.0,
  "relative_path": "data/frames/video_001/5.jpg",
  "video_id": "video_001"
}
```

实现：

- `FrameExtractor` 提取成功后原子写 manifest；
- `frame_id` 使用毫秒时间戳，避免整数秒碰撞；
- `timestamp` 保留 3 位小数；
- `relative_path` 优先相对项目根，不回退绝对路径；
- 已有 `{int(timestamp)}.jpg` 帧保留；
- 同秒已存在且非空的帧不覆盖；
- manifest 写入失败不会留下半写文件。

涉及：

```text
backend/app/core/frame_extractor.py:31
backend/app/core/frame_extractor.py:36
backend/app/core/frame_index.py
```

### F. 知识点到关键帧

新增：

```text
GET /api/v1/videos/{video_id}/frames
GET /api/v1/videos/{video_id}/frames/{frame_id}
```

实现：

- 优先读取 manifest；
- manifest 不存在时兼容扫描 `{int}.jpg`；
- 仅保留图片实际存在的帧；
- 匹配规则：
  1. 知识点时间范围内有帧：全部返回，按时间升序，`match_strategy="in_range"`；
  2. 范围内无帧：返回时间距离最近的帧，`match_strategy="nearest"`；
  3. 无有效帧：空数组，`match_strategy="none"`；
- 不会跨视频匹配；
- 图片接口只解析 `frames/{video_id}` 下的文件；
- `frame_id` 限制为安全字符，防止路径穿越；
- 全局搜索自动附带帧结果。

涉及：

```text
backend/app/core/frame_index.py
backend/app/api/videos.py:522
backend/app/api/videos.py:548
```

### G. 视频播放与 Range

新增：

```text
GET /api/v1/videos/{video_id}/stream
```

实现：

- 支持无 Range 的完整响应；
- 支持单段：
  - `bytes=0-1023`
  - `bytes=1024-`（开放结束）
  - `bytes=-1024`（后缀范围）
- 返回：
  - `206 Partial Content`
  - `Content-Type`
  - `Content-Length`
  - `Content-Range`
  - `Accept-Ranges: bytes`
- 越界、格式错误、多段 Range 返回 `416`，并带 `Content-Range: bytes */size`；
- 文件流式读取，不把整个视频读入内存；
- 路径由 `settings.videos_dir` + 合法 `video_id` 决定，不接收任意文件路径。

涉及：

```text
backend/app/api/videos.py:568
```

---

## 3. 新增 API 清单

```text
GET  /api/v1/knowledge-points
GET  /api/v1/videos/{video_id}/segments
GET  /api/v1/videos/{video_id}/frames
GET  /api/v1/videos/{video_id}/frames/{frame_id}
GET  /api/v1/videos/{video_id}/stream
```

### API 文档与实际路由核对

实际 OpenAPI 路由与 `docs/handover/api.md` 一致：

```text
GET  /api/v1/knowledge-points
GET  /api/v1/videos/{video_id}/segments
GET  /api/v1/videos/{video_id}/frames
GET  /api/v1/videos/{video_id}/frames/{frame_id}
GET  /api/v1/videos/{video_id}/stream
GET  /api/v1/videos/{video_id}/knowledge-points
GET  /api/v1/videos/{video_id}/result
GET  /api/v1/videos/{video_id}/status
POST /api/v1/videos
POST /api/v1/videos/{video_id}/analyze
GET  /api/v1/videos/{video_id}/exports/word
GET  /api/v1/videos/{video_id}/exports/ppt
```

核对结果：

- 全局检索返回真实 `video_id`、知识点字段、`evidence_quote`、`segment_ids`、`frames`；
- 单视频检索仍可用，响应新增字段向后兼容；
- segments 返回的 `segment_ids` 可用于回查原始文本；
- frames 列表的 `frame_id` 可直接拼成图片接口；
- stream 可直接作为 HTML5 video 的 `src`；
- 分页、空结果、非法 video_id、缺失视频、损坏 JSON 的错误行为已有测试；
- 未发现文档声明但代码未实现的字段或接口。

原有接口未删除、未改变路径：

```text
POST /api/v1/videos
POST /api/v1/videos/{video_id}/analyze
GET  /api/v1/videos/{video_id}/status
GET  /api/v1/videos/{video_id}/result
GET  /api/v1/videos/{video_id}/knowledge-points
GET  /api/v1/videos/{video_id}/exports/word
GET  /api/v1/videos/{video_id}/exports/ppt
```

完整参数、响应和错误见：

```text
docs/handover/api.md
```

---

## 4. 关键数据结构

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

### Transcript

```text
video_id
language
duration_sec
segments: [{id, start, end, text}]
```

持久化路径：

```text
data/transcripts/{video_id}.json
```

### Frame manifest

```text
data/frames/{video_id}/manifest.json
{
  "video_id": "...",
  "frames": [
    {
      "frame_id": "f000005000",
      "timestamp": 5.0,
      "relative_path": "data/frames/.../5.jpg",
      "video_id": "..."
    }
  ]
}
```

### 全局搜索结果

```text
video_id
knowledge_point_id
name
definition
explanation
start_sec
end_sec
tags
aliases
evidence_quote
segment_ids
frames: [{frame_id, timestamp, image_url}]
match_strategy
```

---

## 5. 前端对接说明

### 展示全局搜索结果

```javascript
const res = await fetch(`/api/v1/knowledge-points?q=${encodeURIComponent(q)}`);
const data = await res.json();
// data.items[].video_id / name / evidence_quote / frames
```

### 展示关键帧缩略图

```javascript
item.frames.forEach((frame) => {
  const img = new Image();
  img.src = frame.image_url;
  // 缩略图点击 -> seekTo(frame.timestamp)
});
```

### 点击关键帧播放

```javascript
const video = document.querySelector("video");
video.src = `/api/v1/videos/${videoId}/stream`;
video.currentTime = frame.timestamp;
video.play();
```

### 下载 Word/PPT

```javascript
window.location.href = `/api/v1/videos/${videoId}/exports/word`;
window.location.href = `/api/v1/videos/${videoId}/exports/ppt`;
```

当前仓库没有 `frontend/` 源码，前端实际交互未验证；如果前后端不同源，需要补充 CORS 或同源代理。

---

## 6. 测试执行

执行命令：

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m pytest -q
```

新增测试文件：

```text
tests/test_mvp_features.py
```

覆盖：

- LectureStage 默认值；
- Prompt focus/transition 和题目来源约束；
- Word/PPT focus/transition；
- 四种题型 Word/PPT；
- 跨两个视频全局检索、帧附加、损坏文件跳过、分页；
- Transcript 持久化、真实手工 duration 映射、裁剪；
- AI 失败后 Transcript 保留、AnalysisDocument 不写入、重试成功；
- `analyze_transcript` 跳过视频流程；
- `analyze_video` 在 AI 失败后保留转录；
- segments 成功、重复、非法、缺失、视频不存在；
- manifest 原子写入、精度、相对路径；
- 已有关键帧保留；
- 帧列表/图片接口、路径穿越；
- 视频完整流、三种 Range 形式、合法 206 和非法/越界 416。

实际完整结果：

```text
401 passed, 2 skipped in 7.81s
```

额外真实数据检查（临时目录 + Mock AI，不写用户数据）：

```text
manual transcript: 185 segments
duration_sec: 560.76
last segment end after safe clipping: 560.76
analyze_transcript: analysis_saved=True, transcript_saved=True
manual file SHA-256 unchanged: True
```

两个 skip 是 Windows 符号链接权限问题，不是业务失败。

---

## 7. 已验证与未验证

### 已验证

- Schema 向后兼容；
- 旧 AnalysisDocument（无 focus/transition）可读取；
- Word/PPT 生成与重新打开；
- 全局跨视频检索、分页、坏文件跳过；
- Transcript 保存与读取；
- 手工 `duration` 映射和超长片段裁剪；
- `analyze_transcript` 不调用视频/Whisper；
- segments API 正常和异常路径；
- manifest 原子写、时间戳精度、项目相对路径；
- 已有帧保留；
- 帧列表/图片安全路径；
- 视频 Range 请求和 416；
- 全量测试通过。

### 未验证

- 真实 DeepSeek 生成 focus/transition 的质量；
- 真实 DeepSeek 四种题型的出题质量；
- 真实 Whisper/ffmpeg 重新处理视频；
- 真实浏览器播放器和跨域 CORS；
- 真实大视频 Range 的浏览器兼容性；
- 手工 transcript 通过真实 AI 分析后的最终教学质量。

---

## 8. 仍然存在的限制

1. 全局检索是文件扫描，不是索引；适合当前 MVP 数据量。
2. `analyze_transcript` 是 Service 方法，尚未增加 HTTP 入口。
3. Video Range 只支持单个范围，不支持 multipart ranges。
4. 关键帧匹配使用 manifest/文件名和 `start_sec/end_sec`；没有视觉语义匹配。
5. 前端不在本仓库，下载、缩略图、播放器实际交互未做端到端浏览器验证。
6. 未调用真实 AI/Whisper，未修改 `.env`，未执行 Git 写操作。
7. 手工转录顶层 `duration` 只在 `load_transcript_payload()` / `analyze_transcript()` 中显式映射；原始文件未被修改。
