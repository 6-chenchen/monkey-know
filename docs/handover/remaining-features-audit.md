# 猴知了 MVP 剩余功能审计

> **状态更新（2026-12-09）**：本文件是补全前的审计快照。  
> 讲课思路 focus/transition、四题型小测、全局知识点检索、Transcript 持久化与 segments 回查、关键帧 manifest/API、视频 Range 播放均已实现。  
> 最新实现与测试结果见 `docs/handover/mvp-completion-report.md`，API 见 `docs/handover/api.md`。

审计日期：2026-12-09  
审计范围：`E:\monkey-know\backend` 当前源码与测试  
审计方式：只读源码检查 + 已有测试结果核对  
未调用 DeepSeek、未运行 Whisper、未修改业务源码、未修改 `.env`、未删除数据、未执行 Git 写操作。

---

## 结论摘要

| 功能 | 结论 |
|---|---|
| 讲课思路生成 | **部分实现**：有 `lecture_plan` 结构，但没有独立的“教学顺序/讲解重点/教学衔接”字段；Prompt 只泛化要求“讲课思路” |
| 课堂小测生成 | **已实现基础闭环**：Schema、Prompt、Word/PPT 导出均有；无填空题类型 |
| 视频库知识点检索 | **仅单视频检索**：无跨视频接口、无全局索引 |
| Evidence segment 回查 | **生成时可回查，落盘后不能独立回查**：没有持久化 transcript |
| 关键帧定位与播放 | **仅抽帧与内存列表**：无持久化映射、无帧接口、无播放/跳转接口 |

---

## 一、讲课思路生成

### 1.1 AnalysisDocument 中的相关字段

`backend/app/core/schemas.py:495–501`

```python
class AnalysisDocument(SchemaBase):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    video_id: str
    source: SourceInfo
    generation: GenerationInfo
    warnings: list[ValidationWarning]
    content: AnalysisContent
```

`AnalysisContent` 继承 `AIAnalysisPayload`：`schemas.py:445–452`，其相关字段为：

- `outline`
- `knowledge_points`
- `lecture_plan`
- `ppt`
- `quiz`
- `misconceptions`

其中 **`lecture_plan` 是最接近“讲课思路”的结构**。

`backend/app/core/schemas.py:339–356`

```python
class LectureStage(SchemaBase):
    id: EntityId
    name: str
    duration_min: int
    teacher_actions: list[str]
    student_actions: list[str]
    key_questions: list[str]
    knowledge_point_ids: list[EntityId]

class LecturePlan(SchemaBase):
    total_minutes: int
    stages: list[LectureStage]
```

实际能力：

- 有阶段顺序（`stages` 列表顺序）；
- 有阶段名称、时长；
- 有教师动作、学生动作、关键提问；
- 有关联知识点；
- **没有单独的**：
  - `teaching_focus` / 讲解重点字段；
  - `transition` / 教学衔接字段；
  - `sequence_reason` / 教学顺序说明字段。

因此：

- “教学顺序”可以通过 `stages` 顺序隐式表达；
- “讲解重点”只能塞进 `teacher_actions` 或 `key_questions`；
- “教学衔接”没有结构化字段，只能写在 `teacher_actions` 或 PPT `speaker_notes` 中。

### 1.2 Prompt 是否要求生成教学顺序、重点、衔接

`backend/app/core/prompts.py:279–360`

系统提示词明确说：

```text
你的任务：阅读课堂转录，生成教案/讲义、知识点小测、PPT 大纲和讲课思路。
```

`:292`

```text
lecture_plan 和 ppt 必须提供，不能省略。
```

`:343–355` 字段说明要求：

```text
lecture_plan：total_minutes、stages（id、name、duration_min、
teacher_actions、student_actions、key_questions、knowledge_point_ids）
```

但 Prompt **没有明确要求**：

- 按什么教学顺序组织；
- 哪个知识点是讲解重点；
- 阶段之间如何衔接；
- 如何从上一个知识点过渡到下一个知识点。

Prompt 只要求 `lecture_plan` 必须存在，并要求“只依据转录内容”。  
因此模型可以生成阶段动作，但不能保证必然生成高质量的“重点/衔接”。

`build_user_prompt()`：`prompts.py:363–396`，只强调：

```text
只依据转录内容
evidence.segment_ids 必须来自转录
quote 必须逐字来自转录
只输出 JSON
```

没有额外的讲课思路要求。

### 1.3 是否能根据真实转录生成

链路是：

```text
Transcript
→ prompts.build_messages()
→ AIAnalysisService.analyze()
→ validate_ai_payload()
→ enrich_knowledge_points()
→ AnalysisContent.lecture_plan
```

源码位置：

- `backend/app/core/ai_service.py:153–220`
- `backend/app/core/ai_service.py:395–406`
- `backend/app/core/ai_analyzer.py:204–286`

因此，**只要调用真实 AI，就能基于真实转录生成 `lecture_plan`**。  
但本轮限制不调用真实 API，所以没有验证真实模型输出的教学重点和衔接质量。

Mock 集成中曾生成 `lecture_plan`，只能证明 Schema 和导出链路，不证明真实 AI 质量。

### 1.4 Word/PPT 是否导出

Word 导出：`backend/app/core/export_service.py:163–185`

```python
def _add_lecture_plan(...):
    plan = document.content.lecture_plan
    self._add_section_heading(word, "教学流程")
    word.add_paragraph(f"总时长：{plan.total_minutes} 分钟")
    table = word.add_table(rows=1, cols=5)
    headers = ["阶段", "时长", "教师动作", "学生动作", "关键提问"]
    ...
```

Word 中会导出：

- 阶段；
- 时长；
- 教师动作；
- 学生动作；
- 关键提问。

调用位置：`export_service.py:155`。

PPT 中：

`backend/app/core/ppt_builder.py:1206–1231`

```python
def _notes_for_slide(...):
    ...
    for stage in self.content.lecture_plan.stages:
        if any(point.id in stage.knowledge_point_ids for point in kps):
            stage_parts = [f"教学阶段：{stage.name}（{stage.duration_min} 分钟）"]
            stage_parts.append("教师：" + "；".join(stage.teacher_actions))
            stage_parts.append("学生：" + "；".join(stage.student_actions))
            stage_parts.append("提问：" + "；".join(stage.key_questions))
            parts.append(...)
```

注意：

- PPT 的讲课思路主要写入 **speaker notes（备注）**；
- 不是主幻灯片正文；
- 只有与当前页知识点匹配的 stage 才会进入该页备注。

### 1.5 讲课思路结论

| 能力 | 状态 |
|---|---|
| 讲义/教案阶段结构 | 已实现 |
| 阶段顺序、教师动作、学生动作、关键提问 | 已实现 |
| 讲解重点独立字段 | 未实现 |
| 教学衔接独立字段 | 未实现 |
| Prompt 明确要求顺序/重点/衔接 | 未实现 |
| 基于真实转录生成 | 源码链路支持，真实 AI 未验证 |
| Word 导出 | 已实现并测试 |
| PPT 导出 | 备注级别实现，主页面不直接呈现 |

---

## 二、课堂小测生成

### 2.1 题目 Schema

`backend/app/core/schemas.py:73`

```python
QuizType = Literal[
    "single_choice",
    "multiple_choice",
    "true_false",
    "short_answer",
]
```

`schemas.py:291–336`

```python
class QuizItem(SchemaBase):
    id: EntityId
    knowledge_point_id: EntityId
    type: QuizType
    stem: str
    options: list[QuizOption]
    answer: str
    explanation: str
    difficulty: int
```

字段完整度：

| 字段 | 是否存在 |
|---|---|
| 题干 `stem` | 是 |
| 题型 `type` | 是 |
| 选项 `options` | 是 |
| 答案 `answer` | 是 |
| 解析 `explanation` | 是 |
| 难度 `difficulty` | 是 |
| 关联知识点 | 是 |

### 2.2 支持的题型

已支持：

- `single_choice` 单选题；
- `multiple_choice` 多选题；
- `true_false` 判断题；
- `short_answer` 简答题。

**没有专门的 `fill_blank` / 填空题类型。**

如果要用现有结构表达填空题，只能用：

```text
short_answer
```

或把空格写进 `stem`，但项目没有填空题专用的答案拆分/判分规则。

### 2.3 Prompt 是否生成题目

系统提示词 `prompts.py:319–325`

```text
【题型规则】
1. single_choice：至少两个选项，answer 是单个选项 key。
2. multiple_choice：至少两个选项，answer 至少两个 key。
3. true_false：answer 只能是“正确”或“错误”。
4. short_answer：answer 为非空文本。
5. 所有题目必须引用已定义的知识点。
```

字段说明：`prompts.py:349–350`

```text
quiz[]：id、knowledge_point_id、type、stem、options（key、text）、
answer、explanation（可选）、difficulty（1-5）
```

Prompt 示例也包含 `quiz`：`prompts.py:104–131`。

### 2.4 题目清理与校验

`backend/app/core/ai_analyzer.py:315–317`

```python
data["quiz"] = [
    item for item in data["quiz"] if item["knowledge_point_id"] in valid_ids
]
```

如果题目的知识点被判定无效，题目会被删除。  
Schema 还会校验：

- 单选答案必须在选项 key 中；
- 多选至少两个答案；
- 判断题答案只能是正确/错误；
- 简答题答案非空；
- 选择题至少两个选项。

位置：`schemas.py:309–336`。

### 2.5 Word 导出

`backend/app/core/export_service.py:187–205`

```python
def _add_quiz(...):
    quizzes = document.content.quiz
    ...
    self._add_section_heading(word, "练习题")
    for index, quiz in enumerate(quizzes, start=1):
        ...
        word.add_paragraph(quiz.stem)
        for option in quiz.options:
            ...
        self._add_labeled_paragraph(word, "答案", quiz.answer)
        if quiz.explanation.strip():
            self._add_labeled_paragraph(word, "解析", quiz.explanation)
```

Word 会导出：

- 第几题；
- 题型；
- 难度；
- 题干；
- 选项；
- 答案；
- 解析。

已有测试：`backend/tests/test_export_service.py:82–87`。

### 2.6 PPT 导出

`backend/app/core/ppt_builder.py:768–859`

- 每道题生成练习页；
- 题干、选项在页面上；
- 答案和解析放入 speaker notes，不直接显示在题目页；
- 已有测试：`backend/tests/test_ppt_builder.py:149–168`。

### 2.7 小测结论

| 能力 | 状态 |
|---|---|
| 题目 Schema | 已实现 |
| 单选 | 已实现 |
| 多选 | 已实现 |
| 判断 | 已实现 |
| 简答 | 已实现 |
| 填空 | 未实现专用类型 |
| 答案/解析 | 已实现 |
| Prompt 生成题目 | 已实现 |
| Word 导出 | 已实现并测试 |
| PPT 导出 | 已实现并测试 |
| 真实 AI 题目质量 | 未验证（本轮不调用 API） |

### 2.8 最小 MVP 方案（不开发）

如果需要填空题型，最小方案：

1. 在 `QuizType` 增加 `fill_blank`；
2. `QuizItem.answer` 继续使用字符串；
3. 增加 `blanks` 或 `answers: list[str]` 字段；
4. Schema 校验空格数与答案数一致；
5. Prompt 增加填空题规则；
6. Word/PPT 复用现有题目渲染，仅调整答案展示。

如果暂时不需要自动判分，可以先用 `short_answer` 承载填空题，只做展示。

---

## 三、视频库知识点检索

### 3.1 当前接口范围

唯一知识点查询接口：

```text
GET /api/v1/videos/{video_id}/knowledge-points?q=...&limit=...&offset=...
```

源码：`backend/app/api/videos.py:307–354`

```python
@router.get("/videos/{video_id}/knowledge-points")
def search_knowledge_points(
    video_id: str,
    q: str,
    ...
):
    document = _load_document(video_id, registry, storage)
    for point in document.content.knowledge_points:
        ...
```

检索字段：

- `point.name`
- `point.aliases`
- `point.tags`
- `point.definition`
- `point.explanation`

匹配方式：`normalize_for_match` 后的双向包含判断。

返回字段：`backend/app/api/schemas.py:53–61`

```python
class KnowledgePointSearchItem(BaseModel):
    id: str
    name: str
    definition: str
    explanation: str
    start_sec: float
    end_sec: float
    tags: list[str]
    aliases: list[str]
```

### 3.2 是否支持跨多个视频

**不支持。**

原因：

1. URL 必须包含单个 `video_id`；
2. 代码只加载一个 `document`；
3. 没有全局 `search` 路由；
4. 没有遍历 `analyses_dir` 的逻辑。

`AnalysisStorage` 只有：

```text
save(video_id)
load(video_id)
exists(video_id)
```

源码：`backend/app/core/storage.py:74–154`。

没有：

- `list_video_ids()`
- `search_all()`
- 全局索引文件/数据库。

### 3.3 是否有持久化知识点索引

**没有独立索引。**

持久化内容只有每个视频一份：

```text
data/analyses/{video_id}.json
```

即完整 `AnalysisDocument` JSON。  
检索时临时加载该 JSON，在内存中过滤。没有倒排索引、数据库表或统一知识点目录。

### 3.4 是否能根据 evidence.segment_ids 找到转录片段

字段本身存在。

`backend/app/core/schemas.py:192–211`

```python
class Evidence(SchemaBase):
    quote: str
    segment_ids: list[StrictInt]
```

`KnowledgePoint` 保留 `evidence.segment_ids`：`schemas.py:214–246`。

但落盘后的 `AnalysisDocument` **不保存 Transcript 本身**：

`schemas.py:460–464`

```python
class SourceInfo(SchemaBase):
    duration_sec: float
    language: str | None
    segment_count: int
    transcript_hash: str
```

只有：

- 片段数量；
- transcript hash；
- 语言；
- 时长。

没有：

- `segments` 数组；
- `transcript_path`；
- 片段 id → 文本/时间的持久化映射。

因此：

- 生成阶段可以回查：`ai_analyzer.py:204–260` 使用内存中的 `Transcript`；
- 落盘后仅凭 `AnalysisDocument` 不能解析 `segment_ids`；
- 除非外部仍保留 `data/transcripts/*.json`，并自行按 `video_id` 加载。

当前没有 API 提供“根据 video_id + segment_ids 返回原文片段”。

### 3.5 检索响应是否包含 evidence

**不包含。**

`KnowledgePointSearchItem` 没有：

- `evidence.quote`
- `evidence.segment_ids`

只能通过：

```text
GET /api/v1/videos/{video_id}/result
```

读取完整 `AnalysisDocument`，再从中取 evidence。

### 3.6 视频 ID、时间戳、帧文件之间是否有持久化映射

**没有。**

- 视频文件由 `data/videos` 管理；
- 关键帧由 `FrameExtractor` 写入 `data/frames/{video_id}/...`；
- `AnalysisDocument` 只保存知识点的时间范围；
- 没有保存 frame 列表、frame 时间戳、frame 路径；
- 没有保存“知识点 → frame”的映射。

### 3.7 检索结论

| 能力 | 状态 |
|---|---|
| 单视频知识点搜索 | 已实现并测试 |
| 跨视频搜索 | 未实现 |
| 全局索引 | 未实现 |
| 知识点时间范围返回 | 已实现 |
| evidence.quote/segment_ids 随搜索返回 | 未实现 |
| 根据 segment_ids 回查原文 | 生成时有，落盘后无独立接口 |
| 视频 ID/时间戳/帧文件映射 | 未实现 |

---

## 四、关键帧定位与播放

### 4.1 关键帧提取策略

`backend/app/core/frame_extractor.py:27–68`

默认参数：

```text
interval = 30.0 秒
scene_threshold = 0.25
hash_threshold = 8
width = 1280
quality = 2
max_frames = 200
detect_scene = True
hash_height_ratio = 0.75
```

策略：

1. 从 `0.0` 开始；
2. 如果启用场景检测，用 ffmpeg `select='gt(scene,0.25)'` 提取切镜时间；
3. 同时按 30 秒兜底网格取点；
4. 合并距离小于 1 秒的时间点；
5. 限制到视频时长内；
6. 逐帧抓取；
7. 用画面顶部 75% 区域计算 dHash；
8. 与已保留画面汉明距离小于 8 的帧丢弃；
9. 每个视频最多 200 帧。

源码：`frame_extractor.py:112–150`、`:153–196`、`:199–231`。

### 4.2 是否保存到磁盘

**是。**

输出目录：

```text
data/frames/{video_id}/{int(timestamp)}.jpg
```

`frame_extractor.py:104–148`

返回结构：

```python
[
    {"timestamp": 20.0, "path": "frames/video_001/20.jpg"},
    ...
]
```

路径相对 `path_root`，默认 `PROJECT_ROOT` 或 `data_dir`。

### 4.3 是否能通过知识点证据定位到关键帧

**目前不能可靠定位。**

原因：

- `KnowledgePoint` 有 `start_sec` / `end_sec`；
- 关键帧有 `timestamp`；
- 理论上可以找最近帧；
- 但 `AnalysisDocument` 不保存 frames 列表；
- `VideoAnalysisService.last_frames` 只在当前进程内存中；
- 进程结束/重启后，frame 列表丢失；
- 没有持久化 `knowledge_point -> frame` 映射。

`video_analysis_service.py:145–147`：

```python
self.last_frames = self.frame_extractor.extract(
    path, video_id, info.duration
)
```

`video_analysis_service.py:169–175` 只保存 `AnalysisDocument`：

```python
storage_path = self.storage.save(document, overwrite=overwrite)
```

`last_frames` 没有进入 `AnalysisDocument`，也没有写入单独 manifest。

### 4.4 是否存在视频播放或时间戳跳转接口

**没有。**

当前 API 路由只有：

```text
POST /api/v1/videos
POST /api/v1/videos/{video_id}/analyze
GET  /api/v1/videos/{video_id}/status
GET  /api/v1/videos/{video_id}/result
GET  /api/v1/videos/{video_id}/knowledge-points
GET  /api/v1/videos/{video_id}/exports/word
GET  /api/v1/videos/{video_id}/exports/ppt
```

源码：`backend/app/api/videos.py` 路由定义。

没有：

- 视频流/分片播放；
- `Range` 请求处理；
- `seek` / `jump` 时间戳接口；
- 视频文件下载接口；
- 前端播放器配置接口。

### 4.5 前端是否能获取关键帧图片

**不能通过现有 API。**

- 关键帧保存在 `data/frames`；
- `main.py` 没有 `StaticFiles` 挂载；
- API 没有 `/frames/...` 路由；
- 因此前端无法通过现有后端 URL 直接取图。

只能由后端代码内部读取文件，或者由部署层额外暴露静态目录，但当前仓库没有这个配置。

### 4.6 关键帧结论

| 能力 | 状态 |
|---|---|
| 关键帧提取 | 已实现 |
| 关键帧落盘 | 已实现 |
| 关键帧去重/限数 | 已实现 |
| 关键帧持久化 manifest | 未实现 |
| 知识点 → 关键帧映射 | 未实现 |
| 帧图片 API | 未实现 |
| 视频播放接口 | 未实现 |
| 时间戳跳转接口 | 未实现 |
| `last_frames` 持久化 | 未实现（仅内存） |

---

## 五、已有测试覆盖

### 5.1 已实现且已有测试

| 功能 | 测试 |
|---|---|
| `lecture_plan` 清理与引用完整性 | `backend/tests/test_ai_analyzer.py:406–427` |
| Word “教学流程”导出 | `backend/tests/test_export_service.py:82` |
| Word 练习题、答案、解析 | `backend/tests/test_export_service.py:84–87` |
| PPT 练习题页面、答案在备注 | `backend/tests/test_ppt_builder.py:149–168` |
| 单视频知识点检索、分页、空查询 | `backend/tests/test_api_videos.py:430–457` |
| 关键帧输出路径与安全校验 | `backend/tests/test_frame_extractor.py:53–150` |
| AnalysisDocument/Schema 校验 | `backend/tests/test_schemas.py` |
| AI 输出清理/引用 | `backend/tests/test_ai_analyzer.py` |

当前完整测试结果（本轮之前执行）：

```text
385 passed, 2 skipped
```

两个 skip 均为 Windows 符号链接权限问题，不是业务失败。

### 5.2 已实现但未完整验证

- 真实 AI 生成的讲课思路质量；
- 真实 AI 生成的题目质量、难度和答案准确性；
- PPT 中 `lecture_plan` 备注的实际可读性；
- 真实视频的关键帧提取效果（测试主要使用 fake ffmpeg/受控路径）；
- 真实视频分析后 frame 列表与知识点的对应效果。

### 5.3 尚未实现

- 跨视频知识点搜索；
- 全局知识点索引；
- 搜索响应返回 evidence quote/segment_ids；
- transcript 持久化与 segment 回查 API；
- 帧 manifest 持久化；
- 知识点到关键帧映射；
- 帧图片 API；
- 视频播放/时间戳跳转；
- 填空题专用类型；
- 讲课重点/教学衔接结构化字段。

---

## 六、最小开发方案

### 6.1 讲课思路

最小方案不新增复杂字段：

1. 在 `LectureStage` 增加两个可选字段：
   - `focus: str = ""`（讲解重点）
   - `transition: str = ""`（与下一阶段的衔接）
2. Prompt 明确要求每个 stage 填写 `focus` 和 `transition`；
3. Word `_add_lecture_plan` 增加两列；
4. PPT `_notes_for_slide` 增加这两项；
5. 旧 analysis JSON 兼容：新字段可选，默认空。

如果不想改 Schema，也可以要求模型把重点和衔接写入 `teacher_actions`，但结构不可靠，不建议作为长期方案。

### 6.2 小测

现有题型已足够 MVP。  
如果必须支持填空题：

1. `QuizType` 增加 `fill_blank`；
2. `QuizItem` 增加 `blanks: list[str]` 或复用 `answer`；
3. Prompt 增加填空规则；
4. Schema 校验空格数/答案数；
5. Word/PPT 复用现有题目渲染。

### 6.3 跨视频知识点检索

最小方案：

1. 新增全局接口：

   ```text
   GET /api/v1/knowledge-points?q=...&limit=...&offset=...
   ```

2. 遍历 `settings.analyses_dir` 下所有 `*.json`；
3. 对每个 `AnalysisDocument` 复用当前单视频匹配逻辑；
4. 返回结果增加 `video_id`；
5. 先不建索引，直接扫描文件，适合 MVP 数据量；
6. 数据量增长后再增加 SQLite/倒排索引。

### 6.4 Evidence 回查

最小方案：

1. 生成分析时，将规范化 Transcript 保存为：

   ```text
   data/transcripts/{video_id}.json
   ```

   或把 `transcript_path` 写入 `SourceInfo`。

2. 新增：

   ```text
   GET /api/v1/videos/{video_id}/segments?ids=...
   ```

3. 用 `segment_ids` 返回原文、start、end；
4. 搜索结果可增加 `segment_ids`，但不要返回全部 transcript。

### 6.5 关键帧与播放

最小方案：

1. 生成完 frames 后，将 frame 列表写入：

   ```text
   data/frames/{video_id}/manifest.json
   ```

2. 或写入 `AnalysisDocument` 的新 sidecar 字段；
3. 增加：

   ```text
   GET /api/v1/videos/{video_id}/frames
   GET /api/v1/videos/{video_id}/frames/{filename}
   ```

4. 提供按知识点 `start_sec` 查最近帧的辅助函数；
5. 视频播放/跳转可以先由前端使用 HTML5 video + `currentTime`，后端只提供视频文件或流接口；
6. 若需要后端 seek，增加 Range 支持的视频流接口。

---

## 七、前端需要配合的工作

### 讲课思路

- 在分析结果页展示 `lecture_plan.stages`；
- 按顺序显示阶段、时长、教师动作、学生动作、关键提问；
- 如果新增重点/衔接字段，增加对应列或卡片；
- PPT 中讲课思路主要在备注中，前端如需展示应读取备注或后端返回结构化 plan。

### 小测

- 题目页显示题干、选项、题型、难度；
- 答案和解析默认折叠，避免直接泄露；
- 支持单选、多选、判断、简答；
- 如果增加填空题，增加空格渲染和答案校验。

### 视频库检索

- 从“单视频搜索”改为“全局搜索”；
- 结果项显示 `video_id`；
- 点击结果跳转到对应视频的知识点时间；
- 搜索结果需要 video_id + start_sec/end_sec。

### 关键帧/播放

- 需要后端先提供 frames API；
- 前端用知识点时间找最近帧；
- 点击帧跳转到视频对应时间；
- 使用 HTML5 video 的 `currentTime`，或由后端提供流接口；
- 当前仓库无前端源码，无法验证实际交互。

---

## 八、审计边界声明

本轮：

- 未调用真实 DeepSeek API；
- 未重新运行 Whisper；
- 未重新下载模型；
- 未使用 FFmpeg 处理视频；
- 未修改正式业务源码；
- 未修改 `.env`；
- 未删除数据；
- 未执行 Git add/commit/push。

所有“已测试”结论来自现有测试源码和此前已执行的完整测试结果；所有“未验证”均已明确标注。
