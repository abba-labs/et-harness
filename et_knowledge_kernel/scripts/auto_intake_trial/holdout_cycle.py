"""Independent fifth-IP acceptance after the first four trials. The choice is frozen before A."""
from pathlib import Path
from time import perf_counter
import sys
import traceback

import cycle_author as a
import cycle_features as f
import cycle_reader as b
from cycle_author import ROOT,HAL,save,read_json,sha,digest,elapsed
from pick_cycle import select
import pick_cycle

OLD=ROOT/"docs/evidence/feedback-cycle"
AREA=ROOT/".local/holdout-pvd"
QUESTION=("PVD_IRQHandler",
          "帮我排查 STM32F4 电源电压检测中断。请依据这版驱动说明中断处理函数什么时候调用回调、什么时候清挂起，是否会因为别的外部中断挂起就误调用。",
          "STM32F4 的 HAL_PWR_PVD_IRQHandler 看的是哪个寄存器的哪一位？只有别的线挂起时会调回调吗？目标线挂起时先回调还是先清，清除时具体怎么写？",
          ["检查 EXTI 的 PR 寄存器。","筛选第 16 位，即 0x00010000 或等值掩码。",
           "只有别的线挂起不会调用 PVD 回调，目标位置位才进入处理。",
           "先执行 PVD 回调，再直接向 PR 写入目标位掩码，不能把读改写或硬件运行结果当作该代码的行为。"])


def scope():
    a.AREA=f.AREA=b.AREA=AREA
    b.BATCH=AREA/"readers"
    a.CASES={"pwr":QUESTION}


def start():
    assert not sys.flags.optimize
    AREA.mkdir()
    source=OLD/"results.json"
    assert sha(source)==read_json(OLD/"checksums.json")[source.relative_to(ROOT).as_posix()]
    choice=select(read_json(source))
    save(AREA/"choice.json",dict(**choice,history=sha(source),selector=sha(Path(pick_cycle.__file__)),runner=sha(Path(__file__))))
    print("Trial choice",choice["selected"],sha(AREA/"choice.json"),flush=True)
    scope()
    a.seal()
    save(AREA/"frozen.json",dict(choice=sha(AREA/"choice.json"),plan=sha(AREA/"plan.json")))
    (AREA/"authors/pwr").mkdir(parents=True)
    t=perf_counter()
    a.author("pwr")
    save(AREA/"authors/status.json",dict(ms=elapsed(t),jobs=dict(pwr=0)))
    t=perf_counter()
    (AREA/"probe-one").mkdir()
    (AREA/"probe-one/probe.c").write_text('#include "stm32f4xx_hal_pwr.h"\n',encoding="utf8")
    table=f.headers()
    proof=f.derive(table)
    assert proof==read_json(OLD/"results.json")["first"]
    catalog=set(proof["active"])
    for card in read_json(AREA/"authors/pwr/shelf.json")["current"]["proposals"]:
        catalog.update(f.deps(f.definitions(card["proposal"]["quote"],table),table))
    save(AREA/"catalog.json",dict(index_ms=elapsed(t),discovery=proof,definitions={k:table[k] for k in sorted(catalog)}))
    save(AREA/"probe-one/results.json",dict(header_build=sha(AREA/"probe-one/probe.c"),host_execution_in_separate_probe=True))
    b.prepare()
    t=perf_counter()
    b.run_one("pwr")
    save(b.BATCH/"status.json",dict(ms=elapsed(t),codes={"pwr":0}))
    assert read_json(AREA/"frozen.json")==dict(choice=sha(AREA/"choice.json"),plan=sha(AREA/"plan.json"))


if __name__=="__main__":
    try:
        start()
    except Exception:
        if not (AREA/"error.txt").exists():
            (AREA/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
        raise
