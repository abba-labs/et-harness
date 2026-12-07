# TRACE_CTI 首次盲测与跨页专项

2026-11-30，冻结上轮 SCB、TRACE_FUNNEL 验收后的项目插件和知识内核，用普通工程问题检验另一位 Agent 能否直接复用知识。开考前锁定了 37 个实现及隔离配置文件。1,561 份历史工程提示、57 份报告和设计文档中没有找到 TRACE_CTI 的既往工程题。四份资料、两个问题和评分条件都在开考前封存。A、B 均使用 GPT-6.1 Terra 中等，B 是新会话，只看到查询所得卡片。[实现版本](../.local/tests/frozen-ip-audit-20261130/before-freeze.json) · [历史核查](../.local/tests/frozen-ip-field-20261130/prior-coverage.json) · [封题](../.local/tests/frozen-ip-field-20261130/freeze.json)

## 首次工程题

工程问题是处理器停钟并恢复时，怎样处理与该处理器相连的交叉触发接口，以及 SDK 现有双核 WFI 压测能证明什么。A 得到 Arm CoreSight SoC-400 手册、ET6801 SVD、设备头文件和 SDK 内带 ET6001 名称的压测源文件。手册第 315 页第 8.2.3 节给出建议及原因，同一页还列了两个操作步骤。SDK 含有这段压测程序，但随题没有 ET6801 板上运行回执。[真实手册原页](../.local/tests/frozen-ip-field-20261130/grading-page.png) · [封存的评分条件](../.local/tests/frozen-ip-field-20261130/grading-only.json)

第一次 A 读完四份资料。正式入库两条，一条是该版手册第 315 页第 51–58 行，包含条件、原因和两步操作，另一条是 WFI 压测函数的源代码。B 没有读取原文件或调用外部工具，引用了这两条记录。它回答 Arm 建议在停钟前禁用相连的 CTI，先清 CTIINEN 的事件到通道映射，再清 CTIOUTEN 的通道到事件映射，目的是降低意外事件进入交叉触发系统或在恢复时钟时影响处理器的可能性。B 也指出源码没有相应板测回执。这次工程题的手册条件和步骤在第一个 A 到第一个 B 之间就完整传递了。[首位 A 原答](../.local/tests/frozen-ip-field-20261130/A/submission.json) · [首位 B 原答](../.local/tests/frozen-ip-field-20261130/B/submission.json) · [来源与访问审计](../.local/tests/frozen-ip-field-20261130/delivery-review.json)

## 去掉手册后的对照

撤去手册后，用相同的 B 题目另开会话。数据库有且仅有正例中同一版本、逐字相同的 WFI 源码。B 能说明这段代码做了双核 WFI、唤醒和压力测试，但明确说缺少停钟前的 CTI 处置及后果依据，不能证明板上通过。题内使用 WFI 源码是为了核对该用例的证据范围；该函数没有显示 CTI 测试。单凭它被放在这道 CTI 题的资料清单中，不能认定它是 CTI 的硬件覆盖项。[去手册后的 B 原答](../.local/tests/frozen-ip-field-control-20261130/without-manual/B/submission.json) · [正负两边逐条核对](../.local/tests/frozen-ip-field-control-20261130/matches-original.json)

第一次建立去手册库时，测试器给内核传了缺少登记清单的空目录，B 尚未启动就报错。改的是对照脚本。另起独立盘后重放同一个 A，逐字核对原答、读取轨迹及两条正式记录，再用同盘新库只关掉手册贡献。正例成绩和计时沿用第一场真实 A/B。[保留的故障记录](../.local/tests/frozen-ip-field-20261130/without-manual/harness-failure.json) · [负例隔离审计](../.local/tests/frozen-ip-field-control-20261130/without-manual/observation.json)

## 贡献的额外时间

A 整道工程题用时 99.01 秒，B 只查库回答用时 15.49 秒。用 A 完全相同的原答及读取记录，对手册贡献开、关各跑五次，每对用新库并交替顺序。打开贡献后的交付额外等待中位数为 **8.03 毫秒**，五对差值为 4.40 至 15.92 毫秒。手册选段至收到内核回执的中位数为 11.55 毫秒，其中数据库调用 6.98 毫秒。重复提交中位数 9.46 毫秒，复用已有记录。整题差值和流程内部用时分别测量。实际首轮两次写入，从请求到回执，手册 11.47 毫秒，源码 8.57 毫秒。登记这版手册的索引用了 427.65 毫秒，贡献没有追加模型调用。[五对原始计时](../.local/tests/frozen-ip-field-20261130/pairs.json) · [首次写入和模型耗时](../.local/tests/frozen-ip-field-20261130/delivery-review.json) · [登记耗时](../.local/tests/frozen-ip-field-20261130/registration.json)

## 跨页专项

TRACE_CTI 通过后，用已测过的 TRACE_FUNNEL 做另一道提前封存的工程题。CoreSight 手册第 294 页第 6.2.6 节说明进入拓扑检测的方法，下一页才说检测时不能同时使能多个输入，硬件不会阻止这种编程错误，检测结束后必须复位系统。第 89 页也独立支持进入模式和复位，只找到这两项不足以答全本题。[原页与评分条件](../.local/tests/frozen-ip-crosspage-20261130/grading-only.json) · [可接受的另一处出处](../.local/tests/frozen-ip-crosspage-20261130/alternative-evidence.json)

**首次跨页交接失败，有两个独立的原因。**

1. A 查了四份资料，读了手册中 18 个不同的物理页，没读到第 294、295 页。搜索“topology detection”先命中较早的条目。A 从其他页答对了进入集成模式和系统复位，却误称手册没有明确说同时开两个输入不合法，也漏了硬件无保护。[A 原答](../.local/tests/frozen-ip-crosspage-20261130/live/A/submission.json) · [真实读取记录与隔离审计](../.local/tests/frozen-ip-crosspage-20261130/live/role-audit.json)
2. 评分时绕过 A 的搜索，直接把同一版本第 294、295 页正确的两段行号给正式选段器。两处各自都能核对版本和行号，合在一起仍选不出完整知识。现有索引按页保存，碰到本页没结束或从前页接下来的小节，会保留空缺。单页定位也不能如实表示双页共同支撑的条件和后果。[给足正确行号的对照](../.local/tests/frozen-ip-crosspage-20261130/live/direct-index-probe.json)

B 最终拿到第 82 页的普通端口使能表和 SWO_Init 源码。它说明缺少检测模式依据，也没有声称板上通过，但未能回答禁止多输入、无硬件保护、检测后须复位。**另有一处不能忽略的适用范围问题**：B 引用的表包括 EnS4，手册第 80 页说明实际实现哪些字段取决于配置，这句没有随续表入库。当前 ET6801 SVD 把这个实例描述为四进一出，只列 ENS0–3。B 说的是通用表，并未声称观察到第五路，但在回答 ET6801 时未交代该区别。[B 原答](../.local/tests/frozen-ip-crosspage-20261130/live/B/submission.json) · [第 80、82 页与 ET6801 SVD 的逐项对照](../.local/tests/frozen-ip-crosspage-20261130/live/instance-scope.json)

A 完成跨页题用 122.30 秒，B 用 18.21 秒。成功入库的是普通寄存器表和源码，所问的跨页知识入库 **0 条**。开关五对增加的 12.03 毫秒测的是普通表的贡献，无法据此估计成功贡献一条跨页知识要多久。[专项评分](../.local/tests/frozen-ip-crosspage-20261130/live/grade.json) · [计时](../.local/tests/frozen-ip-crosspage-20261130/live/cost.json)

## 验收结论

当前版本通过 TRACE_CTI 首次盲测和去手册对照，跨页专项未通过。下一次改动应先保护容易误用的续表，把型号限定和原表一起核对，再让已核对的同一小节保留两页出处；资料检索还需要让 A 找到相关功能小节。复测时分别验证“给正确页能否收全”和“A 自己能否找到”，两道关卡分开判分。此次只修了反例测试脚本，生产实现和 Agent 使用规则均保持封题时的版本。试验盘均已回收。[TRACE_CTI 独立评分](../.local/tests/frozen-ip-field-20261130/reviewer-grade.json) · [版本与空间复查](../.local/tests/frozen-ip-audit-20261130/closeout.json)
