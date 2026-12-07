# SCB 第 62 页的警告能否交给下一位 Agent

2026-11-30，在项目的正式贡献入口做对照。A 分析真实的 PDF、ET6801 SVD、SDK 驱动和测试源码。B 用新会话，只能看到本次数据库给它的卡片。A 和 B 均用 GPT-6.1 Terra 中等。所有写入使用项目目录内的临时 PostgreSQL。

## SCB 同题对照

评审题问一级缓存启用的条件、操作顺序、跳过时的后果，以及现有性能用例能证明什么。依据是 Arm Cortex-M7 r1p2 手册 DDI 0489F，物理第 62 页，第 4.1.3 节，第 11–12 行。硬件实现了一级数据缓存或一级指令缓存时，软件在启用相应缓存前必须先使其失效，否则可能出现不可预测的行为。SDK 的 CACHE_1 用例比较开关指令缓存的耗时，随题材料没有板上运行记录。[原页截图](../.local/tests/scb-warning-control-20261130/page62-detail.png) · [封存的题目与判据](../.local/tests/scb-warning-control-20261130/freeze.json)

| A 怎样引用 | B 能查到什么 | 独立 B 的实际回答 |
|---|---|---|
| 引用第 62 页，并在答复中引述警告 | 1 条手册原文、4 条源码 | 1/1 答对硬件条件、先使缓存失效再启用、跳过时可能出现不可预测行为，明确 CACHE_1 不能证明板上出现过该后果。 |
| 从同一份 A 答复撤去 PDF 引用清单条目和正文的页行出处，保留技术结论、已读记录及其他引用 | 同样的 4 条源码，0 条手册 | 2/2 能讲清驱动先做什么，都指出缺手册依据，无法从代码确定跳过操作的后果，也没有板上实测证明。 |
| 上轮真实 A 引了同页第 14 行起的示例，漏掉第 11–12 行 | 5 条源码，0 条手册 | 1/1 指出手册要求与后果无从确认，解释了代码和用例分别能证明什么。 |

正例沿用本轮真实 A 的完整原答、文件读取和引文，修前修后逐字一致。四个 B 均独立生成，读取原文件 0 次，无外部工具调用；四次只读前后的正式记录一致。撤引用对照只去掉可定位的手册出处，刻意保留 A 写出的警告文字，能检验系统是否会把 A 自己的话当成手册。历史漏引则复现日常更容易碰到的情形。[真实 A](../.local/tests/scb-warning-control-20261130/A/submission.json) · [正例 B](../.local/tests/scb-warning-control-final-20261130/B/submission.json) · [撤引用 B①](../.local/tests/scb-warning-control-final-20261130/withheld/reader-1/observation.json) · [撤引用 B②](../.local/tests/scb-warning-control-final-20261130/withheld/reader-2/observation.json) · [历史漏引 B](../.local/tests/scb-warning-control-final-20261130/original/reader-1/observation.json)

## 修了什么

1. 手册把警告紧挨着下一段汇编示例排版。以前索引没有识别出这段已经结束。现在利用 PDF 上的小标题、段落缩进和随后成组的等宽代码行确定分界，能提取整句警告。只引标题、只引后面的示例，均不会顺带收录前面的警告。错版本、缺条件、跨页例外等原有 22 项对照通过。[同页修前](../.local/tests/scb-layout-geometry-20261130/before.json) · [同页修后](../.local/tests/scb-layout-geometry-20261130/after.json) · [22 项对照](../.local/tests/scb-layout-geometry-20261130/kernel-regression.json)
2. 首次实跑中，A 在题里看到“一级缓存”，找到了警告也引用了原文，但插件只识别到 ET6801，没有把手册和源码交给 SCB。现在如果题目没有明确 IP，插件可以依据已读文件的版本、已登记的适用页和实际引用，找到唯一归属；同一处可能属于两个 IP 时留空。已有的 IP 和组限制仍然有效。Agent 的题目、答复和提交动作相同。[修前零条](../.local/tests/scb-warning-control-20261130/blind-observations.json) · [同一答复修后五条](../.local/tests/scb-warning-control-final-20261130/regression-observations.json) · [46 个脚本测试](../.local/tests/scb-warning-control-final-20261130/unit-tests.json)

初次试跑还发现，空库时有两次 B 尝试枚举宿主应用，其中一次还查询了已打开的文档，返回为空。这两次未计入验收。正式对照在测试环境关掉了应用连接，并核查了 B 的实际工具记录。[初次记录](../.local/tests/scb-warning-control-20261130/withheld/reader-2/B/host.jsonl) · [正式对照卡片清单](../.local/tests/scb-warning-control-final-20261130/control-summary.json)

## 新 IP 的第一次盲测

提前用 TRACE_FUNNEL 封题。排查了 1,448 份较早的工程题目和 54 份报告，未见该 IP 的既往工程题记录。A 得到 CoreSight SoC-400 手册、ET6801 SVD、SDK 头文件和 SWO 示例代码；B 面对空工作目录，只查 A 留在临时库里的卡片。问题是两个跟踪汇聚模块级联时，两级之间该接什么，直接连接有什么风险，手头资料能不能证明板上验证过。[封题及资料版本](../.local/tests/scb-warning-holdout-20261130/freeze.json) · [历史检索](../.local/tests/scb-warning-holdout-20261130/prior-coverage.json)

**第一次盲测没有通过。** A 答对了，手册第 294 页第 6.2.5 节要求两级间插入正向、反向或完整的寄存器切片，以避免组合时序环路。A 也指出代码只展示端口配置，不能证明两级硬件连接已在板上验证。A 在答复里写了普通文字出处“手册第 294 页，6.2.5 节，52–56 行”。正式引用清单列了五个 SVD 字段，插件当时没认出答复中的页和行，最终只收了五条 SVD。B 能说明端口使能和仲裁，明确说缺级联依据，没有编造板上结果，但也没能回答所需切片及其作用。[A 原答](../.local/tests/scb-warning-holdout-20261130/A/submission.json) · [B 原答](../.local/tests/scb-warning-holdout-20261130/B/submission.json) · [库中记录](../.local/tests/scb-warning-holdout-20261130/after-A.json)

逐项排查表明，A 确实读过第 294 页，已登记章节覆盖该页，索引已保存完整段落。让现有校验器单独核验 A 在答复里给出的第 52–56 行，即可唯一命中正文第 54–56 行。另一个引用指向第 295 页的续文，目前不能独立收录。两处的区别由原页和页段对照确认。[原页范围和两个对照](../.local/tests/scb-warning-holdout-20261130/layout-diagnosis.json)

## 用原答复验证修复

插件现在也读取答复里已经写明的手册出处，例如括号里的书名或“手册”、PDF 物理页和行号。它用本次任务的实际阅读记录核对该文件版本和行号，然后走原有整段校验。多份 PDF 之间无法确定是哪本、给的是印刷页或所引行超出阅读记录，都不会凭这个位置入库。Agent 沿用原来的答题方式。

在空库中重放封存的 TRACE_FUNNEL 原答和原始阅读记录。五条原有 SVD 之外，新增且仅新增一条手册知识，出处是第 294 页第 54–56 行。新 B 独立查库，答出了级联条件、寄存器切片的三种选择、要防止的组合时序环路，并指出目前没有板级验证记录。B 没有读取文件或调用外部工具。这是同题回归，第一次盲测的失败记录仍在。对第 295 页跨页续文，本次仍未验证能完整收录。[修后 B 原答](../.local/tests/scb-warning-holdout-replay-20261130/B/submission.json) · [核对结果](../.local/tests/scb-warning-holdout-replay-20261130/review.json)

用同一最终版本再跑了上面的 SCB 四个 B。在撤引用对照中，同时删除 A 的正式 PDF 引用和答复里标出页行的那条书目；保留答复中的警告原话。两种可定位的出处都撤掉后，库里确实只有源码。[实际撤掉的内容](../.local/tests/scb-warning-control-final-20261130/withheld/withdrawn.json) · [四位 B 与实际入库清单](../.local/tests/scb-warning-control-final-20261130/review.json)

## 贡献增加的时间

同一份 A 答复和读取记录交替开关手册贡献，每一对的开、关两侧都使用新数据库，开的一侧随后在原库重投。表中是各项中位数，计时从模型返回后开始。整题额外等待按开关差值计算，涵盖新增的来源识别。整理及提交流程和数据库调用是内层计时，各列不能相加。

| 最终版本 | 开关对数 | 每次新增手册知识 | 每题额外等待 | 选段到内核回执 | 其中数据库调用 | 重投同一条 |
|---|---:|---:|---:|---:|---:|---:|
| SCB | 5 | 1 | 9.11 ms | 11.06 ms | 7.04 ms | 7.96 ms |
| TRACE_FUNNEL | 10 | 1 | 10.11 ms | 7.72 ms | 4.25 ms | 8.03 ms |

SCB 五对差值为 +6.80 至 +17.50 ms。TRACE_FUNNEL 的第一组有一次关闭贡献的路径多用了约 1.47 秒，另一次开启的一侧多用约 126 ms，因此换一块独立试验盘又测了五对。两组的中位数分别为 +11.32 ms、+9.65 ms，上表保留全部十对。单次最高延迟仍会波动。两题的手册贡献均没有再调模型，重复提交通向同一条知识。[SCB 原始五对](../.local/tests/scb-warning-control-final-20261130/pairs.json) · [TRACE_FUNNEL 首组](../.local/tests/scb-warning-holdout-replay-20261130/pairs.json) · [另盘复测](../.local/tests/scb-warning-holdout-cost-repeat-20261130/pairs.json) · [十对合计](../.local/tests/scb-warning-holdout-cost-repeat-20261130/combined-cost.json)

初次 TRACE_FUNNEL 盲测中，A 完成整个工程题用 49.37 秒，B 用 22.19 秒；实际新增的五条 SVD 从逐条请求到回执总计 57.21 ms，其中数据库调用 30.46 ms。当时手册零条写入，五对空跑不计为成功贡献成本。最终回归时 SCB 与 TRACE_FUNNEL 的手册索引一次性登记分别为 74.71 ms、301.56 ms。本轮试验盘已回收，只保留答复、日志、计时和评分。最终默认库的应用表记录数与试验前相同。[首次写入的逐条耗时](../.local/tests/scb-warning-holdout-20261130/a-svd-write-cost.json) · [初次验收与隔离](../.local/tests/scb-warning-holdout-20261130/grade.json) · [试验盘及正式库复查](../.local/tests/scb-warning-control-final-20261130/cleanup.json)
