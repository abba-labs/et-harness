# ET6801 Harness 的 ADC 与 SRPWM 知识库试点

2026-11-27。目标是判断知识内核能否服务于下一个 IP 的驱动验证。资料取自用户指定的本地 `01_Code` 工作树，分支 `codex/dev`，HEAD 为 `587d7773c191e076d96f095b6226bd9e9f484789`，工作树已有未提交改动。盘点采用当前磁盘文件。实验数据写入知识内核项目内的独立 PostgreSQL schema，未改 Harness 源码、运行配置及正式测试记录，未编译、下载或操作板卡。

## 工程现状

| 证据口径 | 核对结果 |
|---|---|
| 当前生效的功能测试白名单 | AES、CORDIC、CPU、CRC、DMA、DualCore、FMAC、Resource、STIMER、SYSCNT、UART、WDG。12 个测试模块共登记 189 个用例标识，包括平台资源和双核等测试模块。参数化后的一次执行项数另算。 |
| 已有 PC 驱动、未进入功能测试白名单 | CAN、CRG、GPIO、I2C、IPCM、SPI、SPINLOCK、SYSCTRL、XBAR。I2C 的合入记录还给出了离线验证和固件构建结果。电性和压力测试的独立白名单目前均为空。 |
| 可追溯的全量 FPGA 回归 | 2026-09-28，Run `7eee00f8-cdfb-479d-9728-26313f268011`，12 个模块、385 项，375 PASS、3 FAIL、7 SKIP。失败来自 STIMER 的暂停场景和 WDG 的两组 NMI 场景。后来的 FMAC 单项流水线 `bdf4d621-3eee-4ba0-939b-500c34149a27` 为 52/52 PASS，独立于前述全量统计。 |
| 下一批 ADC、SRPWM | SVD 和 CMSIS 头文件已有相应字段，板级文件也有特定 SRPWM 引脚引用。两个 IP 都未发现专属 PC 硬件驱动目录、固件服务目录或正式功能 Case 登记。 |

原始依据见 [功能白名单](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/pc/test_cases/function_test/ip_registry.py)、[历史全量回归及勘误](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/artifacts/records/ET6801/_PIPELINE/FPGA_REGRESSION.md)、[I2C 合入记录](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/artifacts/records/ET6801/I2C/current/DRIVER_MERGE_VALIDATION.md)。

## 驱动问题、出处与用例输入

| 问题 | 从项目资料得到的答案 | 消费端从知识卡生成并核对的离线测试输入 |
|---|---|---|
| ADCA 软件触发虚拟通道后，能否轮询触发位判定转换完成？ | `VC_FORCE.SARC_VC_FORCE[15:0]` 的寄存器偏移为 `0x7C`。对应位写 1 发出软件转换请求，写 0 无效，读该位返回 0。读回 0 不能用作完成判据。 | 对 VC0、VC7、VC15 写入的请求掩码分别为 `0x0001`、`0x0080`、`0x8000`。本轮没有验证转换完成的观测路径。 |
| SRPWM0 如何选择上下计数，同时保留同一寄存器的其他设置？ | `TB_CTL.TB_MD` 位于偏移 `0x1C` 的 bit 4。`0` 选择上下计数，`1` 选择向上计数。 | 对假定原值 `0x30`，选择上下计数得到 `0x20`。对假定原值 `0x21`，选择向上计数得到 `0x31`。这些数值验证驱动侧位运算，未测 PWM 波形。 |

项目 SVD 字段正文用于解释行为；同项目 CMSIS 头文件用于核对掩码和位号；ET6801 手册物理第 47、965 页用于交叉核对。SVD 与生成头文件可能同源，未作为两票独立证据。SVD、头文件和手册指纹及引文均在回执中。[项目 SVD](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/firmware/chips/et6801/svd/ET6801.svd) · [ADC 位定义](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/firmware/chips/et6801/driver/CMSIS/Device/Include/et6801.h:8650) · [SRPWM 位定义](D:/lihuan/vibe_code/codex/workspaces/ET_Harness_Refactor_Unified_Local_git/01_Code/firmware/chips/et6801/driver/CMSIS/Device/Include/et6801.h:6736)

## 正式入口与对照

| 阶段 | ADC | SRPWM |
|---|---|---|
| 已有人工分类和功能节点，首次提交 SVD 出处 + 规范事实 | 待定，`unknown_location` | 待定，`unknown_location` |
| 额外用原版 PDF 索引器处理目标章节，再提交目标位置 | ADC 章提取 0 行，目标位置待定 | SRPWM 章提取 9 行，目标小节不在索引，待定 |
| 宿主提取完整 SVD 字段、登记出处、原文、规范值与等级，再从普通会话贡献 | 正式采纳 | 正式采纳 |
| 人为注入旧错误，正式 SVD 纠正后重发旧错误 | 新答案保持生效，旧记录可追溯 | 新答案保持生效，旧记录可追溯 |
| 将错误解释或“已在 FPGA 验证通过”附在真实 SVD 出处后提交 | 两条均待定 | 两条均待定 |
| 新普通会话仅查询知识库 | 3 个请求取回正确卡片 | 3 个请求取回正确卡片 |

SVD 对照由试验脚本选定两个字段，从 XML 原文、位号、宽度、访问属性及偏移机械构造规范值，宿主通过 `set_source_policy` 登记。贡献端用 `contribute.claim` 提交同一份规范文本。这样验证了可信来源接入后的选用、幂等和复用，未证明原始的 `contribute.fact` 可以自动理解任意 SVD。先前的两个待定输入也没有被本试验自动重算。

纠错时，专用测试来源中的错误笔记先按 2 级采纳；宿主配置的项目 SVD 为 3 级。仅登记 SVD 时旧值仍生效，实际贡献到达后新值取代旧值。第三个客户端重发正确贡献得到 `merged`。这些是隔离库中的定向故障注入。复用由独立 CLI 客户端执行；查询时未传事实 ID，测试按预设题目和断言评分，未做两个模型的自然语言盲测。

两份目标表都跨页，ADC 还是 WO 字段；现有 PDF 索引以同页且满足特定 RW 寄存器排版的行作候选。SVD 路径在现有正式入口也没有通用来源适配。下一次验收应优先把版本化 SVD 文件和字段路径作为出处，把同一问题换成事先未选的字段。成功标准为宿主只提供可信文件及分类，能够首次贡献、保留字段原文、纠正错误并让另一个会话复用。持续跑更大试验前还应处理本项目测试盘余量，本轮结束时剩余约 3.3 MiB。

[完整请求、当前答案与来源变更历史](../../.local/pilots/adc-srpwm-harness/adc_srpwm_cbd516a4c290/report.json) · [原版 PDF 索引对照](../../.local/pilots/adc-srpwm-harness/adc_srpwm_cbd516a4c290/pdf-check.json) · [查询与离线用例输入](../../.local/pilots/adc-srpwm-harness/adc_srpwm_cbd516a4c290/vectors.json)
