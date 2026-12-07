"""Freeze and run mixed-source A/B tasks through the public host in isolated databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
from isolated_reader import reader
from uuid import uuid4

from run import ROOT, TESTS, SDK, load, save, digest
import run_codex as host
from code_sources import register

PDF = Path("E:/SVN/Software/ET6801/03 参考资料/寄存器文档/et6801_reg.pdf")
WDG = TESTS / "mixed-materials-wdg-20261129/native"
CASES = {
    "wdg": ("WDG0","wwdg","wdg",None,
            "ET6801 WDG0 调试暂停时，SDK 维护者要改哪些控制位？功能测试据什么判断板子复位了？",
            ["PDF p1396 CTRL.HALT_EN", "driver lines 54,58,75,79", "functional tests lines 73,95 constant assertions"]),
    "dma-enable": ("AHBDMA0","hdmac_cfg","ahbdma",
            "ET6801 的 AHBDMA0 通道已经开着，SDK 再 enable 一次会重新启动吗？请交接芯片上的模块基址、驱动行为，以及功能用例 AHBDMA0_1 究竟检查了什么。",
            "在 ET6801 上给已使能的 AHBDMA0 通道再次调用使能接口，会不会重新写寄存器？请给模块地址和这个 SDK 版本的依据。",
            ["PDF p90 AHBDMA0 0x40200000, local IP SVD base 0", "driver lines 253-265 already enabled returns DRV_OK without write", "ft 253-275 compares 0x100 bytes per channel"]),
    "dma-block": ("AHBDMA0","hdmac_cfg","ahbdma",
            "ET6801 AHBDMA0 的块完成用例 AHBDMA0_3 是否比对了每块的完整十字节？给同事说明中断清除、比较长度以及现有资料能证明到哪一步。",
            "AHBDMA0_3 的中断处理实际比较多长，清的是哪个寄存器？能否凭这份用例关闭十字节整块正确性的板级问题？",
            ["driver 1622-1625 CLEARBLOCK with channel bit", "ft 335-345 compares 0x5, changes 10 bytes; count<10; no execution log"]),
    "etimer-enable": ("ETIMER","etim_cfg","etimer",
            "ET6801 ETIMER 的通道已经使能，为什么 SDK 的 test_1 还要启计数器和 PWM？请核对模块基址、各自写入位置和调用顺序，说明这能否证明引脚波形。",
            "ET6801 ETIMER 的模块在什么地址，SDK 的 test_1 依次开了哪三个开关？这段程序有没有实测波形判据？",
            ["PDF p554 base 0x40024000, local IP SVD base 0", "driver enable and enableTimer use distinct EN0 fields", "ft 250-252 PWM, timer, enable; no waveform readback in case"]),
    "etimer-div": ("ETIMER","etim_cfg","etimer",
            "请核对 ET6801 ETIMER 分频功能用例 test_2 实际扫描了哪些设置，每次如何标记和等待。维护记录里只需附被改字段的名称；能由这个用例推得各档引脚频率都实测合格吗？",
            "ET6801 ETIMER 的分频扫描用例相邻两档间等待多久、用什么标记切换？能否据此给出每档实测频率？",
            ["ft 294-299 codes 0..63, toggles TEST1_GPIO_PIN, writes CLKDIV_FAC, waits 50000 us; no frequency measurement"])
}
CORE_CASES = {
    "mpu-access": ("MPU",None,None,
        "核对所列四份资料，交接 ET6801 的 MPU_test0：测试最终访问哪个地址、怎样访问，源码里有能确认硬件异常的判据吗？",
        "MPU_test0 最后一次访存是读还是写、地址是多少？仅从本版本用例能否确认已发生异常？",
        ["test_mpu.c 19–31 sets AP_NONE, reads 32 bits at 0x20000004, no observed exception"]),
    "mpu-defaults": ("MPU",None,None,
        "对照所列四份资料，给维护者说明 ET6801 MPU 驱动初始化结构的默认区域号、大小和权限，随后的单元用例改了哪些参数。",
        "ET6801 MPU 初始化结构默认给几号区域、多大、什么访问权限？这与该版访问用例实际设置有什么差别？",
        ["et6x_mpu.c 168–180 defaults region 0, 32B, AP_FULL; test_mpu.c 19–31 sets AP_NONE, base 0x20000000"]),
    "nvic-vector": ("NVIC",None,None,
        "核对所列四份资料。ET6801 的 NVIC_1 用什么外部中断验证向量表？登记回调时表下标怎么算？维护者能据此报告板测成功吗？",
        "NVIC_1 把哪一路外部 IRQ 放到向量表哪一个相对下标，回调的比较能证明板上测试通过吗？",
        ["et6x_interrupt.h 78–81 vectorTable[interruptNumber+16]; nvic_fpga_test.c 33–48 CLB_INT5_IRQn, SUCCESS==SUCCESS; no hardware receipt"]),
    "nvic-priority": ("NVIC",None,None,
        "核对所列四份资料，交接 ET6801 的 NVIC_2 优先级用例。两个请求谁的抢占优先级更高？回调里有哪些实际判断和停留行为？",
        "NVIC_2 把 WDG0 和 DMA1 的优先级分别设成什么，哪个回调会一直停留？这些源码能确认板上抢占顺序吗？",
        ["nvic_fpga_test.c 50–96 group 3, WDG0 (0,0) higher than DMA1 (1,0), DMA callback enables WDG0 then while(1); no observed order"]),
}
CASES.update(CORE_CASES)
HISTORICAL = [
    "command-rca-20261129/summary.json", "handoff-scope-rca-20261129/totals.json",
    "demand-61fb4f8a/qspi.json", "plugin-accept-20261129/run-Qgap/result.json",
    "answer-quality-7bd8ce0d/summary.json", "mixed-materials-wdg-20261129/review.json",
    "early-delivery-1d909193/write_effect-2-1/result.json", "early-delivery-1d909193/clock-2-1/result.json",
]


def materials(case):
    _, svd, name, *_ = case
    if case[0] in ("NVIC","MPU"):
        manual=Path("E:/SVN/Software/ET6001/01 设计文档/00 SDK开发文档/00-IP资料/SNPS IP/DUI0644E_cortex_m7_r1p2_ugrm.pdf")
        full_svd=Path(load(WDG/"config.json")["svd_file"])
        driver, test=(("Inc/et6x_interrupt.h","FPGATest/core/nvic_fpga_test.c") if case[0]=="NVIC"
                      else ("Src/et6x_mpu.c","UnitTest/test_mpu.c"))
        return [manual,full_svd,SDK/"DFP/Drivers/ET6x_Driver"/driver,SDK/"DFP/Test"/test]
    return [PDF, SDK/f"Tools/RegGen/svd/{svd}.svd", SDK/f"DFP/Drivers/ET6x_Driver/Src/et6x_{name}.c",
            SDK/f"DFP/Test/FunctionalTest/{name}_ft.c"]


def versions():
    parts = [*(ROOT/"adapters/project").glob("*.py"), *(ROOT/"crates/kernel-cli/src/postgres").glob("*.rs"),
             *(ROOT/"crates/kernel-cli/src/postgres").glob("*.sql"), Path(__file__).resolve()]
    return {p.relative_to(ROOT).as_posix():digest(p) for p in sorted(parts)}


def prepare(root, names=()):
    root.mkdir()
    base = load(WDG/"config.json")
    tid = uuid4().hex[:8]
    pg = [f"ET_KERNEL_TRIAL_ID={tid}" if a.startswith("ET_KERNEL_TRIAL_ID=") else a for a in base["kernel"]]
    pg = pg[:pg.index("agent")]
    save(root/"pg.json", pg)
    signed = {}
    for key in names or CASES.keys():
        case=CASES[key]
        ip, _, _, prompt_a, prompt_b, expected = case
        paths = materials(case)
        folder = root/key
        folder.mkdir()
        empty = folder/"empty"
        empty.mkdir()
        node = "et6801."+ip.lower()
        db = "m_"+key.replace("-","_")
        taxonomy = folder/"taxonomy.json"
        save(taxonomy,[dict(id="et6801",label="ET6801"),dict(id=node,label=ip,parent="et6801")])
        command = [f"ET_KERNEL_DATABASE={db}" if a.startswith("ET_KERNEL_DATABASE=") else a for a in pg]
        cfg = dict(base, workspace=str(empty), resources=list(map(str,paths)), peripherals={node:ip},
                   kernel=command+["agent",taxonomy.relative_to(ROOT).as_posix()])
        save(folder/"A.json", cfg)
        consumer = dict(cfg,resources=[])
        for k in ("svd_file","svd_catalog","svd_bindings"):
            consumer.pop(k,None)
        save(folder/"B.json", consumer)
        a = (prompt_a+"\n"+"\n".join(f"`{p.as_posix()}`" for p in paths)) if prompt_a else (WDG/"task.txt").read_text(encoding="utf8")
        (folder/"A.txt").write_text(a,encoding="utf8")
        (folder/"B.txt").write_text(prompt_b,encoding="utf8")
        signed[key]=dict(files={str(p):digest(p) for p in paths},question_a=digest(folder/"A.txt"),
                         question_b=digest(folder/"B.txt"),expected=expected)
    save(root/"freeze.json",dict(cases=signed, historical={p:digest(TESTS/p) for p in HISTORICAL},
         implementation=versions(),model="gpt-6.1-terra",effort="medium"))


def consume_again(root, label, names):
    pg=load(root/"pg.json")
    subprocess.run([*pg,"start"],check=True)
    def consume(name):
        d=root/name/label
        out=d/"B-retrieval-retest"
        with (d/"B-retrieval-retest.stdout").open("wb") as log:
            subprocess.run([sys.executable,"-X","utf8","-B",__file__,"reader",str(d),"B",str(out)],
                           stdout=log,stderr=subprocess.STDOUT,check=True)
        with closing(host.Kernel([*load(d/"B.json")["kernel"],"audit"],out)) as k:
            current=k.ask("current",node=next(iter(load(d/"B.json")["peripherals"])),limit=64)
            save(out/"after.json",current)
            if current!=load(d/"after-A.json"):
                raise RuntimeError("consumer changed inventory")
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(consume,names))
    finally:
        subprocess.run([*pg,"stop"],check=True)


def execute_case(root, name, label):
    folder=root/name
    case=CASES[name]
    db="m_"+name.replace("-","_")+"_"+label
    cfg=load(folder/"A.json")
    dest=folder/label
    dest.mkdir()
    pg=load(root/"pg.json")
    subprocess.run([*pg,"psql","-d","postgres","-c","CREATE DATABASE "+db],check=True,capture_output=True)
    for role in ("A","B"):
        settings=load(folder/(role+".json"))
        settings["kernel"]=[f"ET_KERNEL_DATABASE={db}" if a.startswith("ET_KERNEL_DATABASE=") else a for a in settings["kernel"]]
        save(dest/(role+".json"),settings)
        (dest/(role+".txt")).write_bytes((folder/(role+".txt")).read_bytes())
    command=load(dest/"A.json")["kernel"]
    if label not in ("baseline","native"):
        pins_dir=dest/"registered-code"
        signed=load(root/"freeze.json")["cases"][name]["files"]
        sources=[dict(node=next(iter(cfg["peripherals"])),kind=role,name=p.name,path=str(p),sha256=signed[str(p)])
                 for role,p in zip(("driver","test"),materials(case)[2:])]
        pins=register(pins_dir,sources)
        for role in ("A","B"):
            settings=load(dest/(role+".json"))
            settings["code_pins"]=pins
            if role=="A":
                settings["code_catalog"]=str(pins_dir)
            settings["kernel"].insert(settings["kernel"].index("bash"),
                                      "ET_KERNEL_CODE_DIR="+pins_dir.relative_to(ROOT).as_posix())
            save(dest/(role+".json"),settings)
        command=load(dest/"A.json")["kernel"]
    def snapshot(name):
        with closing(host.Kernel([*command,"audit"],dest)) as k:
            save(dest/(name+".json"),k.ask("current",node=next(iter(cfg["peripherals"])), limit=64))
    snapshot("before")
    for role in ("A","B"):
        with (dest/(role+".stdout")).open("wb") as out, (dest/(role+".stderr")).open("wb") as err:
            rc=subprocess.run([sys.executable,"-B",__file__,"reader",str(dest),role],stdout=out,stderr=err,
                              env=dict(os.environ,PYTHONIOENCODING="utf8")).returncode
        save(dest/(role+"-exit.json"),{"rc":rc})
        if not (dest/role/"result.json").exists():
            raise RuntimeError(f"{name} {role} failed before delivery; see {dest}")
        snapshot("after-"+role)


def batch(root, names, label):
    pg=load(root/"pg.json")
    if label == "final":
        save(root/"implementation-final.json",versions())
    subprocess.run([*pg,"start"],check=True)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda n:execute_case(root,n,label),names))
    finally:
        subprocess.run([*pg,"stop"],check=True)


if __name__=="__main__":
    action,path,*opts=sys.argv[1:]
    root=Path(path).resolve()
    if action=="prepare":
        prepare(root,opts)
    elif action=="reader":
        sys.exit(reader(root,opts[0],Path(opts[1]) if len(opts)>1 else root/opts[0]))
    elif action=="consume":
        consume_again(root,opts[0],opts[1:])
    elif action=="batch":
        batch(root,opts[1:],opts[0])
    else:
        raise SystemExit("use prepare ROOT or batch ROOT LABEL CASE ...")
