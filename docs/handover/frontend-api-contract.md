# 猴知了前后端接口交接文档

日期：2026-12-10  
后端：FastAPI，实际 OpenAPI 路径来自 `backend/app/main.py` 的 `create_app()`  
Base URL：

```text
http://127.0.0.1:8000/api/v1
```

Swagger：

```text
http://127.0.0.1:8000/docs
http://127.0.0.1:8000/openapi.json
```

前端开发服务器建议：

```text
http://localhost:5173
```

---

# 一、通用约定

## 1. JSON 错误格式

所有业务错误统一返回：

```json
{
  "error": {
    "code": "VIDEO_NOT_FOUND",
    "message": "视频不存在"
  }
}
```

请求参数校验失败也使用该结构：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "请求参数校验失败"
  }
}
```

前端必须以 HTTP 状态码判断失败，不要只看 `code`。

## 2. 文件下载

以下接口返回二进制文件，不是 JSON：

```text
GET /videos/{video_id}/frames/{frame_id}
GET /videos/{video_id}/stream
GET /videos/{video_id}/slides/{page_id}/image
GET /videos/{video_id}/slides/v2/{page_id}/image
GET /videos/{video_id}/exports/word
GET /videos/{video_id}/exports/ppt
```

前端应使用：

```ts
fetch(url).then(async (response) => {
  if (!response.ok) {
    const error = await response.json();
    throw error;
  }
  return response.blob();
});
```

下载文件名从 `Content-Disposition` 读取，不要假定固定文件名。

## 3. 上传文件

只有视频上传接口是 `multipart/form-data`：

```text
POST /videos
```

字段：

```text
file
```

其他写接口使用 JSON 或 query。

## 4. 异步分析

分析不是同步接口：

```text
POST /videos/{video_id}/analyze  -> 202 + pending
GET  /videos/{video_id}/status   -> 轮询
GET  /videos/{video_id}/result   -> 读取 AnalysisDocument
```

前端建议 1–2 秒轮询一次，并设置总超时。

---

# 二、实际注册接口清单

以下是从 `create_app().openapi()` 枚举出的业务接口，共 23 个操作（21 个路径）。

| # | 方法 | 完整路径 | 用途 |
|---:|---|---|---|
| 1 | GET | `/api/v1/videos` | 视频列表 |
| 2 | POST | `/api/v1/videos` | 上传视频 |
| 3 | GET | `/api/v1/videos/{video_id}` | 视频详情 |
| 4 | DELETE | `/api/v1/videos/{video_id}` | 删除视频及级联数据 |
| 5 | POST | `/api/v1/videos/{video_id}/analyze` | 启动分析 |
| 6 | GET | `/api/v1/videos/{video_id}/status` | 查询分析任务状态 |
| 7 | GET | `/api/v1/videos/{video_id}/result` | 获取 AnalysisDocument |
| 8 | GET | `/api/v1/videos/{video_id}/knowledge-points` | 单视频知识点检索 |
| 9 | GET | `/api/v1/knowledge-points` | 全局知识点检索 |
| 10 | GET | `/api/v1/videos/{video_id}/segments` | 按 ID 查询转录片段 |
| 11 | GET | `/api/v1/videos/{video_id}/transcript-anomalies` | 转录异常提示 |
| 12 | GET | `/api/v1/videos/{video_id}/frames` | 关键帧列表 |
| 13 | GET | `/api/v1/videos/{video_id}/frames/{frame_id}` | 关键帧图片 |
| 14 | GET | `/api/v1/videos/{video_id}/stream` | 视频流／Range 播放 |
| 15 | POST | `/api/v1/videos/{video_id}/slides/detect` | 检测原课件页面 |
| 16 | GET | `/api/v1/videos/{video_id}/slides` | 原课件页面列表 |
| 17 | GET | `/api/v1/videos/{video_id}/slides/{page_id}/image` | 原课件页面图片 |
| 18 | POST | `/api/v1/videos/{video_id}/slides/v2/detect` | V2 课件检测 |
| 19 | GET | `/api/v1/videos/{video_id}/slides/v2` | V2 课件页面列表 |
| 20 | GET | `/api/v1/videos/{video_id}/slides/v2/{page_id}/image` | V2 页面图片 |
| 21 | GET | `/api/v1/videos/{video_id}/exports/word` | 下载 Word |
| 22 | GET | `/api/v1/videos/{video_id}/exports/ppt` | 下载 AI PPT／原课件 PPT |
| 23 | GET | `/api/v1/videos/{video_id}/transcript-search` | 转录原文关键词检索 |

> 严格路由数量以 OpenAPI 为准；本表是业务路由，不含 `/docs`、`/redoc`、`/openapi.json`。

---

# 三、核心接口明细

## 1. 视频列表

```text
GET /api/v1/videos
```

请求参数：无。

成功：`200`

```json
{
  "items": [
    {
      "video_id": "video_002",
      "filename": "video_002.mp4",
      "size_bytes": 11854754,
      "uploaded_at": "2026-12-09T15:06:32Z",
      "duration_seconds": 356.589,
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

失败：

```json
{"error":{"code":"VIDEO_CATALOG_IO","message":"视频目录读写失败"}}
```

## 2. 视频上传

```text
POST /api/v1/videos
Content-Type: multipart/form-data
```

字段：

```text
file: 视频文件，支持 mp4/mkv/mov/avi/flv/webm/ts/m4v
```

成功：`201`

```json
{
  "video_id": "v_ab12...",
  "filename": "lecture.mp4",
  "size_bytes": 123456,
  "status": "uploaded"
}
```

失败：

```json
{"error":{"code":"EMPTY_UPLOAD","message":"上传文件名为空"}}
{"error":{"code":"UNSUPPORTED_VIDEO_TYPE","message":"不支持的视频格式"}}
{"error":{"code":"VIDEO_TOO_LARGE","message":"视频文件过大"}}
{"error":{"code":"VIDEO_ALREADY_EXISTS","message":"视频已存在"}}
{"error":{"code":"UPLOAD_FAILED","message":"视频保存失败"}}
```

## 3. 视频详情

```text
GET /api/v1/videos/{video_id}
```

成功：`200`，字段同列表项。  
失败：

```json
{"error":{"code":"VIDEO_NOT_FOUND","message":"视频不存在"}}
```

## 4. 删除视频

```text
DELETE /api/v1/videos/{video_id}
```

成功：`200`

```json
{
  "video_id": "video_002",
  "status": "deleted",
  "deleted": ["video", "transcript", "frames", "analysis", "exports"],
  "not_deleted": [],
  "errors": [],
  "preserved": []
}
```

部分成功：`500`，`status="partial"`，检查 `not_deleted/errors/preserved`。  
失败：

```json
{"error":{"code":"VIDEO_NOT_FOUND","message":"视频不存在"}}
{"error":{"code":"VIDEO_DELETING","message":"视频正在删除"}}
```

## 5. 启动分析

```text
POST /api/v1/videos/{video_id}/analyze
Content-Type: application/json
```

Body 可选：

```json
{"overwrite": false}
```

成功：`202`

```json
{"video_id":"video_002","status":"pending"}
```

失败：

```json
{"error":{"code":"VIDEO_NOT_FOUND","message":"视频不存在"}}
{"error":{"code":"ANALYSIS_IN_PROGRESS","message":"分析任务正在执行"}}
{"error":{"code":"ANALYSIS_EXISTS","message":"分析结果已存在"}}
{"error":{"code":"TASK_QUEUE_FULL","message":"分析队列已满"}}
```

## 6. 查询任务状态

```text
GET /api/v1/videos/{video_id}/status
```

成功：`200`

```json
{
  "video_id": "video_002",
  "status": "processing",
  "error": null,
  "created_at": "2026-12-10T12:00:00Z",
  "started_at": "2026-12-10T12:00:01Z",
  "finished_at": null
}
```

`status` 可能值：

```text
pending / processing / completed / failed
```

失败：

```json
{"error":{"code":"TASK_NOT_FOUND","message":"分析任务不存在"}}
```

## 7. 读取 AnalysisDocument

```text
GET /api/v1/videos/{video_id}/result
```

成功：`200`

```json
{
  "video_id": "video_002",
  "status": "completed",
  "document": {
    "schema_version": "1.0",
    "video_id": "video_002",
    "source": {
      "duration_sec": 356.589,
      "language": "zh",
      "segment_count": 151,
      "transcript_hash": "sha256:..."
    },
    "generation": {
      "model": "deepseek-flash",
      "prompt_version": "analysis-v1",
      "attempts": 1,
      "usage": {"prompt_tokens": 6559, "completion_tokens": 2923, "total_tokens": 9482}
    },
    "content": {
      "title": "三角形的外接圆与外心",
      "subject": "初中数学",
      "grade_level": "九年级",
      "summary": "...",
      "learning_objectives": [],
      "outline": [],
      "knowledge_points": [],
      "quiz": [],
      "lecture_plan": {},
      "ppt": {},
      "misconceptions": []
    },
    "warnings": []
  },
  "is_last_successful_result": false,
  "error": null
}
```

失败：

```json
{"error":{"code":"ANALYSIS_NOT_READY","message":"分析任务尚未完成"}}
{"error":{"code":"ANALYSIS_NOT_FOUND","message":"分析结果不存在"}}
{"error":{"code":"ANALYSIS_CORRUPT","message":"分析结果文件损坏"}}
```

## 8. 单视频知识点检索

```text
GET /api/v1/videos/{video_id}/knowledge-points?q=外心&limit=20&offset=0
```

Query：

```text
q      必填，1–100 字符
limit  可选，1–50，默认 20
offset 可选，>=0，默认 0
```

成功：`200`

```json
{
  "video_id": "video_002",
  "query": "外心",
  "total": 1,
  "items": [
    {
      "id": "kp2",
      "video_id": "video_002",
      "knowledge_point_id": "kp2",
      "name": "三角形的外心",
      "definition": "三角形外接圆的圆心叫做三角形的外心。",
      "explanation": "外心就是外接圆的圆心，与三角形三顶点距离相等。",
      "start_sec": 49.6,
      "end_sec": 53.04,
      "tags": ["圆", "三角形"],
      "aliases": ["外心"],
      "evidence_quote": "三角形外接元的元星",
      "segment_ids": [16],
      "frames": [
        {
          "frame_id": "f000090000",
          "timestamp": 90.0,
          "image_url": "/api/v1/videos/video_002/frames/f000090000"
        }
      ],
      "match_strategy": "nearest"
    }
  ],
  "skipped": 0
}
```

**注意：**

- 这是**知识点检索**，不是直接对 transcript 关键词检索；
- 需要该视频已有 AnalysisDocument；
- `evidence_quote` 是原始 ASR 证据，可能带错字；
- `frames` 是按知识点区间匹配到的关键帧，不一定是严格同帧。

失败：

```json
{"error":{"code":"ANALYSIS_NOT_FOUND","message":"分析结果不存在"}}
{"error":{"code":"INVALID_QUERY","message":"查询关键词归一化后为空"}}
```

## 8a. 全视频库转录检索

```text
GET /api/v1/transcript-search?q=外心&limit=20&offset=0
```

遍历视频目录中 `status=available` 的视频；已存在正式 transcript 的才参与匹配。  
每个视频只返回该视频内 `start` 最小的一条 `first_match`。  
`limit` / `offset` 分页的是**命中视频**，不是 segment 匹配记录。

```json
{
  "query": "外心",
  "found": true,
  "total": 1,
  "total_matches": 11,
  "limit": 20,
  "offset": 0,
  "items": [
    {
      "video_id": "video_002",
      "video_name": "video_002.mp4",
      "match_count": 11,
      "correction_status": "confirmed",
      "first_match": {
        "segment_id": 10,
        "start": 37.6,
        "end": 39.2,
        "text": "形的外星",
        "corrected_text": "形的外心",
        "corrections": [
          {
            "original": "外星",
            "corrected": "外心",
            "status": "confirmed",
            "reason": "几何语境下“外星”与“外心”同音/近音，需人工确认"
          }
        ],
        "match_strategy": "confirmed_correction",
        "matched_terms": ["外星"],
        "frames": [],
        "slide_ids": []
      }
    }
  ],
  "skipped": [
    {
      "video_id": "video_007",
      "video_name": "video_007.mp4",
      "reason": "TRANSCRIPT_NOT_FOUND"
    }
  ],
  "warnings": []
}
```

- 视频按 `video_name`（不区分大小写）、再按 `video_id` 稳定排序；
- 转录未完成的视频不进入 `items`，而是进入 `skipped`，不能当作“无匹配”；
- `frames=[]` 表示没有符合时间范围/邻近范围的关键帧，不伪造时间戳；
- 原有单视频接口 `GET /api/v1/videos/{video_id}/transcript-search` 保持兼容。

## 9. 全局知识点检索

```text
GET /api/v1/knowledge-points?q=外心&limit=20&offset=0
```

响应结构同单视频检索，`video_id` 可能为 `null`，每个 item 带自身 `video_id`。  
没有全局分析结果时返回：

```json
{"video_id":null,"query":"外心","total":0,"items":[],"skipped":0}
```

## 10. 按 ID 查询转录片段

```text
GET /api/v1/videos/{video_id}/segments?ids=0,1,2
```

Query：

```text
ids 必填，逗号分隔的非负整数，不能重复
```

成功：`200`

```json
{
  "video_id": "video_002",
  "items": [
    {"id": 0, "start": 0.0, "end": 8.88, "text": "..."},
    {"id": 1, "start": 9.0, "end": 20.2, "text": "..."}
  ]
}
```

**注意：**

- 没有“一次返回全部转录片段”的接口；
- 前端必须先有 segment IDs，或新增检索接口；
- 不存在的 ID 返回 `404 SEGMENT_NOT_FOUND`。

## 11. 转录异常提示

```text
GET /api/v1/videos/{video_id}/transcript-anomalies
```

请求参数：无。

成功：`200`

```json
{
  "video_id": "video_002",
  "total": 26,
  "items": [
    {
      "video_id": "video_002",
      "segment_id": 5,
      "start": 28.8,
      "end": 30.6,
      "original_text": "内阶三角行",
      "suspicious_term": "三角行",
      "suggested_term": "三角形",
      "reason": "“三角行”疑似“三角形”同音误识",
      "review_status": "pending",
      "context_excerpt": "内阶三角行",
      "context_confirmed": true,
      "related_frame_ids": [],
      "related_slide_ids": []
    }
  ]
}
```

**注意：**

- 只读，不修改 transcript；
- 只是候选提示，不是确定纠错；
- `review_status` 初始为 `pending`；
- 目前 `related_frame_ids` / `related_slide_ids` 为空，是扩展字段。

失败：

```json
{"error":{"code":"TRANSCRIPT_NOT_FOUND","message":"转录文件不存在"}}
{"error":{"code":"TRANSCRIPT_CORRUPT","message":"转录文件损坏"}}
```

## 12. 关键帧列表

```text
GET /api/v1/videos/{video_id}/frames?start_sec=0&end_sec=30
```

Query 可选：

```text
start_sec >= 0
end_sec   >= 0
```

成功：`200`

```json
{
  "video_id": "video_002",
  "items": [
    {
      "frame_id": "f000090000",
      "timestamp": 90.0,
      "image_url": "/api/v1/videos/video_002/frames/f000090000"
    }
  ]
}
```

失败：

```json
{"error":{"code":"INVALID_FRAME_RANGE","message":"结束时间不能小于开始时间"}}
```

## 13. 关键帧图片

```text
GET /api/v1/videos/video_002/frames/f000090000
```

返回 `image/jpeg`。失败返回 JSON 错误。

## 14. 视频流

```text
GET /api/v1/videos/{video_id}/stream
```

返回视频二进制，支持 Range：

```text
Range: bytes=0-1023
```

成功：`200` 或 `206 Partial Content`。  
可直接用于：

```html
<video src="/api/v1/videos/video_002/stream" controls />
```

失败：

```json
{"error":{"code":"VIDEO_NOT_FOUND","message":"视频不存在"}}
{"error":{"code":"RANGE_NOT_SATISFIABLE","message":"字节范围不合法"}}
```

## 15. 原课件检测与查看

```text
POST /api/v1/videos/{video_id}/slides/detect?overwrite=false
```

成功：`200`，返回 `SlideDeckResponse`：

```json
{
  "video_id": "video_001",
  "detection_mode": "classic",
  "pages": [
    {
      "page_id": "p0001",
      "page_index": 0,
      "start_sec": 0.0,
      "end_sec": 12.0,
      "timestamp": 0.0,
      "image_url": "/api/v1/videos/video_001/slides/p0001/image",
      "kind": "slide",
      "source": "classic",
      "confidence": 0.9,
      "review_required": true
    }
  ],
  "warnings": []
}
```

```text
GET /api/v1/videos/{video_id}/slides
GET /api/v1/videos/{video_id}/slides/{page_id}/image
```

V2：

```text
POST /api/v1/videos/{video_id}/slides/v2/detect?overwrite=false
GET  /api/v1/videos/{video_id}/slides/v2
GET  /api/v1/videos/{video_id}/slides/v2/{page_id}/image
```

**当前 video_002 没有 slide/v2 数据，GET 会返回 404 `SLIDES_NOT_FOUND`。**

## 16. Word 下载

```text
GET /api/v1/videos/{video_id}/exports/word
```

成功：`200`，`application/vnd.openxmlformats-officedocument.wordprocessingml.document`。  
如果导出文件不存在，后端会用当前 AnalysisDocument 重新生成。

失败：

```json
{"error":{"code":"ANALYSIS_NOT_FOUND","message":"分析结果不存在"}}
{"error":{"code":"EXPORT_FAILED","message":"Word 文件生成失败"}}
```

## 17. PPT 下载

```text
GET /api/v1/videos/{video_id}/exports/ppt
GET /api/v1/videos/{video_id}/exports/ppt?mode=original
```

- 默认 `mode=ai`：AI 总结 PPT；
- `mode=original`：原课件图片版 PPT，需要 slides 数据；
- 返回 `application/vnd.openxmlformats-officedocument.presentationml.presentation`；
- `mode` 只接受 `ai` 或 `original`。

失败：

```json
{"error":{"code":"ANALYSIS_NOT_FOUND","message":"分析结果不存在"}}
{"error":{"code":"SLIDES_NOT_FOUND","message":"幻灯片页面数据不存在"}}
{"error":{"code":"EXPORT_FAILED","message":"PPT 文件生成失败"}}
```

---

# 四、CORS 检查结果

## 实测

```text
OPTIONS /api/v1/videos
Origin: http://localhost:5173
-> 405
Access-Control-Allow-Origin: 无

GET /api/v1/videos
Origin: http://localhost:5173
-> 200，但没有 Access-Control-Allow-Origin
```

## 代码

`backend/app/main.py` 没有 `CORSMiddleware`。  
项目中也没有实际的 Vue 前端目录；前端在外部仓库/独立目录时也一样。

## 结论

```text
当前后端不允许浏览器跨域直连。
Vue 开发服务器如果直接使用 http://127.0.0.1:8000/api/v1，
浏览器会拦截。
```

## 推荐方案：Vite 代理，不改后端

`vite.config.ts`：

```ts
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
```

前端 API base：

```ts
const API_BASE = "/api/v1";
```

这样浏览器请求同源 `http://localhost:5173/api/v1/...`，由 Vite 转发，不需要 CORS。

## 备选：后端加 CORS

如果必须直连 `http://127.0.0.1:8000`，需要后端增加类似：

```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)
```

本轮**没有修改后端 CORS**，因为 Vite 代理已经足够，且避免扩大后端安全面。

---

# 五、路径/字段不一致与前端无法直接使用的问题

## 1. 转录关键词检索 API 已补齐

```text
GET /api/v1/videos/{video_id}/transcript-search?q=外心&limit=20&offset=0
```

Query：

```text
q      必填，1–100 字符
limit  可选，1–50，默认 20
offset 可选，>=0，默认 0
```

成功：`200`

```json
{
  "video_id": "video_002",
  "query": "外心",
  "found": true,
  "total": 11,
  "limit": 20,
  "offset": 0,
  "first_match": {
    "segment_id": 10,
    "start": 37.6,
    "end": 39.2,
    "text": "形的外星",
    "corrected_text": "形的外星",
    "corrections": [
      {
        "original": "外星",
        "corrected": "外心",
        "status": "pending",
        "reason": "上下文不足，仅提示候选"
      }
    ],
    "match_strategy": "normalized_alias",
    "matched_terms": ["外星"],
    "frames": [],
    "slide_ids": []
  },
  "items": [
    {
      "segment_id": 10,
      "start": 37.6,
      "end": 39.2,
      "text": "形的外星",
      "corrected_text": "形的外星",
      "corrections": [
        {
          "original": "外星",
          "corrected": "外心",
          "status": "pending",
          "reason": "上下文不足，仅提示候选"
        }
      ],
      "match_strategy": "normalized_alias",
      "matched_terms": ["外星"],
      "frames": [],
      "slide_ids": []
    },
    {
      "segment_id": 26,
      "start": 66.76,
      "end": 71.24,
      "text": "你发现在三角心的圆心和外心是同样的",
      "match_strategy": "exact",
      "matched_terms": ["外心"],
      "frames": [
        {
          "frame_id": "f000090000",
          "timestamp": 90.0,
          "image_url": "/api/v1/videos/video_002/frames/f000090000"
        }
      ],
      "slide_ids": []
    }
  ]
}
```

`first_match` 是**全量匹配中按 `start` 排序的第一条**，即使请求带 `offset` 也不会变成当前分页的第一条。

### match_strategy

```text
exact                    原文直接包含查询词
normalized               NFKC、去空白/标点后命中
normalized_alias        已知 ASR 错字别名命中，但纠错仍为 pending
confirmed_correction    上下文确认的术语纠错命中
```

每个 item 保留：

```text
text              原始 transcript 文本，禁止修改
corrected_text    仅在 corrections.status=confirmed 时应用替换，否则等于 text
corrections[]      original / corrected / status / reason
```

`confirmed_correction` 的 `corrected_text` 只用于检索展示，不会写回 transcript。  
`normalized_alias` 的 `corrections[].status` 为 `pending`，前端不得显示为已确认纠正。

别名匹配只用于查询提示，**不会修改 transcript**。  
返回的 `text` 永远是原始转录文本；`slide_ids` 没有课件数据时为 `[]`。

### 无结果

```json
{
  "video_id": "video_002",
  "query": "不存在的词",
  "found": false,
  "total": 0,
  "limit": 20,
  "offset": 0,
  "first_match": null,
  "items": []
}
```

### 失败

```json
{"error":{"code":"VIDEO_NOT_FOUND","message":"视频不存在"}}
{"error":{"code":"TRANSCRIPT_NOT_FOUND","message":"转录文件不存在"}}
{"error":{"code":"INVALID_QUERY","message":"查询关键词归一化后为空"}}
```

实现复用：

```text
TranscriptStorage.load()
normalize_for_match()
ERROR_VARIANTS
load_frames()
match_frames_for_interval()
```

不调用 DeepSeek，也不把知识点检索冒充 transcript 搜索结果。

## 2. 没有全量 transcript 接口

```text
GET /segments?ids=...
```

必须提供 IDs。前端不能一次拉取全部片段做搜索。

## 3. 结果接口嵌套

```text
GET /result -> {status, document, is_last_successful_result, error}
```

前端不要把响应本身当成 `AnalysisDocument`；内容在 `data.document.content`。

## 4. 当前 video_002 正式数据状态

现有：

```text
data/transcripts/video_002.json       有
data/frames/video_002/manifest.json   有
data/analyses/video_002.json          已导入（真实 DeepSeek 验收结果）
data/exports/video_002.docx           已生成
data/exports/video_002-...pptx        已生成
```

因此：

```text
GET /result                          -> 200
GET /knowledge-points?q=外心          -> 200（3 条）
GET /transcript-search?q=外心         -> 200（11 条）
GET /exports/word                    -> 200
GET /exports/ppt                     -> 200
GET /transcript-anomalies            -> 200（26 条）
GET /frames                          -> 200
```

正式存储来源：

```text
data/outputs/acceptance/video_002/controlled_formal_20261210/analysis_document.json
```

导入时已重新校验：

```text
AnalysisDocument schema
video_id = video_002
source.duration_sec
source.segment_count = 151
source.transcript_hash
generation（模型/prompt_version/usage/attempts 原样保留）
```

导入是幂等的：重复执行返回 `already_imported`，不会重复写入；不同内容会报冲突，不覆盖已有正式结果。

## 5. `ppt?mode=original` 依赖 slides

video_002 没有 slides/v2 数据，调用 `mode=original` 会 404。  
默认 AI PPT 已经可以下载。

## 6. 字段命名

- 视频时间：`start_sec` / `end_sec`（知识点），`start` / `end`（transcript segment、frame timestamp）；
- 帧：`frame_id`、`timestamp`、`image_url`；
- 分析状态：`status`（任务）与 `status`（结果）语义不同；
- 后端字段使用 snake_case，前端不要自行改成 camelCase 发送 query/body。

---

# 六、前端启动联调所需配置

## 1. 启动后端

在项目根目录：

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

检查：

```powershell
Invoke-WebRequest http://127.0.0.1:8000/api/v1/videos
```

## 2. 前端 Vite 代理

```ts
server: {
  port: 5173,
  proxy: {
    "/api": {
      target: "http://127.0.0.1:8000",
      changeOrigin: true,
    },
  },
}
```

API base：

```ts
const API_BASE = "/api/v1";
```

## 3. 上传

```ts
const form = new FormData();
form.append("file", file);
await fetch(`${API_BASE}/videos`, { method: "POST", body: form });
```

## 4. 分析轮询

```text
POST /videos/{id}/analyze
-> GET /videos/{id}/status 每 1–2 秒
-> completed 后 GET /videos/{id}/result
```

## 5. 下载

```ts
const response = await fetch(`${API_BASE}/videos/${id}/exports/word`);
if (!response.ok) throw await response.json();
const blob = await response.blob();
```

## 6. 视频播放

```html
<video :src="`${API_BASE}/videos/${id}/stream`" controls />
```

Vite 代理会转发 Range 请求，后端支持 `206`。

---

# 七、联调优先顺序

```text
1. GET /videos
2. GET /videos/{id}
3. POST /videos（上传）
4. GET /videos/{id}/frames
5. GET /videos/{id}/transcript-anomalies
6. POST /videos/{id}/analyze（需要正式 Key，且会产生费用）
7. GET /videos/{id}/status
8. GET /videos/{id}/result
9. GET /videos/{id}/knowledge-points
10. GET /videos/{id}/segments
11. GET /videos/{id}/exports/word
12. GET /videos/{id}/exports/ppt
13. GET /videos/{video_id}/transcript-search?q=外心  （转录关键词检索）
```

---

# 八、最终结论

```text
23 个业务 API 已注册（21 个路径）。
视频上传/列表/分析/结果/Word/PPT/知识点检索/异常提示/帧/流均已有接口。
transcript 关键词检索已补齐。
CORS 当前未配置；推荐 Vite 代理，无需改后端。
video_002 已有正式 AnalysisDocument 和正式 Word/PPT，结果/检索/导出接口可用。
```

对前端最关键的两个缺口已消除：

```text
1. transcript-search 生产 API 已新增；
2. video_002 的正式 AnalysisDocument 已安全导入。
```

剩余限制：

```text
- CORS 未配置，需 Vite 代理或后端单独加 CORS；
- video_002 没有原课件 slides，mode=original PPT 不可用；
- 关键词检索的 normalized_alias 是提示性匹配，不代表原文一定正确。
```

本轮新增源码与导入脚本：

```text
backend/app/core/transcript_search.py
backend/app/core/analysis_import.py
backend/scripts/import_formal_analysis.py
backend/app/api/videos.py
backend/app/api/schemas.py
backend/tests/test_transcript_search.py
docs/handover/frontend-api-contract.md
```

未调用 DeepSeek、未重跑 ASR、未修改正式 transcript/音频/关键帧。
