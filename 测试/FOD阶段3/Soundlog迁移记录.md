# 阶段 3 · Soundlog 迁移与验证记录

2026-12-25 16:15，当前 Mac。按用户确认，使用未加密的外置硬盘 `/Volumes/QQ移动硬盘/aidata` 按阶段 3 顺序推进，本轮仅迁移 Soundlog，Farmland 与 FarmersMemory 保持原目录不变。

## 1. 独立备份与空目录恢复抽验

- 备份位置：`/Volumes/QQ移动硬盘/aidata/backups/2026-12-25/`（USB 外置物理盘 APFS，Volume UUID `94387EBA-CB3A-408A-97C3-2D6F7CAD08E1`，未开启磁盘加密）。
- 已完成 9 类备份：Soundlog、Farmland、FarmersMemory 三模块及云日志（20 文件）、归档程序（19 文件）、启动项（2 文件）、配置（27 文件）、本地模型（99 文件）、外部专业原件（6,104 文件，跳过并记录 10 个失效 PDF 链接）。
- 已留存旧版正式程序到 `/Volumes/QQ移动硬盘/aidata/backups/2026-12-25/old-programs/`（旧版 `SoundlogCLI`、`Farm One Day.app`、`Soundlog.app`）。
- 从外置盘恢复到本机临时空目录的抽验全部通过（回执见 `/Volumes/QQ移动硬盘/aidata/backups/2026-12-25/restore-verification.json`）：
  - 10 个模块 SQLite 数据库全部通过 SHA-256 核对与 `pragma integrity_check`（`ok`）。
  - 归档录音样本 `20261107070318.mp3` 通过哈希校验与 `ffmpeg` 开头 3 秒解码。
  - 工作日结样本 `2026-12-25.md` 通过哈希校验与正文读回。
  - 真实外部 PDF 样本（8 页）通过哈希校验与第 7 页渲染。

## 2. 正式程序更新与验证

- 重新编译正式 Release `SoundlogCLI`（SHA-256 `1187a7fd92dfcdd3c589db461515bc1d65af5d5412b92c89ba43cf8ea045d257`），通过 [命令行验证](../FOD三期/命令行验证.json)，`productionPath: true`，压缩明细续跑、还原、重复检查及符号链接拦截全部通过。
- 重新构建 `界面/应用/Farm One Day.app` 并通过 `codesign --verify --deep --strict`。
- 修复 `fod_storage.py`（三模块同步更新并通过 8 项二期存储测试）：忽略 macOS 访达自动生成的 `.DS_Store`，避免查看备份目录后触发恢复哈希校验失败。

## 3. Soundlog 迁移与实测结果

- 停写旧版 `Soundlog.app` 与 `local.soundlog.mount-monitor` 后，从外置盘备份经 `fod_storage.py restore` 恢复到 `/Volumes/QQ移动硬盘/aidata/soundlog`，逐文件 SHA-256 校验通过。
- 通过 `fod_storage.py select /Volumes/QQ移动硬盘/aidata/soundlog` 完成正式登记。
- 实测结果：
  - `fod_storage.py show`：Soundlog 指向 `/Volumes/QQ移动硬盘/aidata/soundlog`；Farmland 与 FarmersMemory 仍在原本地目录。
  - 冷启动 `Farm One Day.app`（工作台版本 18）：`/api/health` 200、`/api/fod/storage` 三模块均 `ready`、`/api/fod/tasks` 正常、`/api/products` 读出 44 天交付记录。
  - 跨日搜索 `/api/delivery-search?q=磁浮` 返回 200（24 条命中）。
  - 原音回听 `/api/audio?id=ev-e707c71dc28b20aac4d5511c` 通过 SHA-256 校验，Range 请求返回 `206`（`audio/mpeg`）。
- 本机原 Soundlog 数据目录未删除，按计划至少保留 7 天。

## 4. 真机发现与待处理项

1. **后台录音笔监听 `local.soundlog.mount-monitor` 受 macOS 权限拦截**：`launchd` 不允许把日志直接输出到 `/Volumes/...`，且后台 `/usr/bin/python3` 读取 `/Volumes/QQ移动硬盘/aidata/soundlog/.fod-data.json` 时报 `PermissionError: Operation not permitted`（macOS 可移动宗卷权限限制）。已暂先卸载该监听任务避免每 10 秒循环报错。待在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」授权 Python 后可重新加载。
2. **未开启磁盘加密**：按用户确认使用未加密外置盘，FOD 设置页的加密备份校验将继续显示未通过，不影响当前读写。
3. **观察期**：Soundlog 进入两个正常任务周期观察，通过后再依次迁移 Farmland 与 FarmersMemory。
