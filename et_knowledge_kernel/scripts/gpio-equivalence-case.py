"""Blind pilot: source-scoped NLI with a fail-closed vocabulary coverage check."""
import hashlib
import json
import re
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / ".local/pilots/gpio-free-equivalence"
sys.path.insert(0, str(HERE/"deps"))
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

MODEL_SHA = "27c39e884c14b03cf46cfc5485971b6db70ff330220d93dfe729c63fde43af0e"
MIN_ENTAILMENT = .70
MIN_MARGIN = .30

# These are words and short, indivisible domain concepts, not utterance templates.
# Unknown material blocks confirmation, regardless of the entailment score.
COMMON = """
ET6801 GPIOA INTTYPECLR GPIOA.INTTYPECLR GPIOA的INTTYPECLR 1 一 壹 0x1 BIT PIN
该 这 那 此 某 这个 这一个 对应 相应 指定 目标 当前 相关 所在 单个 每个 各 对应于 对应着
位 比特 位域 字段 寄存器 类型位 引脚 管脚 针脚 管腿 引脚位 脚 管脚位 通道 线路 路 一路
一个 的 得 了 着 把 将 对 从 向 往 给 按 由 在 里 中 上 下 内 处 时 时候 后 之后 就 即 便 则 是 为 这一
作为 作 当作 看作 记为 记作 标为 归为 算作 也就是 等于 代表 对应 表示 说明 表明 意味着 反映 示意
它 其 它的 值 数值 位值 内容 为 值为 数字 软件 驱动 硬件 配置 设置 状态 模式 方式 类型 功能 操作 行为
可以 可 能 会 用 使用 采用 选择 设成 设为 配成 配为 配置为 被 让 使 看 看见 看到 看出 显示 判断 确定 得知 知道
the a an this that corresponding respective target bit bits pin register field gpioa.inttypeclr to of for in from is as it means indicates denotes
"""
READ = """
读 读取 读回 回读 读到 读出 读取到 读数 读作 读为 读值 读出来 读回来 回读值 返回 返回值 取值 取到 得到
中断 触发 触发方式 中断源 边沿 边缘 边沿型 边沿触发 边沿模式 边沿方式 沿触发 采用的是 走 属于
上升沿 下降沿 上升 下降 边沿方向 极性 方向 哪个 哪种 哪一 种 究竟 具体 如何 还是 或者 或 与 和
单凭 仅凭 光凭 单看 光看 只看 仅看 区分不了 看不出来 看不出 分不出 无法区分 不能区分 不能判断 无法判断 不能判定 无法确定 不区分
read reads reading readback returned returns value edge triggered triggering edge-triggered mode interrupt
"""
WRITE = """
写 写入 写进 写到 写下 写为 写个 写操作 写进去 写成 送入 送 写值 下发 掩码 置位 置一
清 清除 清零 清掉 清空 消除 抹掉 归零 复位 擦掉 清掉了 清为零 清成零 清零操作
中断 类型 中断类型 清除位 写一清零
write writes written writing one clears clear cleared clearing interrupt type interrupt-type reset
"""
SCOPE = "ET6801.GPIOA.INTTYPECLR[15:0]"
LOC = "ET6801 寄存器手册 p.658 §18.10 GPIOA.INTTYPECLR[15:0]"
REFS = {
    "read":["目标位读回 1 表示对应引脚为边沿触发。","目标位读回 1 表示边沿触发，不能单凭此位区分上升沿或下降沿。"],
    "write":["向目标位写 1 会清除对应的中断类型位。","写入 1 的效果是清零该引脚的中断类型位。"],
}
FOILS = {"read":"目标位读回 1 并不表示该引脚为边沿触发。","write":"写入 1 不会清除该引脚的中断类型位。"}

def uncovered(raw, action):
    tokens = (COMMON + (READ if action=="read" else WRITE)).lower().split()
    text = unicodedata.normalize("NFKC",raw).lower()
    for clause in re.split(r"[。;,，；]",text):
        if re.search("不|无",clause) and not (action=="read" and re.search("方向|升沿|降沿|极性",clause)):
            return clause[:32]
    # Ignore only layout and sentence punctuation. Keep comparison signs, question
    # marks, digits and identifier characters significant. Never use substring hits.
    at = {0}
    for i in range(len(text)):
        if i not in at:
            continue
        if text[i].isspace() or text[i] in ",;:。、“”‘’":
            at.add(i+1)
        elif text[i]=="." and i==len(text)-1:
            at.add(i+1)
        for word in tokens:
            if text.startswith(word,i):
                at.add(i+len(word))
    return "" if len(text) in at else text[max(at):][:32]

class NLI:
    def __init__(self):
        model=HERE/"model"/"model_quantized.onnx"
        with model.open("rb") as f:
            assert hashlib.file_digest(f,"sha256").hexdigest()==MODEL_SHA
        self.tokenizer=Tokenizer.from_file(str(HERE/"model"/"tokenizer.json"))
        opts=ort.SessionOptions()
        opts.intra_op_num_threads=4
        opts.inter_op_num_threads=1
        self.session=ort.InferenceSession(str(model),opts,providers=["CPUExecutionProvider"])

    def score(self, premise, hypothesis):
        e=self.tokenizer.encode(premise,hypothesis)
        if len(e.ids)>256:
            return 0.
        inputs=dict(input_ids=e.ids,attention_mask=e.attention_mask,token_type_ids=e.type_ids)
        feed={s.name:np.array([inputs[s.name]],dtype=np.int64) for s in self.session.get_inputs()}
        logits=self.session.run(None,feed)[0][0]
        probs=np.exp(logits-logits.max())
        return float(probs[0]/probs.sum())

    def check(self,raw,action):
        pairs=[[self.score(raw,s),self.score(s,raw)] for s in REFS[action]]
        best=max(min(p) for p in pairs)
        foil=self.score(raw,FOILS[action])
        residue=uncovered(raw,action)
        nli=best>=MIN_ENTAILMENT and best-foil>=MIN_MARGIN
        return dict(pairs=pairs,opposite=foil,uncovered=residue,nli=nli,accept=nli and not residue)

def predict():
    registered=json.loads((ROOT/".local/pilots/gpio-manual-check/source-policy.json").read_text("utf8"))
    with Path("E:/SVN/Software/ET6801/03 参考资料/寄存器文档/et6801_reg.pdf").open("rb") as f:
        assert hashlib.file_digest(f,"sha256").hexdigest()==registered["sha256"]=="d0d0ae0365dc481661c07a8abf61b4daafcea11fc7e3dc8ed57a74e6848f9727"
    for policy in registered["policy"]:
        action=policy["node"].rsplit(".",1)[-1]
        assert policy["policy"]["sources"][0]["value"] in REFS[action]
    model=NLI()
    items=json.loads((HERE/"inputs.json").read_text("utf8"))
    out={}
    for row in items:
        assert row["source_ref"]==LOC
        action=row["optimistic"]["action"]
        start=time.perf_counter()
        decision=model.check(row["claim"],action)
        out[row["id"]]=dict(action=action,**decision,ms=(time.perf_counter()-start)*1000)
    (HERE/"predictions.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":
    predict()
