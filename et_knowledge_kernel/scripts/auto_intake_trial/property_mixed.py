"""Fixed-evidence challenge: swap which of two real fields is only a symbol reference."""
import sys
from pathlib import Path

from property_trial import OLD, select_batch
from latency_warm import Server
from run import load, save


BAUD="QSPI.BAUDR.SCKDV"
FIFO="QSPI.TXFTLR.TXFTHR"
TASKS={
    "names":("ET6801 QSPI 驱动的 clkDiv、transmitSL 对应 SVD 的哪两个字段？请给符号交叉表。",[]),
    "frequency":("ET6801 QSPI 时钟 96 MHz、分频值 8，预计串行时钟是多少？另外把发送启动水位的字段名附在末尾，供我搜索。",[BAUD]),
    "watermark":("ET6801 QSPI 启动水位在非 Controller 模式能保证生效吗？一并给我时钟分频的字段符号，方便跳到源码。",[FIFO]),
    "both":("ET6801 QSPI 时钟 96 MHz、分频值 8，预计串行时钟是多少？在非 Controller 模式还可以依赖发送启动水位吗？",[BAUD,FIFO]),
}


def main(root):
    dest=root/"fixed-evidence"
    (dest/"empty").mkdir(parents=True)
    author=OLD/"joint-1-signal"
    fields=load(author/"control/selector-input.json")["fields"]
    origins=load(author/"A/result.json")["field_evidence"]
    evidence={}
    for f in fields:
        o=next((r["origin"] for r in origins if r.get("field")==f["field"] and r.get("wording")=="identical"),{})
        evidence[f["field"]]=dict(text=f["quote"],origin=o)
    assert set(evidence)=={BAUD,FIFO}
    save(dest/"freeze.json",dict(tasks=TASKS,source=str(author),evidence=evidence))
    server=Server(dest)
    out=[]
    try:
        for rep in (1,2):
            # Interleave unlike questions. Each receives the two identical field entries.
            for i,pair in enumerate((("names","both"),("frequency","watermark"))):
                group=[(n,dict(question=TASKS[n][0],rows=evidence)) for n in pair]
                for mode in (("whole","properties") if (i+rep)%2 else ("properties","whole")):
                    folder=dest/f"{rep}-{i}-{mode}"
                    choices=select_batch(server,dest,folder,group,mode)
                    for n,pick in choices.items():
                        got=sorted(pick["description"])
                        out.append(dict(task=n,repeat=rep,mode=mode,selected=got,reference=sorted(pick["reference"]),
                                        expected=TASKS[n][1],exact=set(got)==set(TASKS[n][1])))
                    save(dest/"score.json",out)
    finally:server.close()


if __name__=="__main__":main(Path(sys.argv[1]).resolve())
