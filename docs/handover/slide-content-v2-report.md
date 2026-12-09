# PPT 内容重建第二阶段报告

完成时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`

> 本轮只构建可追溯的内容规划，不调用 DeepSeek、不运行 Whisper、不重新检测视频、不生成 Word/PPT。

---

## 1. 数据源实际检查

| 数据 | 实际路径 | 状态 |
|---|---|---|
| Transcript（默认） | `data/transcripts/video_001.json` | **不存在** |
| Transcript（实际使用） | `data/transcripts/video_001_manual_transcript.json` | 存在，185 段 |
| AnalysisDocument（默认） | `data/analyses/video_001.json` | **不存在** |
| AnalysisDocument（实际使用） | `data/outputs/real_api_demo/analyses/video_001.json` | 存在，真实 API 结果 |
| V2 截图 manifest | `data/slides_v2/video_001/manifest.json` | 存在，10 页 |
| V2 截图 | `data/slides_v2/video_001/page_0001..0010.jpg` | 存在 |
| 关键帧 manifest | `data/frames/video_001/manifest.json` | 存在，12 帧 |

缺失的默认路径已在 JSON 的 `warnings` 和报告开头明确记录，没有伪造补齐。

---

## 2. 新增数据结构与服务

新增：

```text
backend/app/core/slide_content_schemas.py
backend/app/core/slide_content_service.py
backend/tests/test_slide_content_service.py
```

### SlideContentDocument

主要字段：

```text
schema_version
video_id
title
subject
grade_level
source:
  transcript_path
  analysis_path
  slides_manifest_path
  frames_manifest_path
  transcript_hash
pages[12..18]
warnings
```

### SlideContentPage

```text
slide_id
page_index
title
page_type
key_points
body_content
formulas
examples
teaching_notes
source_slide_ids
evidence_segment_ids
source_frame_ids
start_sec
end_sec
confidence
review_required
review_reasons
```

公式和例题分别使用 `FormulaEvidence` / `ExampleEvidence`，各自带：

```text
segment_ids
source_slide_ids
verified
review_required
missing_reason
```

---

## 3. 实际生成结果

```text
data/outputs/slide_content_v2/video_001/
├── slide_content.json
└── slide_content_report.md
```

实际页数：**14 页**，在 12–18 页范围内。

| 页 | 标题 | 类型 | 原截图 | 时间 |
|---:|---|---|---|---:|
| s001 | 二次函数的概念与建模 | title | p0001 | 0–28.334 |
| s002 | 学习目标 | objectives | p0002 | 28.667–29.334 |
| s003 | 二次函数的一般形式 | concept | p0003 | 29.667–75.2 |
| s004 | 二次项、一次项与常数项 | definition | p0003 | 75.2–218 |
| s005 | 判断二次函数的三个条件 | conditions | p0004 | 218.333–235.11 |
| s006 | 概念深化：二次函数的特殊形式 | concept_deepening | p0004 | 235.11–264.667 |
| s007 | 示例：认识二次函数的项与系数 | example | p0005 | 265–299.334 |
| s008 | 典例1：判断二次函数 | exercise_question | p0006 | 299.667–350 |
| s009 | 典例1：分析与结论 | exercise_solution | p0006 | 350–400.667 |
| s010 | 根据实际问题构建二次函数模型 | model | p0007 | 401–424.334 |
| s011 | 典例2：长方形面积问题 | example_question | p0008 | 424.667–455 |
| s012 | 典例2：解题过程 | example_solution | p0008 | 455–480 |
| s013 | 典例2：结论与自变量范围 | example_conclusion | p0008 | 480–506.334 |
| s014 | 课堂小结 | summary | p0009 | 506.667–557.334 |

三个 V2 补回页面均已进入内容规划：

```text
p0002 → s002 学习目标
p0004 → s005/s006 概念深化
p0006 → s008/s009 典例1
```

---

## 4. 公式与例题证据

### 公式

- `y=ax²+bx+c（a≠0）`：segments 23,29,31,32,34 / p0003
- `y=3x²-2x+1`：segment 95 / p0003/p0005
- `a≠0`：segments 31,80,81 / p0004
- `y=ax²`、`y=ax²+c`、`y=ax²+bx`：segments 86–94 / p0004
- `(2x-3)(3x-2)=6x²-15x+6`：segments 121–123 / p0006
- `y=(10-x)(6-x)`：segments 145,148,150,152,154,155 / p0008
- `0<x<6`：segments 160,161,163,165,166 / p0008

每个公式均在 JSON 中有 `segment_ids` 和 `source_slide_ids`。

### 例题

- 典例2（长方形面积）证据完整：
  - 题面：segments 142–144；
  - 关系式：145–155；
  - 自变量范围：156–166。
- 典例1（判断二次函数）：
  - 题面完整文字在转录中不完整；
  - 已关联 p0006 截图和 segments 109–136；
  - `review_required=true`，`missing_reason` 明确记录。

没有凭空添加视频中没有的复杂例题。

---

## 5. 需要人工复核的内容

| 页 | 原因 |
|---|---|
| s002 学习目标 | V2 截图仅持续约 0.67s，需确认页面完整 |
| s008 典例1题目 | 转录只包含教师口述和部分题项，完整题面需对照 p0006 |
| s009 典例1分析 | ASR 同音错误较多，结论需对照 p0006 |

所有 14 页均标记了 `source_slide_ids`、`evidence_segment_ids` 和真实时间范围；文献中的 ASR 原文没有被当作可编辑文本直接复制。

---

## 6. 现有材料是否足够

结论：

- **足够支撑 14 页教学结构草案**，覆盖标题、目标、概念、条件、概念深化、示例、典例1、建模、典例2、课堂小结；
- **不足以宣称已完成教师级最终稿**，因为：
  - 典例1题面未在转录中逐字出现；
  - ASR 存在同音错误；
  - 未对 V2 截图做 OCR；
  - 截图中的教师画面、字幕和批注未裁剪。

因此，本轮产物是可追溯的内容规划，不是最终可发布 PPT。

---

## 7. 验证与测试

验证：

- JSON 通过 `SlideContentDocument` Schema；
- 14 页顺序正确；
- 每个 `evidence_segment_id` 存在于真实 transcript；
- 每个 `source_slide_id` 存在于 V2 manifest；
- 公式和例题均有 segment/slide 证据；
- 缺失默认数据源已记录；
- 未调用 DeepSeek/Whisper，未生成 PPT。

新增测试：

```text
backend/tests/test_slide_content_service.py
```

覆盖：

- 真实源构建；
- 12–18 页；
- 三个 V2 补回页面；
- 公式/例题引用；
- 人工复核标记；
- 无效证据拒绝；
- JSON roundtrip 和报告生成。

完整测试：

```text
423 passed, 2 skipped in 8.58s
```

两个 skip 为 Windows 符号链接权限问题。

---

## 8. 本轮边界

- 未调用 DeepSeek；
- 未运行 Whisper；
- 未重新检测视频；
- 未生成 Word/PPT；
- 未修改原始视频、transcript、AnalysisDocument、V2 截图；
- 未修改前端；
- 未执行 Git 操作；
- 未删除任何数据。

---

## 9. 产物

```text
data/outputs/slide_content_v2/video_001/slide_content.json
data/outputs/slide_content_v2/video_001/slide_content_report.md
```

---

## 10. 与产品原则和第三阶段的关系

本文件产物是**内容规划**，不是最终 PPT，也不是已经完成 A/B/C 逐项分级的终稿。

第三阶段不能直接把这份 14 页 JSON 机械转成 14 页幻灯片。必须先：

1. 为每条正文、公式、例题、步骤和结论补齐 A/B/C 来源分级；
2. 为每条重要内容补齐 segment/slide/frame/time 证据；
3. 处理 s002、s008、s009 的人工复核项；
4. 决定哪些原始截图只作为局部辅助素材；
5. 选择教学版式，必要时合并或拆分页面；
6. 再使用 `python-pptx` 生成可编辑 PPT。

当前 JSON 的主要不足：

- 只有页面级 `source_slide_ids` / `evidence_segment_ids`，缺少逐项 A/B/C 标记；
- 教学笔记和总结中的 B 类整理内容尚未逐条标注；
- 典例1题面不完整；
- s002 是短页面；
- 尚未 OCR 截图。

完整规范见：

- [产品定位与教学资源生成原则](ppt-content-design-principles.md)
- [第三阶段 PPT 生成蓝图](ppt-generation-blueprint-v3.md)
