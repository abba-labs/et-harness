# ET Knowledge Kernel：开放式自进化知识内核架构设计与实施蓝图 (RFC v0.1)

> **文档定位**　§0 是 2026-11-26 提出的整体治理策略，供团队评审。后续章节给出工程设计及接口草案。原型已有能力以 README 和实际实现为准。

---

## 0. 整体治理策略（评审稿）

系统对使用者作出的承诺是：给定一个工程问题和已知条件，返回团队当前采纳的结论、适用边界和可追溯依据。条件不足就说清还差什么。将来证据改变，系统能解释哪个范围的答案从哪一版开始改变，以及为什么。**治理的单位是一个有适用条件的工程结论。** 同一分类节点可以有多个问题，一个问题可以有多个条件分支，多人提交也可以只产生一条正式答案。

已有要求包括自研微内核、PostgreSQL 持久化、人工维护可扩展的分类、输入来源开放、Agent 顺手贡献和全过程效率监测。以下是建议统一采用的治理规则。借鉴的成熟实践及一手材料见[贡献与治理调研](docs/research/知识库贡献与治理调研.md)。

### 0.1 人定来源策略，内核自动取舍

领域维护者预先配置“知识类型 × 来源类别 → 置信等级”，并界定哪些条件会改变答案。Agent 顺手提交发现和出处，同一个 Agent 可以协助提取、归类和识别同义说法。宿主绑定实际取得的原件、版本和位置。内核按已登记的来源赋级，在同一问题、同一适用范围内自动采纳最高等级的值。常规贡献、提级和替换都无需逐条审核。

来源分类要保留材料的用途。一张工作表里的步骤、预期、实际结果可以回答三个不同的问题。直接摘取的字段可以使用原件的来源类别；Agent 综合几份材料得出的新推断，按推断类赋级。贡献者自行填写的分数、搜索相关度和同一条资料被转述的次数均不改变等级。上游 PDF、代码、日志和人工记录沿用原格式。

### 0.2 GPIO 来源等级示例

高、中、低表示有序等级。下表是建议的 GPIO 初始配置，具体档位由领域维护者调整。在不同知识类型下，同一份材料可以取得不同等级，也可能完全不参与比较。

| 工程师问什么 | 采用什么来源 | 目前可自动输出什么 |
| --- | --- | --- |
| GPIOA 某寄存器写 1 的效果是什么？ | 匹配芯片、寄存器和访问方向的正式手册为高；有明确目标的 SDK 行为推断为中；Agent 自身推测为低。已明确修正某版手册的正式勘误，在其覆盖修订内优先。 | 手册 §18.9、§18.10 对应两个写入目标：`INTTYPESET` 写 1 置位，`INTTYPECLR` 写 1 清位。两处共同描述的读回编码另作一条。 |
| 本版 SDK 的电平模式分支写哪个寄存器？ | 当前快照的驱动源码为高；版本不明的转述可作低置信线索。 | 该分支写 `INTTYPECLR`。同一份源码对软件行为是直接来源。 |
| 回片用例规定怎样测？表中登记了什么结果？ | 该版用例表中的步骤、预期、实际结果栏分别是各自问题的高等级来源。 | `GPIO_TC_006` 要求 GPIO47 先低后高，D7 是预期，E7 的登记值是 `open`。 |
| GPIO48 这次板级上升沿有没有通过？ | 对得上本次用例、运行和实际观测的板测记录为高，可来自仪器或可定位的人工记录。单测汇总属于另一个问题。 | 本批资料里板测结果未确认。归档日志“17 项检查通过”可作为单测汇总的高等级记录；它没有这次板测的运行标识，不能覆盖板测答案。 |

上述材料均来自已有 [GPIO 资料推演](docs/research/ET6801-GPIO治理推演.md)。示例等级供评审，尚未经团队样本校准。

### 0.3 同一问题怎样取代、去重和输出

先定位对象、所问属性或动作，以及会改变答案的芯片修订、配置、软件版本或测试运行。不同条件分别出答案，部分重叠只比较交集。未知修订保持未知，跨芯片共享按已登记的 IP 映射处理。随后按下表执行，保留每份原件出处和版本。

| 情形 | 内核自动执行 | 普通查询的结果 |
| --- | --- | --- |
| 同值，有更高等级来源 | 合并为一条，提高当前等级，更新首选出处。 | 相同结论，更高等级；同一原件的多个转述只计一次。 |
| 同范围异值，等级有高低 | 高等级值替代低等级值。低等级后来再出现也不会把高等级值压下去。 | 当前值、等级及来源，历史可查替代前的值和原因。 |
| 最高同级给出互斥值 | 先应用已配置的修订范围、勘误替代等规则。仍同级且同范围时记录分歧。 | 并列两种说法和出处，标明“同级冲突，暂无唯一结论”。到达先后和票数均不破平局。 |
| 只有低等级线索；或没有适用来源 | 前者保留为低置信参考；后者标记未确认。 | 明示“低置信参考”或“未确认”，可说明缺少的范围或资料。 |
| 来源撤回、等级策略或映射变更 | 依新策略重算受影响范围及下游引用。 | 可能提级、降级、回退到另一值或转为未知；旧版本仍可追溯。 |

**人工何时介入。** 普通知识没有强制人工复核环节。被引用的手册后来出现勘误、或更高等级的板测结果到达时，可以直接自动更新。同级冲突可保持分歧，等新来源自动消解；若业务必须立即给出唯一答案，才请人补资料、澄清范围或修订优先规则。来源登记、权限与规则修改属于治理动作，按项目授权执行。

**提取结果怎样继承来源等级。** 原件按来源策略赋级。Agent 提交一句解释以及原件定位即可。对于已有解析规则的资料版式，整理端从已登记版本取回原段、表头和字段名，独立读出对象、操作、值、效果及限定条件；也可以直接由这些字段生成答案。内核只在字段能对应到同一条原文语义时，让该解释继承原件等级。这项检查解决转录错配，资料本身的可信度仍按来源策略处理。

例如手册第 658 页 §18.10 的同一行既有写入说明也有读回说明。写入子句给出“对目标位写 1 → 清除类型位”；读回子句给出“读回 1 → 边沿触发”。读回的值表跨句，段末的“1”仍属于前面的读回说明。单纯匹配页码、同一行或关键词会把两种操作混在一起。对这两条能分别定位的记录，系统可自动生成答案；若 Agent 提交“写 1 → 边沿触发”，该候选与已解析的写入记录不符，不进入当前答案。[GPIO 原件定位与案例](docs/research/ET6801-GPIO治理推演.md)

未知版式、OCR 错行、条件跨页等情况允许返回“无法可靠拆分”。这时保留原件和引文，将 Agent 的说法标为低置信解读；正式查询沿用已有适用答案，没有适用答案则返回“未确认”，允许展开原文。解析规则可按常见资料版式复用，贡献者无需填写语法模板，也无需修改上游资料。模型可以辅助寻找更好的定位；两个模型一致本身不构成高置信摘录。若可信解析规则后来发现有误，可按其版本定位受影响的记录并重新取舍。

**存储与效率。** 保留贡献、来源、问题与范围、等级、策略版本、选用理由和当前版本。PostgreSQL 维护各问题的生效结果；正文、投影、并发版本和缓存按 §2.4 同步。证据相同的重复贡献可聚合，长期无法定位的线索可按领域保留期归档。同步热读只取当前答案、必要分支及状态。

### 0.4 怎样检验这套策略

用 GPIO 手册第 658 页验证同义读回合并、SET 与 CLR 的写动作分开；先给低等级推断、后给高等级手册，再交换到达顺序，最终值应一致。用 D7、E7 和单测日志验证预期、登记状态和板上实际结果不串用。另构造最高同级冲突、特定修订勘误、来源撤回与策略换版，核对当前输出及历史理由。这些为桌面验收场景。

同时测误归类、错配范围、错误提级、自动处理比例、实际人工介入量和每次贡献的请求数、模型调用量。固定正式知识规模，增加历史、重复与并发，观察候选数与返回 token。沿用本地热读 P95 小于 50 ms、同步读模型调用为零的目标，团队规模下另行实测。

## 1. 背景、定位与核心愿景

### 1.1 问题定义
企业在落地 AI 编程代理（Coding Agent）时面临三类结构性瓶颈：
1. **知识静态化与只读局限**：传统 RAG 仅负责文档切片与向量检索，无法承接研发过程中“**阅读资料建立假设 -> 执行测试验证假设 -> 用实测结论反向校准知识**”的动态闭环。
2. **强治理与高效率的冲突**：企业级研发需要可控、可审计、可追溯的工程治理，但重型校验和同步大模型调用会显著增加交互延迟与 Token 消耗，导致一线开发者绕开治理体系。
3. **生态绑定与架构耦合**：多数知识库将抽取算法、向量/图谱存储、特定模型 SDK 和单一宿主工具硬编码在一起，无法跨项目复用，也无法在单机研发态与企业团队态之间平滑演进。

### 1.2 核心愿景：微内核插座架构
本系统不是封闭的垂直知识库产品，而是一套**开放的、模型无关的、宿主无关的知识治理与自进化微内核（Microkernel + Hexagonal Architecture）**：
* **内核本身是一套“底层插座”**：它不独立运行，不包含具体数据库驱动或文档解析代码，只负责核心的**知识分类、拓扑关联、置信度演化、冲突治理、受控状态机与预算化输出编排**。
* **外部世界全部作为“插头”接入**：AI 阅读代码/文档流、Git Diff、自动化测试日志是输入插头；Git Markdown、SQLite、向量库、图数据库是存储插头；本地小模型与云端大模型是算力插头；Pi（`@earendil-works/pi-coding-agent`）是一号宿主 Agent 插头。
* **双向受控闭环**：所有知识的输入与输出均经过内核治理，形成 `外部输入 <-> 知识内核 <-> 存储引擎` 以及 `知识注入 -> 测试执行 -> 证据归因 -> 知识进化` 的完整闭环。

### 1.3 与 `et-harness` 上游框架的边界关系
本内核作为 `et-harness` 公共底座中的核心知识治理引擎：
* **公共上游（`main` 分支）**：承载知识内核本身、公共端口契约、默认存储与宿主适配器以及 `global_knowledge/`（跨项目通用知识）。
* **项目分支（`project/<name>`）**：通过 `agent_harness/projects/<project>/` 下的 `project.yaml` 与 `knowledge/` 挂载项目私有知识，与项目的 Architecture / Rules / Gates（A/R/K/G）共享统一生命周期（项目识别 -> 路由 -> Context 构建 -> Tool Preflight -> Evidence -> Reflection -> Closure），实现**业务与治理彻底解耦、老项目零重构接入**。

---

## 2. 架构设计原则与硬性工程红线（SLOs）

任何后续实现与代码生成都必须严格遵守以下红线，并将其纳入自动化基准测试与回归门禁。

### 2.1 性能与效率红线（Efficiency SLOs）
1. **热路径 P95 延迟低于 50ms**：Agent 思考前的同步知识检索（Recall）与规则预检，必须在本地毫秒级完成，做到研发无感。
2. **热路径大模型调用次数严格为 0**：同步读链路严禁调用任何外部或本地 LLM，仅允许执行确定性哈希、路径锚点倒排、BM25 及纯代码加权排序。
3. **采集与持久化分开计时**。Agent 旁路采集只等待有界入队，单独测量入队开销。调用方需要保存确认时，返回可追踪的提交 ID，权威记录持久化成功后才报告“已保存”。另行记录何时可检索，以及排队、拒收和重试次数。
4. **严格保护 Prompt Cache 与 Token 预算**：热读输出实行 L0/L1/L2 渐进式披露，按硬 Token 上限裁剪；动态检索结果严禁修改 System Prompt 头部，必须以尾部消息注入以保持云端缓存命中率。

### 2.2 防污染与治理红线（Governance Redlines）
1. **原文与实测严格分离**：每条原子知识强制拆分为 **`Spec`（资料/源码原文提取）** 与 **`Empirical`（实测校准补丁）** 两层。**严禁任何自动进化流程静默覆盖或改写 `Spec` 原文**。
2. **按来源等级自动取舍**。在同一知识问题和适用范围内自动采纳或替代，记录策略版本。低等级异议不使高等级答案下线，最高同级仍冲突时并列展示。详见 §0。
3. **双轨容错策略**：
   * **知识增强与观测采集（Recall / Ingestion）**：采用 **Fail-Open**（超时熔断、静默降级），内核异常绝不影响宿主 Agent 正常读写代码。
   * **架构与安全门禁（Preflight / Gate）**：仅对显式声明为强约束的规则采用 **Fail-Closed** 阻断。

#### 芯片功能知识的准入与输出

芯片知识库只发布能回答硬件问题的确定性结论。贡献者应能说清：哪个芯片或共用 IP 的哪个功能，在什么条件下，有什么行为或约束，哪段证据直接支持它。寄存器语义、复位状态、时序、触发条件、芯片勘误，以及硬件要求驱动遵守的操作顺序，均属于这个范围。来源可以是手册、勘误、测试、代码或人的记录，按结论的内容和证据覆盖范围决定是否收录。

| 真实案例 | 准入判断 |
| --- | --- |
| ET6801 寄存器手册 §18.9–18.10 规定 GPIOA 中断类型位读回 0 表示电平、1 表示边沿 | 可收录为手册规定的寄存器行为，注明 GPIOA 和原文出处。两节描述同一读回编码，可共同支持一条结论。 |
| SDK 的 `CRC_initConfigStruct` 把 `initialValue` 设为 `0xFFFFFFFFU` | 这是软件初始化选择，排除出正式芯片知识；若问题是硬件复位值，需另找定义该复位状态的证据。 |
| GPIO 单元测试日志汇总 17 项通过，GPIO48 板级上升沿用例的实际结果栏为 `open` | 两者均不足以确认该板级用例通过。保留有核验价值的出处，板级问题保持待确认。 |

同一事实聚合出处，不同范围分别保留。实测记录关联其对应条件。对低置信参考、同级冲突和未确认分别返回明确状态，依据与等级可查。无关材料在采集时可跳过，原始文档继续由来源目录管理。

### 2.3 内核纯净度红线（Kernel Purity）
* `kernel-core` 保持 **Sans-IO（零 I/O、零异步运行时耦合）**：不引入 `tokio`、不依赖具体数据库驱动、不引入具体 LLM SDK、不感知 Pi 或任何特定宿主细节。

### 2.4 数据库、多人贡献与效率监测

正式版本和首个数据库适配器选用 **PostgreSQL**。选型假设是多位贡献者能通过内网访问一个团队服务。Agent 通过内核接口查询和提交，服务端复用数据库连接。单人开发可连接本机 PostgreSQL，使用相同的数据契约。若后续要求长期离线贡献，另行设计本地缓存与同步协议。SQLite 的旧版索引草图保留在 §7.3 作单机参考。

**数据归属**。保留 Git 对已采纳知识正文的版本管理。PostgreSQL 持久保存原始摘录及来源定位、贡献者、提议与裁决、知识版本关联和审计记录，并保存供检索的正文投影。正式发布绑定具体 Git 提交，提交可读取后再切换数据库中的发布版本；失败可凭贡献 ID 重试。热读直接在库中取得主张、原句及出处。重建检索索引只重建派生数据，贡献与裁决须单独备份和恢复。

**查询与验收**。按项目、节点 ID、别名、寄存器标识和知识版本建立索引。分类树存父子关系，共用 IP 或功能点存有类型的引用关系。一次上下文请求可批量读取所选节点及其直接引用的主张和出处。中文手册段落和寄存器标识分别验证候选召回质量。用 §2.4 的端到端计时配合 PostgreSQL 的 `pg_stat_statements` 定位高成本查询。团队吞吐和延迟须在目标内网实测。

**贡献与合并**。宿主记录稳定的提交 ID、贡献者、可得的来源定位及适用范围线索。提交时允许范围未知，发布前须解析。修订带目标和基准版本；存储端原子检查身份、权限、提交 ID 和版本。同一提交重试只生效一次，同一 ID 携带不同内容返回错误。独立资料保留各自出处，并发修订保留两份建议供重新比较。语义关系由 Agent 提议，合并依据和受影响范围可审计。

**同一次操作的计量边界**。宿主和存储适配器使用同一请求 ID 关联计时；异步写入通过提交 ID 继续跟踪。纯内核的计时由调用边界采集。端到端延迟从 Agent 发出工具请求到收到可用响应计算，各阶段分别报告；并行和嵌套耗时单独解释。

| 测量位置 | 需要回答的问题 | 观测量 |
| --- | --- | --- |
| Agent ↔ 内核 | 一次知识任务让 Agent 等了多久、往返几次、读了多少内容？ | 每次工具调用及整项任务的端到端延迟、往返次数、请求与响应字节数、注入上下文的 token 数（估算时标明）、超时和降级次数 |
| 内核处理 | 候选查找、共享 IP 展开、排序和合并判断各花多少时间？ | 分阶段耗时、扫描条数、候选与返回条数；冷路径模型的等待时间和调用次数 |
| 内核 ↔ 数据库 | 慢在查询、排队、锁等待还是提交？ | 每请求查询次数、读写耗时、返回行数、写入队列深度、锁等待、重试次数、从接受到持久化及可检索的延迟 |
| 多人同时贡献 | 并发增加时，读取是否变慢，是否有贡献丢失？ | 每秒读取与持久化贡献数、读延迟分位数、幂等重放数、版本冲突数、待处理积压，以及输入与最终记录的逐条对账 |

延迟按操作报告 P50/P95/P99、样本数、错误和超时数。日常使用记录低开销计数和耗时分布，详细阶段记录按请求采样；压测对比监测开启和关闭的成本。性能指标仅用操作和结果等有限类别聚合，请求 ID 用于追踪个例。

---

## 3. 总体系统架构拓扑

```text
[ 外部输入插头 (Input Plugs) ]             [ 宿主与消费插头 (Host / Consumer Plugs) ]
  ├─ Pi 扩展旁路采集 (read / bash 日志)      ├─ Pi 薄适配器 (N-API 进程内直调)
  ├─ Python 重型解析器 (PDF / 手册 / 表格)   ├─ 其他 Agent / IDE (JSON-RPC / CLI)
  ├─ Git Hooks (Commit / Diff 路径变更)      └─ CI 流水线 / 人工审查工具
  └─ 自动化测试运行器 (结构化 Pass/Fail)
               │                                              ▲
               ▼ (有界入队 / 异步持久化)                       │ (同步热读 < 50ms / 零 LLM)
┌─────────────────────────────────────────────────────────────────────────────────┐
│                       ET KNOWLEDGE KERNEL (开放微内核插座)                        │
│                                                                                 │
│  [IngestionPort]                                             [RecallPort]       │
│         │                                                         ▲             │
│         ▼                                                         │             │
│  ┌──────────────┐   ┌────────────────┐   ┌────────────────┐   ┌──┴──────────┐  │
│  │ L0 确定性拦截 │──▶│ L1/L2 定位与关联 │──▶│ 状态机与置信度演化 │──▶│ 预算化编排输出 │  │
│  │ (哈希/路径)   │   │ (锚点/BM25/语义) │   │ (晋升/标旧/冲突) │   │ (L0/L1+凭证)  │  │
│  └──────────────┘   └────────────────┘   └────────────────┘   └─────────────┘  │
│                                 │                                               │
│          [ReasoningPort]        │               [StoragePort]                   │
│        (冷路径 L3 语义建议)      │         (真相源 Truth + 查询索引 Index)         │
└─────────────────────────────────┼───────────────────────┬───────────────────────┘
                                  ▼                       ▼
                    [ 算力插头 (LLM Plugs) ]   [ 数据库插头 (Storage Plugs) ]
                      ├─ 本地小模型 (抽取分类)    ├─ 已采纳知识正文: Git Markdown + YAML
                      └─ 外部大模型 (冲突建议)    ├─ 团队贡献、裁决、热索引: PostgreSQL
                                                 └─ 可选扩展: LanceDB / Qdrant / Graphiti
```

### 3.1 四类标准插座（Ports）职责定义

| 插座端口 | 调用路径 | 核心契约职责 | 默认 v0.1 / v0.2 插头 |
| :--- | :--- | :--- | :--- |
| **`IngestionPort`** | 冷路径（异步） | 接收批量归一化后的 `Observation`，触发防抖、L0 拦截与进化流水线 | 内存队列 / CLI JSON-RPC / Pi `tool_result` 批处理 |
| **`StoragePort`** | 读写分离 | 拆分为 **TruthStore**（持久化原子知识与审计日志）与 **IndexStore**（锚点、词法与引用关系查询） | PostgreSQL 团队存储与检索，已采纳知识正文按 Git 版本发布 |
| **`RecallPort`** | 热路径（同步） | 按作用域与预算返回 L0/L1 摘要并签发 `usage_token`；提供按 ID 展开 L2 详情与测试反馈回传口 | `bridge-napi` 进程内接口 + `kb_expand` 工具 |
| **`ReasoningPort`** | 冷路径（异步） | 当确定性算法无法判定语义去重、冲突归因或摘要压缩时，提供模型无关的推理能力 | Mock 实现（v0.1）-> OpenAI-compatible Adapter（v1.0） |

---

## 4. 核心数据契约：内核中间表示（Kernel IR）

内核通过强类型中间表示（IR）统一所有输入与存储插头。Rust 核心结构体使用 `serde` 与 `schemars`，编译期自动导出标准 JSON Schema 与 TypeScript `.d.ts`，确保 Rust 内核、TypeScript 宿主与 Python 解析脚本三端数据结构零漂移。

### 4.1 核心 Rust IR 定义草案（`crates/kernel-core/src/ir.rs`）

```rust
use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// 知识条目类型
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum AtomType {
    Spec,        // 来自手册、设计文档或源码的理论规范
    Empirical,   // 经运行或测试验证的实测行为与环境约束
    Rule,        // 架构红线或开发约束
    AntiPattern, // 历史踩坑与避坑经验
}

/// 早期接口的摘要标签。§0 定义的发布状态、适用范围和复核进度须分别记录。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum KnowledgeStatus {
    Draft,      // 未发布的候选
    Verified,   // 指定范围已有生效采纳裁决
    Stale,      // 关联代码/文档锚点发生变更，待复验
    Conflicted, // 复核线索；正式可见性须读取该范围的发布决定
    Archived,   // 过时软下线，热读屏蔽但保留审计历史
}

/// 输入观测来源类型。证据效力取决于主张、条件和可核验的覆盖范围。
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum ObservationSource {
    AutomatedTest, // 自动测试及其实际观测
    GitCommit, // 源码及配置变更
    ManualReview, // 人工记录或审核意见
    CodeRead, // 源码摘录及其解释
    DocRead, // 文档摘录及其解释
    ChatInference, // 对话推断，待核验
}

/// 测试/运行证据载荷
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct EvidencePayload {
    pub run_id: String,
    pub passed: bool,
    pub failure_category: Option<FailureCategory>,
    pub summary: String,
    pub artifact_uri: Option<String>,
}

/// 测试失败根因分类（防止把环境抖动或代码 Bug 误写成知识污染）
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum FailureCategory {
    EnvironmentOrInfra, // 不触发知识更新
    ProductCodeBug,     // 不触发知识更新
    KnowledgeMismatch,  // 触发定向知识修订或冲突提案
    KnowledgeMissing,   // 触发补充新 Empirical 条目
}

/// 1. 统一输入观测包（所有 Input Plug 必须翻译为此结构）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct Observation {
    pub obs_id: String,
    pub project_id: String,
    pub source: ObservationSource,
    pub source_ref: String,                  // 如 "docs/spec.pdf#p42" 或 commit hash
    pub content_hash: String,                // 用于 L0 快速去重
    #[serde(default)]
    pub scope: Vec<String>,                  // 作用域标签，如 ["module-a", "init"]
    #[serde(default)]
    pub anchors: Vec<String>,                // 绑定的代码文件路径或符号锚点
    pub suggested_type: AtomType,
    pub claim: String,                       // 提炼的核心主张或事实
    #[serde(default)]
    pub changed_files: Vec<String>,          // GitCommit 来源填充，用于定位可能受影响的主张
    pub evidence: Option<EvidencePayload>,
    pub related_usage_token: Option<String>, // 关联热读时签发的引用链凭证
    pub timestamp_unix_ms: i64,
}

/// 单条实测校准记录（只追加，不覆盖 Spec）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct EmpiricalNote {
    pub note_id: String,
    pub run_id: String,
    pub content: String,
    #[serde(default)]
    pub overrides_spec_in_context: bool,
    pub recorded_at_unix_ms: i64,
}

/// 2. 原子知识单元（内核管理与存储的唯一标准单元）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct KnowledgeAtom {
    pub id: String,
    pub project_id: String,                  // "global" 表示公共知识，否则为项目隔离 ID
    pub atom_type: AtomType,
    #[serde(default)]
    pub scope: Vec<String>,
    #[serde(default)]
    pub anchors: Vec<String>,
    pub status: KnowledgeStatus,
    pub confidence: f32,                     // 旧草案兼容字段；当前取舍依据 §0 的有序来源等级与策略版本
    pub source_ref: String,
    pub content_hash: String,
    pub l0_summary: String,                  // 一句话极简摘要（约 30-80 Tokens）
    pub l1_overview: String,                 // 结构化要点概览（约 200-500 Tokens）
    pub spec_body: String,                   // 原文理论定义（禁止自动覆盖）
    #[serde(default)]
    pub empirical_notes: Vec<EmpiricalNote>,
    #[serde(default)]
    pub evidence_refs: Vec<String>,
    pub version: u64,
    pub last_verified_at_unix_ms: Option<i64>,
    pub updated_at_unix_ms: i64,
}

/// 3. 内核进化审计决策记录（Sans-IO 核心输出，可追溯可回滚）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
#[serde(tag = "action", rename_all = "snake_case")]
pub enum EvolutionDecision {
    NoOp {
        reason: String,
    },
    CreateDraft {
        atom: KnowledgeAtom,
    },
    Corroborate {
        atom_id: String,
        new_confidence: f32,
        evidence_ref: Option<String>,
    },
    PromoteToVerified {
        atom_id: String,
        new_confidence: f32,
        evidence_ref: String,
    },
    AppendEmpirical {
        atom_id: String,
        note: EmpiricalNote,
    },
    MarkStale {
        atom_ids: Vec<String>,
        trigger_files: Vec<String>,
    },
    RaiseConflictProposal {
        proposal_id: String,
        atom_id: String,
        existing_spec: String,
        conflicting_claim: String,
        evidence: EvidencePayload,
    },
    Archive {
        atom_id: String,
        reason: String,
    },
}

/// 热路径查询请求
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct RecallQuery {
    pub project_id: String,
    #[serde(default)]
    pub active_files: Vec<String>,           // 当前打开或操作的文件路径
    #[serde(default)]
    pub scope_hints: Vec<String>,            // 任务域标签
    #[serde(default)]
    pub keywords: String,                    // 词法查询词
    pub token_budget: usize,                 // 硬 Token 上限（如 1500）
    #[serde(default = "default_true")]
    pub include_global: bool,
    #[serde(default)]
    pub include_drafts: bool, // 仅供显式调查查询；正式查询固定排除草稿
}

fn default_true() -> bool {
    true
}

/// 热路径返回的单条轻量卡片（L0/L1）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct RecallCard {
    pub atom_id: String,
    pub atom_type: AtomType,
    pub status: KnowledgeStatus,
    pub confidence: f32,
    pub risk_badge: Option<String>,          // 如 "UNVERIFIED_DRAFT" 或 "STALE_ANCHOR"
    pub snippet: String,                     // L0 或 L1 内容
    pub estimated_tokens: usize,
}

/// 热路径查询结果（含隐身追踪凭证）
#[derive(Debug, Clone, Serialize, Deserialize, JsonSchema)]
pub struct RecallResult {
    pub usage_token: String,                 // 供宿主隐身存储，用于闭环归因
    pub cited_atom_ids: Vec<String>,
    pub cards: Vec<RecallCard>,
    pub total_estimated_tokens: usize,
    pub latency_ms: u64,
    #[serde(default)]
    pub metadata: BTreeMap<String, String>,
}
```

### 4.2 已采纳知识正文的 Git 发布格式（Markdown + YAML Frontmatter）
已采纳的 `KnowledgeAtom` 正文以 Markdown 发布于 `agent_harness/projects/<project>/knowledge/`（或 `global_knowledge/`），可通过 Git Diff 和 PR 审查。卡片元数据反映该次发布的快照，贡献与裁决历史见 §2.4。

```markdown
---
id: K-0108
project_id: sample-proj
atom_type: spec
scope: [module-a, init-sequence]
anchors: [src/driver/module_a_init.c]
status: verified
confidence: 0.92
source_ref: "docs/spec_v2.pdf#p42"
content_hash: "sha256:9f86d081..."
version: 3
evidence_refs: ["run-20261124-003"]
last_verified_at_unix_ms: 1795478400000
updated_at_unix_ms: 1795478400000
---

## L0 Summary
模块 A 初始化须先配置参数 X 再拉高使能 Y，实测冷启动需额外等待 2ms。

## L1 Overview
- 理论顺序：先配置参数 X，再拉高使能标志 Y。
- 实测校准：首次上电需在配置 X 后插入 2ms 延时，避免偶发超时。

## Spec
初始化模块 A 时，需先配置参数 X，再拉高使能标志 Y。

## Empirical Notes
- **[run-20261124-003]** 实测在首次上电场景下，配置 X 后需至少等待 2ms 再拉高 Y，否则偶发超时；原文档未注明该时序裕量。
```

---

## 5. Sans-IO 核心 Port Trait 契约（`crates/kernel-core/src/ports.rs`）

为了保持内核纯净并支持纯内存毫秒级回归测试，`kernel-core` 的 Port Trait 全部为同步接口：

```rust
use crate::ir::*;

#[derive(Debug, thiserror::Error)]
pub enum KernelError {
    #[error("storage error: {0}")]
    Storage(String),
    #[error("index error: {0}")]
    Index(String),
    #[error("invalid observation: {0}")]
    Validation(String),
    #[error("reasoning error: {0}")]
    Reasoning(String),
}

pub type KernelResult<T> = Result<T, KernelError>;

/// 真相源存储插座（Git Markdown / SQLite / Postgres 等）
pub trait TruthStore {
    fn get_atom(&self, atom_id: &str) -> KernelResult<Option<KnowledgeAtom>>;
    fn find_by_content_hash(&self, project_id: &str, content_hash: &str) -> KernelResult<Option<KnowledgeAtom>>;
    fn save_atom(&mut self, atom: &KnowledgeAtom) -> KernelResult<()>;
    fn append_decision_log(&mut self, decision: &EvolutionDecision, timestamp_unix_ms: i64) -> KernelResult<()>;
}

/// 索引与引用链查询插座（默认 PostgreSQL）
pub trait IndexStore {
    fn find_by_anchors(&self, project_id: &str, files: &[String]) -> KernelResult<Vec<KnowledgeAtom>>;
    fn search_candidates(&self, query: &RecallQuery, limit: usize) -> KernelResult<Vec<(KnowledgeAtom, f32)>>;
    fn upsert_index(&mut self, atom: &KnowledgeAtom) -> KernelResult<()>;
    fn record_usage_token(&mut self, token: &str, project_id: &str, atom_ids: &[String], ts_ms: i64) -> KernelResult<()>;
    fn resolve_usage_token(&self, token: &str) -> KernelResult<Option<Vec<String>>>;
}

/// 仅限冷路径调用的模型推理插座（v0.1 默认提供 Noop/Mock 实现）
pub trait ReasoningPort {
    fn summarize_l0_l1(&self, raw_claim: &str) -> KernelResult<(String, String)>;
    fn classify_relation(&self, existing: &KnowledgeAtom, obs: &Observation) -> KernelResult<RelationVerdict>;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RelationVerdict {
    Unrelated,
    Corroborates,
    Refines,
    Contradicts,
}
```

---

## 6. 内核核心算法：四层漏斗与受控自进化机制

### 6.1 候选检索与异步语义判断

| 漏斗层级 | 运行路径 | 核心算法 | 单次耗时目标 | 职责与截断策略 |
| :--- | :--- | :--- | :--- | :--- |
| **L0 精确匹配** | 热 / 冷 | 提交 ID、内容版本、来源定位与锚点索引 | 小于 1ms（阶段目标） | 相同提交可幂等返回；来源路径变更仅定位受影响的候选，保留同文不同问题及独立来源 |
| **L1 结构化与词法筛选** | 热 / 冷 | PostgreSQL 的项目、锚点与别名索引，结合词法检索 | 1–5ms（阶段目标） | 取有界候选集；按真实芯片名、寄存器名和中文描述验证命中率 |
| **L2 语义候选** | 选配，冷路径 | 计算向量或语义相似度，缩小待比较范围 | 另测 | 词法不足时供整理使用；正式查询走 §2.1 的确定性路径 |
| **L3 模型建议** | 冷路径 | 通过宿主或推理接口生成语义关系建议和摘要草稿 | 异步计量 | 只处理值得进一步判断的候选。能否发布由 §0 的证据和权限条件决定 |

### 6.2 依据来源等级更新当前版本

每次有效贡献、来源撤回或策略换版，按 §0.2–0.3 对受影响的问题和条件重算。记录取舍前后的值、来源类别、置信等级、策略版本和原因。测试反馈依据用例、运行和结果类型归类。引用凭证帮助定位，未知的运行关系保持未确认。原有日志、手册和人工记录按源格式输入。

### 6.3 正式查询与调查查询

正式查询先筛项目权限、问题和适用范围，读取 §0.3 的生效值、等级、分歧或未确认状态，再按锚点、别名和词法相关度排序。置信等级和查询相关度分别记录。查询服务异常单独报告。

调查查询可显式取回待审、历史与撤回记录，显示状态和来源。日常回答提供结论、必要限定、证据位置和发布版本，再按预算展开；预算不足以表达关键条件时，返回可安全表达的条件分支或请求补充范围。

### 6.4 引用链追踪与测试归因闭环（Lineage Loop）
1. **签发凭证**：热读 `RecallPort::recall()` 返回卡片的同时生成唯一 `usage_token`，在本地索引记录 `usage_token -> [cited_atom_ids, timestamp]`。
2. **隐身透传**：宿主扩展将 `usage_token` 存入不进入 LLM 上下文的会话元数据中，实现**零 Token 损耗的上下文血缘追踪**。
3. **定向归因**：测试执行完毕后，输入插头提交带 `related_usage_token` 和 `EvidencePayload` 的 `Observation`。内核仅取出该次命中的 `cited_atom_ids` 进行小范围定向比对，避免“每次测试失败都全库盲目检索”的算力开销。

---

## 7. 技术选型与 Rust Cargo Workspace 工程结构

### 7.1 为什么选择 Rust 作为内核语言
* **单一真相契约**：利用 `enum` 穷尽匹配在编译期锁死进化状态机，消除漏处理冲突分支的隐患；通过 `schemars` 自动派生 JSON Schema。
* **进程内零 IPC 开销接入 Pi**：借助 `napi-rs` 编译为原生 `.node` 模块，Pi（TypeScript）直接同进程 FFI 调用，热读省去跨进程序列化与守护进程保活成本。
* **跨平台分发**。Windows 和 Linux 宿主通过内核接口访问团队服务，PostgreSQL 由服务端部署、备份和监测。

### 7.2 Cargo Workspace 分层结构

```text
et-knowledge-kernel/
├── Cargo.toml                         # Workspace 根配置
├── schemas/                           # 自动导出的 IR JSON Schema（供 Python/TS 校验）
├── crates/
│   ├── kernel-core/                   # 【核心层】纯 Sans-IO，零 I/O，零异步
│   │   └── src/
│   │       ├── lib.rs
│   │       ├── ir.rs                  # Observation / KnowledgeAtom / EvolutionDecision
│   │       ├── ports.rs               # 同步 Port Trait 定义
│   │       ├── funnel.rs              # L0 哈希与路径锚点拦截器
│   │       ├── state_machine.rs       # 确定性进化状态机与置信度模型
│   │       ├── ranker.rs              # 热读排序与 Token 预算裁剪器
│   │       ├── engine.rs              # 无状态 Kernel 协调入口
│   │       └── tests/                 # 纯内存 InMemoryStore 正负向回归测试
│   │
│   ├── store-postgres/                # 【计划中的默认存储插头】TruthStore + IndexStore
│   │   └── src/
│   │       ├── contributions.rs       # 贡献、幂等提交与版本冲突
│   │       ├── index.rs               # 节点、别名、全文与引用关系查询
│   │       └── publication.rs          # 已采纳正文的 Git 版本与查询投影对齐
│   │
│   ├── bridge-napi/                   # 【Pi 宿主桥接层】napi-rs 原生绑定
│   │   └── src/
│   │       ├── lib.rs                 # 暴露热读直调、L2 展开、门禁校验、异步入队
│   │       └── worker.rs              # 后台 tokio 线程池消费冷路径写入队列
│   │
│   └── cli-daemon/                    # 【开放通用入口】独立二进制
│       └── src/
│           ├── main.rs                # 子命令：ingest / recall / git-hook / reindex / verify
│           └── jsonrpc.rs             # stdin/stdout JSON-RPC 常驻模式（对接非 Node 宿主）
│
└── adapters/
    ├── pi-extension/                  # Pi 一号宿主薄适配器（TypeScript）
    │   ├── index.ts
    │   └── package.json
    └── python-extractors/             # 外围重型输入插头（PDF/测试日志清洗，输出标准 JSON）
```

### 7.3 SQLite 单机索引草图（历史方案，供离线场景参考）

以下 DDL 仅描述早期单机方案。PostgreSQL 适配器的事务和验收范围见 §2.4 和 Phase 1。

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 3000;

CREATE TABLE IF NOT EXISTS atoms (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    atom_type TEXT NOT NULL,
    status TEXT NOT NULL,
    confidence REAL NOT NULL,
    content_hash TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    l0_summary TEXT NOT NULL,
    l1_overview TEXT NOT NULL,
    json_payload TEXT NOT NULL,
    updated_at_unix_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_atoms_project_hash
    ON atoms(project_id, content_hash);

CREATE TABLE IF NOT EXISTS atom_anchors (
    atom_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    anchor_path TEXT NOT NULL,
    PRIMARY KEY (atom_id, anchor_path)
);

CREATE INDEX IF NOT EXISTS idx_anchors_lookup
    ON atom_anchors(project_id, anchor_path);

CREATE VIRTUAL TABLE IF NOT EXISTS atoms_fts USING fts5(
    atom_id UNINDEXED,
    project_id UNINDEXED,
    scope_text,
    l0_summary,
    l1_overview,
    spec_body,
    empirical_text
);

CREATE TABLE IF NOT EXISTS usage_tokens (
    token TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    cited_atom_ids_json TEXT NOT NULL,
    created_at_unix_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS decision_audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_json TEXT NOT NULL,
    created_at_unix_ms INTEGER NOT NULL
);
```

### 7.4 Rust 落地关键避坑准则
1. **核心层严格 Sans-IO**：`kernel-core` 的 Trait 方法全部保持同步（不使用 `async fn`），避免异步 Trait 生命周期复杂化；所有异步并发、队列背压、文件监听、LLM HTTP 超时重试统一收敛在 `bridge-napi` 和 `cli-daemon` 层。
2. **IR 结构体优先使用 Owned 类型**：在 `Observation` 与 `KnowledgeAtom` 中直接使用 `String` / `Vec<T>`，避免过早引入 `<'a>` 生命周期参数拖慢早期模型迭代。
3. **有界连接池与短事务**。服务端复用 PostgreSQL 连接；单独记录取连接等待、SQL 执行与事务提交耗时。在持续写入和同一主张并发修订时实测前台读延迟与重试次数。

---

## 8. 一号宿主接入方案：Pi 薄适配器设计

Pi（`@earendil-works/pi-coding-agent`）扩展以进程内 TypeScript 模块运行（支持 `/reload` 热重载）。适配器必须保持极薄——**只做事件翻译、防抖批处理、缓存友好注入与元数据桥接，绝不包含任何进化算法**。

### 8.1 Pi 生命周期原语与内核端口映射

| Pi 扩展原语 | 对接内核能力 | 核心逻辑与效率约束 |
| :--- | :--- | :--- |
| **`session_start`** | 初始化项目上下文 | 读取当前仓库 `project.yaml` 与 Git 分支，初始化内核服务客户端和观测提交队列 |
| **`before_agent_start` / `context`** | 热读召回（Recall） | 同步调用 N-API `recall()`（超时 50ms，Fail-Open）；**将 L0/L1 卡片注入尾部用户/上下文消息，绝不改写 System Prompt 头部** |
| **`pi.appendEntry()`** | 血缘隐身存储 | 将 `usage_token` 与 `cited_atom_ids` 写入 Pi 的 Append-Only JSONL 会话树，**不进入 LLM 上下文窗口（0 Token 开销）** |
| **`pi.registerTool("kb_expand")`** | 二段按需展开 | 暴露极简工具 `kb_expand(atom_id)`，仅当模型判断某条 L0/L1 卡片值得深挖时，按 ID 精确拉取 L2 `spec_body` 与 `empirical_notes` |
| **`tool_call`** | Tool Preflight / Gate | 对敏感写操作或命令调用内核强规则校验，命中红线返回 `{ block: true, reason }`（Fail-Closed） |
| **`tool_result`** | 异步观测采集 | 旁路捕获 `read`（代码/文档）与 `bash`（测试输出）。重复读取可按路径与内容版本防抖。独立测试和不同贡献者的记录保留各自身份，并按 §2.4 测量入队与持久化开销。 |
| **`session_before_compact` / `turn_end`** | 压缩抢救与测试归因 | 在对话压缩前或单轮结束时，取出 JSONL 中最近的 `usage_token` 绑定当前测试结果，触发内核冷路径异步进化 |
| **`session_shutdown`** | 优雅排空 | 刷新本地缓冲队列至内核后台 Worker，等待落盘完成或超时后安全退出 |

---

## 9. 分阶段研发路线图与验收标准

为避免战线过长迟迟跑不通闭环，开发严格划分为四个可独立验收的里程碑：

### Phase 0 / v0.1：纯内核骨架与内存回归测试（优先级最高）
* **交付物**：`crates/kernel-core` 完整实现 + 纯内存 `InMemoryStore` Mock + 自动化回归测试套件。
* **核心验收用例（必须全部跑绿）**：
  1. **正向进化链**。同一问题先有低置信参考，较高等级来源自动提级或替代；反序到达的最终结果一致。孤立的日志汇总不匹配板级用例。
  2. **范围重评**。来源文件变动只定位相关主张。无关范围和按旧版本成立的结论继续有效。
  3. **负向防污染测试**：输入 `AutomatedTest(passed=false, category=ProductCodeBug)` -> 内核返回 `NoOp`，原有知识不受损。
  4. **冲突保护测试**。低等级异议保留记录，高等级来源自动替代低等级值，最高同级仍有分歧时并列显示，原文始终可追溯。
  5. **预算与资格**。构造混合状态和多范围的候选，正式输出只含可引用结论，并保留解释该结论所必需的条件。返回内容须在预算内。

### Phase 1 / v0.2：PostgreSQL 团队存储、热索引与 CLI
* **交付物**：`crates/store-postgres` + `crates/cli-daemon` + 自动导出 `schemas/*.json`。
* **核心验收标准**：
  * 通过数据库适配器完成写入、重启和查询。删除派生索引后，从权威知识文件和贡献记录重建，核对原文、贡献者、版本、证据与合并结果。
  * 用两个独立客户端验证同时贡献、同一提交重试、基于旧版本修订的情形。已确认保存的记录须可恢复。提交方可凭提交 ID 查看结果。
  * 对同一组查候选、取上下文、提交贡献操作，先测内存版，再测数据库版；记录机器、提交版本、数据规模、读写比例、并发数与缓存冷热。分别测单人读取、多人混合读写和批量导入期间的前台读取，同时核对召回与合并正确性。
  * 在 10,000 条原子知识下，已有的本地热读目标为 Agent 端 P95 低于 50ms，15ms 为进一步优化目标。更大数据量和更高并发分档扩测，报告吞吐、排队和尾延迟的变化。团队部署的端到端指标依据实测另定。
  * Git 变更通知可触发按来源定位的影响分析，分别核验复核队列和正式可见性。

### Phase 2 / v0.3：Pi 进程内直调闭环与首个真实项目试点
* **交付物**：`crates/bridge-napi` + `adapters/pi-extension`。
* **核心验收标准**：
  * `napi-rs` 成功编译 Windows / Linux 原生 `.node` 模块并自动生成 `.d.ts`。
  * 在真实项目中跑通原文采集、候选定位、受控发布、按需展开、使用反馈与纠错。用不覆盖该主张的测试通过记录验证错误晋升会被拒绝。
  * 在测试环境注入团队服务不可达、连接池忙和慢查询场景，验证 Pi 扩展的读超时与降级行为，分别记录 Agent 端等待和服务端处理耗时。

### Phase 3 / v1.0：冷路径智能增强与开放生态扩展
* **交付物**：`ReasoningPort` 模型建议适配器、复杂文档解析插头及可选的冷路径语义索引。
* **核心验收标准**：
  * Python 解析脚本通过 `cli-daemon` JSON-RPC 管道无缝接入并受 JSON Schema 校验。
  * 冲突提案可自动生成标准的 Git Patch / Markdown PR 摘要供人工 10 秒内审阅合并。

---

## 10. 给 AI 编程助手（GPT）的实施指令与开发守则

当你基于本文档编写代码时，请严格遵守以下执行约束：

1. **严禁越阶段开发**：先完整交付 **Phase 0（`crates/kernel-core` 及全部正负向内存单元测试）** 并确保 `cargo test` 全部通过，再进入 PostgreSQL 存储层和 N-API 桥接层；切忌一开始就搭建复杂的微服务、Web UI 或多数据库大杂烩。
2. **严守 Sans-IO 边界**：检查 `crates/kernel-core/Cargo.toml`，只允许引入极简纯计算依赖（如 `serde`, `serde_json`, `schemars`, `thiserror`, `sha2`），**禁止在 `kernel-core` 中引入 `tokio`、`reqwest`、`rusqlite` 或任何文件系统/网络库**。
3. **写死不变量断言**：在状态机单元测试中，显式断言任何进化动作都不会原地覆盖既有 `KnowledgeAtom.spec_body`；显式断言 `Archived` 知识永远不会出现在 `RecallResult.cards` 中。
4. **保持错误模型清晰**：使用 `thiserror` 为每个 Crate 定义明确的结构化错误枚举，在 `bridge-napi` 边界清晰区分可静默降级的读/写超时错误与必须阻断的 Gate 违规错误。
5. **所有新增数据结构必须同步 Schema 兼容**：IR 字段扩展保持向后兼容（使用 `#[serde(default)]` 与显式版本号），确保旧版本 Git Markdown 知识卡片能平滑读取。
