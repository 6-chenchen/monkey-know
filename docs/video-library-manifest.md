# 猴知了视频库素材清单

> 生成时间：2026-12-09  
> 本阶段只做素材准备和只读检查。未下载视频、未修改原始视频、未重命名、未转码。

---

## 1. 目录准备结果

使用项目 `Settings` 默认路径完成检查和创建。

| 目录 | 检查前 | 当前状态 | 路径 |
|---|---:|---:|---|
| `data/videos` | 已存在 | 已确认 | `E:\monkey-know\data\videos` |
| `data/transcripts` | 已存在 | 已确认 | `E:\monkey-know\data\transcripts` |
| `data/transcripts/audio` | 不存在 | **已创建** | `E:\monkey-know\data\transcripts\audio` |
| `data/frames` | 已存在 | 已确认 | `E:\monkey-know\data\frames` |
| `data/analyses` | 不存在 | **已创建** | `E:\monkey-know\data\analyses` |
| `data/exports` | 不存在 | **已创建** | `E:\monkey-know\data\exports` |
| `data/models` | 不存在 | **已创建** | `E:\monkey-know\data\models` |

另：

- `data/outputs` 原已存在，保留为空目录，未删除。
- 未创建任何假视频或测试视频。

---

## 2. 当前视频数量

```text
data/videos 中的视频文件数：1
```

当前只有 1 个视频，距离目标 5–10 个仍缺少至少 4 个。

---

## 3. 视频素材清单

| 文件名 | 扩展名 | 大小（bytes） | 大小（MiB） | 完整路径 |
|---|---:|---:|---:|---|
| `video_001.mp4` | `.mp4` | 26,186,809 | 24.97 | `E:\monkey-know\data\videos\video_001.mp4` |

---

## 4. 视频合规检查

### 4.1 扩展名

当前 API 支持的扩展名来自 `SUPPORTED_VIDEO_SUFFIXES`：

```text
.mp4
.mkv
.mov
.avi
.flv
.webm
.ts
.m4v
```

`video_001.mp4`：

- 扩展名：`.mp4`
- 是否支持：**是**

### 4.2 video_id 合法性

API 的 `VIDEO_ID_PATTERN`：

```text
^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$
```

当前文件名去扩展名后：

```text
video_001
```

检查结果：

- 是否匹配：**是**
- 是否可作为 `video_id`：**是**

### 4.3 冲突检查

当前只有一个视频文件：

- 不存在同名不同扩展名的冲突；
- 不会触发 `VIDEO_AMBIGUOUS`。

### 4.4 不符合要求的视频

当前**没有扩展名不支持或 video_id 非法的视频**。

唯一的问题是数量不足：

```text
目标：5–10 个
当前：1 个
缺口：4–9 个
```

---

## 5. ffprobe 检查

本机 ffprobe 可用：

```text
ffprobe version 7.1.1-full_build-www.gyan.dev
```

仅执行元数据读取，未执行转码或视频处理。

### `video_001.mp4`

| 字段 | 值 |
|---|---|
| 时长 | `560.762993` 秒 |
| 时长（格式化） | 约 `00:09:20.763` |
| 容器格式 | `mov,mp4,m4a,3gp,3g2,mj2` |
| 总码率 | `373,588` bps |
| 视频编码 | `h264` |
| 分辨率 | `1280x720` |
| 平均帧率 | `30/1` |
| 音频编码 | `aac` |
| 音频声道 | `2` |
| 音频采样率 | `44100` Hz |

---

## 6. 当前数据完整性

| 数据类型 | 当前数量 |
|---|---:|
| 原始视频 | 1 |
| 音频文件 | 0 |
| 原始 transcript JSON | 0 |
| 关键帧图片 | 0 |
| AnalysisDocument JSON | 0 |
| Word/PPT 导出 | 0 |
| Whisper 模型文件 | 0 |

对应状态：

```text
data/videos      1 个文件，26,186,809 bytes
data/transcripts 0 个文件
data/frames      0 个文件
data/analyses    0 个文件
data/exports     0 个文件
data/models      0 个文件
```

---

## 7. 与视频库目标的差距

当前只完成了“素材目录 + 1 个原始视频”。

尚缺：

1. 另外 4–9 个公开视频；
2. 每个视频的视频 ID 规范确认；
3. 实际分析后的 transcript、frames、analyses；
4. 关键帧索引；
5. 视频流/关键帧 HTTP 访问接口；
6. 跨视频知识点检索接口。

本阶段不开发这些功能。

---

## 8. 后续建议

1. 继续向 `data/videos` 放入 4–9 个公开视频。
2. 保持文件命名规范：

```text
{video_id}{extension}
```

例如：

```text
video_002.mp4
video_003.mp4
...
```

3. `video_id` 必须匹配：

```text
^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$
```

4. 每个 video_id 只能对应一个视频扩展名，避免 `VIDEO_AMBIGUOUS`。
5. 后续可通过现有上传/分析 API，或本地处理流程生成分析 JSON。
6. 第一阶段素材齐备后，再进行视频库索引、关键帧和跨视频检索开发。
