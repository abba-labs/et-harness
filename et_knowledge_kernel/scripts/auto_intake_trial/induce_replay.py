"""After freezing all actions, check source coverage of previously unsolved tasks. No new scores."""
from induce_program import HOME,RAW,OLD,ROOT,read_json,save,sha,digest,locked,lock,elapsed
from induce_blind import verify,js,cap
from time import perf_counter
import cycle_features as f
import json

def replay():
    p,_=verify()
    t=perf_counter()
    path=HOME/"replay"
    (path/"probe-one").mkdir(parents=True,exist_ok=True)
    probe=path/"probe-one/probe.c"
    probe.write_bytes((RAW/"probe-one/probe.c").read_bytes())
    f.AREA=path
    table=f.headers()
    keys=sorted(table,key=digest)
    ids={"r"+str(i):k for i,k in enumerate(keys)}
    catalog=json.dumps([dict(id=name,symbol=k,file=table[k]["file"],text=table[k]["quote"]) for name,k in ids.items()],ensure_ascii=False)
    archive=read_json(OLD/"plan.json")
    index=read_json(OLD/"assignment.json")
    items=read_json(HOME/"trace/input.json")["cases"]
    rows={}
    # Compare against the dependency closure of the exact vendor calls used in the previous executable oracle.
    for ip,c in archive["cases"].items():
        question=c["question"]
        given=next(r["given"] for r in items if r["task"]==question)
        assert digest(given)==c["points"][0]["body_hash"]
        required={"uart":["UART_BRR_SAMPLING8","UART_BRR_SAMPLING16"],"usart":["USART_BRR"],
                  "i2c":["I2C_SPEED","I2C_DUTYCYCLE_2","I2C_DUTYCYCLE_16_9"],"smbus":["SMBUS_SPEED_STANDARD"]}[ip]
        need=sorted(set().union(*(f.deps([n],table) for n in required)))
        for k in need:
            assert table[k]["sha"]==read_json(OLD/"oracle.json")["headers"][table[k]["file"]]
        row=dict(need=need,methods={})
        for side in ("trace","masked","zero"):
            out,m=js(side,question,given,catalog)
            selected,n=cap([ids[j] for j in out],table,p)
            row["methods"][side]=dict(selected=selected,chars=n,missing=sorted(set(need)-set(selected)),ms=m["ms"])
        rows[ip]=row
        print(ip,len(need),{k:len(v["missing"]) for k,v in row["methods"].items()},flush=True)
    lock(HOME/"history_replay.json",dict(rows=rows,catalog=digest(catalog),count=len(ids),ms=elapsed(t),
         use="Retrospective coverage, not blind correctness. Neither selection nor reward."))

if __name__=="__main__":
    replay()
