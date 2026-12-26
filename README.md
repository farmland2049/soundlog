# soundlog: 本地随身录音 AI 智能分析与记忆系统

> **核心使命**：构建一套**完全本地离线、隐私安全、硬件无关的音频智能系统**，让日常使用的**普通录音笔**（或任意录音设备）直接拥有并超越当前市面热门 AI 录音/记录/记忆设备（如 Plaud Note、Limitless Pendant、OMI）的核心智能能力。

**打开工作台：双击 [Farm One Day.app](界面/应用/Farm%20One%20Day.app)**。默认打开每日简报。工作日志从记忆库找线索并回查可读原件，按所选日期自动补写。月度日志直接编辑坚果云 Markdown，工作日志页面可打开 Obsidian「工作管理」库。兼容入口为[启动Soundlog.command](启动Soundlog.command)，用法见[工作台说明](界面/README.md#farm-one-day)。

**开始处理：** 在工作台「设置 → Soundlog」点「开始处理录音」，或运行 `python3 scripts/soundlog_pipeline.py start`。入口完成本机转写、环境声分类、说话人分离、原文对齐及按天归档。

**外部存储接入时处理：** 在工作台「设置 → Soundlog → 录音来源」启用接入自动处理，并填写录音存储的 `/Volumes/卷名/目录`。macOS 登录后的挂载监听器会打开桌面应用并启动处理。首次安装见[录音来源设置](界面/README.md#录音来源设置与前置导入2026-11-17)。

**查找项目文件：打开[项目目录](_index.md)**。按程序与流程、当前成果与交付、本机存储查找。逐字稿和正式交付分别从各自的索引进入。

### Skill使用形式：soundlog

在支持本地 skill 的 agent 中调用 `$soundlog 开始处理录音`，即可处理收件箱并按天归档。查看进度使用 `status`，录音问答按所问范围单独执行。

可维护的skill源码在[skills/soundlog/SKILL.md](skills/soundlog/SKILL.md)，依赖现有Soundlog仓库与本机音频环境。本机安装在`~/.codex/skills/soundlog`，链接回仓库这一份源码。另一台机器可将该目录链接到相应agent的技能目录；若单独复制skill，则通过`SOUNDLOG_ROOT`指定有效Soundlog仓库。定位辅助脚本不会处理音频，显式路径无效时直接报错，不退回其他项目。

当前可用的 A—F 功能、入口与实测边界见[功能使用与验收](资料/A-F功能使用与验收.md)。当前语义提炼使用agent，音频引擎在本机运行；全链断网自治仍是后续目标。

---

## 为什么做 soundlog？

市面上现有的 AI 录音设备（如 Plaud Note/NotePin、Limitless 等）展示了强大的场景：将日常交谈与会议自动转化为日程、总结、思维导图与个人记忆。然而，它们普遍存在无法忽视的局限：
1. **严重的隐私与保密风险**：全天私密对话、商务会议、医疗健康或家庭生活录音被强制上传至第三方商业云端；
2. **昂贵的专用硬件绑定与订阅税**：硬件售价高昂，且每月需支付高额的云端转写/LLM 订阅费用；
3. **断网与续航受限**：受制于手机蓝牙流式传输或轻薄硬件的电池容量。

**soundlog 的破局方案**：
* **硬件无关 (Hardware-Agnostic)**：您可以使用手头已有的任何普通录音笔（如索尼、飞利浦或平价 USB 录音笔）。它们拥有长达数十小时的强劲续航、物理独立开关与充裕存储。
* **本地音频处理与数据主权**：音频引擎在 Apple Silicon（Mac M 系列）本机运行，原始音频不上传；当前语义阶段使用agent能力，不能据此承诺文字全链离线。实测吞吐达 **50x 实时倍速**（25 小时录音仅需约 30 分钟）。
* **多模态场景感应 (Multimodal Acoustics)**：不仅做语音转字，更原生融合 **168+ 类环境声音分类**（行车、打字、进餐、欢笑等），为大模型还原真实的物理情境证据。
* **跨切片全天连续场景重构**：彻底打破录音笔每 3 小时一段的生硬硬件物理截断，基于自然交谈停顿（90 秒无语音）自动将全天录音缝合为高密度的**连续生活/工作实体场景剧本**。

---

## 历史底座路线图（最新功能状态见使用与验收）

- [x] **第一阶段：本地离线分析底座与连续场景构建（已完成）**
  - [x] 纯 Foundation 无时区严格时间戳映射核心；
  - [x] 苹果原生 SpeechAnalyzer 中文转写管线；
  - [x] SoundAnalysis 168+ 类环境声事件分类与流式候选；
  - [x] FluidAudio 0.17.7 离线说话人聚类与区间候选对齐；
  - [x] 自动化收纳与归档流水线（`scripts/process-inbox.sh`）；
  - [x] 跨文件每日场景全景提炼器（`scripts/build_daily_scenes.py`，字数覆盖率 99.7%+）；
  - [x] 87 项跨平台单元测试与 Mac 实体机验证。
- [ ] **第二阶段：市面 AI 录音/记忆设备对标调研与功能规划（进行中）**
  - [x] 调研 Plaud Note、Limitless、OMI、Screenpipe 等硬件与开源生态架构；
  - [x] 梳理高阶功能需求（生活日志、待办提取、思维导图、记忆库 RAG、画像推断）；
  - [ ] 制定普通录音素材对接本地/外部大模型的落地实现方案。
- [ ] **第三阶段：高阶 AI 智能与记忆体落地（规划中）**
  - [ ] 全天活动轨迹与日程自动复盘（Daily Journal）；
  - [ ] 会议纪要、待办事项（Action Items）与承诺提醒自动提取；
  - [ ] 个人记忆库问答与语义检索（Ask My Memory / Audio RAG）；
  - [ ] 个人与常接触人物的声纹绑定与画像演进。

---

## 项目文档

- [需求说明](需求说明.md)：当前功能范围与时间轴、观测/推断边界。
- [项目状态](PROJECT_STATUS.md)：当前验证进展与阶段成果。
- [当前产品目标与迭代开发测试计划](资料/产品目标与迭代开发测试计划.md)：总体功能、下一版范围、测试门槛和后续顺序。
- [内容价值标准](资料/2026-11-13-产品功能与内容价值标准.md)：按目标功能判断高价值内容，独立记录可信度与归属。
- [生成前语义验收流程](资料/语义验收流程.md)：冻结24例金标准与8例留出集，按信息点、引文支持和严重错误评分。
- [历史第三阶段功能开发计划（2026-11-11）](资料/2026-11-11-市面AI录音设备功能与GitHub开源项目调研/后续功能开发计划.md)：对标 Plaud/Limitless 与融合 Mem0 + Basic Memory 的全景落地规划。
- [AI录音设备与开源生态调研报告](资料/2026-11-11-市面AI录音设备功能与GitHub开源项目调研/市面AI录音设备与开源生态调研报告.md)：市面标杆（Plaud/Limitless）与 GitHub 开源生态深度分析。
- [每日场景大模型素材库](产出/大模型分析素材/每日场景/README.md)：已生成的每日高密度场景剧本及 JSON 索引。
- [本地草稿试验与进度边界](资料/本地功能草稿试验.md)：已有模型的离线试验结果、未通过质量项及真实进度查询。
- [四类功能提炼](资料/四类功能提炼.md)：日记、纪要、待办和学习笔记的材料导出、证据校验、局部试验及结果阅读。
- [新版素材与原文检索](资料/场景素材与原文检索.md)：独立快照、完整逐句来源、关键词回查及故障状态。
- [输出格式](资料/输出格式.md)：共同时间轴及首版结果字段约定。
- [技术调研综述](资料/2026-11-09-Mac本地环境音与说话人识别/综合调研.md)：本地候选路线及公开证据限制。

公开仓库：[farmland2049/soundlog](https://github.com/farmland2049/soundlog)。

---

## 本地阅读页面

运行 `python3 scripts/soundlog_web.py`，在浏览器中打开终端显示的本机地址；按 Ctrl+C 停止。页面可按日期和栏目浏览候选、按主题查看、展开原文并查看同一音频的相邻转写，也可按关键词检索单日或当前选择的全部日期。它只监听本机回环地址，使用一次性访问路径，不提供上传或写入操作；待办性质和期限均为历史录音信息，不代表当前状态。

## 本地结果入口

```bash
python3 scripts/soundlog.py status
python3 scripts/soundlog.py inbox
python3 scripts/soundlog.py process
python3 scripts/soundlog.py view 2026-11-10 journal
python3 scripts/soundlog.py search 关键词 --date 2026-11-10
python3 scripts/soundlog.py context 2026-11-10 证据ID
```

`process` 运行现有录音流水线，成功处理的源文件会移动到已归档目录；`inbox` 只检查。`view` 输出已校验的阅读版路径，`search` 并列返回原文与候选；关键词检索不是自然语言问答。`context` 根据搜索结果中的证据 ID，显示经过哈希校验的原文及同一录音的相邻转写。入口读取本机当前选择清单，未选择完整结果时会报错。

## 快速使用

### 1. 日常随身录音一键处理流水线（推荐）

平时只需将录音笔内的录音文件拷贝至 `录音/待处理/`（文件名格式如 `20261108153711.mp3`），然后执行：

```bash
python3 scripts/soundlog_pipeline.py start
```

脚本调用本机音频引擎完成四项处理，将成功处理的原音移至 `录音/已归档/`，并更新 `产出/每日录音归档/latest.json`。索引按日期定位带哈希的证据版本，保留逐句原文、声学事件、说话人时间线及其底层产物引用。

---

### 全部录音原文检索（新版）

```bash
python3 scripts/build_daily_scenes.py
python3 scripts/search_recordings.py 轮胎 --date 2026-11-07
```

生成器复用现有运行产物，保留所有长短发言和声学候选；原文检索覆盖未提炼为记忆的内容。新版按文件限定匿名标签，片段、声学候选与现实活动分开。详见[新版素材与原文检索](资料/场景素材与原文检索.md)。

### 2. 底层 CLI 命令说明

`swift run SoundlogCLI manifest --input <文件或目录> --output-dir <输出根目录>`可生成输入清单。`swift run SoundlogCLI transcribe --input <文件或目录> --output-dir <输出根目录> [--run-dir <已有运行目录>] [--param locale=zh-CN]`用于苹果转写入口。不给`--run-dir`时会在输出根目录创建新的独立运行目录；续跑时传回同一运行目录。Apple Speech适配器已在 macOS 27.2 上构建通过，并对一份长录音完成本机处理；文字质量未经人工核验。Linux会明确报平台不支持并以非零状态退出。

`swift run SoundlogCLI sound-events --input <文件或目录> --output-dir <输出根目录> [--run-dir <已有运行目录>] [--param confidenceThreshold=0.3] [--param minimumEventDurationSeconds=0.5] [--param mergeGapSeconds=0.5]`对每个文件生成 `sound-events.json` 与 `sound-event-windows.ndjson`。摘要保存合并事件、元数据和候选 sidecar 引用；NDJSON 每行保存一个窗口的原始候选，事件索引可用 `SoundEventWindowReader` 回查。阈值范围为 0–1；最短事件时长和合并间隔须为非负秒数，非法参数会报错。真实录音效果与人工误报/漏报抽查仍待验证。

需要一次运行三类分析时，使用 `swift run SoundlogCLI process --input <文件或目录> --output-dir <本机产出目录> [--param locale=zh-CN] [--param confidenceThreshold=0.3] [--param minimumEventDurationSeconds=0.5] [--param mergeGapSeconds=0.5] [--param identityLibrary=<身份库路径>] [--param identityThreshold=0.8]`。每个录音在同一结果目录内生成 `raw.json`、`sound-events.json`、`sound-event-windows.ndjson`、`speaker-timeline.json`、`speaker-aligned-transcript.json/.md`、转写`status.json`及汇总运行状态的`processing-status.json`；若传入 `--param identityLibrary`，还会进一步提取匿名说话人声纹特征并比对只读身份库，在对应目录写出 `speaker-identities.json`。三条识别管线独立执行并分别记录状态；逐字稿与说话人关联按区间时间重叠生成候选，不拆分原转写片段。重复指定同一`--run-dir`时，各模块按源/引擎/参数指纹及产物校验续跑；旧版内嵌窗口产物缺少 sidecar 时会重跑一次；processing-status 缓存产物字节数、纳秒 mtime 和 SHA-256，状态文件自身不进入清单哈希。模块状态另记录执行前后 RSS 与进程峰值。

若未提供 `--param identityLibrary`，`speakerIdentities` 模块将被跳过并在 `processing-status.json` 中记为 `skipped`。传入身份库时：
- 只读加载身份库文件，若文件不存在则视为空库；流程绝不自动登记、采集或写入任何新身份或真实声纹。
- 比对结果以原始相似度（raw similarity score，非概率）记录已确认身份或未知状态。
- **Mock 模式**：使用 `MockSpeakerEmbeddingExtractor` 根据文件哈希与说话人编号生成确定性伪向量（标识含 `mock`），在 Linux 上可完整跑通流程。
- **Mac 原生实现与待验证事项**：Mac 上使用 `FluidAudioSpeakerEmbeddingExtractor`（受 `#if os(macOS) && canImport(FluidAudio)` 保护）；本适配器为 **Mac 专用，目前未在 Mac 实体机验证真实模型推理 API**，代码中保留骨架并在调用时抛出明确的“Mac 待实现/待验证”错误，真实模型对接留待后续 Mac 环境调试。非 Mock 模式下的 Linux 运行环境如实记录 `unsupported`。单个模块失败不会导致整批批处理中断。

首次在本机安装固定的离线说话人模型时，显式运行 `swift run SoundlogCLI speaker-models install`。此命令从固定版本模型仓库下载、校验权重与署名/来源文件，并加载模型但不处理录音；当前本机回执为 revision `df2625ac79a7ac6b65ad868fee6d80f320da4232`，21 项固定资产共 21,599,417 字节。FluidAudio 0.17.7 要求 macOS 14 或更高版本。SwiftPM 解析该包时还会下载其声明的 Nemo 二进制工件，即使 Swift 6.2 清单关闭了 traits；它与说话人模型分开，保存在忽略的 `.build/` 中。`bash scripts/mac-verify.sh --simulate-missing-model` 使用临时空模型目录进行缺失模型模拟，不删除或更改真实模型缓存；Linux 会在报告中记录 FluidAudio unsupported。

对文件执行匿名说话人分离：`swift run SoundlogCLI speaker-diarize --input <音频文件或目录> --output-dir <本机产出目录>`。每个输入生成 `speaker-timeline.json`，用文件名起始钟表时间映射绝对时间，不添加时区。编号仅在单个文件内有效，不是身份；当前示例运行的准确性尚未人工评价。

Mac 一键合成验证：`bash scripts/mac-verify.sh`。脚本依次运行 `swift build`、`swift test`，生成 1 秒静音 WAV 并调用 `process`，把版本、测试数及各模块状态写到 `/tmp/soundlog-mac-verify.md`；可用 `SOUNDLOG_VERIFY_REPORT=/path/to/report.md` 指定位置。Linux 也可执行，报告按实际结果记录模块状态和退出码。脚本不使用真实录音、不下载模型；Mac 若已安装说话人模型，合成流程会从本机缓存加载它；缺少模型时，状态会记录失败原因。

综合分析的单段阅读稿统一为 `speaker-aligned-transcript.md`，按天归档保存在 `产出/每日录音归档/`。独立转写命令仍提供 `transcript.md`。综合分析另外生成 `run-manifest.json`。稿件中的说话人标签是匿名时间重叠候选，不代表身份确认；无候选显示“未匹配”。清单记录源哈希、模块状态/指纹、产物哈希、覆盖缺口和首中尾抽样；其中“覆盖”仅指转写覆盖。当前从 WAV、MP3、M4A 容器读取时长：WAV读取data chunk，MP3优先使用Xing/Info或VBRI帧数并按整数样本数扫描回退，M4A读取mvhd/mdhd。损坏或不支持的输入会在清单中保留失败原因并将时长及覆盖报告置空。MP3帧扫描按采样率累计整数样本数，避免长文件的浮点累加漂移。

每次 `process` 批量运行结束均在运行目录下生成 `<运行目录>/记录/整理验收.json`，汇总运行时间、输入路径、是否 mock、文件总数、成功数、失败数、每个文件状态及失败原因。整批有文件失败时 CLI 返回非零退出码，但验收记录与已完成产物照样写出。

Linux 开发或无原生模型环境下，可通过环境变量 `SOUNDLOG_MOCK_ENGINES=1` 或 CLI 参数 `--param engines=mock` 开启 Mock 模式。开启时使用 Mock 假引擎运行转写、声音分类和说话人分离（产物引擎标识包含 `mock`），Mock 引擎会真实读取并校验音频文件容器和时长，损坏或无法读取时如实报错失败。不开 mock 时行为与原生一致（Linux 记录 unsupported，Mac 使用真引擎）。

## Mac 上批量导入测试

在 Mac 实机上批量处理录音文件的完整步骤如下：

### 1. 编译 release 版本

```bash
swift build -c release
```
编译产物位于 `.build/release/SoundlogCLI`。

### 2. 首次安装离线说话人模型（仅需执行一次）

```bash
.build/release/SoundlogCLI speaker-models install
```
该命令会自动从固定模型仓库下载并校验权重文件至本机缓存，后续运行无需联网。

### 3. 处理整个录音文件夹

将需要处理的录音（支持 wav/mp3/m4a 等格式，文件名格式推荐类似 `20261110120000.wav`）放在一个文件夹中（例如 `~/Recordings`），运行：

```bash
.build/release/SoundlogCLI process --input ~/Recordings --output-dir ~/Output
```
程序会按字母顺序逐个处理其中所有音频文件。若遇到损坏、不可读或无法解析时长的坏文件，会记录失败原因并自动继续处理下一个文件，不会中断整批流程。

### 4. 查看结果与验收记录

每次运行会在输出根目录下生成独立的运行目录（如 `~/Output/run-2026-11-10T18-00-00Z-xxxxxxxx/`）：
- **全量验收清单**：查看 `<运行目录>/记录/整理验收.json`，内含文件总数、成功数、失败数、每个文件的路径/状态/失败原因及各模块状态。
- **单个文件结果**：每个文件在 `<运行目录>/<hash前16位>-<文件名>/` 目录下生成：
  - `raw.json`、`transcript.md`（原始转写与时间戳文本）
  - `sound-events.json`、`sound-event-windows.ndjson`（环境声音事件摘要与流式候选明细）
  - `speaker-timeline.json`（匿名说话人时间线）
  - `speaker-aligned-transcript.json/.md/.txt`（候选说话人对齐逐字稿）
  - `run-manifest.json`（运行清单与指标）
- **失败排查**：当处理未完全成功时，先看 `<运行目录>/记录/整理验收.json` 确定哪些文件失败及原因；需要看底层详情时，查看对应文件目录下的 `processing-status.json`（包含各模块的具体错误信息与底层系统错误码）。

## 本地记忆处理（首版）

新增独立本地记忆库，支持逐句证据整理、Markdown 原子记忆、关键词检索、候选确认、更正审核和撤销。采用 Basic Memory 风格的可读笔记与关系，借鉴 Mem0 的增量更新方法；外部模型支持 API 与材料导出／结果导入两种通道，本地模型仅预留接口。

```bash
python3 scripts/memory.py prepare --date 2026-11-07
python3 scripts/memory.py export --date 2026-11-07
python3 scripts/memory.py search 关键词
```

默认 `记忆库/` 已被 Git 忽略；不接入现有正式知识库，不自动运行外部 API。详细协议、配置、审核及验证见 [本地记忆处理](资料/本地记忆处理.md)。

## 技术边界

苹果原生转写、声音分类及 FluidAudio 说话人分离均已有本机实跑；识别结果仍未经人工抽查，不承诺识别准确率或处理速度。声音分类候选不等于已确认的地点、活动或现场/外放判断。

## 按天归档与历史成果

`python3 scripts/soundlog_pipeline.py status` 分别显示音频归档状态与历史语义任务状态。新归档通过 `产出/每日录音归档/latest.json` 按日期查找。已有日记、纪要及其它语义成果仍从 `产出/自动交付/README.md` 和工作台读取。

### 每日首页、事项线索和证据问答

自动交付中的每个日期现在包含 `README.md` 每日首页、`timeline.md/json` 录音时间日记、`daily-review.md/json` 日复盘及 `scenes/` 原文卡片。卡片仅整理一条保留内容，不据此推定完整连续场景；复盘由agent填写，缺失时显示尚未形成复盘。

`产出/自动交付/actions.md` 汇总跨日的历史事项线索。当前不自动合并同名事项，也不把历史承诺认定为现在仍未完成。

```bash
python3 scripts/soundlog_library.py tasks
python3 scripts/soundlog_library.py ask '当时答应发送什么资料？' --query 仿真 --query 文件
python3 scripts/soundlog_library.py solve --question <返回的问题编号>
```

日常问答在 Farm One Day「搜索与问答」中使用。命令行通过上面的 solve 命令处理原文问题，调用 Hermes CLI。匹配转写来自最新按日录音归档和已交付保留内容，旧安装可回退到场景快照。程序核对原文编号与引文后保存 `answer.md/json`，原始音频由本机提供回听。

常规功能使用项目内的 Swift 音频程序、Python 服务与脚本。自动发布由 macOS LaunchAgent 启动，检索、回听和声纹确认由 Soundlog 服务执行，成果问答和证据问答调用本机 Hermes CLI。Codex 的聊天、内置工具和技能均为可选接入，发布设置中的 Codex CLI 是单独安装的执行器。语义模型服务沿用所选 CLI 的连接配置。

## 跨天与每周复盘

工作台提供“跨天与每周复盘”入口。可用`soundlog_features.py review --from YYYY-MM-DD --to YYYY-MM-DD`生成范围证据索引，附`--spec`发布agent审阅后的精选复盘；命令只复用本机既有资料，不重新转写。儿童/成人学习分开，缺少资料的日期明确列出，历史承诺不直接当今天待办。每个段落可回到内容卡、原文与录音偏移，旧复盘版本保留。字段、边界与用法见[功能使用与验收](资料/A-F功能使用与验收.md)。

### 每日经历分析与归档

在 Farm One Day 的「设置 → Soundlog」中找到每日发布，可开关定时、调整本机发布时间、选择发布 CLI、手动发布昨天成果或查看最近回执。发布 CLI 支持本机 Hermes、Codex CLI 和 Claude Code，默认 Hermes，定时和手动发布共用已保存的选择。macOS 登录会话的 LaunchAgent `local.soundlog.daily-delivery` 默认每天 10:00 启动，按北京时间计算前一自然日，并发布到 Soundlog 成果页和 FarmersMemory。录音笔接入仍触发独立的音频处理入口。参见[次日上午定时分析](scripts/pipeline-agent.md#次日上午定时分析)。

- 定时入口为 `python3 scripts/soundlog_daily_runner.py`。加 `--check` 预检，加 `--date YYYY-MM-DD` 补跑指定日期，`--cli` 可指定本次使用的 CLI。`--install` 安装或更新当前 macOS 用户的后台任务。运行回执位于 `记忆库/运行/自动管线/daily-runs/`。
- 「扫描本机 CLI」查找可执行入口，用定时任务的 PATH 做启动自检，并检查 Codex 和 Claude Code 的登录状态。扫描详情显示实际入口路径、启动失败原因及发布接入状态。「验证后台命令」使用合成任务测试 Antigravity 的无界面 shell 权限，仅保存结果和时间，CLI 二进制变化后需要重新验证。扫描保留当前发布配置。
- 后台读取不到坚果云工作日志时，回执记录该来源。新日期可用其余可用来源继续取材，已有完整成果在来源暂不可读时保留。补齐文字来源后可手动补跑。
- 成果页左侧「搜索与问答」支持本机关键词搜索和指定起止日期的自然语言问答。搜索默认覆盖全部已发布日期，问答默认截至最近发布日的 7 天。问答使用 Hermes 配置的模型，只提交范围内选取的成果文本，返回日期覆盖和可点击的来源。长范围优先选取日概括及相关条目，显示实际取材数量。

在 Soundlog 项目运行以下命令。标准工作区会自动定位正式 Basic Memory 笔记目录。独立检出可在子命令前加 `--notes <笔记目录>`，或设置 `SOUNDLOG_BASIC_MEMORY_NOTES`。

```bash
python3 scripts/soundlog_pipeline.py start
python3 scripts/soundlog_pipeline.py prepare-analysis --date YYYY-MM-DD
```

- 音频处理保留项目内的原音、完整运行产物和技术索引。同步将逐句转写、时间戳、匿名说话人、声学事件和证据 ID 写入 Basic Memory 的 `soundlog/sources/YYYY-MM-DD.json`。既有 Markdown 来源笔记保留。已有录音可运行 `archive` 补齐每日素材。
- `prepare-analysis` 从 Basic Memory 的当日素材生成分析请求，另在 `sameDaySources` 提供 Basic Memory 日常摘要、工作日结、事件及「工作管理」当日工作日志。可用 `--work-log` 指定工作日志目录。没有录音但有文字来源的日期也能处理。重复取材复用已完成结果，来源变化后可重新分析。
- 遇到回顾或跨天延续的话题，用 `history-search --date YYYY-MM-DD --term 关键词` 检索当天之前的录音和文字来源，按[历史情境核对](scripts/pipeline-agent.md#历史情境核对)保存证据与关联判断。
- Agent 按[同日资料核对](scripts/pipeline-agent.md#同日资料核对)归纳内容，使用既有导入、筛选、发布与派生流程。发布通过同一份交付生成 Soundlog 界面数据和 Basic Memory 的 `soundlog/daily/YYYY-MM-DD.md`。旧成果可用 `archive-delivery --date YYYY-MM-DD` 补归档。正文发生人工修改时，归档会报告冲突。
- `scripts/soundlog_daily_record.py --date YYYY-MM-DD --evidence 证据ID` 可回查已归档的原句、原音文件及偏移；路径独立变更后需对应更新原音定位。

### 环境声窗口明细

- `python3 -B scripts/soundlog_windows.py` 快速统计原件、压缩件大小和历史清理记录，不解压。
- `python3 -B scripts/soundlog_windows.py --verify` 只读校验全部现存明细，可加 `--date YYYY-MM-DD` 限定录音开始日。

新版本支持原始 NDJSON 及其 gzip 副本，原件优先，压缩副本按解压后的原始内容校验。手动批量生成副本保留原件。收件箱新录音在分析完成并归档后自动压缩，逐字节核对、检查行数和原始 SHA-256，压缩有效后仅移除对应的未压缩明细。失败时保留原文件，错误见 audio.log。在隔离副本中，可用 `python3 -B scripts/soundlog_windows.py --runs <副本运行历史目录> --date YYYY-MM-DD --restore` 还原缺失的原格式。已有原件只做比对。参见[第三阶段验收报告](测试/FOD三期/第三阶段验收报告.md)。

### FOD 本机存储与每日检查（2026-12-26）

程序和日常文字留本机，原音可在登记盘同步。录音笔导入会检查冷存清单，断盘也可识别重复。自动同步保留本机原音。设置 → 储存与任务可查看登记条数和设备状态，统计容量时会按内容核对本机录音。核对也可运行 `python3 -B scripts/fod_cold.py --audit`，不写入资料。

本机保留 WorkBuddy 每天 10:00 的安排，Soundlog 的同名定时入口保持停用。昨日简报卡片按北京时间检查昨日成果及归档，手动触发会单独标明。缺少成果时可确认补发，进入现有手动队列。排队、已归档或状态无法核实时不重复提交。

在「储存与任务 → 冷存同步与备份」可预览并同步原音、选择外置备份盘、运行全量或增量备份，再选批次验证恢复。长时间操作由本机工作台后台执行，结果保存在任务记录中。三个模块和补充资料的覆盖情况、缺失原音以及同盘风险可在批次回执查看。备份目录用 `AIdata/backups`，恢复验证用临时空目录。详见 [FOD 后续开发计划](FOD后续开发计划.md#储存与任务的验收)。
