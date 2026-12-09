# Whisper 模型下载失败 Windows 权限诊断报告

> 诊断时间：2026-12-09  
> 项目：`E:\monkey-know`  
> 模型目录：`E:\monkey-know\data\models`  
> 模型：faster-whisper `small`  
> 性质：只诊断，不修复。未下载模型、未启动 Whisper、未调用 ffmpeg/AI、未修改 ACL/环境变量/配置/源码。  
> 本文档路径：`docs/whisper-cache-permission-audit.md`

---

## 1. 结论摘要

模型下载失败不是视频/音频问题，也不是 DeepSeek 问题，而是**Windows 文件权限与低完整性进程缓存写入问题的组合**。

核心结论：

1. **当前 Python 进程运行在 Low Mandatory Level（低完整性）**。
2. `data/models` 的 ACL 包含：
   - `Everyone Deny DeleteSubdirectoriesAndFiles`
   - `Mandatory Label\Low Mandatory Level: (NW)`
3. 在普通当前进程下：
   - 能在 `data/models` 创建目录；
   - **不能写入测试文件**；
   - 不能清理测试目录。
4. 在完整权限探测下：
   - `data/models` 的写入、读取、嵌套目录创建和 `rmtree` 可以通过；
   - 但 `C:\Users\MyPC\.cache` 下仍无法创建临时测试目录。
5. Hugging Face 默认缓存目录不存在：
   - `C:\Users\MyPC\.cache\huggingface`
   - `C:\Users\MyPC\.cache\huggingface\hub`
   - `C:\Users\MyPC\.cache\huggingface\xet`
6. 实际模型缓存目录是项目目录：

```text
E:\monkey-know\data\models
```

其中缺少：

```text
model.bin
```

7. `faster-whisper` 的 `download_root` 只控制模型文件位置；Hugging Face/Xet 仍使用用户缓存路径，当前该路径不可写。

---

## 2. 当前进程用户与完整性级别

### 用户

```text
CY-20240731IIWI\MyPC
SID: S-1-5-21-1683392420-494748667-3415810494-1001
```

### 完整性级别

```text
Mandatory Label\Low Mandatory Level
```

这说明当前执行诊断/先前模型下载的进程位于低完整性沙箱环境。

### 对权限判断的影响

低完整性级别会限制对普通用户目录和某些项目目录的写入。  
`data/models` 还带有低完整性 `NW`（No Write Up）标签，使普通写入进一步受限。

---

## 3. 目录 ACL 检查

### 3.1 `E:\monkey-know\data\models`

`icacls` 关键输出：

```text
Everyone:(I)(CI)(DENY)(DC)
S-1-4-466339890-145310820:(I)(OI)(CI)(W,D,DC)
NT AUTHORITY\Authenticated Users:(I)(OI)(CI)(F)
NT AUTHORITY\SYSTEM:(I)(OI)(CI)(F)
BUILTIN\Administrators:(I)(OI)(CI)(F)
BUILTIN\Users:(I)(OI)(CI)(RX)
Mandatory Label\Low Mandatory Level:(I)(OI)(CI)(NW)
```

需要特别关注：

#### `Everyone:(DENY)(DC)`

`DC` = `DeleteSubdirectoriesAndFiles`。

这是**显式拒绝删除子目录和子文件**。  
它会影响 Hugging Face 临时目录的清理，以及 `shutil.rmtree()` 删除非空临时目录。

#### `Mandatory Label\Low Mandatory Level:(NW)`

`NW` = No Write Up。

低完整性进程无法向该目录正常写入文件。  
这可以解释：

- 可以创建目录；
- 但写入文件时失败；
- 删除自己创建的目录也失败。

### 3.2 父目录

`E:\monkey-know`、`E:\monkey-know\data` 具有同类 ACL：

```text
Everyone:(CI)(DENY)(DC)
Mandatory Label\Low Mandatory Level:(NW)
```

因此问题不是只发生在 `data/models` 子目录，父目录也携带相同策略。

### 3.3 模型仓库目录

```text
E:\monkey-know\data\models\models--Systran--faster-whisper-small
```

ACL 与 `data/models` 同源，同样包含：

```text
Everyone:(I)(CI)(DENY)(DC)
Mandatory Label\Low Mandatory Level:(I)(OI)(CI)(NW)
```

---

## 4. 实际文件权限测试

### 4.1 普通当前进程

在 `data/models` 下创建唯一临时目录：

```text
E:\monkey-know\data\models\.perm-file-test-...
```

结果：

| 操作 | 结果 |
|---|---|
| 创建临时目录 | 成功 |
| 创建/写入 `a.txt` | **失败：PermissionError [Errno 13]** |
| 读取测试文件 | 未执行，因写入失败 |
| 重命名测试文件 | 未执行 |
| 删除测试文件 | 未执行 |
| 删除临时目录 | **失败：PermissionError [WinError 5]** |

另一个非空目录测试：

```text
.perm-delete-test-...
  nested/
    file.txt
```

结果：

- 创建目录成功；
- 删除嵌套目录时 **PermissionError [WinError 5]**；
- `shutil.rmtree()` 清理失败。

### 4.2 完整权限探测

在完整权限探测下：

| 目录 | 操作 | 结果 |
|---|---|---|
| `data/models` | 创建目录、写入嵌套文件、读取、非空 `rmtree` | **成功** |
| `C:\Users\MyPC\.cache` | 创建临时目录 | **失败：PermissionError [WinError 5]** |

这说明：

- `data/models` 的问题与当前低完整性/ACL 直接相关；
- HF 用户缓存路径是**独立于 data/models 的第二个阻塞点**；
- 仅修复 `data/models` 仍不足以保证 HF/Xet 全程可写。

### 4.3 测试清理

本轮创建的测试目录：

```text
E:\monkey-know\data\models\.perm-file-test-...
E:\monkey-know\data\models\.perm-delete-test-...
```

已通过完整权限清理，当前 `data/models` 中没有 `.perm-*` 测试目录残留。  
未删除任何已有模型缓存。

---

## 5. Hugging Face 缓存路径

### 5.1 环境变量

当前：

```text
HF_HOME = UNSET
HF_HUB_CACHE = UNSET
HUGGINGFACE_HUB_CACHE = UNSET
XDG_CACHE_HOME = UNSET
HF_HUB_DISABLE_XET = UNSET
HF_XET_CACHE = UNSET
```

### 5.2 实际默认路径

从安装的 `huggingface_hub` 常量读取：

```text
HF_HOME           = C:\Users\MyPC\.cache\huggingface
HF_HUB_CACHE      = C:\Users\MyPC\.cache\huggingface\hub
HUGGINGFACE_HUB_CACHE = C:\Users\MyPC\.cache\huggingface\hub
HF_XET_CACHE      = C:\Users\MyPC\.cache\huggingface\xet
```

### 5.3 目录存在性

```text
C:\Users\MyPC\.cache                   存在
C:\Users\MyPC\.cache\huggingface      不存在
C:\Users\MyPC\.cache\huggingface\hub  不存在
C:\Users\MyPC\.cache\huggingface\xet  不存在
```

### 5.4 ACL

`C:\Users\MyPC\.cache` 显示：

```text
CY-20240731IIWI\CodexSandboxUsers Allow ReadAndExecute, Synchronize
NT AUTHORITY\SYSTEM Allow FullControl
BUILTIN\Administrators Allow FullControl
CY-20240731IIWI\MyPC Allow FullControl
```

ACL 中没有显式 deny，但实际创建临时目录仍失败。  
这与当前低完整性进程以及沙箱访问限制一致。

### 5.5 关键区别

项目模型缓存：

```text
E:\monkey-know\data\models
```

与 Hugging Face 缓存：

```text
C:\Users\MyPC\.cache\huggingface
```

**不是同一个目录。**

`Transcriber` 只传入：

```python
download_root = settings.models_dir
```

但 Hugging Face/Xet 的日志、临时文件和部分缓存放到了用户缓存路径。  
因此只修复项目模型目录权限，仍可能被 HF 用户缓存路径阻塞。

---

## 6. 模型缓存结构与缺失文件

### 当前目录

```text
E:\monkey-know\data\models
```

### 已存在

```text
data/models/CACHEDIR.TAG
data/models/.locks/
data/models/models--Systran--faster-whisper-small/
  blobs/...
  refs/main
  snapshots/536b0662742c02347bc0e980a01041f333bce120/
    config.json
    tokenizer.json
    vocabulary.txt
  trees/...
```

### 缺失

具体缺失的模型文件：

```text
E:\monkey-know\data\models\models--Systran--faster-whisper-small\snapshots\
536b0662742c02347bc0e980a01041f333bce120\model.bin
```

检查结果：

```text
snapshot_exists = true
model_bin_exists = false
```

### 残留临时目录

```text
data/models/tmp8f7pi5ee
data/models/models--Systran--faster-whisper-small/tmpml_avla9
data/models/models--Systran--faster-whisper-small/tmpnanb9_p9
data/models/models--Systran--faster-whisper-small/tmpry75h5d4
data/models/.../snapshots/.../tmp7ud_llww
...
```

这些是失败下载留下的临时目录，当前未删除。

---

## 7. 具体拒绝访问路径

根据前一次实际异常和目录检查，相关路径包括：

```text
E:\monkey-know\data\models\tmp8f7pi5ee
E:\monkey-know\data\models\tmp8f7pi5ee\dummy_file_src
E:\monkey-know\data\models\models--Systran--faster-whisper-small\tmpml_avla9
E:\monkey-know\data\models\models--Systran--faster-whisper-small\tmpnanb9_p9
E:\monkey-know\data\models\models--Systran--faster-whisper-small\tmpry75h5d4
E:\monkey-know\data\models\...\snapshots\536b...\tmp7ud_llww
E:\monkey-know\data\models\...\snapshots\536b...\tmpntw6new7
E:\monkey-know\data\models\...\snapshots\536b...\tmpymk3re1y
C:\Users\MyPC\.cache\huggingface\xet\logs\xet_20261209T152225498+0800_4984.log
```

其中 HF/Xet 日志路径实际不存在，创建该路径时被拒绝。

---

## 8. 原因判断

### 8.1 直接原因 A：低完整性进程 + 项目目录 ACL

`data/models`：

- `Everyone Deny DeleteSubdirectoriesAndFiles`；
- Low Mandatory Level `NW`；
- 当前进程是 Low Mandatory Level。

实际测试：

- 建目录成功；
- 写文件失败；
- 删除非空临时目录失败。

这已经足以导致 HF 临时目录和模型下载失败。

### 8.2 直接原因 B：HF/Xet 用户缓存目录不存在且不可写

HF 默认缓存：

```text
C:\Users\MyPC\.cache\huggingface
```

不存在。

Xet 缓存/日志目录：

```text
C:\Users\MyPC\.cache\huggingface\xet
```

也不存在。

当前进程无法创建临时测试目录，因此 Xet 初始化和日志写入失败。

### 8.3 为什么 `model.bin` 缺失

其他较小文件已下载：

```text
config.json
tokenizer.json
vocabulary.txt
```

但 `model.bin` 是更大的模型权重文件。  
下载过程需要临时目录、重命名/清理和 Xet 缓存的完整写入权限；上述权限失败导致最终未生成 `model.bin`。

---

## 9. 最小风险修复建议

> 本轮只诊断，不实际修改。

### 建议 1：只修复项目模型目录 ACL

最小范围：

```text
E:\monkey-know\data\models
```

需要当前运行账户具备：

- 创建文件；
- 写入文件；
- 读取；
- 重命名；
- 删除自己的临时文件；
- `DeleteSubdirectoriesAndFiles`（当前被 Everyone deny）。

不要修改：

- 整个 `E:\`
- 整个用户目录
- 全局 ACL

可以先只针对 `data/models` 调整或移除 `Everyone Deny DC`，并确保运行服务使用的账户有修改权限。

### 建议 2：把 Hugging Face 缓存移到项目可控目录

优先将 HF 缓存显式指向项目内可写目录，例如：

```text
E:\monkey-know\data\models\hf-cache
```

相关环境变量（仅为建议，本轮未设置）：

```text
HF_HOME
HF_HUB_CACHE
HUGGINGFACE_HUB_CACHE
HF_XET_CACHE
```

要求该目录对运行账户可写、可删除子文件。

这样可以避免依赖：

```text
C:\Users\MyPC\.cache\huggingface
```

### 建议 3：处理 Xet 临时文件问题

当前：

```text
HF_HUB_DISABLE_XET 未设置
```

如果修复缓存权限后 Xet 仍因临时文件失败，可在下一阶段明确评估：

```text
HF_HUB_DISABLE_XET=1
```

但不建议在没有修复目录权限前直接关闭 Xet；两者可能同时存在问题。

### 建议 4：不要无差别修改权限

不要建议或执行：

- 给 `E:\` 全体用户完全控制；
- 给整个 `C:\Users\MyPC` 放宽权限；
- 关闭 Windows 安全机制；
- 直接递归修改用户目录 ACL。

### 建议 5：重新下载前处理不完整缓存

当前快照：

```text
snapshots/536b.../
```

缺少 `model.bin`，并残留多个 `tmp*` 目录。

在权限修复后，建议先备份/确认后清理这些不完整缓存，再重新下载。  
本轮未删除这些目录。

---

## 10. 建议的验证方式

权限修复后，按以下顺序验证：

1. 在 `data/models` 创建唯一测试文件并完成：
   - 写入；
   - 读取；
   - 重命名；
   - 删除。
2. 创建并删除一个非空临时目录。
3. 在 HF 目标缓存目录做同样测试。
4. 确认 Xet 日志目录可创建。
5. 重新下载 `faster-whisper-small`。
6. 确认：

```text
data/models/models--Systran--faster-whisper-small/snapshots/.../model.bin
```

存在。
7. 再启动 Whisper 验证转录。

---

## 11. 总结

| 检查项 | 结果 |
|---|---|
| 当前用户 | `CY-20240731IIWI\MyPC` |
| 当前完整性 | Low Mandatory Level |
| `data/models` 存在 | 是 |
| `data/models` ACL 正常 | **否**；有 `Everyone Deny DC` 和 Low `NW` |
| 普通进程写入文件 | **失败** |
| 普通进程删除非空临时目录 | **失败** |
| 完整权限探测写 `data/models` | 通过 |
| HF 用户缓存存在 | **否** |
| HF 用户缓存可创建临时目录 | **否** |
| `data/models/model.bin` | **缺失** |
| 是否有现成模型可用 | **否** |
| 是否已再次下载 | **否** |
| 是否修改 ACL/环境变量 | **否** |

**最终判断：**

- 项目 `data/models` 的 ACL/低完整性写入限制是模型临时文件失败的直接原因；
- Hugging Face/Xet 默认用户缓存路径不存在且不可创建，是第二个独立阻塞点；
- 必须同时解决这两个位置，或统一把 HF 缓存迁移到项目可控且可写的目录，才能完成模型下载；
- 不建议修改整个 E 盘或用户目录权限。

本轮未下载模型、未启动 Whisper、未调用 ffmpeg/AI，未修改 ACL、环境变量、配置、源码或 `.env`，未执行 Git 操作。
