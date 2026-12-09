# 猴知了真实 DeepSeek API 端到端演示报告

执行时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`

> 本报告记录一次真实 DeepSeek API 调用及其产物验证。  
> 未打印、未记录、未展示 API Key；未修改 `.env`；未运行 Whisper；未重新提取音频；未重新下载模型；未执行 Git add/commit/push。

---

## 1. 真实 API 调用

| 项目 | 结果 |
|---|---|
| 模型 | `deepseek-flash` |
| 调用方式 | 项目现有 `AIAnalysisService` + `Settings` |
| 真实 API 调用次数 | 1 次 `analyze()` 调用 |
| `generation.attempts` | 1 |
| `finish_reason` | `stop` |
| 延迟 | 13,742 ms |
| prompt tokens | 7,852 |
| completion tokens | 3,184 |
| total tokens | 11,036 |
| warnings | 0 |

转录输入：

```text
data/transcripts/video_001_manual_transcript.json
segments=185
duration_sec=560.76（显式映射 duration）
last_end=560.76（安全裁剪，原文件未修改）
```

输出 JSON：

```text
data/outputs/real_api_demo/video_001_real_api.json
```

该 JSON 的 `generation` 字段记录了本次真实模型调用信息，未用 Mock 数据替换。

---

## 2. 真实生成内容

| 内容 | 数量/结果 |
|---|---:|
| 标题 | 二次函数的概念与建模 |
| 学科/年级 | 初中数学 / 九年级 |
| 学习目标 | 3 条 |
| 知识点 | 5 个 |
| 教学流程阶段 | 5 个 |
| 小测题目 | 6 道 |
| 知识点 quote 校验 | 全部通过 |

知识点：

1. 二次函数的一般形式
2. 二次项、一次项与常数项
3. 判断二次函数的三个条件
4. 二次函数的特殊形式
5. 构建二次函数模型与自变量取值范围

题型：

- 单选 3 道
- 多选 1 道
- 判断 1 道
- 简答 1 道

教学阶段：

1. 导入与概念引入
2. 项与系数的辨析
3. 判断二次函数的三个条件
4. 构建二次函数模型
5. 课堂小结

每个阶段均包含真实生成的 `focus` 和 `transition`。

---

## 3. Word / PPT 产物

目录：

```text
E:\monkey-know\data\outputs\real_api_demo\
```

| 文件 | 大小 |
|---|---:|
| `video_001_real_api.docx` | 40,578 bytes |
| `video_001_real_api.pptx` | 93,838 bytes |
| `video_001_real_api.json` | 19,534 bytes |

### Word 验证

- `python-docx` 重新打开成功；
- 109 个段落；
- 2 个表格（教学流程、易错点）；
- 3,178 个正文字符；
- 已确认包含：
  - 标题
  - 学习目标
  - 知识点
  - 教学流程
  - 讲解重点
  - 教学衔接
  - 练习题
  - 答案
  - 解析
  - 课程总结
- 未发现操作系统课程内容。

### PPT 验证

- `python-pptx` 重新打开成功；
- 21 页；
- 3,266 个页面文本字符；
- 4,247 个备注字符；
- 无空白页；
- 未检测到明显形状越界（仅坐标检查，不等于人工视觉检查）；
- 题目页面不包含 `答案：` 或 `解析：` 标签；
- 6 道题的答案和解析全部存在于对应页面的 speaker notes；
- `focus` / `transition` 进入匹配页面的 speaker notes。

题目页检查结果：

```text
q1..q6: page_has_answer_label=False, page_has_explanation_label=False
q1..q6: notes_has_answer=True, notes_has_explanation=True
```

> 题目页会正常显示选项 key（A/B/C/D），这是选项本身，不是答案泄露。  
> 答案/解析只通过备注提供。

### 内容检查

- 公式以 `y=ax²+bx+c`、`y=3x²-2x+1`、`(10-x)(6-x)` 等形式出现；
- 未发现操作系统关键词；
- Word/PPT 均基于同一个 `video_001_real_api.json` `AnalysisDocument`；
- 未修改真实 AI 生成内容以美化结果。

---

## 4. 关键词定位与关键帧

### 真实帧提取

原 `data/frames/video_001/` 不存在。  
本轮只运行了 `FrameExtractor` 对已有视频抽帧：

- 未重新提取音频；
- 未运行 Whisper；
- 未伪造帧；
- 未使用测试图片。

结果：

```text
data/frames/video_001/
manifest.json: 1,934 bytes
frames: 12 张真实视频帧
```

### API 验证

使用真实 `AnalysisDocument`、真实 transcript、真实帧，并通过 FastAPI 路由（TestClient）验证。

说明：验证时使用演示专用 `Settings`，将 `analyses_dir` / `transcripts_dir` 指向：

```text
data/outputs/real_api_demo/analyses
data/outputs/real_api_demo/transcripts
```

视频和帧仍使用真实：

```text
data/videos/video_001.mp4
data/frames/video_001
```

路由实现与生产默认应用相同；演示 JSON 没有覆盖 `data/analyses` 或手工转录文件。

```text
GET /api/v1/knowledge-points?q=二次函数
→ 200
→ total=5
→ video_id=video_001
```

5 个知识点均返回：

- 真实 `video_id`；
- `knowledge_point_id`；
- `evidence_quote`；
- `segment_ids`；
- `frames`；
- `match_strategy`。

实际匹配策略：

```text
所有 5 个知识点均为 nearest
```

原因：当前真实关键帧时间点为 0、30、217、240、264、...、510 秒；知识点时间段内没有帧，因此按规则返回最近帧，没有伪造范围内帧。

### segments 回查

对每个知识点的 `segment_ids` 调用：

```text
GET /api/v1/videos/video_001/segments?ids=...
```

全部返回 200，并返回对应原文片段。

### 关键帧图片

对返回的 `image_url` 逐个调用：

```text
GET /api/v1/videos/video_001/frames/{frame_id}
```

结果：

- 全部返回 200；
- `Content-Type: image/jpeg`；
- 图片文件真实存在且可读取；
- 示例大小：41,103 / 139,039 / 147,907 bytes。

### 视频 stream

```text
GET /api/v1/videos/video_001/stream
→ 200
→ 26,186,809 bytes
→ video/mp4
→ Accept-Ranges: bytes

Range: bytes=1000-1999
→ 206
→ 1000 bytes
→ Content-Range: bytes 1000-1999/26186809
```

可直接用于 HTML5 video；前端通过设置 `video.currentTime` 跳转，无需后端额外 seek 算法。

本轮未进行真实浏览器播放验证。

---

## 5. 内容质量检查

### 优点

- 知识点覆盖了视频中的概念、项与系数、三个判断条件、特殊形式和建模；
- 教学目标、教学阶段、重点、衔接、题目、答案、解析均完整；
- 小测覆盖四种题型；
- PPT 未在题目页泄露答案/解析；
- Word/PPT 无操作系统内容；
- 无空白页；
- 公式和中文均正常显示。

### 发现的问题

1. **证据 quote 保留了 ASR 识别错误**  
   例如：
   - `A就是二次像的细數`
   - `實際的問題一定要注意X的曲子`
   
   这些是原始转录的识别问题；知识点定义由 AI 重新表述为规范数学表达，但 Word 的“视频证据”会保留 quote 原文。

2. **关键帧较稀疏**  
   12 帧分布在约 9 分钟视频中，知识点时间段内无帧，API 只能返回最近帧。  
   这不是伪造，属于当前抽帧策略的结果；如果演示需要范围内帧，可调整抽帧间隔或按知识点时间点补充真实抽帧。

3. **PPT 视觉溢出只做了坐标检查**  
   未做人工逐页视觉审查；不能声称完全无溢出。

4. **真实 API 内容仍需要教师复核**  
   虽然结构完整、公式未发现明显错误，但 AI 生成内容不应直接作为最终教学稿发布。

---

## 6. 真实 API 与 Mock 的区分

### 本次真实 API 产物

```text
data/outputs/real_api_demo/video_001_real_api.json
data/outputs/real_api_demo/video_001_real_api.docx
data/outputs/real_api_demo/video_001_real_api.pptx
```

- 由真实 `deepseek-flash` 生成；
- `generation.model=deepseek-flash`；
- 有真实 token 用量；
- 未使用 FakeChatClient。

### 之前的 Mock 产物

```text
docs/handover/artifacts/video_001.docx
docs/handover/artifacts/video_001-二次函数.pptx
```

- 由 `docs/handover/generate_math_artifacts.py` 生成；
- 使用数学专用 Mock payload；
- 不是真实 DeepSeek 输出；
- 本轮未覆盖。

---

## 7. 边界声明

本轮：

- 只进行一次真实 DeepSeek `analyze()` 调用；
- 未使用真实 API 批量生成；
- 未重新运行 Whisper；
- 未重新下载模型；
- 未重新提取音频；
- 只对已有视频运行一次关键帧提取；
- 未修改 `.env`；
- 未输出 API Key；
- 未覆盖 Mock 产物；
- 未修改前端；
- 未执行 Git add/commit/push。

---

## 8. 产物路径

```text
data/outputs/real_api_demo/video_001_real_api.json
data/outputs/real_api_demo/video_001_real_api.docx
data/outputs/real_api_demo/video_001_real_api.pptx
data/frames/video_001/manifest.json
```
