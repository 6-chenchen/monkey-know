# PPT 原课件截图第一阶段实现报告

完成时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`

> 本轮只实现第一阶段：原课件页面候选检测、截图、manifest、图片版 PPT。
> 未实现混合模式、自动分类、OCR；未调用真实 DeepSeek API；未运行 Whisper；未重新提取音频。

---

## 1. 新增和修改文件

### 新增

```text
backend/app/core/slide_schemas.py
backend/app/core/slide_storage.py
backend/app/core/slide_detector.py
backend/app/core/slide_ppt_builder.py
backend/tests/test_slide_features.py
docs/handover/slide-phase1-report.md
```

### 修改

```text
backend/app/core/config.py
backend/app/api/schemas.py
backend/app/api/videos.py
.env.example
.gitignore
docs/handover/api.md
```

未修改：

```text
backend/app/core/schemas.py 中的 AnalysisDocument 既有字段
现有 FrameExtractor 的 30 秒检测主逻辑
现有默认 AI PPT 行为
前端代码
```

---

## 2. 页面检测算法与参数

新增独立模块：

```text
backend/app/core/slide_detector.py
```

### 采样

- 使用 FFmpeg 输出低分辨率灰度原始帧；
- 默认：
  - `sample_fps = 1.0`
  - `sample_width = 160`
  - `sample_height = 90`
- 不读取完整高清视频到内存；
- 不依赖 FrameExtractor 的 30 秒采样逻辑。

### 差异检测

比较连续低分辨率帧：

```text
mean_abs_diff / 255
changed_fraction（像素差 > 25 的比例）
```

默认阈值：

```text
change_threshold = 0.05
changed_fraction_threshold = 0.12
stable_threshold = 0.03
stable_seconds = 1.0
min_page_seconds = 1.5
dedupe_threshold = 0.04
```

### 噪声过滤

- 候选切换必须在新画面上持续稳定；
- 短暂遮挡、鼠标移动、单帧异常会被拒绝；
- 过短页面候选会被合并；
- 连续相似代表帧会被去重；
- 页面类型 `kind=unknown`，`review_required=true`，不做自动 PPT/板书分类。

### 代表帧

- 页面区间内选择像素方差较高的帧作为代表帧；
- 回到原视频通过 FFmpeg 提取高清 JPG；
- 尽量保持原始比例；
- 不要求 OCR，不生成可编辑文本。

### 输出

```text
data/slides/{video_id}/page_0001.jpg
data/slides/{video_id}/page_0002.jpg
...
data/slides/{video_id}/manifest.json
```

manifest 采用临时文件 + `os.replace` 原子写入。

每页字段：

```json
{
  "page_id": "p0001",
  "page_index": 1,
  "start_sec": 0.0,
  "end_sec": 30.0,
  "timestamp": 2.0,
  "image_path": "data/slides/video_001/page_0001.jpg",
  "kind": "unknown",
  "source": "video_frame",
  "confidence": 0.85,
  "review_required": true,
  "image_hash": "..."
}
```

---

## 3. 图片版 PPT

新增：

```text
backend/app/core/slide_ppt_builder.py
```

- 每页放置一张原始视频截图；
- 按图片宽高比缩放，不拉伸；
- 页面标记：
  - `原课件截图`
  - `视频时间 MM:SS`
  - 页码
- 不生成 OCR/可编辑文本框；
- 输出文件名：

```text
data/exports/{video_id}-original-slides.pptx
```

该文件名与默认 AI PPT 文件名不同，不会覆盖 AI 总结 PPT。

---

## 4. API

新增：

```text
POST /api/v1/videos/{video_id}/slides/detect
GET  /api/v1/videos/{video_id}/slides
GET  /api/v1/videos/{video_id}/slides/{page_id}/image
GET  /api/v1/videos/{video_id}/exports/ppt?mode=original
```

兼容：

```text
GET /api/v1/videos/{video_id}/exports/ppt
GET /api/v1/videos/{video_id}/exports/ppt?mode=ai
```

不传 `mode` 时仍是原有 AI 总结 PPT 行为。

### 检测示例

```http
POST /api/v1/videos/video_001/slides/detect?overwrite=true
```

返回：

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

### 图片示例

```text
GET /api/v1/videos/video_001/slides/p0001/image
→ 200 image/jpeg
```

### 图片版 PPT

```text
GET /api/v1/videos/video_001/exports/ppt?mode=original
→ 200 application/vnd.openxmlformats-officedocument.presentationml.presentation
```

错误：

- `404 SLIDES_NOT_FOUND`
- `409 SLIDES_EXIST`
- `422 INVALID_PAGE_ID`
- `500 SLIDES_CORRUPT`
- `500 SLIDE_PPT_FAILED`

图片接口有 `page_id` 白名单校验和 `data/slides/{video_id}` 相对路径校验。

---

## 5. 测试

执行：

```powershell
cd E:\monkey-know\backend
..\.venv\Scripts\python.exe -m pytest -q
```

结果：

```text
412 passed, 2 skipped in 8.37s
```

新增 `tests/test_slide_features.py` 覆盖：

- 页面切换检测；
- 短暂遮挡过滤；
- 连续相似页合并；
- 页面时间戳/顺序；
- 高清代表帧提取（注入式）；
- manifest 保存和读取；
- 路径安全；
- 图片版 PPT 生成；
- API 页面列表/图片；
- 原课件 PPT 导出；
- 默认 AI PPT 回归测试由原有测试继续覆盖。

原有 401 项测试没有被删除或跳过以换取通过；当前总数为 412（新增 11 项）。

---

## 6. 真实视频本地验证

使用：

```text
data/videos/video_001.mp4
```

只做本地页面检测和截图，未运行 Whisper，未调用 DeepSeek，未重新提取音频。

实际结果：

```text
data/slides/video_001/manifest.json
7 个页面候选
```

页面区间：

| 页码 | 开始 | 结束 | 代表时间 |
|---:|---:|---:|---:|
| 1 | 0.0 | 30.0 | 2.0 |
| 2 | 30.0 | 218.0 | 186.0 |
| 3 | 218.0 | 403.0 | 299.0 |
| 4 | 403.0 | 425.0 | 407.0 |
| 5 | 425.0 | 510.0 | 470.0 |
| 6 | 510.0 | 558.0 | 510.0 |
| 7 | 558.0 | 560.76 | 559.0 |

`detect` API 实际返回 `200`，7 页。

图片版 PPT：

```text
data/exports/video_001-original-slides.pptx
7 页
835,216 bytes
```

用 `python-pptx` 重新打开成功；每页有 1 张图片和「原课件截图」/时间戳/页码标签。

已检查页面图片可访问：

```text
GET /api/v1/videos/video_001/slides/p0001/image
→ 200 image/jpeg
```

---

## 7. 当前不足和人工复核点

1. **页面类型未自动分类**  
   当前 `kind=unknown`，`review_required=true`；无法保证每页都是 PPT 而不是过渡画面或老师画面。

2. **过渡/空画面可能进入候选**  
   自动检测只按稳定性和视觉差异，不能理解“空白页/转场页”。  
   实际 7 页中可能包含过渡或教师遮挡画面，需要人工检查。

3. **教师、鼠标、字幕会进入截图**  
   当前不裁剪 PPT 区域，也不做 OCR/背景分离；截图保留完整视频画面。

4. **页面切换阈值依赖视频**  
   当前参数适合该视频；光照、录屏比例、动画、摄像头画面差异大的视频需要调参或人工复核。

5. **动画/渐进式出现可能被合并或拆分**  
   没有语义模型，不能区分“动画步骤”和“新页面”。

6. **未做完整视觉检查**  
   未逐页人工确认清晰度、遮挡、裁切和内容完整性。

7. **未做 OCR**  
   图片版 PPT 仍是截图，不是可编辑文本。

---

## 8. 当前阶段边界

已实现：

- 独立本地页面检测；
- 页面候选 manifest；
- 独立截图目录；
- 图片版 PPT；
- mode=original API；
- 默认 AI PPT 兼容。

未实现：

- 混合模式；
- 自动 PPT/板书分类；
- OCR 重建；
- 页面手工修正编辑 API；
- 自动选择 AI/original 模式；
- 前端页面筛选 UI。
