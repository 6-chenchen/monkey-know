# 猴知了真实 DeepSeek API 端到端 PPT 生成测试报告

完成时间：2026-12-09（Asia/Shanghai）  
项目：`E:\monkey-know`  
测试对象：`data/videos/video_001.mp4`

> 本轮真实调用了项目已配置的 DeepSeek API。未运行 Whisper，未修改原始视频、转录、历史 AnalysisDocument、V2/V3 产物或检测算法，未输出 API Key，未执行 Git 操作。

---

## 验收归档结论（2026-12-09）

本轮真实 API 测试已完成并归档：

1. 已完成真实 DeepSeek API 调用。
2. 使用模型：`deepseek-flash`。
3. 单次调用，24,491 tokens，耗时约 22.68 秒。
4. 模型实际参与教学内容分析、教学顺序、页面结构、标题、内容 blocks、布局类型和 Speaker Notes 设计。
5. 程序根据模型设计生成可编辑 PPT。
6. 最终生成 14 页，266 个原生形状，189 个含文本形状，1 个原生表格，0 张图片。
7. 14 页均成功渲染。
8. 模型存在补造选项、补充无视频依据内容、来源等级标记不准确等问题，最终通过证据审校和程序修正处理。
9. s009 争议公式继续排除，不能擅自确定教师原意。

**归档结论：**

> 本轮证明猴知了已经实现真实 API 驱动的教学内容分析、页面设计和可编辑 PPT 生成闭环；但仍需要事实审校和视觉排版优化。当前产物是真实测试样例，不是完全自动化的教师级课件成品。

后续视觉排版工作记入：

- [第三阶段 PPT 生成蓝图](ppt-generation-blueprint-v3.md) 的“PPT 视觉排版优化方向”章节。

---

## 1. 是否真实调用 DeepSeek API？

**是。**

- Provider：DeepSeek
- 接口：OpenAI 兼容 `chat.completions`
- 结构化输出：`response_format={"type":"json_object"}`
- API Key：从项目配置读取，未打印、未写入任何产物
- 调用次数：**1 次**
- 内容重试：**0 次**
- `finish_reason`：`stop`

---

## 2. 实际模型

```text
deepseek-flash
```

---

## 3. 模型实际分析了哪些数据？

模型输入包含：

1. `data/transcripts/video_001_manual_transcript.json`
   - 185 个片段；
2. `data/outputs/real_api_demo/analyses/video_001.json`
   - 既有真实 AnalysisDocument；
3. `data/slides_v2/video_001/manifest.json`
   - 10 页 V2 截图元数据；
4. `data/frames/video_001/manifest.json`
   - 12 个关键帧；
5. 人工截图核验文字
   - p0001–p0010 的页面内容摘要、s002 四条目标、s008 完整题面、s009 排除说明等。

**重要：模型没有收到图片。**  
本轮没有把截图作为多模态图片输入，也没有声称模型“看过截图”。截图证据是人工核验后的文字，与图片输入不同。

---

## 4. 模型输出了哪些教学分析？

`teaching_analysis.json` 包含：

- `content_summary`：二次函数概念、一般形式、三个条件、特殊形式、建模的总体概括；
- `teaching_sequence`：按视频顺序梳理教学环节；
- `key_points`：5 个核心知识点；
- `difficult_points`：含参数表达式、化简后最高次数、自变量范围；
- `common_errors`：忽略 `a≠0`、分式/根式误判、忽略取值范围等；
- `examples`：典例1、典例2；
- `evidence_notes`：s002、s005、s008、s010、s014 的来源说明；
- `order_adjustment`：声明未调整教师顺序，只把 s001 教师口述放入封面 notes。

模型设计出 **14 页**：

1. 封面；
2. 学习目标；
3. 二次函数概念与一般形式；
4. 二次项、一次项与常数项；
5. 判断三个条件；
6. 特殊形式；
7. 典例1；
8. 构建二次函数模型；
9. 典例2；
10. 自变量取值范围；
11. 课堂小结；
12. 易错辨析：`a≠0` 与参数讨论；
13. 易错辨析：整式与化简后最高次数；
14. 待定系数法。

---

## 5. A、B、C 内容来源情况

模型在 `source_origins` 中把所有页面的来源都标成 **A**，没有主动标出 C。  
但实际检查发现模型输出中含两处未核验/C 类内容：

### 5.1 典例2选项

模型原始 `ppt_design.json` 的选项 A/B/D 是它自行构造的干扰项：

```text
A. y=(10−x)(6−x)(0<x<10)
B. y=(10−x)(6−x)(0<x<6)
D. y=(10+x)(6+x)(0<x<6)
```

这与 p0008 原始截图不一致。模型自己的 `review_reason` 也承认 A/B/D 是 AI 补充干扰项。

**处理：** 使用人工核验的 p0008 原始选项替换：

```text
A. y=32−4x（0<x<6）
B. y=32−4x（0≤x≤6）
C. y=(10−x)(6−x)（0<x<6）
D. y=(10−x)(6−x)（0≤x≤6）
```

### 5.2 易错表格

模型原始 `sl13` 表格包含：

- `y=ax³+bx²+c`
- `y=√(x⁴)`

这些内容没有在本视频截图中直接核验到；尤其 `y=√(x⁴)` 不应作为本讲例题出现。

**处理：** 从学生页面删除，仅保留 p0006 可核验的：

- `y=1/x²−3x+5`（分式）；
- `y=√(2x²−4x+3)`（根式）。

### 5.3 s009 争议公式

- 模型 raw response 的 `review_reason` 提到 `6x²−15x+6` / `6x²−13x+6`，作为复核说明；
- 学生页面没有展示任何一版展开式；
- 不判断哪个是教师原意；
- 只展示答案 C、②④⑥、共 3 个。

### 5.4 最终学生页面

最终 PPT 的学生页面中没有 C 类内容；所有 A/B 来源都保留在 v3 之外的原始模型设计和 speaker notes 中。  
`ppt_design_applied.json` 是程序做过证据替换后的应用设计，**不是模型原样输出**。

---

## 6. 模型有没有改变原视频知识结论？

**没有改变核心知识结论。**

模型保留了：

- 一般式 `y=ax²+bx+c（a≠0）`；
- 三个判断条件；
- 特殊形式及条件；
- 典例1答案 C、②④⑥、共 3 个；
- 典例2关系式 `y=(10−x)(6−x)`、范围 `0<x<6`；
- 建模三步；
- 待定系数法。

但模型有两处需要纠正的越界：

1. 自行补造典例2的 A/B/D 干扰项；
2. 在易错表格加入 `y=√(x⁴)` 等未核验内容。

这两处没有被直接带进最终学生页面，已在应用设计中替换/删除。

---

## 7. 模型是否生成了有价值的教学组织和表达优化？

**有，但质量不均衡。**

模型做得较好的地方：

- 把学习目标、概念、条件、示例、典例、建模、总结串成完整 14 页；
- 增加了“易错辨析：a≠0 与参数讨论”；
- 把 s005 条件与 s010 三步建模显式化；
- 为每页提供了 `teaching_purpose` 和 speaker notes；
- 保留了教师顺序。

不足：

- 题面/选项排版偏文字化；
- 典例1答案直接出现在题目页，未拆成“题目页 / 分析页”；
- 第 8、14 页内容较空；
- 第 13 页表格行高过大；
- 模型自己生成了 C 类选项和未核验表格行，说明“结构化输出”并不等于“事实自动正确”。

---

## 8. PPT 是模型设计后由程序排版，还是固定模板直接生成？

**模型设计后由程序排版，并经过证据修正。**

### 模型生成

- 页面顺序；
- 每页标题、副标题；
- `layout_type`；
- `blocks`（bullets/formula/cards/question/table/process/callout）；
- `teaching_purpose`；
- `source_origins`；
- `speaker_notes`。

### 程序生成

- 使用 `python-pptx` 把上述设计映射为原生 PPT 对象；
- 选择颜色、字号、卡片、表格、流程线和版式；
- 不生成模型未给出的新知识结论；
- 对两处已核验事实进行替换/删除（见第 5 节）。

因此不是 V3 固定模板直接套用，也不能称为“模型直接输出 PPT 文件”。

---

## 9. API 实际 Token 消耗和调用次数

| 指标 | 实际值 |
|---|---:|
| 调用次数 | 1 |
| prompt_tokens | 16,315 |
| completion_tokens | 8,176 |
| total_tokens | 24,491 |
| 请求耗时 | 22,680 ms |
| finish_reason | stop |
| 最大输出设置 | 12,000 tokens |

预调用估算：

- 输入字符：38,334
- 粗略输入 token 估算：19,167
- 实际 prompt tokens：16,315

没有配置单价，因此不虚构金额；以上为真实 usage。

---

## 10. PPT 是否可编辑、是否成功渲染？

PPT：

```text
data/outputs/real_api_ppt_v1/video_001/monkey-know-deepseek-v1.pptx
```

- 页数：14
- 16:9
- 可被 `python-pptx` 打开
- LibreOffice 渲染 14/14 页成功
- 原生形状：266
- 含文本形状：189
- 原生表格：1
- 图片：0
- 整页截图：0
- speaker notes：14/14

---

## 11. 仍需教师复核

1. **s009 争议公式**
   - 学生页面已排除；
   - 教师需确认 `-15x/-13x` 原意；
   - 确认前不补回。

2. **s008 题面**
   - 模型使用了人工核验的完整题面；
   - 根号范围和选项仍需教师最后核对。

3. **s002 学习目标**
   - 截图页只有约 0.67 秒；
   - 四条目标文字已保留，建议教师确认。

4. **模型 C 类内容**
   - 典例2 A/B/D 干扰项已替换；
   - `y=√(x⁴)` 等表格行已删除；
   - 说明模型的结构化输出仍需事实审校。

5. **教学版式**
   - 典例1答案在题目页；
   - 第 8、14 页偏空；
   - 第 13 页表格偏疏；
   - 下一轮可优化版式和题目/分析分页。

---

## 12. 产物清单

```text
data/outputs/real_api_ppt_v1/video_001/
├── model_raw_response.json         真实模型响应正文、usage、finish_reason
├── teaching_analysis.json          模型教学分析
├── ppt_design.json                 模型原始逐页设计
├── ppt_design_applied.json         程序做证据替换后的应用设计
├── api_estimate.json               调用前粗略估算
├── api_usage.json                  实际模型、调用次数、token、耗时
└── monkey-know-deepseek-v1.pptx    最终可编辑 PPT
```

预览：

```text
.tmp/real_api_ppt_v1_preview/contact-sheet.jpg
.tmp/real_api_ppt_v1_preview/pages/page_01.png … page_14.png
```

---

## 13. 边界

- 未运行 Whisper；
- 未修改原始视频、转录和历史 AnalysisDocument；
- 未覆盖 V2/V3 文件；
- 未修改检测算法；
- 未调用除本次 DeepSeek 测试外的付费 API；
- 未输出或保存 API Key；
- 未执行 Git add/commit/push；
- 未删除任何文件。
