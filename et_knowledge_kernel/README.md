# ET Knowledge Kernel

这是一个可离线运行的 Rust 知识微内核，支持 PostgreSQL 持久化和内存样例。同一个 Agent 可以提交原文、凭线索查询人工分类树、读取已有知识，再提交带引文的解释与关系建议。完整设计见 [et_knowledge_kernel.md](./et_knowledge_kernel.md)。

## 2026-12-14 研究进展

**同一版驱动、同一调用配置下，系统能从失败记录中找出值得保留的出处，供下一位 Agent 换题复用。跨 IP 的通用自我改进仍未通过验收。** 这部分在隔离环境运行，正式插件沿用现有策略。

| 验证内容 | 结果 |
|---|---|
| [首次贡献漏收](docs/FDCAN首次函数贡献复测.md) | 项目插件修复了带版本指纹的函数引用识别，补回 5 个函数。FDCAN 两题的四位新读者各从 0/6 提到 6/6。 |
| [失败后换题复用](docs/失败后复用已核实出处与跨IP对照.md) | 4 道新题各测两次，旧检索答对 4/8，复用后 8/8。原来就稳定的 DCMI 沿用旧检索。 |
| [跨 IP 验证](docs/失败后复用已核实出处与跨IP对照.md) | 同样让模型专门选资料，带文字经验与不带经验均为 6/6。尚未测出文字经验的独立收益。 |
| [从真实回归结果获取反馈](docs/ET6801归档能给系统哪些反馈.md) | ET6801 的 12 个 IP 共 387 项历史记录中，3 项失败时命令均无异常，39 项通过时发生过命令异常。自动核对需要具体运行、用例和参数。 |

只看命中经验的 3 个函数，复用和重新选资料均答对 6/6。复用时核对原文件约需 5–6 毫秒，重新调用模型选资料平均需 9.87 秒。两种方法的读者平均用时分别为 17.45 秒和 19.25 秒。首次建立索引和独立验证另计。[逐题成绩与耗时](docs/evidence/self-repair/summary.json)

下一步重点是检验能否直接利用已有的回归记录识别生效条件，减少为每道题单独搭建验证环境的工作。仓库保留代码、报告和归档证据。完整复核还依赖本机 SDK、原工程归档和 `.local` 下的原始记录。数据库、临时试验盘和原始会话不随代码发布。

## 在本机使用 PostgreSQL

普通工程问题可以从[通用项目插件入口](adapters/project/README.md)启动。宿主先查项目适用的正式知识，结束时依据 Agent 实际引用的本地字段调用贡献入口。换项目可以继续使用同一个插件和知识库。[两个新 IP 的跨项目验收](docs/项目插件雏形验收.md)

第一阶段的完整复测入口是 [accept-stage1.sh](scripts/accept-stage1.sh)。在项目根目录运行下方命令，参数换成实际 ET6801 SVD 的 WSL 路径。脚本在项目下的独立实例上工作，需要本机 Ubuntu WSL、可从 WSL 运行的 Windows Python 及项目构建依赖。每次会保留测试数据库和原始数据，具体结果和口径见[第一阶段验收报告](docs/第一阶段验收报告.md)。

```powershell
wsl -d Ubuntu -- bash scripts/accept-stage1.sh /mnt/d/path/to/ET6801.svd
```

在本项目根目录打开 PowerShell。以下命令启动本项目的 PostgreSQL 实例并查看状态。Windows 或 WSL 重启后可再次运行 `start`。需要停止时将参数换成 `stop`。

```powershell
wsl -d Ubuntu -- bash scripts/postgres-local.sh start
wsl -d Ubuntu -- bash scripts/postgres-local.sh status
```

实例使用 WSL Ubuntu 26.04 x86_64 上的 PostgreSQL 18.6。启动脚本校验 Ubuntu 软件包 SHA-256 并解包到项目目录。数据库使用 WSL 用户身份认证和私有 Unix 套接字，TCP 监听关闭。项目内的 `.local/postgres/cluster.ext4` 是逻辑容量 1 GiB 的本地验证用数据盘，包含所有数据库、索引、WAL 和服务日志。启动时借助 WSL 的 root 权限挂载这一个文件，PostgreSQL 以普通用户运行。

**Agent 持久会话**使用下列入口，两个参数依次为人工分类文件和贡献者标识。下面的分类文件是虚构样例。业务库 `et_kernel` 首次连接时会绑定传入的分类，开始录入真实知识时请传入项目实际使用的分类文件。后续会话校验已存分类与传入文件是否一致。

```powershell
wsl -d Ubuntu -- bash scripts/postgres-local.sh agent examples/taxonomy.json engineer-a
```

每行输入一个 JSON 请求，读取一行响应，同一进程复用一个数据库连接。每份原文和每条提议分别保存 ID、载荷、贡献者和记录时间。贡献者标识由宿主提供，本机多个 Agent 共用 WSL 登录身份。

**调整分类目录。** 初始分类文件继续用作数据库的身份校验。维护者可以在已有节点之间插入目录，也可以先建空目录。PostgreSQL 单独记录这次变动。知识、出处和项目插件继续使用原节点编号。操作和 GPIO 实测见[分类目录维护](docs/分类目录维护.md)。

**多个组共用一个功能。** [GPIO 分类示例](examples/et6801-gpio-shared-feature.json)只建一个“中断类型读回”功能点。可归到此处的组和已取得证据的组分别记录。普通贡献仍提交出处和一句事实。按组查询可用 `{"op":"current","node":"gpio-interrupt-type-read","group":"GPIOB"}`。[接入方法和真实 A/B 验收](docs/GPIO共享功能与分组出处.md)

- **独立贡献**沿用 `observe` 和 `submit`。在 `proposal.link` 中写明关系、目标和理由后，双方来源都可追溯。同一贡献者重发相同 ID 与载荷得到 `already_present`。
- **修订**在 `submit` 请求顶层附加 `"revision":{"target":"p-run","base_version":1}`。目标是原始主张 ID；新提议使用新 ID 和自己的原文。数据库按目标串行检查版本。基于当前版本的首份修订推进版本；基于旧版本的建议仍持久化，响应中 `version_conflict:true` 表示需要裁决。版本推进仅代表修订顺序。
- **溯源**用 `{"op":"history","target":"p-run"}` 读取当前版本、全部建议、贡献者和出处。用 `context` 读某节点及直接共用 IP 的知识，可加 `limit` 分页，再用上一页最后一条主张 ID 作 `after`。
- **计时**在 WSL 命令的 `bash` 前加 `env ET_KERNEL_TIMING=1`。返回的 `kernel_us` 是请求处理耗时，`db_us` 是同步等待数据库往返的累计耗时，`db_calls` 是 SQL 往返次数。Agent 端往返另外测量，包含输入输出和 JSON 编解码。

## 贡献、纠错与知识输出

- `observe.item.source_context` 可选，可以填写外层函数签名、PDF 章节名或表格列名。`lookup` 会把它与原文一起检索，`submit.proposal.quote` 仍须逐字命中原文本身。只收录新材料或在聊天中给出新答案，都不会改动已采纳的结论。
- 主张先成为 `draft`。纠正时提交有独立出处的新提议，可以用显式 `revision` 指定原主张组。新提交在同一分类节点以 `conflicts` 指向具体旧提议时，也会进入该组等待复核。跨节点的关系保留双方各自的适用范围。系统依靠贡献者表达关系，自然语言相似度本身不会触发替换。
- 面向最终答案时，调用 `{"op":"current","node":"节点 ID"}`。默认按已有审核流程返回已裁决且没有待处理修订的主张；启用来源等级的节点按下文规则返回。调查用的 `context` 可查原提议。`proposals` 支持节点引用和分页。旧主张可通过 `history`、`inspect` 追溯。
- 已定位节点时可加 `query`，例如 `{"op":"current","node":"et6801.adc","query":"延时处理冲突","limit":5}`。内核在当前主张（含 SVD 字段名）和原文引句中匹配一个连续片段，忽略英文大小写，按提议 ID 分页。可传寄存器名、字段名或原文关键词。分页时沿用关键词并传上一页最后一项的 ID。结果过少时可换词，或去掉 `query` 和 `after` 从节点第一页浏览。省略或留空 `query` 都返回常规节点结果。来源策略的 `source_answers` 始终表示整个问题的状态，关键词只筛选 `proposals`。
- 读取 `history` 得到 `contribution_count`、`review_version`、全部候选和历次裁决。审核会话提交 `review`，其中 `target` 是原主张组 ID，`chosen` 是要采纳的成员。保留原结论时同样写明理由。内核在同一事务里检查审阅快照，保存审核人、理由、所见候选、采纳项和时间。若快照过期会返回 `stale_review`。历史中的 `head` 表示提交版本头，`current` 表示当前采纳项，待裁决时为 `null`。

```json
{"op":"review","decision":{"id":"review-002","target":"p-original","chosen":"p-correction","expected_count":2,"expected_review":1,"reason":"核对初始化函数的原文后，确认先前误将测试配置视为默认值。"}}
```

本机模式由宿主在启动审核进程时设置 `ET_KERNEL_CAN_REVIEW=1`，普通 Agent 会话提交裁决会返回 `review_forbidden`。该能力依赖本机宿主，团队账户认证仍属于后续部署工作。已输出到聊天或外部文件的旧答案保留原样，消费者再次查询 `current` 即可取得最新采纳结果。

首次连接时，新内核校验初始分类并将 v1–v7 库事务性迁移到 v8。v7 增加目录变更记录，v8 增加知识与分组证据的对应表。已有知识保留原先记录的范围。更早的 v5 库中，已经按 `candidate_only` 关联的贡献会回到待定队列，旧判定保存在贡献历史中。原手册的规范事实继续可查，只有重新确认的原话才会出现在当前事实卡的贡献链接中。升级内核时请重开旧内核进程。同一新版内核上的会话会在下次访问目录时看到最新层级。

## 两字段贡献入口

查询已有 GPIO 知识时，普通 PostgreSQL 会话可先发 `{"op":"lookup","clues":"ET6801 GPIO 下降沿中断"}`，再把返回的具体节点传给 `current`。一批候选通过一次 SQL 查询核对可见性。每项均带有芯片和端口路径；知识挂在寄存器或功能点时，返回能直接取到卡片的下级节点。单独输入 `GPIO` 可以跨芯片浏览。端口名按分类标签识别，支持 `GPIOA`、`GPIO0` 这样的字母或数字端口。按原文 ID 做贡献分类时，仍可定位尚无正式事实的节点。

普通 Agent 贡献寄存器知识时，提交出处和一条事实。对象、作用和条件采用来源目录的名称。动作写成 `读回` 或 `写入`，后接十进制数值。

```json
{"op":"contribute","source_ref":"ET6801 寄存器手册 p.658 §18.10 GPIOA.INTTYPECLR[15:0]","fact":"ET6801.GPIOA.INTTYPECLR[15:0] | 读回 1 | 触发类型为边沿触发"}
```

一行只写一个事实。否定作用写成 `不：触发类型为边沿触发`，有额外前提就在末尾加 `| 条件=已解锁`，多个条件各占一栏。内核按完整作用和条件集合匹配。匹配唯一登记项就返回事实 ID 和 `verification_scope=registered_fact`；有差异或出处未登记就保存为 `pending`。这条路径不需要模型复读。宿主可在 `intake.register.effect_label` 设置中文作用名，也可直接使用已有的 `fact.effect` 标识。格式不能代为找回贡献者漏填的条件。

原有自由表述仍通过 `claim` 提交。一个请求在 `fact` 和 `claim` 中任选其一。

```json
{"op":"contribute","source_ref":"ET6801 寄存器手册 p.658 §18.10 GPIOA.INTTYPECLR[15:0]","claim":"该位读回 1 表示边沿触发。"}
```

每次返回贡献 `id`。`status=linked` 表示原话已关联到一条有出处的规范主张。`receipt=created` 为首次建立，`merged` 表示复用已有主张，`already_present` 表示重复投递同一贡献。不同贡献者和措辞各自留痕。`current` 继续按问题和来源等级输出；返回卡片上的 `contribution_id` 可通过 `{"op":"get_contribution","id":"…"}` 查到首次两字段贡献的原话、出处和贡献人。

宿主沿用 `set_source_policy` 登记规范出处、原件摘录、规范值和等级。可为来源设置 `intake.aliases`（该处的其他完整定位写法）及 `intake.forms`（明确表达同一含义的句式）。每种句式由依次匹配的词组选项组成，要求消费整句。未配置句式时，完整规范出处和规范值也可直接匹配。登记本身不会发布新答案。[GPIO 读回和写入的独立规则](examples/et6801-gpio-short-policy.json)

来源未知、定位到多个不同原件、整句话无法唯一匹配时，原话保存在 `pending` 状态，回执说明原因。待确认输入不参与答案排序。宿主更新规则后，以原贡献身份重发相同两字段即可用同一 ID 重新匹配。这条入口支持已登记的出处及句式，未接入通用自然语言模型。[本地 PostgreSQL 验收脚本](scripts/short-contribution-case.py)

首次读取空节点的 `current` 时，`available_children` 列出往下能找到正式知识的直接子分类。用其中的 `node` 继续查询，可逐层到达知识所在的位置。空数组表示这些分支里没有可读的正式知识。分页末尾或仅因关键词未命中而返回的空页不提供子分类提示。维护者可用 `catalog_children` 查看全部直接子分类，包括空目录。

### 从手册首次贡献

宿主用 `python3 scripts/index-manual-rows.py PDF SHA256 芯片 IP 输出.json` 为固定版本的寄存器手册建立原文索引，启动贡献会话时将 `ET_KERNEL_MANUAL_ROWS` 指向这个宿主管理的文件。芯片和 IP 对应已有分类，例如 `et6801.gpioa`。建索引只记录整行原文和位置，首次贡献前 `current` 仍为空。

Agent 沿用 `source_ref + fact`。定位符可从索引键取得，例如以下请求。

```json
{"op":"contribute","source_ref":"ET6801/et6801_reg.pdf@sha256:d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727#pdf-page=659;section=18.12;GPIOA.INTPOLCLR[15:0]","fact":"ET6801.GPIOA.INTPOLCLR[15:0] | 写入 1 | Clears the interrupt polarity bit."}
```

对于同页完整、具有明确 `Write` 和 `Read back` 数值枚举的寄存器行，内核按对象、动作和值取出该表项，逐字核对完整作用。本路径采用原文作用，句尾句号可省略。核对通过后在同一事务内保存提议、原文和自动核对记录，返回 `manual_table_entry`。其他 Agent 用 `lookup` 定位 IP 后从 `current` 读取已有事实和引文，查询会话无需加载原文索引。跨页表格、额外前提和需要自由翻译的结论留待定。现有来源策略继续优先处理其已登记的事实。[首次贡献验收脚本](scripts/gpio-first-contribution.py)

### 从 SVD 首次贡献

宿主在项目目录运行 `bash scripts/postgres-local.sh register-svd 文件.svd`。默认将原件和外设索引保存在 `.local/svd/<数据库名>/`，也可用 `ET_KERNEL_SVD_DIR` 指向宿主管理的目录。首次登记的芯片版本作为初始版本，同一内容从另一目录登记仍返回相同标识。其他内容可先登记，再由审核会话调用 `publish_svd` 选择项目使用的版本。在线登记回执反映该数据库的选择，离线回执的 `active_basis=offline_catalog_default` 表示目录的初始设置。

### 追溯、撤回和资料换版

普通贡献沿用原接口。对于有来源等级的工程问题，`current.official_rulings` 给出正式采纳的值，冲突或缺证据时该值为空。`source_support` 使用 `node` 和 `value` 展开各份有效出处、贡献者和等级。原提议、已变更的证据和裁决分别通过 `history`、`governance_history`、`source_history` 追溯。

审核会话可在一次事务中撤回或恢复多项。下例中的目标须换成实际提议编号。要撤一条原文或一份完整的已知原件，`kind` 分别用 `source` 和 `edition`，目标分别填写完整出处或 `sha256:<64位小写摘要>`。每次提交取全库最新治理修订号，可从 `governance_history` 按修订号分页读取。初始修订号为 0。相同身份用相同请求编号和内容重试可取回原回执。

```json
{"op":"apply_governance","id":"withdraw-001","expected_revision":0,"reason":"本条结论把读回值当成了写入效果","changes":[{"kind":"proposal","target":"实际提议编号","withdrawn":true}]}
```

审核会话用 `publish_svd` 发布已经登记的同一芯片的另一份 SVD，提供请求编号、预期的芯片发布修订号、当前来源、新来源和原因。文件尾部的字段定位不属于这两个来源标识。已有且可核验的字段属性会在同一事务里重新计算，缺失字段列入回执。文件登记顺序不会推翻显式发布。用 `svd_history` 加 `device` 查看历次发布及逐项结果。撤回与发布权限由宿主提供，目录变动沿用独立的目录管理权限。[第三阶段工程实例与验收](docs/第三阶段知识演化与治理验收.md)

```json
{"op":"publish_svd","id":"select-sdk-snapshot","expected_revision":0,"previous":"svd:sha256:<原版本摘要>","source":"svd:sha256:<新版本摘要>","reason":"项目改用已确认的 SDK 快照"}
```

登记时同时索引原件中独立外设实例显式声明的 `baseAddress`。旧目录可在相同目录配置下重新登记对应版本的 `original.svd`，补建索引并保留原件和指纹。JSONL 接口 `svd_peripheral` 接受 `source_ref`，格式为 `svd:sha256:<摘要>#AHBDMA1/baseAddress`。回执返回原件字面值和版本启用状态。已知实例缺少地址时值为 `null`，未找到实例则返回错误。项目插件只展示当前版本。[跨会话实测](docs/答复交付与必读资料修复实测.md)

Agent 把回执的 `source` 与字段名拼成 `source_ref`，例如 `svd:sha256:<64位摘要>#ADCA.EOC_STS.EOC_ALM_VCNUM`。调用 `svd_field` 并传入这个引用可读取该版本的完整字段说明和属性。正式贡献沿用 `contribute` 的两个字段。比如用上述引用作为 `source_ref`，用 `ADCA.EOC_STS.EOC_ALM_VCNUM | 位宽 | 4` 作为 `fact`。

可贡献字段说明、位宽、位偏移和访问属性。说明须保留该字段的完整原文。初始分类中的芯片和直属 IP 须能按名称或别名唯一对应。后续插入显示层级仍沿用这两个编号。登记资料只建立证据索引，首次贡献通过后才在对应 IP 的 `current` 出现。核对范围为 `svd_field`。如只摘取某个枚举值的含义、遗漏前提或给出实测结论，贡献留待定。[真实 SVD 验收脚本](scripts/test-svd-first.py)

### 自由表述与寄存器候选

接入的 Agent 可以在同一个 `contribute` 请求里附上 `candidate`。始终保留贡献者的原话。Agent 根据已知出处补足芯片、寄存器和字段，使用约定的动作、作用及条件标识，将原话中对应动作、值和作用的连续片段分别放进 `anchors`。作用标识由接入方和来源目录共用，例如 `edge_either` 表示边沿触发且该位不能区分方向，`clear_type_bit` 表示清除中断类型位。

```json
{
  "op": "contribute",
  "source_ref": "ET6801 寄存器手册 p.658 §18.10 GPIOA.INTTYPECLR[15:0]",
  "claim": "驱动写 GPIOA.INTTYPECLR 时，掩码里置 1 的位置对应要清掉的中断类型位。",
  "candidate": {
    "coverage": "complete",
    "fact": {"subject":"ET6801.GPIOA.INTTYPECLR[15:0]","action":"write","value":1,"effect":"clear_type_bit","conditions":[]},
    "anchors": {"action":"写","value":"1","effect":"清掉的中断类型位"}
  }
}
```

若原话只部分落在一个事实内（例如还声称会清掉挂起中断），用 `partial`。疑问、猜测或无法确定指向时用 `uncertain`。这两种状态可省略 `fact` 和 `anchors`。只有整句可表达为一条事实时才填 `complete`。提取时应保留原话的方向、条件和作用，即使它们与已知手册结论相反。

宿主针对来源的技术事实登记一次 `intake.register.fact` 及逐字摘自 `quote` 的 `evidence`。内核先确定唯一版本的出处，校验原话片段、可识别的字面矛盾，再精确比较对象、动作、数值、作用和条件集合。找不到唯一候选时返回 `pending`。命中登记整句的贡献可以直接关联；其他结构匹配的自由表述还须核对原话。同一事实的不同措辞共享主张 ID。[GPIO 来源登记](examples/et6801-gpio-short-policy.json)

### 独立核对原话

普通 Agent 仍只提交一次。对于新的自由表述，回执 `awaiting_independent_reading` 表示还在等第二次解读。宿主给独立模型会话分配单独的身份和 `ET_KERNEL_SEMANTIC_READER=1`。可使用同一模型的新上下文。以本机样例库为例，会话入口如下。

```powershell
wsl -d Ubuntu -- env ET_KERNEL_SEMANTIC_READER=1 ET_KERNEL_DATABASE=<数据库名> bash scripts/postgres-local.sh agent <分类文件> semantic-reader
```

读者请求 `{"op":"reading_tasks","limit":32}`，每项只有任务 ID、出处和原话。让模型忠实表达整句，包括作用受到肯定、否定还是存疑，以及是否还有实质前提或第二项主张。动作和值已经属于事实本身，例如“当读回 1 时”无需再记成生效条件。返回任务原 ID 和一个逐字摘录，下面是一条否定写入作用的回执示例。

```json
{
  "op": "record_reading",
  "id": "<任务 ID>",
  "reading": {
    "polarity": "denied", "coverage": "complete",
    "fact": {"subject":"ET6801.GPIOA.INTTYPECLR[15:0]","action":"write","value":1,"effect":"clear_type_bit","conditions":[]},
    "basis": "写入 1，并不会清除对应的中断类型位"
  }
}
```

内核在同一事务内保存解读并重新处理正在等它的贡献。否定核心作用、遗漏条件、非完整陈述和事实字段不一致均保留待定。第二次解读与第一候选和当前来源登记都相符时返回 `verification_scope=independent_reading`。同一出处和完全相同的原话可复用已完成的独立解读。若读者离线，队列保存在 PostgreSQL；普通查询继续使用已有规范事实。`get_contribution` 可查看原话、独立解读、摘录、当前状态和历次候选（最近十次）。旧版 `candidate_only` 出现在历史判定中。

阅读会话只开放取任务和回填两种操作，内核拒绝贡献者给自己的任务回填。独立性仍依赖宿主提供独立上下文和身份。模型推理在接入端运行，本地内核提供持久队列、去重和确定性的比较。如果两遍都误解了同一句话，自动关联仍会出错。[GPIO 独立解读盲测](docs/research/GPIO否定与生效条件盲测.md)

## 按问题与来源等级自动取舍

此功能用于 PostgreSQL 中**一个节点对应一个问题及适用范围**的场景，例如“ET6801 UART0 THR 的访问条件”。普通 Agent 仍使用 `observe`、`submit` 和 `current`。受信任的宿主会话通过 `set_source_policy` 登记该问题的来源类别、等级（1 低、2 中、3 高）和已从原件提取的记录。每条记录绑定具体源码或文档位置、原句、规范值和类别，参见 [UART 手册样例](examples/et6801-uart-thr-source.json)。

首次配置传入 `node`、`expected_version: 0` 和 `policy: {"levels":{"manual":3},"sources":[…]}`。sources 中每项含 `source_ref`、`quote`、`value`、`category`；节点在请求外层指定。后续变更携带当前版本，重复配置原样返回，版本过期且内容有变时拒绝更新。政策生效时会对该节点已有贡献重新取舍。普通贡献者无法登记来源。宿主负责从可信原件及版本提取、核对原句与规范值；内核不自行认证文件路径或解释任意 PDF。

- 当前问题下，完整协议 `submit` 的来源位置、引文、规范值同时命中登记记录时，才继承该类别的等级。未命中按低置信线索处理。两字段入口 `contribute` 可以先将匹配的不同表述归到同一规范事实。
- 唯一最高且为中/高等级时，`current.proposals` 返回一条 `knowledge_state=source_ranked` 的答案；原贡献仍保留。同级最高值冲突时，正式答案留空，`source_answers` 返回 `conflict`、总选项数及最多 10 个选项和出处。只有一条低等级说法时为 `low_reference`，没有记录时为 `unconfirmed`。同一范围的状态摘要独立于 `proposals` 的分页。
- `submit` 的 `source_selection` 返回提交后的状态。使用 `{"op":"source_history","node":"节点 ID"}` 查看历次生效变化、策略快照及触发方。来源变化与答案更新在同一事务中提交；`current` 读取已计算的结果。当前版本对有新贡献的受管节点重算该节点，热点问题的写入规模仍需压测。

本机已启动项目 PostgreSQL、已构建带 postgres 特性的发布二进制时，可运行以下隔离回放。每次创建新测试库，业务库保持原状。

```powershell
wsl -d Ubuntu -- bash scripts/cargo-local.sh build --locked --release -p kernel-cli --features postgres
wsl -d Ubuntu -- bash scripts/postgres-local.sh run python3 -B scripts/source-rank-case.py examples/et6801-uart-thr-source.json
```

两次独立盲答、来源顺序和纠错回放的结果见 [ET6801 UART 首轮验收结果](docs/research/ET6801-UART首轮验收结果.md)。

## 固定版本 SDK 默认值的自动裁决

CRC 默认值案例用于验证纠错机制。其结果是 SDK 的软件赋值，仅保存在试点库。正式芯片知识的准入要求见[设计文档 §2.2](./et_knowledge_kernel.md#芯片功能知识的准入与输出)。当前裁决接口记录采纳状态，芯片知识的内容筛选仍需单独实现。

宿主可以为某个数据库、分类节点和主张组启用 `sdk_u32_default_v1`。本机启动入口读取 `.local/postgres/policies/<数据库名>.json`，直接运行二进制的宿主可通过 `ET_KERNEL_AUTO_POLICY` 传入策略文件。业务库默认沿用人工复核流程。

策略指定源码快照的 SHA-256、来源定位、函数签名所需的类型和参数、目标字段，以及能完整表达这个问题的句式。句式用 `{value}` 标出数值位置。主源码和可作为旁证的源码都按固定哈希读取。贡献者仍可按原协议提交 PDF、测试或自由文本。

普通 `submit` 将新意见与旧主张关联后，若组内出现争议，内核在同一事务里执行核对。验证器读取本机源码，从唯一的直接赋值提取无符号整数，对照组内各候选的完整主张、原句和文件行号。唯一匹配的候选成为当前结论。来源变更、条件赋值、重复赋值、额外语义或多个同样符合条件的候选都会保留争议。该规则核对源码层的常量默认值；编译选项的效果、芯片复位值和板上运行结果分别需要对应证据。

- `submit` 的原收据仍然有效，命中规则时响应顶层增加 `auto_review`。其中 `adopted` 表示已采纳，`pending` 附带保持待裁决的原因，`not_applicable` 表示本次没有适用的争议。
- 当宿主修复来源路径或恢复已登记的快照，可调用 `{"op":"recheck","target":"原主张组 ID"}` 重验。`recheck` 只能使用宿主配置，重复执行不会重复裁决。
- `current` 的机器采纳项自带 `verification`，记录源码哈希、行号、赋值原句、提取值和规则指纹。`history` 中对应裁决的执行者为 `kernel/source-default`。后续切换 SDK 版本时，原裁决仍归属于记录的旧快照。

## PostgreSQL 验收与性能复测

以下验收在项目目录创建一块临时测试盘。该轮的贡献、读者和重启共用这块盘；命令结束后回收测试盘，报告保存在 `.local/tests`。默认正式库可以同时服务。原有的独立压测、纠错、短贡献与来源等级测试的 `run` 命令也会进入测试盘。

```powershell
wsl -d Ubuntu -- bash scripts/cargo-local.sh test --workspace --locked --features postgres
wsl -d Ubuntu -- bash scripts/cargo-local.sh build --release --locked -p kernel-cli --features postgres
wsl -d Ubuntu -- bash scripts/postgres-local.sh test python3 -B scripts/test-postgres.py --restart-local
```

脚本使用多个真实内核进程，验证并发重试、独立补充、版本冲突、来源隔离和重启后的逐项恢复。四个客户端通过正常接口写入一万对原文与主张，覆盖 128 个合成功能点。随后测单客户端和三个读客户端加一个写客户端时的 P50、P95、P99。上下文每页 25 条。分类候选使用会话缓存的人工分类树，凭原文 ID 检索时先从数据库取原文。

测试库名、分类文件、JSON 报告和实际查询计划保存在 `.local/tests/<测试库名>/`。需要测 Windows 客户端时，将压测和 Windows 读者放进同一次验收。下面的命令在回收前完成两个客户端的测量，另跑真实 SVD 用例。

```powershell
wsl -d Ubuntu -- bash scripts/accept-stage1.sh <WSL中的ET6801-SVD路径>
```

用 `wsl -d Ubuntu -- bash scripts/postgres-local.sh space` 查看正式盘的可用空间、数据库数量、事务日志及所选库的知识表、索引、候选结论和出处数量。新的多步测试用 `postgres-local.sh test bash <整轮脚本>` 一次包住，生产者和读者使用同一盘。需要留档的试点须在这一轮退出前导出数据库和引用的原件、索引、分类与版本。强制结束后，下一次测试会回收已无人使用且带本工具标记的盘。显式指定的历史长期试验实例继续由调用者管理。

本机 CRC 纠错演练使用独立的 `et_evolution_*` 库，从旧版数据结构开始。下面的命令覆盖错误已被采纳、新证据入库、修订暂挂、采纳修正、重复错误、并发裁决和新会话读取。原始 SDK 摘录、来源路径和哈希存于项目本地的试点目录。

```powershell
wsl -d Ubuntu -- bash scripts/postgres-local.sh run python3 -B scripts/test-postgres.py --evolution .local/pilots/et6801-crc-evolution/fixture.json
```

自动裁决用独立的 `et_auto_*` 库验证真实 SDK 默认值，用 `et_rule_checks_*` 库验证拒绝条件、并发和其他数值。所有变体源码都生成在当前项目测试目录下。

```powershell
wsl -d Ubuntu -- bash scripts/postgres-local.sh run python3 -B scripts/test-postgres.py --auto-default .local/pilots/et6801-crc-evolution/fixture.json
```

长期设计和验收目标见 [RFC §2.4](./et_knowledge_kernel.md#24-数据库多人贡献与效率监测)。

## 运行内存样例

在此项目根目录的 PowerShell 中执行：

```powershell
wsl -d Ubuntu -- bash scripts/cargo-local.sh test --workspace --locked
wsl -d Ubuntu -- bash -c "bash scripts/cargo-local.sh run --quiet --locked -p kernel-cli -- examples/taxonomy.json < examples/session.jsonl"
```

第一条命令运行回归测试。第二条命令以人工定义的[示例分类树](./examples/taxonomy.json)启动一个会话，并按行回放[示例输入](./examples/session.jsonl)。样例采用虚构芯片和资料。

- 第 4 条响应中，只有 `RXWM` 线索的摘录命中 4 个节点。第 5 条响应仍保留摘录原文，归类建议为空。
- 第 8 条响应中，Agent 从芯片 A 的 UART0 功能点读到公共 IP 手册的主张，随后提交 A 的实测记录和可能冲突的理由。
- 最后两条响应分别查询芯片 A 和 B。A 可见公共手册和 A 的运行记录，B 只引用公共手册。每条主张都能追溯到原始出处。

## 让 Agent 参与判断

内存模式下，宿主启动下面的命令并保持进程打开。通过标准输入每行写一个 UTF-8 JSON 对象，通过标准输出每行读取一个响应。宿主可以直接使用自己当前的模型和会话。

```powershell
wsl -d Ubuntu -- bash scripts/cargo-local.sh run --quiet --locked -p kernel-cli -- examples/taxonomy.json
```

| 操作 | 输入和作用 |
| --- | --- |
| `observe` | 提交 `item`，含稳定 ID、来源定位 `source_ref`、原文 `text`。已知分类范围时可附 `scope`，未知时省略。来源可为 PDF 页码、测试记录或人的笔记。 |
| `lookup` | 以 `observation` 的原文或自由文本 `clues` 查分类候选，返回节点 ID、完整路径和命中词。已有来源范围会约束查找。可用 `limit` 限制数量。 |
| `context` | 按 `node` 读取本节点和人工通过 `uses` 直接引用节点的主张。每项保留所属节点、原文引句和出处。 |
| `submit` | 提交 `proposal`，包含稳定 ID、来源观察 ID、节点、自然语言主张和逐字引文。有旧主张时可附 `link`，给出目标主张 ID、关系和理由。可选关系为 `same`、`supplements`、`conflicts` 或 `related`。 |
| `inspect` | 以 `observation` 读取原始材料及已提交的所有建议。无法判断归属时，材料可一直保留在这个状态。 |

成功响应为 `{"ok":true,"result":...}`，错误响应含 `error.code` 和 `error.message`。相同 ID 与相同载荷重试返回 `already_present`，同一 ID 改写原文或主张会返回 `id_conflict`。

内核检查节点、范围、目标和引文是否有效。主张与关系均保留为 Agent 提议，即便引文能在原文中找到，语义正确性仍需另行判断。内存模式的状态仅在进程内有效，保留请求序列即可从空会话回放。PDF 提取和在线模型调用由宿主承担，当前样例中的语义判断为预先给定的测试输入。

## 项目目录约定

| 路径 | 用途 |
| --- | --- |
| `et_knowledge_kernel.md` | 内核设计草案，保留在项目根目录 |
| `crates/kernel-core/` | 内存数据、分类树和知识操作，无文件或网络 I/O |
| `crates/kernel-cli/` | 标准输入输出适配器及端到端回归测试 |
| `examples/`、`scripts/` | 可回放样例及本地 Cargo 运行入口 |
| `.local/postgres/` | 项目数据库、已校验的 Ubuntu 软件包、运行程序及挂载目录 | 
| `.local/tests/` | 按测试库名分类的合成数据目录、验收报告及查询计划 |
| `.local/references/` | 供分析的历史仓库副本。当前的 `et-harness/` 保留了 Git 历史，检出提交为 `0593707` |
| `.local/toolchains/` | 本项目工具链。运行脚本从已校验的 Rust 1.85.1 压缩包在此展开 Linux 工具链，使用随附依赖源码离线编译 |
| `.local/cargo/`、`.local/target/` | Cargo 缓存、编译结果和测试二进制 |
| `.local/tmp/` | 本项目的临时脚本、中间文件和一次性输出 |
| `.graphflow/` | GraphFlow 在本项目内生成的索引辅助数据 |

本项目产生的下载、参考副本和临时文件均放在上述项目内目录。后续运行工具时，若工具需要缓存或构建目录，也将其显式设在项目内。`.local/` 和 `.graphflow/` 已列入根目录的 Git 忽略规则。
