# GPIO 的共享功能和各组出处

目录为 `ET6801 → GPIO → 中断 → 中断类型读回`。GPIO 是 IP。GPIOA、GPIOB 是这项功能可以涉及的两个组。维护者登记字段、位范围和读写动作；工程结论的值、含义和适用组由提交的原文决定。[分类样例](../examples/et6801-gpio-shared-feature.json)

## 实际使用

维护者可以在新库的初始目录中配置 `register_feature`，也可以通过已有的 `insert_catalog_group` 管理入口在线创建功能叶节点。在已有的芯片和 GPIO 节点下操作，传入当前目录版本、父节点、功能编号、名称、空的 `children` 以及样例中的 `register_feature`。已经打开的会话在下一次查询时可使用它。旧目录里已经存下的知识保留原归属。

Agent 照常提交 `contribute(source_ref, fact)`。项目插件以真实资料生成可引用的表项，Agent 只需要在解决工程问题时引用用到的条目。正式知识的编号由内核分配。再次收到同一功能、同一动作、同一值且原文作用相同的结论时，内核在同一事务中关联该组的出处。每组保留自己的贡献者、原文、出处和核验记录。同一组重交同一出处可以追踪贡献，但库里只算一份依据。

项目配置将 `peripherals` 的 GPIO 项映射到 IP 节点，并用 `grouped_registers: true` 启用指定节点的交互式分组检索。只查已有知识时可省略 `feature_materials`。需要查阅原始资料并贡献时设为 `true`：PDF 使用宿主的 `ET_KERNEL_MANUAL_ROWS` 索引，SVD 使用项目已登记的版本。重新登记整份原始 SVD 可为旧的本地资料目录补建继承索引。已采纳的 SVD 依据在读取时核对已启用的版本，查询宿主应挂载对应的 SVD 目录。

```jsonl
{"op":"current","node":"gpio-interrupt-type-read","group":"GPIOA"}
{"op":"current","node":"gpio-interrupt-type-read","group":"GPIOB"}
{"op":"current","node":"gpio-interrupt-type-read"}
```

前两项只返回该组已核实的记录。第三项按知识编号列出结论，`group_evidence` 列出当前可用的各组依据。已登记为可能适用的组，如果没有已采纳的依据，按组查询返回空数组。检索现有知识和主动打开资料属于两次不同的取证。

## 一轮真实测试

每个问题交给一个全新的 GPT-6.1 Terra 中等会话。Agent 只收到具体工程问题，测试宿主按顺序开放资料。问题在 B 组取得依据前后使用同一段文字。

| 顺序 | Agent 能看到的资料 | 内核结果 |
|---|---|---|
| A 首次贡献 | 固定指纹的 ET6801 寄存器手册第 658 页 §18.10 | A 的“读回 1 对应下降沿或上升沿”创建一条知识 |
| 第一次问 B | 只查已经收录的 B 组记录 | 返回零条。Agent 说明缺少 B 组依据 |
| B 补充 | 固定指纹的整芯片 SVD | XML 明确声明 GPIOB 继承 GPIOA 的寄存器定义，B 自己的基址为 `0x40211000`。核对 B 的字段、位段、读回动作和值后，补入继承路径和字段出处 |
| 再问 A 和 B | 各自新开会话，只查已收录知识 | 同一知识编号，A 引用手册，B 引用 SVD 的 GPIOB 字段和继承声明 |

本次只覆盖能够通过现有解析器完整核对动作、数值和作用的寄存器表项。措辞不同且无法确定等价时，不自动合并。同一功能上的驱动使用方式、板级测试现象与手册定义需要各自的依据。[首次完整原始数据](../.local/tests/gpio-group-accept-20261130/acceptance.json) · [复测脚本](../scripts/auto_intake_trial/gpio_group_trial.py)

第二个独立库通过管理入口在线添加功能点，再用相同问题重复了这四步。库内计数为 1 个功能点、1 条知识和 2 份原文依据。冒用另一组出处、改值、改成写操作、加条件或只保留单一边沿方向的 6 次提交都留在待定区。两个会话并发重交 B 组材料后仍是两份依据。交替查询两组各 50 次，含本机 Windows 到 WSL 的往返和日志记录，P95 为 7.23 毫秒。另取一个 v7 库的副本升级，原有 4 张知识卡逐项相同。[独立复测数据](../.local/tests/gpio-group-final-20261130/acceptance.json) · [查询入口逐次记录](../.local/tests/gpio-group-final-20261130/search.jsonl) · [旧库副本升级记录](../.local/tests/gpio-shared-feature-20261130/v7-upgrade.json)

在项目根目录的 PowerShell 中复测，依次传入新测试目录、真实 PDF 和整芯片 SVD。脚本会在项目本地 PostgreSQL 中创建独立数据库。可选的 `--online-feature` 会在会话打开后通过管理入口添加共享功能点。

```powershell
python -X utf8 -B scripts/auto_intake_trial/gpio_group_trial.py .local/tests/gpio-group-repeat <et6801_reg.pdf路径> <ET6801.svd路径> --online-feature
```
