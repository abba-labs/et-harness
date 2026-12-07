# 函数自动补宏与 PTIMER、AXIDMA 盲测

2026-12-04，正式贡献入口已支持函数携带同版宏出处。PTIMER 的初始化函数核对出 15 个宏，新 IP AXIDMA 的通道使能函数核对出 20 个。两者与逐项核查的集合完全一致。六位只查库的 B 全部答出了各自题目的主要数值；按事先封存的整题判据，两题各有三份答卷，完整通过均为 0/3。[逐项核对与版本隔离](../.local/tests/automatic-macro-handoff-20261204/validation.json) · [六份匿名评分](../.local/tests/automatic-macro-handoff-20261204/blind-grade/results.json)

## 什么随函数入库

A 沿用原有入口。插件从已经确认的函数出发，沿本文件和能唯一定位的已登记头文件，找出源码实际引用的宏，并继续找宏用到的常量。数据库在贡献事务中保存原始定义和函数对定义的引用。每个定义带文件哈希、符号、起止行和原文。同一出处被多个函数使用时，依赖表复用同一份定义；A 单独引用且符合既有规则的常量还可以有自己的知识卡。

解析针对可确定的静态源码。当前跟随已登记的双引号文件名包含，能识别跨行定义，跳过注释、字符串、宏中未使用的参数及未确定的编译分支。依赖编译参数、动态拼接宏名或未登记头文件的内容可能缺失。这里只能证明源码写了什么。查询只返回与当前版本相符的宏。[插件实现](../adapters/project/code_dependencies.py) · [内核校验与保存](../crates/kernel-cli/src/postgres/code_sources.rs)

## B 只查库的结果

PTIMER 用上一轮真实 A 的原答和阅读回执重放正式入口，B 沿用原题、原四项判据。AXIDMA 在 3,467 份历史任务文本与 73 份报告中未检出既有测试。先封存资料哈希、题目和判据，再让全新 A 做一次普通驱动维护。每个 IP 各用三位全新 GPT-6.1 Terra 中等 B，空工作区、无源码入口，按正式检索排序，可以补查。六份都是首答，判分只使用答复和所引记录。[新 IP 排查](../.local/tests/automatic-macro-handoff-20261204/prior-coverage.json) · [PTIMER 判据](../.local/tests/automatic-macro-handoff-20261204/PTIMER/rubric.json) · [AXIDMA 判据](../.local/tests/automatic-macro-handoff-20261204/AXIDMA/rubric.json)

| 题目 | 三位 B 共同答对的内容 | 仍缺什么 |
|---|---|---|
| PTIMER 初始化 | 三位都由函数、检查宏及其引用的常量答出 `prescaler <= 65534`。三位都答出超过 `0xFFFFFFFF` 时断言只接受 PIT0/PIT1，并说明周期的高低字写入。 | PIT2 的大周期示例已入库，首批三次都没送到。两位没有补查，一位补查后指出示例冲突。原判据还要求说明另一个 64 位宏的 PIT2/PIT3 分组；初始化函数没有引用它，因此没有随函数收录。两位说明了断言配置未知，未明确提出核查构建配置。三份分别得 2、2、3 分，满分 4 分。 |
| AXIDMA 通道使能 | 三位都答出可传 0–15，通道 3 先用 `0x8` 检查，已经使能就直接返回 `DRV_OK`，否则写 `0x80008`。三位都无需补查。 | 三位都说明了源码不能保证板上使能成功，均未明确写出“不能证明传输完成”，未拿到完整的边界分。一位给对通道范围，漏写具体校验宏名。三份分别得 3、3、2 分，满分 4 分。 |

PTIMER 整批 11 条原知识保留，32 处宏引用共用 16 份定义，其中 `PTIM_Init` 使用 15 份。AXIDMA 整批为一个使能函数和 A 另外明确引用的三个已有类型的通道常量卡。使能函数的 20 份依赖包含 `AXIDMA_CH_ENABLE → CH_ENABLE_OFFSET` 以及头文件中的 16 个通道编号；禁用、挂起、中止和超时的宏都没有随它入库。两份 A 原样再提交，查询结果均无增加。[PTIMER 库存](../.local/tests/automatic-macro-handoff-20261204/PTIMER/run-555aa8/after-A.json) · [AXIDMA 库存](../.local/tests/automatic-macro-handoff-20261204/AXIDMA/run-7b44c0/after-A.json)

## 耗时

| 本机独立 PostgreSQL 盘 | A 返回后插件完成处理 | 其中贡献调用累计 | 其中数据库计时 | B 整题中位数（三次） | 其中查询材料中位数 |
|---|---:|---:|---:|---:|---:|
| PTIMER | 199.81 毫秒 | 167.23 毫秒 | 62.89 毫秒 | 19.76 秒（19.76、17.58、33.62） | 139.25 毫秒 |
| AXIDMA | 96.11 毫秒 | 60.97 毫秒 | 25.58 毫秒 | 17.36 秒（15.85、17.71、17.36） | 130.90 毫秒 |

这些是整批耗时。首次资料登记另花 50.48 和 52.93 毫秒。AXIDMA 的 A 自然阅读和作答花 31.22 秒。PTIMER 重放历史交付，没有重新计 A 的模型时间。另以相同 A 答卷，在三个老版、新版空库配对中比较。自动补宏使交付后处理每批额外花费的中位数为 PTIMER **34.33 毫秒**、AXIDMA **15.87 毫秒**，贡献调用次数分别仍为 11 和 4。B 整题计时包含模型和宿主，这轮没有单独比较新旧检索速度。[PTIMER 耗时](../.local/tests/automatic-macro-handoff-20261204/PTIMER/run-555aa8/intake.json) · [AXIDMA 耗时](../.local/tests/automatic-macro-handoff-20261204/AXIDMA/run-7b44c0/intake.json) · [六组配对耗时](../.local/tests/automatic-macro-handoff-20261204/controls/paired-costs.json)

## 版本和验收决定

用试验副本只更换 AXIDMA 头文件，原函数立刻不再带出旧版宏。重新贡献同一函数后，原卡号保持不变，新宏带新文件指纹和正确行号。另用真实的 v13 试验库升级，重交原函数后在原卡上补出了 20 份依赖。正式默认数据库没有用于测试。四个临时 PostgreSQL 卷均已释放。[跨版本与升级回执](../.local/tests/automatic-macro-handoff-20261204/controls/version-check.json) · [核验结果](../.local/tests/automatic-macro-handoff-20261204/validation.json)

**本项通过同版依赖收录、排除无关定义、重复提交和换版验证。第二阶段整题验收仍开放。** 下一项值得验证的是把初始化函数和已经在库的使用示例一同交给 B，并继续将独立位宽说明按自己的出处处理。为了补足原题分数而把相邻未使用宏挂在函数下，会破坏这轮刚验证的范围。
