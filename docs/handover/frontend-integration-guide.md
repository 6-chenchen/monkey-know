# 猴知了前端联调交付指南

适用对象：Vue 前端联调同学  
项目：`E:\monkey-know`  
后端：FastAPI  
后端测试基线：`401 passed, 2 skipped`

> 本指南只做交付说明，不修改前端代码。  
> 不要提交 `.env`、API Key、视频、模型、转录、帧、分析结果或导出产物。

---

## 1. 后端项目获取

GitHub：

```text
https://github.com/6-chenchen/monkey-know.git
```

当前分支：

```text
main
```

获取：

```powershell
git clone https://github.com/6-chenchen/monkey-know.git
cd monkey-know
```

> 当前工作区还有未提交的源码、测试和文档变更，见本文件最后一节。  
> 这些文件需要由负责人在确认后自行 commit/push；本指南不执行任何 Git 写操作。

---

## 2. Windows 环境安装

### 2.1 Python

当前验证环境：

```text
Python 3.14.6
E:\monkey-know\.venv\Scripts\python.exe
```

新电脑创建虚拟环境：

```powershell
cd E:\monkey-know
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

如果本机没有 `py`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2.2 FFmpeg / FFprobe

当前启动时，默认 `VideoAnalysisService` 会实例化 `VideoProcessor` 和 `FrameExtractor`，二者会调用 `find_ffmpeg()` / `find_ffprobe()`。

因此：

- **即使暂时不分析视频，后端默认启动也需要 FFmpeg/FFprobe 在 PATH 中。**
- 未安装时，后端启动阶段可能失败，报“未找到 ffmpeg”。

验证：

```powershell
ffmpeg -version
ffprobe -version
```

当前机器可用路径示例：

```text
C:\Users\MyPC\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-7.1.1-full_build\bin\
```

不要把 FFmpeg 可执行文件提交到仓库。

### 2.3 `.env`

`.env.example` 已包含：

```text
DEEPSEEK_API_KEY
DEEPSEEK_BASE_URL
DEEPSEEK_MODEL
DEEPSEEK_TIMEOUT_SEC
DEEPSEEK_MAX_RETRIES
DEEPSEEK_MAX_TOKENS
DEEPSEEK_TEMPERATURE
DEEPSEEK_THINKING
DATA_DIR
```

创建本地配置：

```powershell
Copy-Item .env.example .env
notepad .env
```

填写真实 `DEEPSEEK_API_KEY`，不要提交 `.env`，不要把 Key 发到聊天、日志或前端代码。

子目录变量：

```text
ANALYSES_DIR
TRANSCRIPTS_DIR
VIDEOS_DIR
MODELS_DIR
FRAMES_DIR
EXPORTS_DIR
```

这些在 `.env.example` 中是注释示例；不配置时从 `DATA_DIR` 派生。

### 2.4 无 DeepSeek Key 启动

已实际验证：

```text
无 Key 时 /openapi.json 返回 200
服务可以启动
非 AI 接口可以访问
```

无 Key 时：

- 上传、状态、结果读取、知识点检索、segments、frames、stream、Word/PPT 读取等可以工作；
- 发起真实分析任务时会因缺少 Key 失败；
- **不要用空 Key 调用真实 AI**。

---

## 3. 后端启动命令

从项目根目录 `E:\monkey-know`：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

或进入 `backend`：

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器打开：

```text
http://127.0.0.1:8000/docs
http://127.0.0.1:8000/openapi.json
```

API 前缀：

```text
http://127.0.0.1:8000/api/v1
```

不同电脑联调时，需要把 `--host 127.0.0.1` 改成：

```powershell
--host 0.0.0.0
```

并让另一台机器访问：

```text
http://<后端电脑局域网IP>:8000/api/v1
```

Windows 防火墙需要允许 8000 端口。

---

## 4. 前端 Base URL

### 方案 A：Vite 代理（推荐，避免 CORS）

`vite.config.ts` 增加代理（由前端同学负责）：

```ts
server: {
  proxy: {
    "/api": {
      target: "http://127.0.0.1:8000",
      changeOrigin: true,
    },
  },
},
```

前端请求：

```ts
const API_BASE = "/api/v1";
```

这样浏览器同源访问 Vite，Vite 转发到后端，不产生跨域预检。

### 方案 B：直连

```ts
const API_BASE = "http://127.0.0.1:8000/api/v1";
```

此方案必须配置 CORS，见下一节。

---

## 5. CORS 与不同电脑联调

### 当前状态

已检查源码：

- `main.py` 没有 `CORSMiddleware`；
- 没有 `Access-Control-Allow-*` 响应；
- 对 `OPTIONS /api/v1/videos` 的实际预检返回 `405`。

因此 Vue 开发服务器直连后端时，浏览器会拦截跨域请求。

### 最小必要修改建议（未擅自修改）

在 `backend/app/main.py` 创建 `FastAPI` 后加入：

```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Range"],
    expose_headers=[
        "Content-Range",
        "Accept-Ranges",
        "Content-Length",
        "Content-Disposition",
    ],
)
```

说明：

- 只开放常见 Vue Vite 开发地址，不推荐 `allow_origins=["*"]`；
- `OPTIONS` 用于预检；
- `Content-Type` 用于 JSON 和 multipart 上传；
- `Range` 用于视频/媒体请求；
- `Content-Range`、`Accept-Ranges`、`Content-Length` 需要暴露给前端读取；
- 上传文件本身不需要额外 `allow_headers`，但需要 `Content-Type`；
- 如果前端不是 5173，请按实际地址替换，不要直接放开所有来源。

### 不同电脑

- 后端 `--host 0.0.0.0`；
- 前端 `vite --host 0.0.0.0`；
- 前端 Base URL 指向后端局域网 IP；
- 不要把 `localhost` 写死为后端地址；
- 多台机器联调时，CORS 的 origin 要包含前端实际地址，例如：
  ```text
  http://192.168.1.20:5173
  ```

---

## 6. API 功能清单与推荐调用顺序

完整参数和响应见：

```text
docs/handover/api.md
```

### 推荐顺序

```text
1. POST /api/v1/videos                         上传视频
2. POST /api/v1/videos/{video_id}/analyze      启动分析
3. GET  /api/v1/videos/{video_id}/status       轮询任务
4. GET  /api/v1/videos/{video_id}/result       获取 AnalysisDocument
5. GET  /api/v1/videos/{video_id}/knowledge-points
   或 GET /api/v1/knowledge-points             知识点检索
6. GET  /api/v1/videos/{video_id}/segments     原文回查
7. GET  /api/v1/videos/{video_id}/frames       帧列表
8. GET  /api/v1/videos/{video_id}/frames/{id}  帧图片
9. GET  /api/v1/videos/{video_id}/stream       视频播放
10. GET /api/v1/videos/{video_id}/exports/word 下载 Word
11. GET /api/v1/videos/{video_id}/exports/ppt  下载 AI PPT
12. POST /api/v1/videos/{video_id}/slides/detect 检测原课件页面
13. GET  /api/v1/videos/{video_id}/slides         查看页面候选
14. GET  /api/v1/videos/{video_id}/slides/{page_id}/image 查看页面截图
15. GET  /api/v1/videos/{video_id}/exports/ppt?mode=original 下载图片版 PPT
16. GET  /api/v1/videos                        视频列表
17. GET  /api/v1/videos/{video_id}             视频详情
18. DELETE /api/v1/videos/{video_id}           删除单个视频及级联数据
```

### 上传

```http
POST /api/v1/videos
Content-Type: multipart/form-data
```

字段名必须是：

```text
file
```

### 分析轮询

- `POST /analyze` 返回 202；
- 轮询 `GET /status`，直到 `completed` 或 `failed`；
- `failed` 时读取 `error.code` / `error.message`；
- 不要在前端无限轮询，建议 1–2 秒间隔并设置超时。

### 下载

```text
GET /api/v1/videos/{video_id}/exports/word
GET /api/v1/videos/{video_id}/exports/ppt
```

使用 `window.location.href` 或 `<a download>`；响应是文件流。

### 关键词、segments、frames、stream

- 全局搜索：
  ```text
  GET /api/v1/knowledge-points?q=二次函数&limit=20&offset=0
  ```
- 单视频：
  ```text
  GET /api/v1/videos/{video_id}/knowledge-points?q=二次函数
  ```
- 原文：
  ```text
  GET /api/v1/videos/{video_id}/segments?ids=1,2,3
  ```
- 帧列表：
  ```text
  GET /api/v1/videos/{video_id}/frames?start_sec=0&end_sec=30
  ```
- 帧图片：
  ```text
  GET /api/v1/videos/{video_id}/frames/{frame_id}
  ```
- 播放：
  ```text
  GET /api/v1/videos/{video_id}/stream
  ```

### 原课件页面截图与图片版 PPT

检测（本地 FFmpeg，不调用 AI）：

```text
POST /api/v1/videos/{video_id}/slides/detect?overwrite=false
```

读取页面：

```text
GET /api/v1/videos/{video_id}/slides
```

页面截图：

```text
GET /api/v1/videos/{video_id}/slides/{page_id}/image
```

下载图片版 PPT：

```text
GET /api/v1/videos/{video_id}/exports/ppt?mode=original
```

- 默认 `/exports/ppt` 仍下载 AI 总结 PPT；
- `mode=original` 使用独立文件名，不覆盖 AI PPT；
- 页面 `kind` 当前为 `unknown`，`review_required=true`，前端不要自动把它当作已确认的 PPT/板书。

---

## 6.4 视频目录与管理

视频列表：

```text
GET /api/v1/videos
```

返回每个视频的：

```text
video_id
filename
size_bytes
uploaded_at
duration_seconds
format
status
has_transcript
has_frames
has_analysis
has_exports
```

- 默认按上传时间倒序；
- `status=available` 表示原视频存在；
- `status=missing` 表示历史元数据仍在但原视频缺失；
- `status=deleting` 表示删除任务存在，尚未完成；不要显示为正常可用；
- `has_*` 是按实际文件计算的派生状态。

上传错误码：

- `409 VIDEO_ALREADY_EXISTS`
- `500 UPLOAD_FAILED`
- `500 VIDEO_CATALOG_IO`
- `500 VIDEO_CATALOG_ERROR`

视频详情：

```text
GET /api/v1/videos/{video_id}
```

不存在返回 `404 VIDEO_NOT_FOUND`。

删除：

```text
DELETE /api/v1/videos/{video_id}
```

前端应：

1. 删除前二次确认；
2. 显示返回的 `deleted` / `not_deleted` / `errors` / `preserved`；
3. `status=partial` 对应 HTTP 500，必须读取响应体，不能因为 `response.ok` 为 false 就丢弃删除进度；
4. partial 后允许再次调用同一个 DELETE 继续清理；
5. 删除期间调用分析、导出或 slides 检测会返回 `409 VIDEO_DELETING`；
6. 删除成功后再次 DELETE 返回 `404 VIDEO_NOT_FOUND`（已不存在）；
7. 删除后重新拉取 `GET /videos`，不要只本地移除列表项。

删除只清理当前 `video_id` 的视频、音频、转录、帧、分析、精确导出和截图；不会删除其他视频或共享模型/配置。无法确认归属的 `{video_id}-*.pptx` 会进入 `preserved` 并保留。

安全部署限制：当前后端没有身份认证/角色权限，删除接口不得直接暴露公网；应通过反向代理、VPN、内网网关或上层管理系统限制访问。

---

## 7. 核心功能联调验收标准

### 上传

- 201；
- 返回 `video_id`；
- 返回 `filename`、`size_bytes`；
- 上传后能轮询/启动分析。

### 分析

- 202；
- 状态依次进入 `pending` → `processing` → `completed`；
- 失败返回 `failed`，带 error code；
- 成功后 `/result` 返回完整 AnalysisDocument。

### 知识点

- 单视频和全局都返回 `video_id`；
- 返回 `knowledge_point_id`、`name`、`definition`、`explanation`；
- 返回 `start_sec` / `end_sec`；
- 返回 `evidence_quote` / `segment_ids`；
- 返回 `frames`（可能为空）。

### 原文

- segments 的 ID 能对应搜索结果里的 `segment_ids`；
- 返回 `id`、`start`、`end`、`text`。

### 关键帧

- frames 的 `frame_id` 能直接拼接图片 URL；
- 图片返回 200，浏览器能显示；
- 不能访问 `../` 等越界路径。

### 播放

- `<video src="/api/v1/videos/{video_id}/stream">` 可用；
- 拖动进度条触发 206；
- `video.currentTime = timestamp` 能跳转；
- 点击关键帧后能播放到对应时间附近。

### Word/PPT

- 下载返回文件而不是 JSON；
- Word 能打开；
- PPT 能打开；
- PPT 题目页不显示答案/解析，答案在备注。

---

## 8. 新电脑运行所需素材和环境

### 必须准备

- Python 3.14 环境；
- `.venv`；
- `requirements.txt` 安装完成；
- FFmpeg 与 FFprobe 在 PATH 中；
- `.env`（可复制 `.env.example`）；
- `data/videos/` 中的待分析视频；
- 若要真实分析：有效 `DEEPSEEK_API_KEY`；
- 若要新视频本地转录：`data/models/manual-small/` 或正确模型配置。

### 可选/已有数据

- `data/transcripts/{video_id}.json`：已有转录，可跳过 Whisper；
- `data/analyses/{video_id}.json`：已有分析结果，可直接查看/检索/导出；
- `data/frames/{video_id}/manifest.json` 和帧图片：关键帧功能；
- `data/exports/`：已有 Word/PPT。

### 不需要提前准备

- 服务启动本身不要求已有视频；
- 只查看已有分析结果/检索/导出，不要求本地视频（但 stream 需要视频）；
- 只使用已有 transcript 时不需要 Whisper 模型。

### 首次启动会自动创建什么

首次启动本身**不会**批量创建 `data` 子目录。目录是在实际使用时创建：

| 目录 | 创建时机 |
|---|---|
| `data/videos/` | 上传视频时 |
| `data/transcripts/audio/` | 提取音频时 |
| `data/transcripts/` | 保存 Transcript 时 |
| `data/frames/{video_id}/` | 抽帧时 |
| `data/analyses/` | 保存 AnalysisDocument 时 |
| `data/exports/` | 导出 Word/PPT 时 |
| `data/outputs/` | 仅演示脚本使用，不是后端启动必需 |

因此新电脑可以先启动服务，再上传视频；不需要手工建全部目录。

---

## 9. Git 交付清单

当前远程：

```text
origin  https://github.com/6-chenchen/monkey-know.git (fetch)
origin  https://github.com/6-chenchen/monkey-know.git (push)
```

当前分支：

```text
main
```

当前工作区状态（未提交）：

```text
 M backend/app/api/schemas.py
 M backend/app/api/videos.py
 M backend/app/core/export_service.py
 M backend/app/core/frame_extractor.py
 M backend/app/core/ppt_builder.py
 M backend/app/core/prompts.py
 M backend/app/core/schemas.py
 M backend/app/core/storage.py
 M backend/app/core/transcript.py
 M backend/app/core/video_analysis_service.py
?? backend/app/core/frame_index.py
?? backend/app/core/transcript_storage.py
?? backend/tests/test_mvp_features.py
?? docs/
?? tools/
```

### 应提交

源码：

```text
backend/app/api/schemas.py
backend/app/api/videos.py
backend/app/core/export_service.py
backend/app/core/frame_extractor.py
backend/app/core/frame_index.py
backend/app/core/ppt_builder.py
backend/app/core/prompts.py
backend/app/core/schemas.py
backend/app/core/storage.py
backend/app/core/transcript.py
backend/app/core/transcript_storage.py
backend/app/core/video_analysis_service.py
```

测试：

```text
backend/tests/test_mvp_features.py
```

文档：

```text
docs/handover/api.md
docs/handover/frontend-integration-guide.md
docs/handover/mvp-completion-report.md
docs/handover/real-api-demo-report.md
docs/handover/remaining-features-audit.md
```

### 视团队约定决定

```text
docs/handover/generate_math_artifacts.py
docs/handover/integration-check-report.md
docs/handover/artifacts/*.docx
docs/handover/artifacts/*.pptx
tools/
```

建议：

- `generate_math_artifacts.py` 是离线演示生成脚本，可不提交；
- `docs/handover/artifacts/` 是可重新生成的二进制演示产物，不建议提交；
- `tools/` 是辅助工具，是否提交由团队决定。

### 不要提交

```text
.env
.env.*（但 .env.example 可提交）
.venv/
__pycache__/
*.pyc
.pytest_cache/
backend/.test-output/
backend/pytest-cache-files-*/
data/videos/
data/models/
data/transcripts/audio/
data/transcripts/*.json（用户数据）
data/frames/
data/analyses/
data/exports/
data/outputs/
.tmp/
*.log
*.tmp
```

当前 `.gitignore` 已覆盖 `.env`、`.venv`、缓存、data 视频/模型/帧/转录/分析/导出/输出。

### 特别提醒

- 不要把真实 API Key 写入源码、README、测试或前端环境变量；
- 不要提交 `data/outputs/real_api_demo` 中的真实视频/转录衍生文件，除非团队明确需要演示产物；
- 不要提交本地 FFmpeg 二进制或模型文件；
- 当前未执行 `git add`、`commit`、`push`。

---

## 10. 联调建议顺序

1. 前端先配置 Vite 代理；
2. 后端以 `0.0.0.0` 启动（跨电脑时）；
3. 先测 `/openapi.json` 和 `/docs`；
4. 再测上传；
5. 用已有分析结果测 result/search/segments/frames/stream；
6. 最后测真实分析任务和 Word/PPT。
