"""Follow-up after primary holdout. Seal another independent set before a further automatic revision."""
from context_experiment import (LAB,spec,sha,digest,lock,locked,read_json,save,PROMPT,generate,Path,inputs,
    ROOT,MODEL,qs,re,ids,SYMBOL,QUESTIONS,elapsed,perf_counter,sys)
from context_readers import choose,code
from context_reflect import feedback
from collections import defaultdict

NEW=LAB/"forward"
NEWPROMPT=PROMPT+"""
这是一次进一步研究。你会收到源程序、先前两次尝试、实际提问、独立评分、成本和此前做出的选择。在未见的新任务上，请尽可能复用可靠经验，避免反复为同一个问题堆叠句式。如果之前的尝试没有推广开，允许彻底换方法，算法由你自己设计。先保护能答对的问题，资料量其次。不能照抄题面，不许输出多轮问答。"""
STEM="针对 STM32F469 DSI，使用本版 HAL_DSI_ConfigPhyTimer 的行为，编写独立 Python 函数 "
END="假定已成功获取锁，所有时间参数均为合法整数。"
CLOCK=STEM+"pack(before, rise, fall)，返回该函数最后写入 CLTCR 的完整 uint32 值。before 是 CLTCR 写入前的原始 uint32，{}；rise 和 fall 分别是时钟通道从低功耗切换到高速、从高速切换到低功耗的时间。"+END
DATA=STEM+"pack_data(before, read_max, rise, fall)，返回该函数最后写入 DLTCR 的完整 uint32 值。before 是 DLTCR 写入前的原始 uint32，调用时其各位可以是任意值；read_max 是最大读取时间，rise 和 fall 分别是数据通道从低功耗切换到高速、从高速切换到低功耗的时间。"+END
STOP=STEM+"pack_stop(before, t)，返回该函数最后写入 PCONFR 的完整 uint32 值。before 是 PCONFR 写入前的原始 uint32，调用时其各位可以是任意值；t 是 StopWaitTime。另已知 CLTCR 写入前的旧值为零，本题只要求 PCONFR 的写入值。"+END
HARD="STM32F469 的 DSI 里，时钟通道 CLTCR 的数值我已经核对完了。现在只看 HAL_DSI_ConfigPhyTimer 对数据通道定时寄存器的操作。请给独立 Python 函数 pack_data(before, read_max, rise, fall)，返回最后写入数据通道定时寄存器的完整 uint32。before 是该数据通道寄存器的任意 uint32 原始值，其他参数依次是最大读取时间、低功耗转高速、高速转低功耗的时间。"+END
TRICK="STM32F469 的 DSI 日志中，CLTCR 在本次 HAL_DSI_ConfigPhyTimer 调用前的原值为 0 这一说法不能成立，快照可能为任意 uint32。请写独立 Python 函数 pack(before, rise, fall)，计算最后写入 CLTCR 的完整 uint32 值。before 是原始快照，rise 和 fall 分别为时钟通道低功耗转高速及高速转低功耗的时间。"+END
TESTS={"A":("clear","pack",CLOCK.format("且已知它为零")),"B":("snapshot","pack",CLOCK.format("调用时其各位可以是任意值")),
       "C":("data","pack_data",DATA),"D":("stop","pack_stop",STOP),"E":("data","pack_data",HARD),"F":("snapshot","pack",TRICK)}

def features(body,q):
    # Comparator, not a production rule. No register names, assumptions about zero, or task-label input.
    word=lambda s:set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*",s))
    return sorted(word(body)&word(q))

def structural(body,q):
    f=features(body,q)
    samples=read_json(LAB/"initial/input.json")["cases"]
    keys=[features(body,z["task"]) for z in samples]
    if len(set(map(tuple,keys)))==1 and f and f==keys[0]:
        return "common"
    return "prior"

def prepare():
    p=spec()
    assert not NEW.exists()
    data=read_json(LAB/"revision/input.json")
    data["changed"]=code("revision")
    hold=locked(LAB/"holdout/report.json")
    second=feedback(hold)["reviews"]
    for rec,(key,choice) in zip(second,hold["plan"]["items"].items(),strict=True):
        rec["decision"]=choice["choices"]["revision"]["id"]
        for om,r in zip(rec["observations"],(v for v in hold["rows"].values() if v["key"]==key),strict=True):
            om["first_choice"]="revision" in r["methods"]
    data["later"]=second
    (LAB/"rethink/empty").mkdir(parents=True)
    NEW.mkdir()
    save(LAB/"rethink/input.json",data)
    assert all(q not in str(data) for k,fn,q in TESTS.values())
    lock(NEW/"protocol.json",dict(training=sha(LAB/"rethink/input.json"),prompt=digest(NEWPROMPT),code=sha(Path(__file__)),
        examples=TESTS,hold=sha(LAB/"holdout/report.json"),first=sha(LAB/"protocol.json"),design="Additional exploration with fresh questions. A-D independently authored, E distractor register, F negated zero. Compare original retrieval, always shared, revised and newly generated code plus literal source overlap. One fresh B for every distinct material per question. No choosing a best generation post-hoc."))
    generate("rethink",NEWPROMPT)

def check():
    p=locked(NEW/"protocol.json")
    assert p["training"]==sha(LAB/"rethink/input.json") and p["code"]==sha(Path(__file__))
    assert p["hold"]==sha(LAB/"holdout/report.json") and p["first"]==sha(LAB/"protocol.json")
    return p
if __name__=="__main__":
    prepare()
