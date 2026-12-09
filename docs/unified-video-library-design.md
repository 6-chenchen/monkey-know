# 猴知了统一教学视频库接入方案审查

> 审查时间：2026-12-09  
> 审查性质：只读代码与本地数据检查。未修改 Python 源码，未创建/移动视频，未调用 Whisper、ffmpeg 或 AI API。  
> 设计目标：统一使用 `data/videos/`，让预置视频和教师上传视频进入同一分析、检索、播放链路。

---

## 1. 总体结论

可以统一。

当前代码已经具备统一视频库的核心基础：

- 所有视频都可以保存到 `settings.videos_dir`，默认 `data/videos/`；
- `analyze` 接口通过 `video_id` 在 `videos_dir` 中查找视频，不关心视频来自上传还是预置；
- 分析结果统一写入 `settings.analyses_dir`；
- `AnalysisDocument` 已包含知识点、起止时间、标题、学科等信息；
- 关键帧文件已经按 `frames/{video_id}/{timestamp}.jpg` 生成。

但当前还缺少四项关键能力：

1. 跨视频知识点检索；
2. 关键帧持久化索引；
3. 关键帧图片访问接口；
4. 原始视频流/播放接口。

另外，“curated / teacher_upload”和“searchable”这两个资源属性，当前无法从 `AnalysisDocument` 或目录结构可靠推导；如果前端需要区分来源或允许某视频不参与检索，才需要轻量资源索引。

当前本地数据：

```text
data/videos      1 个视频（video_001.mp4）
data/transcripts 0 个文件
data/frames      0 个文件
data/analyses    0 个文件
data/exports     0 个文件
data/models      0 个文件
```

当前视频还不足以验证 5–10 个视频的真实库行为。

### 能力状态总表

| 能力 | 状态 | 说明 |
|---|---|---|
| 统一视频目录 `data/videos` | **已经实现** | 上传和预置视频可共用 |
| 服务端生成上传 `video_id` | **已经实现** | `v_<uuid>` |
| 按 `video_id` 查找预置视频 | **已经实现** | `_find_video()` 扫描支持扩展名 |
| 视频分析、转录、AI 分析 | **已经实现** | `VideoAnalysisService` |
| AnalysisDocument JSON 存储 | **已经实现** | `AnalysisStorage` |
| 单视频知识点检索 | **已经实现** | 必须带 `video_id` |
| Word/PPT 导出 | **已经实现** | 与视频库检索无关 |
| 关键帧图片生成 | **已经实现** | 写入 `data/frames/{video_id}` |
| 关键帧精确索引 | **部分实现/尚未实现** | 图片有，索引无 |
| 关键帧图片 HTTP 访问 | **尚未实现** | 无路由/静态挂载 |
| 原视频播放/流接口 | **尚未实现** | 只有磁盘文件 |
| 跨视频知识点检索 | **尚未实现** | 必须提供 `video_id` |
| curated/upload 来源区分 | **尚未实现** | AnalysisDocument 不记录来源 |
| searchable 开关 | **尚未实现** | 当前只能按 JSON 是否存在判断 |
| 持久任务状态 | **尚未实现** | TaskRegistry 仅内存 |

---

## 2. 当前代码实际支持的能力

### 2.1 视频上传

接口：

```http
POST /api/v1/videos
```

实现：`backend/app/api/videos.py:172–240`

实际行为：

```python
video_id = f"v_{uuid.uuid4().hex}"
target = settings.videos_dir / f"{video_id}{suffix}"
```

源码：`videos.py:192–193`

特点：

- `video_id` 由服务端生成；
- 文件只按扩展名保存，不信任原始文件名；
- 保存到统一 `videos_dir`；
- 没有记录“这是上传视频”的来源字段；
- 没有资源索引。

### 2.2 预置视频的查找与处理

`analyze` 接口：

```http
POST /api/v1/videos/{video_id}/analyze
```

源码：`videos.py:246–264`

它调用 `_find_video()`：

```python
def _find_video(settings, video_id):
    matches = []
    for suffix in SUPPORTED_VIDEO_SUFFIXES:
        candidate = settings.videos_dir / f"{video_id}{suffix}"
        ...
```

源码：`videos.py:73–85`

因此，只要预置文件满足：

```text
data/videos/{video_id}{支持的扩展名}
```

就可以直接调用 analyze，不需要先经过上传接口。

当前本地实际文件：

```text
data/videos/video_001.mp4
```

其：

- `video_id = video_001`
- 扩展名 `.mp4` 在支持集合中
- `video_001` 匹配 `VIDEO_ID_PATTERN = ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`

所以它可以作为预置视频进入现有分析链路。

### 2.3 VideoAnalysisService 的职责边界

`VideoAnalysisService.analyze_video(video_path, video_id, overwrite=...)`：

源码：`backend/app/core/video_analysis_service.py:98–174`

它接收的是调用方已经找到的 `video_path`，**自身不扫描 `data/videos`**。

扫描目录的是 API 层：

- `videos.py:73–85` 的 `_find_video()`

这意味着：

- 预置视频和上传视频只要都在 `videos_dir`，分析服务可以同样处理；
- 但“资源发现”目前只是按 video_id 和扩展名扫描，没有来源信息。

### 2.4 AnalysisStorage

`AnalysisStorage`：

源码：`backend/app/core/storage.py:74–154`

支持：

```text
save(document, overwrite=False)
load(video_id)
exists(video_id)
```

路径固定为：

```text
settings.analyses_dir/{video_id}.json
```

源码：`storage.py:148–154`

**没有**：

- `list()`
- `iter()`
- 按标题/学科查询
- 持久化任务状态

### 2.5 当前知识点搜索

接口：

```http
GET /api/v1/videos/{video_id}/knowledge-points?q=...
```

源码：`videos.py:307–355`

必须提供 `video_id`，因为：

1. 路由本身包含 `{video_id}`；
2. 搜索先调用 `_load_document(video_id, ...)`；
3. 再遍历当前文档的 `content.knowledge_points`；
4. 没有遍历 `data/analyses/` 的逻辑。

当前没有全局搜索接口。

### 2.6 关键帧生成

`FrameExtractor.extract()`：

源码：`backend/app/core/frame_extractor.py:85–150`

输出：

```json
[
  {
    "timestamp": 20.0,
    "path": "frames/video_001/20.jpg"
  }
]
```

文件名：

```python
final = out_dir / f"{int(ts)}.jpg"
```

源码：`frame_extractor.py:117`

时间戳字段：

```python
"timestamp": round(float(ts), 1)
```

源码：`frame_extractor.py:146`

最多帧数：

```text
max_frames = 200
```

源码：`frame_extractor.py:38`

### 2.7 关键帧是否持久化

关键帧图片会写入：

```text
data/frames/{video_id}/*.jpg
```

但**没有帧索引**：

- `VideoAnalysisService.last_frames` 只是内存字段：`video_analysis_service.py:94`
- 分析服务把 `last_frames` 赋值为 `extract()` 返回值：`video_analysis_service.py:145–147`
- `AnalysisDocument` 没有 `frames` 字段：`schemas.py:495–501`
- 没有 `frames/{video_id}/index.json`
- 没有 frame API

因此：

- 图片文件存在；
- 精确 timestamp 列表在任务结束后丢失；
- 只能从文件名反推整数秒；
- 无法直接安全地返回前端图片 URL。

### 2.8 视频播放与图片访问

当前只有：

- Word `FileResponse`：`videos.py:388–392`
- PPT `FileResponse`：`videos.py:426–430`

没有：

- `/videos/{video_id}/stream`
- `/videos/{video_id}/download`
- `/frames/...`
- `StaticFiles` 挂载
- `main.py` 中的视频/帧静态目录

`main.py:76–83` 只创建 FastAPI 并挂载现有 API router。

---

## 3. 两种视频入口如何共用 `data/videos/`

### 3.1 教师上传视频

流程：

```text
教师上传
  → POST /api/v1/videos
  → video_id = v_<uuid>
  → data/videos/v_<uuid>.<ext>
  → POST /analyze
  → VideoAnalysisService
  → data/analyses/v_<uuid>.json
```

特点：

- 上传接口负责保存；
- `video_id` 由服务端生成；
- 文件位置统一。

### 3.2 预置公开视频

流程：

```text
管理员放入 data/videos/{video_id}.{ext}
  → POST /api/v1/videos/{video_id}/analyze
  → _find_video() 找到文件
  → VideoAnalysisService
  → data/analyses/{video_id}.json
```

要求：

- 文件名去扩展名后必须是合法 `video_id`；
- 扩展名必须在支持集合；
- 同一 `video_id` 不能有多个扩展名文件，否则 `_find_video()` 返回 `409 VIDEO_AMBIGUOUS`（`videos.py:79–84`）。

### 3.3 统一性结论

现有代码已经支持两者共用同一个物理目录：

- 上传接口和预置视频最终都落在 `settings.videos_dir`；
- analyze 只根据 `video_id` 查找；
- 分析结果都写入同一个 `analyses_dir`；
- 不需要区分物理目录。

但现有代码**不知道视频来源**：

- `AnalysisDocument.source` 是音视频源信息（时长、语言、segment 数、transcript hash），不是 `curated/teacher_upload`；
- 目录和文件名也无法可靠判断来源；
- 若前端需要“公开库”与“教师上传”标签或筛选，需要额外资源元数据。

---

## 4. 分析完成的视频如何进入统一检索范围

### 4.1 当前判定依据

当前没有“检索范围”字段。  
最直接的判定是：

```text
settings.analyses_dir/{video_id}.json 存在且能被 AnalysisStorage.load() 校验
```

即：

- 分析成功 → JSON 存在；
- 分析未完成/失败 → JSON 不存在（或保留旧的成功 JSON）；
- 应用重启后，completed 可由 JSON 恢复。

`AnalysisStorage.exists()`：`storage.py:140–142`  
`AnalysisStorage.load()`：`storage.py:108–138`

### 4.2 建议的 MVP 检索范围

第一版建议：

```text
所有存在且可加载的 data/analyses/*.json
```

即“已完成分析的视频自动可检索”。

原因：

- 不需要数据库；
- 不需要新的索引；
- 5–10 个视频直接扫描 JSON 即可；
- `AnalysisDocument` 已有标题、学科、知识点、起止时间。

### 4.3 需要额外控制时

如果业务需要：

- 某视频暂不进入检索；
- 区分 curated / teacher_upload；
- 显示来源标签；
- 显式设置 subject 或 library title；

则仅靠 `AnalysisDocument` 和目录不够，需要轻量资源索引。

---

## 5. 全局知识点搜索的最小实现

### 5.1 建议接口

```http
GET /api/v1/library/knowledge-points?q=函数&limit=20&offset=0
```

请求参数与当前单视频接口保持一致：

```text
q       必填，1–100 字符
limit   1–50，默认 20
offset  >= 0
```

### 5.2 最小实现流程

```text
1. 枚举 settings.analyses_dir/*.json
2. 从文件名得到 video_id
3. 使用 AnalysisStorage.load(video_id) 校验并读取
4. 遍历 document.content.knowledge_points
5. 使用 normalize_for_match(q) 归一化
6. 对 name / aliases / tags / definition / explanation 做 substring 匹配
7. 汇总所有视频的命中项
8. 先计算 total
9. 按 offset/limit 分页
10. 返回 video_id、标题、知识点、start_sec、end_sec、frame metadata
```

### 5.3 建议响应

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
      "definition": "形如 y = kx + b 的函数。",
      "explanation": "图像是一条直线。",
      "start_sec": 12.4,
      "end_sec": 35.0,
      "tags": ["函数"],
      "aliases": ["线性函数"],
      "frame_timestamp": 12.0,
      "frame_url": "/api/v1/videos/video_001/frames/12"
    }
  ]
}
```

`video_title` 来自：

```python
document.content.title
```

不需要新的标题字段。

### 5.4 是否需要向量检索

不需要。

5–10 个视频、少量知识点，直接扫描 JSON + `normalize_for_match()` 足够。

不应引入：

- 向量数据库；
- Redis；
- Celery；
- 复杂 RAG。

---

## 6. 关键帧索引、图片访问、视频播放的最小方案

### 6.1 关键帧索引

当前：

- `FrameExtractor` 返回精确 `timestamp`；
- 图片文件名只有整数秒；
- `last_frames` 不持久化。

建议新增 sidecar：

```text
data/frames/{video_id}/index.json
```

例如：

```json
{
  "video_id": "video_001",
  "frames": [
    {
      "timestamp": 12.4,
      "file": "12.jpg"
    },
    {
      "timestamp": 48.7,
      "file": "48.jpg"
    }
  ]
}
```

建议在分析成功、AnalysisDocument 保存后写入，确保：

- 只有完成分析的视频才有可检索帧索引；
- 分析失败不会把帧索引误标记为可检索；
- 重跑时覆盖索引；
- 旧帧目录仍由 `FrameExtractor._clean()` 清理。

实现位置建议：

- `VideoAnalysisService` 在保存 AnalysisDocument 成功后写索引；
- 或在 API worker 成功后统一写 sidecar；
- 不修改 core `AnalysisDocument` schema。

### 6.2 图片访问接口

建议：

```http
GET /api/v1/videos/{video_id}/frames/{timestamp}
```

行为：

1. 读取 `frames/{video_id}/index.json`；
2. 选择与请求 timestamp 最近的一帧；
3. 返回 `image/jpeg`；
4. 没有帧返回 404；
5. 路径必须限制在 `settings.frames_dir/{video_id}`；
6. 不接受任意文件路径参数。

安全要求：

- `resolve() + relative_to()`；
- `video_id` 校验；
- 不暴露绝对路径。

### 6.3 视频播放接口

建议：

```http
GET /api/v1/videos/{video_id}/stream
```

行为：

- 根据 `video_id` 在 `settings.videos_dir` 查找支持的扩展名；
- 返回原始视频文件流；
- 使用 `FileResponse` 或部署层静态文件；
- 路径限制在 `videos_dir`；
- 支持浏览器 Range 需要实际验证；
- 前端可使用：

```javascript
video.currentTime = item.start_sec;
```

当前没有视频路由，因此不能直接承诺 Range 播放能力。

### 6.4 关键帧与知识点的关联

推荐规则：

```text
知识点 start_sec
  → 在 frame index 中找 timestamp 最接近的帧
  → 返回 frame_timestamp / frame_url
```

若需要展示 `end_sec` 对应的帧，也可以二次查询；MVP 只需 `start_sec` 最近帧。

---

## 7. 是否需要新增视频资源索引

### 7.1 仅满足 MVP 搜索：不需要索引

如果第一版只要求：

- 已完成分析的视频可检索；
- 不区分 curated / teacher_upload；
- 不提供“某个视频不参与检索”的开关；
- 标题来自 `AnalysisDocument.content.title`；
- 学科来自 `AnalysisDocument.content.subject`；

那么现有：

```text
data/videos/
data/analyses/
```

已经足够。

全局检索只需要：

```text
扫描 analyses/*.json
```

不需要新的视频资源索引。

### 7.2 需要索引的情况

如果业务需要以下任一能力，则建议增加轻量 JSON 索引：

- 区分 `curated` / `teacher_upload`；
- 搜索页显示来源标签；
- 教师上传视频默认不进入公共搜索；
- 某个视频可以 `searchable=false`；
- 分析未完成时也要在资源列表显示；
- 持久化 uploaded / processing / completed / failed 状态；
- 保存公开视频的原始 URL、作者、许可。

建议文件：

```text
data/library.json
```

例如：

```json
{
  "videos": [
    {
      "video_id": "video_001",
      "filename": "video_001.mp4",
      "title": "一次函数",
      "source": "curated",
      "status": "completed",
      "searchable": true,
      "subject": "数学"
    }
  ]
}
```

### 7.3 推荐结论

**MVP 阶段不需要视频资源索引。**

先做：

```text
共享 data/videos
+ 扫描 data/analyses
+ 帧 sidecar
+ 视频/帧访问
```

如果产品确认需要来源标签或检索开关，再加入 `data/library.json`。  
这比一开始引入数据库更符合 5–10 个视频的规模。

---

## 8. 建议开发顺序与涉及文件

### 第一阶段：统一目录和预置视频接入

- 确认所有视频都进入 `settings.videos_dir`；
- 预置视频按 `{video_id}{ext}` 命名；
- 通过现有 `analyze` 接口分析；
- 不需要新增业务代码。

涉及：

- `backend/app/api/videos.py`
- `backend/app/core/video_analysis_service.py`
- `backend/app/core/storage.py`

### 第二阶段：帧 sidecar

新增：

- `backend/app/core/frame_index.py`

修改：

- `backend/app/core/video_analysis_service.py`（保存成功后写索引）
- 或 `backend/app/main.py` 的 worker 包装层

要求：

- 保存精确 timestamp；
- 与 `FrameExtractor` 文件名对应；
- 分析失败不写可检索索引入口。

### 第三阶段：帧图片接口

新增：

- `backend/app/api/frames.py`

修改：

- `backend/app/main.py` 挂载 router
- `backend/app/api/schemas.py` 增加帧响应/元数据模型

### 第四阶段：视频流接口

新增：

- `backend/app/api/streaming.py`

修改：

- `backend/app/main.py`
- `backend/app/api/errors.py`（如需要视频流错误码）

### 第五阶段：全局知识点检索

新增：

- `backend/app/api/library.py`
- `backend/app/core/library.py`（可选，封装扫描 analyses）

修改：

- `backend/app/main.py`
- `backend/app/api/schemas.py`

### 第六阶段：可选资源索引

仅当需要 `curated/teacher_upload`、`searchable`、持久状态时：

- 新增 `data/library.json`
- 新增 `backend/app/core/library_index.py`
- 新增/修改 API 响应字段

### 第七阶段：前端联调

- 全局搜索页；
- 结果卡片显示关键帧；
- 点击结果跳转视频；
- `video.currentTime = start_sec`；
- 处理无视频/无帧/无分析。

---

## 9. 现有实现中可能影响统一视频库的风险

### 9.1 来源无法区分

`AnalysisDocument.source` 不是 `curated/teacher_upload`：

```text
source.duration_sec
source.language
source.segment_count
source.transcript_hash
```

它不记录视频来源。  
如果前端需要“公开库/教师上传”筛选，必须增加轻量元数据。

### 9.2 检索范围没有显式开关

当前只要 JSON 存在，就可能被扫描。  
没有 `searchable` 字段，因此无法阻止某个视频进入公共检索。

### 9.3 覆盖失败后旧 JSON 可能仍被全局搜索

当前覆盖失败会保留最后一次成功 JSON。  
如果全局检索直接扫描 `analyses/*.json`，会检索到旧的成功结果；这与当前单视频 result 的 `is_last_successful_result=true` 语义一致，但需要在全库搜索中明确说明“返回的是最后一次成功分析”。

### 9.4 任务状态不持久化

`TaskRegistry` 是内存状态。  
重启后：

- completed 可从 JSON 恢复；
- pending/processing/failed 丢失；
- 不能在索引中可靠展示持久任务状态。

因此当前不适合把内存状态当作视频资源状态。

### 9.5 关键帧精确时间戳丢失

`last_frames` 只在内存。  
磁盘上只有：

```text
{int(timestamp)}.jpg
```

无法从文件名恢复 0.1 秒精度。  
需要 sidecar 才能精确返回最近帧。

### 9.6 没有视频/帧访问接口

当前 `data/videos` 和 `data/frames` 都只是磁盘目录。  
前端无法播放、无法展示关键帧。

### 9.7 多扩展名冲突

同一 `video_id` 有多个支持扩展名时：

```text
409 VIDEO_AMBIGUOUS
```

上传流程一般不会产生，但预置视频手工放入时可能发生。

### 9.8 单 worker 和单进程

所有分析任务串行执行，且任务状态只在单进程有效。  
视频库规模扩大后，需要重新评估并发和状态持久化，但当前 5–10 个视频不需要 Redis/Celery。

### 9.9 当前数据量不足

目前只有：

```text
data/videos/video_001.mp4
```

没有分析 JSON、关键帧、转录。  
在补齐 5–10 个视频并完成分析前，无法验证真实检索质量、帧定位和播放体验。

---

## 10. 最终建议

### 可以立即基于现有代码做的

1. 继续把预置视频放入 `data/videos/{video_id}{ext}`；
2. 用现有 `POST /api/v1/videos/{video_id}/analyze` 分析；
3. 保持所有分析结果进入 `data/analyses/{video_id}.json`；
4. 不在物理目录上区分 curated 和 teacher_upload。

### 必须先补的能力

1. 全局知识点检索；
2. 关键帧 sidecar 索引；
3. 关键帧图片接口；
4. 原视频流接口。

### 暂不需要

- 数据库；
- Redis；
- Celery；
- 向量数据库；
- 复杂 RAG；
- 复杂版本管理系统。

### 是否需要视频资源索引

**MVP 不需要。**

只有当需要来源标签、检索开关或持久任务状态时，才增加轻量 `data/library.json`。
