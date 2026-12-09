# PPT 原课件截图第二阶段修复报告

完成时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`

> 本轮只实现 v2 截图检测；未生成 Word/PPT，未调用 DeepSeek，未运行 Whisper，未修改第一版检测结果、原始视频或转录。

> 截图检测属于素材与证据基础设施，不定义最终 PPT 形态。后续产品与生成原则见 [产品定位与教学资源生成原则](ppt-content-design-principles.md)。

---

## 1. 修改和新增文件

### 新增

```text
backend/app/core/slide_detector_v2.py
backend/tests/test_slide_v2_features.py
docs/handover/slide-phase2-report.md
```

### 修改

```text
backend/app/core/config.py
backend/app/core/slide_schemas.py
backend/app/core/slide_storage.py
backend/app/api/videos.py
.env.example
.gitignore
docs/handover/api.md
```

### 未修改

```text
data/slides/video_001/
data/exports/video_001-original-slides.pptx
data/videos/video_001.mp4
data/transcripts/
data/analyses/
AnalysisDocument 业务字段
前端代码
```

---

## 2. 第二版算法变化

### 2.1 3 FPS 采样

v2 默认：

```text
sample_fps = 3.0
sample_width = 320
sample_height = 180
```

比 v1 的 1 FPS 更容易捕获 29s 短页面和 299–300s 过渡。

### 2.2 场景过渡候选 + 稳定帧重锚定

v2 使用 FFmpeg 场景切换作为过渡候选，然后在低分辨率连续采样中：

```text
过渡候选
→ 向后搜索
→ 找到连续稳定帧
→ 在稳定帧建立新页面起点
```

不会因为 299s 过渡帧本身不稳定就放弃这次切换；300s 的稳定画面会被重新锚定。

### 2.3 保留真实短页面

v2：

```text
min_page_seconds = 0.50
stable_seconds = 0.34
```

持续约 0.5–0.67 秒、且有稳定画面证据的候选会被保留；短页面：

```text
confidence 降低
review_required = true
```

仍然不会把模糊/纯过渡画面自动当有效课件页。

### 2.4 白底页面结构差异辅助

`_structural_score()` 使用：

- 页面顶部 78% 区域；
- 平均差异；
- 横向/纵向边缘差异。

用于过滤“同页教师移动/鼠标变化”，并辅助识别白底 PPT 的文字/结构变化。场景检测仍负责候选过渡。

### 2.5 代表帧选择

v2 不再对整个长区间直接选方差最高帧，而是：

- 以区间中部为优先区域；
- 同时考虑顶部页面区域方差；
- 惩罚与前后帧差异大的过渡帧；
- 避开首尾过渡。

### 2.6 非课件画面

v2 不自动删除末尾抖音结尾。它保留为：

```text
kind = unknown
review_required = true
```

不会把它伪装成有效教学课件页。

---

## 3. 真实视频验证

### 3.1 v2 manifest

```text
data/slides_v2/video_001/manifest.json
```

页面列表：

| 页 | start_sec | end_sec | timestamp | confidence | 画面 |
|---:|---:|---:|---:|---:|---|
| p0001 | 0.0 | 28.334 | 14.0 | 0.90 | 标题页 |
| p0002 | 28.667 | 29.334 | 28.667 | 0.55 | 学习目标（短页） |
| p0003 | 29.667 | 218.0 | 123.667 | 0.90 | 二次函数概念 |
| p0004 | 218.333 | 264.667 | 241.0 | 0.90 | 概念深化 |
| p0005 | 265.0 | 299.334 | 281.667 | 0.90 | 示例 二次函数 |
| p0006 | 299.667 | 400.667 | 350.333 | 0.90 | 典例1 |
| p0007 | 401.0 | 424.334 | 412.333 | 0.90 | 知识点2 构建模型 |
| p0008 | 424.667 | 506.334 | 465.667 | 0.90 | 典例2 实际问题 |
| p0009 | 506.667 | 557.334 | 531.667 | 0.90 | 课堂小结 |
| p0010 | 557.667 | 560.76 | 559.0 | 0.786 | 抖音结尾（非课件） |

### 3.2 三个已知漏检的修复

#### 29s 学习目标页

- v1：没有独立页面；
- v2：`p0002`，28.667–29.334；
- 截图确认是“学习目标”页面；
- 置信度 0.55，`review_required=true`；
- **已修复**。

#### 219–264s 概念深化页

- v1：被 p0003 长区间合并；
- v2：`p0004`，218.333–264.667；
- 截图确认是“概念深化”页面；
- **已修复**。

#### 300–403s 典例1页

- v1：被 p0003 合并；
- v2：`p0006`，299.667–400.667；
- 截图确认是“典例1”页面；
- 299s 过渡帧被拒绝后，在 300s 附近稳定画面重新锚定；
- **已修复**。

### 3.3 v2 联系表

```text
.tmp/slide_v2_diagnosis/v2-contact-sheet.jpg
```

v1 联系表：

```text
docs/handover/artifacts/slide-contact-sheet.jpg
```

---

## 4. 新旧结果对照

| 指标 | v1 | v2 |
|---|---:|---:|
| 页面总数 | 7 | 10 |
| 有效课件页 | 6 | 9 |
| 明确漏检 | 3 | 0（三个已知漏检均修复） |
| 非课件页 | 1（p0007 抖音结尾） | 1（p0010 抖音结尾，保留并标记复核） |
| 短页面 | 0 个独立短页 | 1 个（学习目标，0.667s） |
| 长区间包含多个页面 | 有（p0003） | 已拆分 |
| 检测耗时 | 约 4.2 秒 | 约 7.5 秒 |

### 代表帧

v2 代表帧：

- 标题：14s；
- 学习目标：28.667s；
- 概念：123.667s；
- 概念深化：241s；
- 示例：281.667s；
- 典例1：350.333s；
- 模型：412.333s；
- 典例2：465.667s；
- 小结：531.667s；
- 结尾：559s。

三个已知漏检页面的代表帧均对应正确页面。

---

## 5. 自动化测试

新增：

```text
backend/tests/test_slide_v2_features.py
```

覆盖：

- 短页面保留；
- 过渡帧不稳定时重锚定到后续稳定帧；
- 白底文字结构差异检测；
- 长区间场景候选分割；
- 非课件结尾保留为 unknown/review；
- v2 输出目录隔离，不覆盖 v1；
- v2 API 与 v1 API 分离；
- v1 原接口保持兼容。

完整测试：

```text
418 passed, 2 skipped in 9.77s
```

两个 skip 为 Windows 符号链接权限问题。

---

## 6. 当前局限

1. v2 仍使用固定场景阈值 `scene_threshold=0.10`，不同视频可能需要调参。
2. 页面区间边界仍可能包含少量过渡/教师画面；p0003 的起点在 29.667s，p0007 的起点在 401s，边界不是绝对完美。
3. 代表帧仍带教师画面、字幕、红色批注，没有做画面区域裁剪。
4. 非课件结尾 p0010 仍然保留，这是有意为之，需要人工排除。
5. v2 未生成图片版 PPT；本轮明确不生成 PPT。
6. 尚未做“新版 PPT 生成”和 AI 内容重建。
7. 自动页面类型分类仍未实现，全部 `kind=unknown`、`review_required=true`。

---

## 7. 数据隔离和边界

第一版保持不变：

```text
data/slides/video_001/manifest.json
data/slides/video_001/*.jpg
data/exports/video_001-original-slides.pptx
```

第二版独立输出：

```text
data/slides_v2/video_001/
├── manifest.json
├── page_0001.jpg
...
└── page_0010.jpg
```

未重新生成 PPT，未修改前端，未调用 DeepSeek，未运行 Whisper，未执行 Git 写操作。
