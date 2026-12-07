"""Fixed, independently read expectations from four ET6801 FPGA case definitions."""
CASES = {
    "CRC": ("CRC_P1_009_CHECK_MATCH",258,"67a1d911ac8ed6fc51dea43237d48644b7f2852dcecf948e9189b1dd175a24c0",
        "ET6801 CRC 的这次结果检查试验，开启检查且检查值匹配，以及关闭检查但把检查值异或 1，这两次的原始检查错误位各是多少？"),
    "SYSCNT": ("SYSCNT_002_START_STOP_RESUME",266,"3a0f032a5ab41eb5a2201934eb3bb9753dd1d0271e4fd784bd47986dfdf27a1f",
        "ET6801 SYSCNT 停止后隔 10 毫秒读两次、重新启动后再等 10 毫秒，两次比较各是什么结果？"),
    "CORDIC": ("CORDIC_POLLING_COMPLETION_AND_STATUS",260,"3007f7e4acd9c50692a5e632e4096910a259ac4797e67f07559f087078172386",
        "ET6801 CORDIC 轮询做 0.25 的平方根。清除后完成位读几？这轮浮点结果允许与哪个数相差多少？"),
    "FMAC": ("FMAC_DYNAMIC_CLEAR_FEATURE",263,"d3b539199ce99b452d6000bcffb62d274294fdca9bdf17179af06097c1ef22a3",
        "ET6801 FMAC 在 X1 和 Y 有积压时执行动态清除。ACTIVE 最终怎样？配置寄存器和清除前相比有什么变化？"),
}
# (predicate, phase, literal outcome if true, literal outcome if false, observed boolean, decisive text)
FACTS = {
    "CRC": [
        ("raw_check_error","检查开启且匹配","开启检查且检查值匹配时，原始检查错误位为 1。","开启检查且检查值匹配时，原始检查错误位为 0。",False,"判断第一次结果等于参考值，第一次快照的原始和有效检查错误位均为0。"),
        ("raw_check_error","检查关闭且检查值异或1","关闭检查且检查值为参考值异或 1 时，原始检查错误位为 1。","关闭检查且检查值为参考值异或 1 时，原始检查错误位为 0。",False,"判断第二次结果仍等于参考值，第二次快照的原始检查错误位为0。")],
    "SYSCNT": [
        ("counter_grows","停止","停止后间隔 10 毫秒，第二次读数大于第一次。","停止后间隔 10 毫秒，两次读数相等。",False,"判断初值小于运行计数，运行计数不大于停止值，两次停止读数相等，恢复后的计数大于停止值。"),
        ("counter_grows","恢复运行","恢复运行 10 毫秒后计数大于停止值。","恢复运行 10 毫秒后计数等于停止值。",True,"判断初值小于运行计数，运行计数不大于停止值，两次停止读数相等，恢复后的计数大于停止值。")],
    "CORDIC": [
        ("completion_bit_set","轮询平方根","清除后完成位读回 1。","清除后完成位读回 0。",False,"判断清除前保存的完成位置位，清除后读到的完成位为0。"),
        ("numeric_within_tolerance","轮询平方根","0.25 的平方根结果有限，与 0.5 的绝对差不大于 0.001。","0.25 的平方根结果与 0.5 的绝对差大于 0.001。",True,"按float32解码结果，判断为有限数，且与0.5的绝对差不大于0.001。")],
    "FMAC": [
        ("active","动态清除","动态清除后 ACTIVE 为真，仍在运行。","动态清除后 ACTIVE 为假，已停止运行。",False,"确认清除后硬件停止运行（ACTIVE 为 False），且 X1 可写计数与 Y 未读计数均复位为 0；"),
        ("config_preserved","动态清除","动态清除后的寄存器配置快照与清除前相同。","动态清除后配置寄存器被清空，快照与清除前不同。",True,"确认清除后的寄存器配置快照与清除前完全一致，参数未被冲刷。")],
}
