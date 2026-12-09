# video_001 本地视频处理与 Whisper 转录验证

> 验证时间：2026-12-09  
> 验证对象：`data/videos/video_001.mp4`  
> 性质：真实执行 ffmpeg 音频提取和 Whisper 初始化；未调用 DeepSeek API，未调用 `VideoAnalysisService.analyze_video()`，未修改源码、配置、`.env` 或视频。  
> 本文档路径：`docs/video-001-transcription-test.md`

---

## 1. 结论

**音频提取成功。Whisper small 模型下载失败，转录未完成。**

因此本次验证结果：

| 项目 | 结果 |
|---|---|
| ffmpeg 音频提取 | **成功** |
| 音频文件 | 已生成 |
| Whisper 模型下载 | **失败** |
| Whisper 模型加载 | 未完成 |
| Whisper 转录 | **未执行/未完成** |
| 转录片段 | 无 |
| 语言识别 | 无结果 |
| transcript JSON | 未生成 |
| DeepSeek API | 未调用 |

---

## 2. 执行前源码核对

### 2.1 `VideoProcessor.extract_audio`

源码：`backend/app/core/video_processor.py:179–205`

签名：

```python
extract_audio(video_path: str | Path, video_id: str) -> Path
```

行为：

- 输出到配置的 `audio_out_dir`；
- 文件名为 `{video_id}.wav`；
- 使用：

```text
pcm_s16le
16000 Hz
单声道
```

源码：`video_processor.py:189–198`

本次使用：

```python
audio_out_dir = settings.transcripts_dir / "audio"
```

### 2.2 `Transcriber`

源码：`backend/app/core/transcriber.py:41–70`

实际默认值：

```python
model_size = "small"
device = "cpu"
compute_type = "int8"
language = "zh"
model_root = settings.models_dir
```

`_load()` 在第一次 `transcribe()` 时才调用 `WhisperModel`：

```python
WhisperModel(
    self.model_size,
    device=self.device,
    compute_type=self.compute_type,
    download_root=str(self.model_root),
)
```

源码：`transcriber.py:59–70`

### 2.3 `Transcriber.save_json`

源码：`transcriber.py:114–122`

实际契约：

```python
save_json(video_id: str, segments: list[dict], out_path: str | Path) -> Path
```

写入内容：

```json
{
  "video_id": "video_001",
  "segments": []
}
```

它**只写 video_id + segments**，不包含：

- language
- duration_sec
- 规范化后的 transcript 结构
- source 信息

因此它不能直接生成与 `normalize_transcript()` / `Transcript` 结构一致的规范化 transcript。  
本次没有调用它保存结果。

### 2.4 明确未调用 AI

本次没有实例化或调用：

```python
VideoAnalysisService
AIAnalysisService
```

也没有调用 `analyze_video()`。  
因此没有 DeepSeek 请求。

---

## 3. 音频提取结果

### 输出路径

```text
E:\monkey-know\data\transcripts\audio\video_001.wav
```

### 文件信息

| 字段 | 值 |
|---|---|
| 文件大小 | 17,944,506 bytes |
| 大小（MiB） | 17.11 MiB |
| 提取耗时 | 0.564 秒 |
| 格式 | WAV |
| 编码 | `pcm_s16le` |
| 采样率 | 16,000 Hz |
| 声道 | 1 |
| ffprobe 时长 | 560.761938 秒 |

音频文件已通过 ffprobe 读取验证。  
未修改原视频。

---

## 4. Whisper 模型下载结果

### 目标缓存目录

```text
E:\monkey-know\data\models
```

### 模型仓库路径

```text
E:\monkey-know\data\models\models--Systran--faster-whisper-small
```

### 结果

**模型未完整下载。**

当前存在的文件：

```text
data/models/CACHEDIR.TAG
data/models/models--Systran--faster-whisper-small/
  blobs/...
  refs/main
  snapshots/536b0662742c02347bc0e980a01041f333bce120/
    config.json
    tokenizer.json
    vocabulary.txt
  trees/...
```

关键缺失：

```text
model.bin
```

因此模型不能完成加载，也未进入转录。

### 失败现象

失败发生在 `faster-whisper` 调用 Hugging Face 下载阶段，核心异常为：

```text
OSError: I/O error: I/O error: 拒绝访问 (os error 5)
```

下载过程还出现了：

- Hugging Face Xet 文件下载组初始化失败；
- 临时缓存目录写入/清理权限错误；
- Windows 文件系统对缓存目录的访问被拒绝。

这不是视频或音频解码错误，也不是 DeepSeek 错误；是**模型缓存本地写入/访问失败**。

---

## 5. 转录结果

由于模型下载/加载失败：

- 没有执行有效转录；
- 没有生成 segments；
- 没有片段数量；
- 没有字符数；
- 没有首尾时间戳；
- 没有语言识别结果；
- 没有可展示的转录文本抽样。

因此这些指标本次均为：

```text
N/A
```

不能把音频提取成功当成 Whisper 验证成功。

---

## 6. 生成的文件与大小

| 文件 | 状态 | 大小 |
|---|---|---:|
| `data/transcripts/audio/video_001.wav` | 已生成 | 17,944,506 bytes |
| `data/models/.../config.json` | 部分下载 | 2,370 bytes |
| `data/models/.../tokenizer.json` | 部分下载 | 2,203,239 bytes |
| `data/models/.../vocabulary.txt` | 部分下载 | 459,861 bytes |
| `data/models/.../model.bin` | **缺失** | — |
| `data/transcripts/video_001.json` | **未生成** | — |
| `data/analyses/video_001.json` | 未生成 | — |

---

## 7. 失败原因分析

直接原因：

```text
Whisper 模型下载需要写入 data/models 下的缓存临时文件；
当前环境对该目录/临时文件的写入或访问返回 PermissionError（os error 5）。
```

相关环境迹象：

- Windows 文件系统不支持 Hugging Face 缓存 symlink（警告）；
- Xet 下载临时文件初始化失败；
- 权限错误发生在 `data/models` 下的 `tmp*` / `.incomplete` 文件；
- 即使尝试模型下载，也在 `WhisperModel` 初始化阶段失败。

这不是代码逻辑错误，也不是视频编码问题。

---

## 8. 后续建议

### 必须解决

1. 确认运行 API/Whisper 的账户对以下目录有完整读写权限：

```text
E:\monkey-know\data\models
```

2. 确认可以写入 Hugging Face 缓存临时目录。
3. 确认模型完整下载，至少存在：

```text
data/models/models--Systran--faster-whisper-small/.../model.bin
```

4. 在不切换模型的前提下，重新加载 `small` 模型并执行转录。

### 可以优先尝试的环境处理

- 修复 `data/models` 权限；
- 将临时目录/缓存目录设置为可写目录；
- 在允许的情况下关闭 Hugging Face Xet 下载或使用兼容缓存模式；
- 清理不完整的模型缓存后重试（需确认不会影响其他模型）。

### 验证通过标准

模型加载成功后：

- `transcriber.last_info` 有语言和时长；
- segments 非空；
- 首尾时间戳单调且不超过视频时长；
- 转录字符数 > 0；
- 再考虑调用 DeepSeek 分析。

### 不建议

- 不要切换到其他模型来掩盖当前缓存问题；
- 不要在模型未验证前调用 AI；
- 不要把音频提取成功当成端到端验证成功；
- 不要自动反复下载。

---

## 9. 当前状态

```text
视频：已存在且可读
音频：已生成并验证
Whisper 模型：部分下载，model.bin 缺失
转录：未完成
AnalysisDocument：未生成
DeepSeek：未调用
```

本次未修改任何 Python 源码、测试、配置、`.env` 或视频，未执行 Git add/commit/push。
