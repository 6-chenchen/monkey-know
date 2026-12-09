# Whisper 缓存权限最小修复方案（修订版）

> 项目：`E:\monkey-know`  
> 修订时间：2026-12-09  
> 性质：只读检查与方案修订。未执行 ACL 修改、未创建/删除缓存目录、未下载模型、未启动 Whisper、未调用 ffmpeg/AI，未修改源码、配置、`.env` 或系统环境变量。  
> 本文档路径：`docs/whisper-cache-repair-plan.md`

---

## 1. 修正后的结论

此前报告把 **Low Mandatory Level** 直接当成写入失败的唯一根因，这是不准确的。

正确结论：

1. 当前进程是 Low Mandatory Level。
2. `E:\monkey-know`、`data`、`data/models` 的对象完整性标签也是 Low Mandatory Level。
3. **Low 进程写入 Low 对象，在完整性策略上本身不应仅因 `NW` 被拒绝**；`NW` 限制的是低完整性主体向**更高完整性对象**写入。
4. `Everyone:(I)(CI)(DENY)(DC)` 是 DACL 中的显式拒绝，只覆盖 `DeleteSubdirectoriesAndFiles`，能解释**删除非空临时目录失败**，但不能单独解释普通文件写入失败。
5. `Authenticated Users:(F)` 本应允许当前用户写入；实际当前低完整性/沙箱进程写入文件仍失败，说明还存在**受限令牌/沙箱有效访问策略**，不能只归因于 Low 标签或 `NW`。
6. `C:\Users\MyPC\.cache` 的 DACL 中当前用户是 FullControl，但低完整性/沙箱进程仍无法创建临时目录，这进一步说明问题不只是一个目录的 `NW`。
7. 因此真正问题是**分层叠加**：
   - DACL 中含 `Everyone Deny DeleteChild`；
   - 当前进程处于受限低完整性环境；
   - Hugging Face/Xet 默认用户缓存目录不存在且不可写；
   - 只修复项目目录 ACL 仍不足以保证 HF/Xet 全程可写。

---

## 2. Windows 完整性标签核实

### 2.1 实际读取结果

当前进程：

```text
用户：CY-20240731IIWI\MyPC
SID：S-1-5-21-1683392420-494748667-3415810494-1001
完整性：Mandatory Label\Low Mandatory Level
```

目录的 `icacls` 标签：

| 路径 | Mandatory Label | 继承 |
|---|---|---|
| `E:\monkey-know` | Low Mandatory Level `(NW)` | 源 ACE，非继承 |
| `E:\monkey-know\data` | Low Mandatory Level `(NW)` | `(I)` 继承 |
| `E:\monkey-know\data\models` | Low Mandatory Level `(NW)` | `(I)` 继承 |

`C:\Users\MyPC\.cache` 的 `icacls` 输出没有显示 Mandatory Label 行；其 DACL 中当前用户有 FullControl，但实际写入测试失败。

### 2.2 `No Write Up (NW)` 的真实含义

`NW` 是对象 Mandatory Label ACE 的策略标志：

```text
较低完整性主体不能向该对象写入
```

它限制的是 **write-up**，即：

```text
Low 进程 → Medium/High 对象：阻止
Low 进程 → Low 对象：不是 write-up
Medium 进程 → Low 对象：允许 write-down
```

因此：

- **Low 进程写入 Low 目录，在完整性策略上应允许**；
- `NW` 本身不能解释当前 Low→Low 文件写入失败；
- 实际失败必须结合 DACL 和当前受限令牌/沙箱策略解释。

### 2.3 当前目录的 DACL

`data/models` 关键 DACL：

```text
Everyone:(I)(CI)(DENY)(DC)
S-1-4-466339890-145310820:(I)(OI)(CI)(W,D,DC)
NT AUTHORITY\Authenticated Users:(I)(OI)(CI)(F)
NT AUTHORITY\SYSTEM:(I)(OI)(CI)(F)
BUILTIN\Administrators:(I)(OI)(CI)(F)
BUILTIN\Users:(I)(OI)(CI)(RX)
Mandatory Label\Low Mandatory Level:(I)(OI)(CI)(NW)
```

逐项解释：

#### `Everyone Deny DC`

- `DC` = `DeleteSubdirectoriesAndFiles`；
- 影响删除子目录/子文件；
- 对创建普通文件和写入文件不是直接拒绝；
- 这解释了 `rmtree`/非空临时目录清理失败，但不能单独解释 `a.txt` 写入失败。

#### `Authenticated Users F`

在当前用户属于 Authenticated Users 的情况下，普通 DACL 应允许完整访问。  
但实际低完整性/沙箱进程仍不能写入文件，说明有效令牌或沙箱策略在 DACL 之外进一步限制了访问。

#### `S-1-4-... Allow W,D,DC`

这是一个非当前标准用户名称的 SID；不能假设它代表 `CY-20240731IIWI\MyPC`。  
它不能作为“当前用户已有权限”的证据。

#### `Mandatory Label Low NW`

如前所述，Low→Low 不是 write-up；不能把 `NW` 单独认定为文件写入失败原因。

### 2.4 实测结果

#### 当前普通进程

在 `data/models`：

| 操作 | 结果 |
|---|---|
| 创建目录 | 成功 |
| 写入测试文件 | **PermissionError** |
| 删除非空测试目录 | **PermissionError** |

在 `C:\Users\MyPC\.cache`：

| 操作 | 结果 |
|---|---|
| 创建临时目录 | **PermissionError** |

#### 完整权限探测

| 目录 | 操作 | 结果 |
|---|---|---|
| `data/models` | 创建、写入、读取、非空 `rmtree` | 成功 |
| `C:\Users\MyPC\.cache` | 创建临时目录 | **仍失败** |

结论：

- `data/models` 的失败同时受到 DACL 和低完整性/沙箱令牌影响；
- `.cache` 的失败在 DACL 中找不到显式拒绝，说明是更上层的有效访问限制；
- **不能**只修 `data/models`，也不能只把 Low 标签当成唯一原因。

---

## 3. faster-whisper 与 Hugging Face 缓存路径

### 3.1 版本

```text
faster-whisper 1.2.1
huggingface_hub 已安装版本见当前环境
```

### 3.2 `WhisperModel` 如何使用 `download_root`

实际源码（安装包 `faster_whisper/transcribe.py`）：

```python
model_path = download_model(
    model_size_or_path,
    local_files_only=local_files_only,
    cache_dir=download_root,
    revision=revision,
    use_auth_token=use_auth_token,
)
```

因此：

```text
download_root
  → faster_whisper.utils.download_model(cache_dir=...)
  → huggingface_hub.snapshot_download(cache_dir=...)
```

`faster_whisper/utils.py` 中：

```python
if cache_dir is not None:
    kwargs["cache_dir"] = cache_dir
return huggingface_hub.snapshot_download(repo_id, **kwargs)
```

结论：

- `download_root` 控制 **模型快照缓存目录**；
- 模型文件（包括 `model.bin`）在该目录下生成；
- 它不是 HF_HOME 的同义词。

### 3.3 `HF_HOME` / `HF_HUB_CACHE` / `HUGGINGFACE_HUB_CACHE`

当前安装的 `huggingface_hub/constants.py`：

```python
HF_HOME = os.path.expandvars(
    os.getenv("HF_HOME", ...)
)
default_cache_path = os.path.join(HF_HOME, "hub")
HUGGINGFACE_HUB_CACHE = os.getenv("HUGGINGFACE_HUB_CACHE", default_cache_path)
HF_HUB_CACHE = os.path.expandvars(
    os.getenv("HF_HUB_CACHE", HUGGINGFACE_HUB_CACHE)
)
```

含义：

| 变量 | 作用 |
|---|---|
| `HF_HOME` | HF 缓存根，默认派生 `hub`、`xet`、Token 等 |
| `HUGGINGFACE_HUB_CACHE` | Hub 缓存的旧名称；仍被读取，作为 `HF_HUB_CACHE` 的 fallback |
| `HF_HUB_CACHE` | 显式 Hub 缓存路径，优先级更高 |
| `HF_XET_CACHE` | Xet 下载缓存路径 |

当前默认：

```text
HF_HOME           = C:\Users\MyPC\.cache\huggingface
HF_HUB_CACHE      = C:\Users\MyPC\.cache\huggingface\hub
HUGGINGFACE_HUB_CACHE = 同上
HF_XET_CACHE      = C:\Users\MyPC\.cache\huggingface\xet
```

### 3.4 `HF_XET_CACHE` 是否被识别

当前安装版本 `constants.py`：

```python
default_xet_cache_path = os.path.join(HF_HOME, "xet")
HF_XET_CACHE = os.getenv("HF_XET_CACHE", default_xet_cache_path)
HF_HUB_DISABLE_XET = _is_true(os.environ.get("HF_HUB_DISABLE_XET"))
```

结论：

- 当前版本识别 `HF_XET_CACHE`；
- 也读取 `HF_HUB_DISABLE_XET`；
- 但实际 Xet 是否完全按该变量写入，必须在设置环境后通过常量检查和下载日志确认。

### 3.5 会同时产生哪些缓存

一次模型下载可能同时产生：

1. **CTranslate2 模型快照**  
   `download_root` / `MODELS_DIR` 下：
   ```text
   models--Systran--faster-whisper-small/
     blobs/
     refs/
     snapshots/.../model.bin
   ```

2. **HF Hub 缓存**  
   `HF_HUB_CACHE` 下可能产生元数据、锁或临时文件。

3. **Xet 缓存/日志/临时文件**  
   `HF_XET_CACHE` 或 `HF_HOME` 下：
   ```text
   .../xet/...
   ```

因此不能只设置 `HF_HUB_CACHE`，也不能只设置 `download_root`。

### 3.6 项目 `MODELS_DIR`

`backend/app/core/config.py` 中：

```python
"MODELS_DIR": "models_dir",
```

`Transcriber`：

```python
self.model_root = Path(model_root or PROJECT_ROOT / "data" / "models")
...
download_root=str(self.model_root)
```

`VideoAnalysisService` 又传入：

```python
Transcriber(model_root=self.settings.models_dir)
```

结论：

- `MODELS_DIR` 是实际支持的环境变量；
- 设置 `MODELS_DIR` 后，新启动的 Python 进程会通过 `Settings` / `Transcriber` 使用新路径；
- **不需要修改源码**；
- 但必须在启动进程前设置，且 `get_settings()` 有缓存，运行中的进程不会热更新。

---

## 4. 修订后的最小修复目标

目标目录：

```text
E:\monkey-know\data\models\hf-cache
```

子目录：

```text
hf-cache
  ├─ models     # MODELS_DIR / download_root
  ├─ hub        # HF_HUB_CACHE / HUGGINGFACE_HUB_CACHE
  └─ xet        # HF_XET_CACHE
```

原则：

- 只修改这个新目录；
- 不修改 `data/models` 的原有 ACL；
- 不修改用户缓存；
- 不修改 `E:\`；
- 不删除既有模型文件；
- 不新增 SYSTEM/Administrators 的额外授权，除非实际运行账户不是当前用户；
- 使用 `Modify + DeleteSubdirectoriesAndFiles` 候选，而不是默认 FullControl；
- 如完整性/沙箱仍阻止，改用正常完整性 PowerShell，而不是放宽全盘权限。

---

## 5. ACL 修复方案

### 5.1 `/inheritance:r` 的实际作用

`icacls <dir> /inheritance:r`：

- 关闭该目录的 ACL 继承；
- **移除该目录上继承来的 DACL ACE**；
- 不删除该目录上显式设置的 ACE；
- 不改变所有者；
- 不改变审计 SACL；
- **不保证自动改变 Mandatory Integrity Label**，必须在执行后用 `icacls` 核实；
- 不影响父目录 ACL；
- 不影响其他目录。

因此父目录的 `Everyone Deny DC` 在继承被关闭后，不应再通过继承链复制到新目录；但父目录的遍历权限仍需要保留。

### 5.2 新目录的 Mandatory Label 是否会继承

新目录默认会继承父目录的 Mandatory Label。  
`/inheritance:r` 主要针对 DACL，不应假定它会自动移除完整性标签。

执行后必须检查：

```powershell
icacls 'E:\monkey-know\data\models\hf-cache'
```

如果输出仍有：

```text
Mandatory Label\Low Mandatory Level:... (NW)
```

则说明完整性标签仍在，不能仅凭 ACL 修改就声称写权限已修复。

### 5.3 最小权限：Modify 还是 FullControl

需要区分：

- 普通文件写入：`Modify` 通常足够；
- 删除非空临时目录：需要 `DeleteSubdirectoriesAndFiles`（`DC`）；
- `Modify` 是否包含 `DC` 不能假定为是；
- 若 Hugging Face 需要清理非空临时目录，**只给 `Modify` 可能仍失败**。

最小候选：

```text
Modify + DeleteSubdirectoriesAndFiles
```

而不是直接 FullControl。  
如果 `icacls` 的 `(M,DC)` 组合在当前系统上不被接受，或者验证仍失败，才在**这个专用目录**上回退到 `FullControl`；不要扩大到父目录。

### 5.4 是否需要 SYSTEM/Administrators

默认不需要为运行时添加额外授权。  
只授权：

```text
当前实际运行账户
```

如果服务由另一个账户运行，则授权那个账户，而不是盲目添加 SYSTEM/Administrators。  
Administrators 可以用于管理员备份/恢复，但不应作为应用运行的必要条件。

### 5.5 精确命令（未执行）

以下命令**本轮未执行**，且只作用于新目录。

```powershell
$cacheRoot = 'E:\monkey-know\data\models\hf-cache'
$user = 'CY-20240731IIWI\MyPC'

if (Test-Path -LiteralPath $cacheRoot) {
    throw "hf-cache 已存在，停止；先确认其来源，不要覆盖"
}

# 1. 只创建父目录
New-Item -ItemType Directory -Path $cacheRoot -Force | Out-Null

# 2. 备份新目录 ACL（此时尚未修改权限）
$backupDir = 'E:\monkey-know\data\repair-backups'
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $backupDir "hf-cache-acl-$stamp.txt"
icacls $cacheRoot /save $backup /t

# 3. 只关闭该目录的继承
icacls $cacheRoot /inheritance:r

# 4. 最小候选授权：Modify + DeleteChild
icacls $cacheRoot /grant:r "${user}:(OI)(CI)(M,DC)"
```

如果 `(M,DC)` 语法/行为验证不可用，可只对该专用目录使用：

```powershell
icacls $cacheRoot /grant:r "${user}:(OI)(CI)F"
```

但必须先确认 `M,DC` 不足，而不是默认使用 FullControl。

### 5.6 创建子目录

必须在 ACL 设置完成后创建：

```powershell
New-Item -ItemType Directory -Path (Join-Path $cacheRoot 'hub') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $cacheRoot 'xet') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $cacheRoot 'models') -Force | Out-Null
```

不要先建子目录再改父 ACL，否则子目录可能保留旧继承 ACE。

### 5.7 检查 ACL

```powershell
icacls $cacheRoot
icacls (Join-Path $cacheRoot 'hub')
icacls (Join-Path $cacheRoot 'xet')
icacls (Join-Path $cacheRoot 'models')
```

预期：

- 没有继承的 `Everyone Deny DC`；
- 只有当前运行账户的显式权限（以及必要的系统继承，若有）；
- 当前用户拥有足够创建/写入/删除非空目录的权限；
- Mandatory Label 的实际值被记录；
- 不使用 `Everyone` 或 `Authenticated Users` 作为新授权对象。

---

## 6. 使用正常完整性 PowerShell

如果当前 Low/受限进程仍然无法写入新目录，不应继续扩大 ACL，而应使用正常完整性级别运行项目。

### 6.1 推荐方式

在 Windows 桌面启动一个**普通 PowerShell/Windows Terminal**，使用与项目运行相同的用户：

```powershell
whoami
[System.Security.Principal.WindowsIdentity]::GetCurrent() |
  Select-Object Name,User
```

确认不是通过当前 Low 沙箱子进程启动。  
不要在 Low shell 中执行：

```powershell
Start-Process powershell
```

因为子进程通常继承当前完整性级别。

### 6.2 不建议

- 不建议用 `runas /trustlevel` 随意降级/提权；
- 不建议修改系统级权限；
- 不建议给 `E:\` 或 `C:\Users\MyPC` 放宽 ACL；
- 不建议为了下载模型关闭 Windows 安全机制。

---

## 7. 环境变量设置

在**将运行 API/Whisper 的同一个 PowerShell 会话**中设置：

```powershell
$cacheRoot = 'E:\monkey-know\data\models\hf-cache'

$env:MODELS_DIR              = Join-Path $cacheRoot 'models'
$env:HF_HOME                 = $cacheRoot
$env:HF_HUB_CACHE            = Join-Path $cacheRoot 'hub'
$env:HUGGINGFACE_HUB_CACHE   = Join-Path $cacheRoot 'hub'
$env:HF_XET_CACHE            = Join-Path $cacheRoot 'xet'
```

不要使用：

```powershell
setx
```

不要修改 `.env`、系统环境变量或源码。

验证路径：

```powershell
@'
import os
import huggingface_hub.constants as c
print('MODELS_DIR', os.environ.get('MODELS_DIR'))
print('HF_HOME', c.HF_HOME)
print('HF_HUB_CACHE', c.HF_HUB_CACHE)
print('HUGGINGFACE_HUB_CACHE', c.HUGGINGFACE_HUB_CACHE)
print('HF_XET_CACHE', c.HF_XET_CACHE)
'@ | E:\monkey-know\.venv\Scripts\python.exe -
```

预期：

```text
MODELS_DIR            = E:\monkey-know\data\models\hf-cache\models
HF_HOME               = E:\monkey-know\data\models\hf-cache
HF_HUB_CACHE          = E:\monkey-know\data\models\hf-cache\hub
HUGGINGFACE_HUB_CACHE = E:\monkey-know\data\models\hf-cache\hub
HF_XET_CACHE          = E:\monkey-know\data\models\hf-cache\xet
```

如果任何一个仍然指向 `C:\Users\MyPC\.cache` 或其他用户目录，停止，不要下载。

---

## 8. 修复前检查

执行任何 ACL 修改前：

1. 确认 `hf-cache` 不存在；若存在，停止并确认来源；
2. 记录 `data/models` 当前 ACL；
3. 记录现有模型文件列表；
4. 确认 `model.bin` 仍缺失；
5. 确认 `data/models` 中的 `tmp*` 不删除；
6. 确认当前用户/完整性；
7. 确认可在目标位置创建、写入、读取、重命名、删除测试文件；
8. 确认 `C:\Users\MyPC\.cache` 不是唯一 HF 缓存路径。

---

## 9. 修复后验证

### 9.1 文件权限

在 `hf-cache` 中创建唯一测试目录：

```powershell
$d = Join-Path $cacheRoot 'perm-test'
New-Item -ItemType Directory -Path (Join-Path $d 'nested') -Force | Out-Null
'ok' | Set-Content -LiteralPath (Join-Path $d 'nested\a.txt')
Get-Content -LiteralPath (Join-Path $d 'nested\a.txt')
Rename-Item -LiteralPath (Join-Path $d 'nested\a.txt') -NewName 'b.txt'
Remove-Item -LiteralPath $d -Recurse -Force
```

预期：

- 创建、写入、读取、重命名成功；
- 非空目录删除成功；
- 没有权限错误。

### 9.2 缓存路径

检查：

```powershell
foreach ($p in @(
  $cacheRoot,
  (Join-Path $cacheRoot 'hub'),
  (Join-Path $cacheRoot 'xet'),
  (Join-Path $cacheRoot 'models')
)) { "$p exists=$(Test-Path -LiteralPath $p)" }
```

预期目录均存在。

### 9.3 模型下载后的文件

下载 `small` 后：

```powershell
$snap = 'E:\monkey-know\data\models\hf-cache\models\models--Systran--faster-whisper-small\snapshots'
Get-ChildItem $snap -Recurse -File | Select-Object FullName,Length
Get-ChildItem $snap -Recurse -File -Filter 'model.bin'
```

预期：

- `model.bin` 存在；
- 文件大小合理；
- 不应再写回用户缓存；
- HF/Xet 缓存目录在项目内。

### 9.4 最后才启动 Whisper

只有模型完整后，才允许：

```python
Transcriber._load()
```

并验证：

- 模型加载成功；
- `last_info` 有语言/时长；
- 转录片段非空；
- 不再出现权限异常。

---

## 10. 回滚

### 10.1 新增目录的回滚

只有在确认 `hf-cache` 没有需要保留的模型文件后：

```powershell
Remove-Item -LiteralPath 'E:\monkey-know\data\models\hf-cache' -Recurse -Force
```

不要删除：

```text
E:\monkey-know\data\models\models--Systran--faster-whisper-small
E:\monkey-know\data\models\tmp8f7pi5ee
```

### 10.2 ACL 回滚

如果修改过 `hf-cache` ACL，恢复备份：

```powershell
icacls 'E:\monkey-know\data\models\hf-cache' /restore $backup
```

如果备份来自 `data/models` 而不是新建目录，必须先确认备份路径，再恢复；不要对父目录做未经备份的 ACL 修改。

### 10.3 环境变量回滚

关闭当前 PowerShell，或：

```powershell
Remove-Item Env:MODELS_DIR -ErrorAction SilentlyContinue
Remove-Item Env:HF_HOME -ErrorAction SilentlyContinue
Remove-Item Env:HF_HUB_CACHE -ErrorAction SilentlyContinue
Remove-Item Env:HUGGINGFACE_HUB_CACHE -ErrorAction SilentlyContinue
Remove-Item Env:HF_XET_CACHE -ErrorAction SilentlyContinue
```

不要使用 `setx` 回写系统环境。

---

## 11. 仍然存在的不确定因素

1. **`M,DC` 的实际组合语义**
   - 需要在独立目录实测；
   - 如果 `Modify` 不包含删除子目录权限，必须确认 `DC` 是否生效；
   - 失败时才考虑该专用目录的 FullControl，不扩大到父目录。

2. **`/inheritance:r` 是否改变 Mandatory Label**
   - 不能假定它会移除完整性标签；
   - 执行后必须用 `icacls` 读取；
   - 如果标签仍为 Low NW 且实际写失败，应改用正常完整性进程，而不是继续扩大 DACL。

3. **当前受限令牌/沙箱策略**
   - DACL 中当前用户本应可写，但实际低完整性探针失败；
   - 说明还有沙箱/令牌层面的限制；
   - 不能仅凭 DACL 判断已修复。

4. **Xet 实际写路径**
   - 当前版本识别 `HF_XET_CACHE`；
   - 仍需在环境变量设置后检查常量与实际下载临时文件；
   - 不能仅凭文档声称已修复。

5. **HF_HUB_CACHE 与显式 `cache_dir`**
   - `WhisperModel` 显式传 `cache_dir=download_root`；
   - 模型文件最终由 `MODELS_DIR` 控制；
   - `HF_HUB_CACHE` 不一定是模型文件位置。

6. **旧模型缓存不完整**
   - `model.bin` 仍缺失；
   - 旧 `tmp*` 目录仍在；
   - 本方案不删除、不移动、不覆盖；
   - 新缓存与旧缓存分离。

7. **网络/Xet 本身**
   - 权限修复后仍可能存在 SSL、网络或 Xet 服务问题；
   - 这些不能通过 ACL 修复。

---

## 12. 修订后的最终建议

1. 不要在 `data/models` 上直接使用 `FullControl` 或递归授权。
2. 建立**独立**的 `data/models/hf-cache`。
3. 只对 `hf-cache` 关闭继承并授权当前运行账户；优先 `Modify + DeleteChild`，不足才用 FullControl。
4. 不添加不必要的 SYSTEM/Administrators 授权。
5. 先创建父目录、改 ACL、再创建子目录。
6. 在正常完整性 PowerShell 中执行下载；Low 进程写入 Low 目录在完整性策略上本应允许，实际限制来自组合 DACL/沙箱，不能只看 `NW`。
7. 设置当前进程的 `MODELS_DIR`、`HF_HOME`、`HF_HUB_CACHE`、`HUGGINGFACE_HUB_CACHE`、`HF_XET_CACHE`。
8. 验证所有常量路径都在项目内且可写后，才允许下载模型。
9. 保留 `data/models` 旧缓存，不删除、不移动。

本轮没有执行任何 ACL 修改、缓存目录创建/删除、模型下载、Whisper/ffmpeg/AI 调用、源码/配置/`.env` 修改或 Git 操作。
