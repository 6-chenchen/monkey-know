# Whisper 缓存 ACL 修复执行报告

> 项目：`E:\monkey-know`  
> 执行时间：2026-12-09  
> 性质：执行前置检查后**阻断**。未创建目录、未修改 ACL、未修改旧缓存、未下载模型、未启动 Whisper、未调用 ffmpeg/AI、未修改环境变量/源码/配置/`.env`、未执行 Git 操作。  
> 报告路径：`docs/whisper-cache-acl-repair.md`

---

## 1. 执行结论

**本次未执行 ACL 修复。**

原因：

```text
当前 PowerShell / Python 工具进程仍运行在 Low Mandatory Level。
```

根据任务要求：

> 如果当前进程仍然是 Low Mandatory Level，停止执行权限修复，要求使用正常完整性 PowerShell 重新运行。

因此：

- 未创建 `E:\monkey-know\data\models\hf-cache`；
- 未执行 `/inheritance:r`；
- 未执行任何 `/grant` 或 `/grant:r`；
- 未修改 `data/models` 或任何父目录 ACL；
- 未创建备份文件；
- 未创建 `hub`、`xet`、`models` 子目录；
- 未执行权限测试；
- 未下载模型；
- 未启动 Whisper。

---

## 2. 账号与完整性检查

### 2.1 当前账户

```text
CY-20240731IIWI\MyPC
SID: S-1-5-21-1683392420-494748667-3415810494-1001
```

与任务要求一致。

### 2.2 当前完整性级别

```text
Mandatory Label\Low Mandatory Level
SID: S-1-16-4096
```

**不满足正常完整性 PowerShell 的前置条件。**

---

## 3. 目标目录与旧缓存状态

### 3.1 目标目录

```text
E:\monkey-know\data\models\hf-cache
```

检查结果：

```text
exists = false
```

没有被创建，因此不存在覆盖或清理风险。

### 3.2 旧模型缓存

```text
E:\monkey-know\data\models\models--Systran--faster-whisper-small
```

仍然存在，未被删除、移动或修改。

当前文件：

| 文件 | 大小 |
|---|---:|
| `blobs/7818adb6de9fa3064d3ff81226fdd675be1f6344` | 2,203,239 |
| `blobs/c9074644d9d1205686f16d411564729461324b75` | 459,861 |
| `blobs/e5047537059bd8f182d9ca64c470201585015187` | 2,370 |
| `refs/main` | 40 |
| `snapshots/536b.../config.json` | 2,370 |
| `snapshots/536b.../tokenizer.json` | 2,203,239 |
| `snapshots/536b.../vocabulary.txt` | 459,861 |
| `trees/536b....json` | 867 |

`model.bin` 仍然缺失。  
旧 `tmp*` 目录未删除、未移动。

---

## 4. ACL 修改前后对比

### 修改前

**没有执行任何 ACL 修改**，因此没有“修改后”的 ACL 状态。

没有执行：

- `icacls ... /inheritance:r`
- `icacls ... /grant`
- `icacls ... /grant:r`
- `icacls ... /setowner`
- `icacls ... /setintegritylevel`
- 父目录 ACL 修改

### 修改后

**无变化。**

没有备份文件，也没有可回滚的 ACL 变更。

---

## 5. 目录创建结果

未创建：

```text
E:\monkey-know\data\models\hf-cache
E:\monkey-know\data\models\hf-cache\models
E:\monkey-know\data\models\hf-cache\hub
E:\monkey-know\data\models\hf-cache\xet
```

因此没有产生任何新缓存目录或测试文件。

---

## 6. 权限测试结果

**未执行。**

因为修复尚未开始，创建测试目录/文件没有意义，而且当前 Low 进程本身无法代表正常完整性运行环境。

没有执行以下测试：

- 创建嵌套目录；
- 创建文件；
- 写入；
- 读取；
- 重命名；
- 删除文件；
- 删除非空子目录。

---

## 7. 备份与回滚

### 7.1 备份

未创建 ACL 备份。  
原因：未修改 ACL，且当前进程不满足执行条件。

### 7.2 回滚

**无需回滚。**

没有修改：

- `E:\monkey-know` ACL；
- `E:\monkey-know\data` ACL；
- `E:\monkey-know\data\models` ACL；
- `C:\Users\MyPC` ACL；
- 任何目录权限；
- 任何旧模型文件。

### 7.3 如后续在正常 shell 中执行修复

回滚原则保持为：

1. 只对新建的 `hf-cache` 做 ACL 修改；
2. 修改前保存该目录 DACL；
3. 使用 `icacls ... /restore <备份文件>` 恢复；
4. 不删除、不移动旧模型缓存；
5. 不对 `data/models` 或父目录执行 restore；
6. 不删除 `model.bin` 所在旧目录（虽然当前仍缺失）；
7. 不删除旧 `tmp*` 目录。

---

## 8. 为什么必须使用正常完整性 PowerShell

### 8.1 当前问题

当前进程：

```text
Low Mandatory Level
```

即使创建目录并修改 ACL，当前进程本身也处于低完整性/受限环境。  
在修复执行前，应该先以正常完整性运行，避免：

- ACL 修改失败；
- 创建目录后仍无法写入；
- 下载阶段再次出现 `os error 5`；
- 把沙箱限制误判为目录 ACL 问题。

### 8.2 建议操作

请不要从当前 DSH 低完整性 shell 派生 PowerShell 子进程，因为子进程通常会继承 Low Mandatory Level。

请在 Windows 桌面正常启动：

- Windows PowerShell；
- PowerShell 7；
- Windows Terminal 中的普通 PowerShell。

不要使用“以管理员身份运行”来绕过问题；管理员会改变令牌和权限，不是最小验证方式。  
应以当前普通用户 `CY-20240731IIWI\MyPC` 运行。

### 8.3 进入正常 shell 后先验证

```powershell
whoami
[System.Security.Principal.WindowsIdentity]::GetCurrent() |
  Select-Object Name,User

whoami /groups | findstr /i "Mandatory Label"
```

预期：

```text
Mandatory Label\Medium Mandatory Level
```

或至少不是：

```text
Mandatory Label\Low Mandatory Level
```

只有当完整性级别正常后，才继续执行 ACL 修复方案。

---

## 9. 下一次执行前必须重新检查

在正常完整性 PowerShell 中重新执行：

1. 当前账户为：

```text
CY-20240731IIWI\MyPC
```

2. 当前不是 Low Mandatory Level。
3. `E:\monkey-know\data\models\hf-cache` 不存在。
4. 旧模型缓存仍存在。
5. 旧缓存文件列表和大小与本次记录一致。
6. `model.bin` 仍未生成。
7. 不删除、不移动旧缓存。
8. 创建新目录前保存新目录原始 DACL。
9. 单独记录新目录 Mandatory Label 和 Owner。
10. 备份文件放在项目内独立目录，且内容非空。

---

## 10. 是否可以进入下一阶段

**当前不可以。**

阻断条件：

```text
当前进程仍为 Low Mandatory Level
```

必须满足：

```text
正常完整性 PowerShell
+ 当前账户 CY-20240731IIWI\MyPC
+ hf-cache 不存在
+ 旧缓存未变
```

然后才能执行：

```text
创建 hf-cache
→ 保存 DACL/Label/Owner
→ /inheritance:r
→ 仅授权当前账户
→ 创建 hub/xet/models
→ 权限实测
→ 备份/回滚验证
```

完成以上步骤后，才可以考虑模型下载；本次不进行模型下载。

---

## 11. 当前未执行事项确认

- 未下载模型；
- 未启动 Whisper；
- 未调用 ffmpeg；
- 未调用 DeepSeek；
- 未设置环境变量；
- 未修改 `.env`、源码、配置；
- 未删除或移动旧模型缓存；
- 未修改父目录 ACL；
- 未执行 Git add/commit/push；
- 未创建任何缓存目录或测试文件；
- 未输出任何密钥。
