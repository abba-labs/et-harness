"""Read-only result verification after the trial database, compiler outputs and JS runtime are gone."""
from statistics import median
import sys
from induce_recheck import score
from transfer_audit import split
from transfer_failure import ROOT,OUT,IPS,read_json,sha,digest

def verify():
    assert not sys.flags.optimize
    for name,expected in read_json(OUT/"checksums.json").items():
        assert (ROOT/name).resolve().is_relative_to(ROOT) and sha(ROOT/name)==expected,name
    get=lambda label:read_json(OUT/(label+".json"))
    a=get("holdout")
    b=get("batches")
    p=get("protocol")
    f=get("validation")
    r=get("repeat")
    t=get("contrast")
    steps=a["choices"]
    assert t["holdout_sha"]==sha(OUT/"holdout.json")
    assert steps["validation"]==sha(OUT/"validation.json") and steps["programs"]==sha(OUT/"repeat.json")
    assert all(x["model"]=="gpt-6.1-terra" and x["effort"]=="medium" for x in [p,r["protocol"],a["plan"]])
    threads=[m["author"]["thread"] for m in b["metadata"].values()]+[a["author"]["thread"]]
    threads.extend(p["thread"] for p in r["programs"].values())
    rows=get("readers")+f["fresh"]+a["readers"]
    assert len({r["tag"] for r in rows})==len(rows)==35
    threads.extend(row["thread"] for row in rows)
    assert len(threads)==len(set(threads))==a["sessions"]==48
    grid=get("oracle")["rows"]
    sd=get("sd-vectors")
    assert digest(sd)==f["sd_oracle"]["sha"] and len(sd)==456
    new=a["oracle"]["rows"]
    assert len(new)==512 and all(y==(x[0]+32768)%65536-32768 for x,y in new)
    discovery,hidden,common=split(grid)
    assert len(discovery)==180 and len(hidden)==540 and len(common)==360
    checks={"dfsdm":("dfsdm_awd",new),"sd":("sd_blocks",sd),**{i:(i+"_cr2",grid[i]) for i in IPS}}
    refs={i:p["cases"][i]["ref"] for i in IPS}
    refs["dfsdm"]=a["plan"]["cases"]["dfsdm"]["ref"]
    refs["sd"]=steps["data"]["head"]["ref"]
    for row in rows:
        k=row.get("case")
        label=row.get("ip") or ("sd" if k in ("head","tail") else IPS[1] if k else "dfsdm")
        fn,tests=checks[label]
        actual=score(row["answer"],fn,tests)
        assert actual==row["score"] and row["calls"]==row["sent"]["calls"]==len(row["sent"]["queries"])
        assert row["supported"]==(row["sent"]["target_seen"] and refs[label] in row["refs"] and actual["label"]=="pass")
        if label==IPS[1]:
            assert row["withheld"]==score(row["answer"],fn,hidden)
    assert score(b["anchor"]["snippet"],"fmpi2c_cr2",hidden)==b["anchor"]["other"]
    assert all(c["probe"]["failed"]==3 and c["test"]["failed"]==422 if c["ip"]==IPS[0]
               else c["probe"]["failed"]==c["test"]["failed"]==0 for c in t["controls"].values())
    for name,m in t["metrics"].items():
        subset=[x for x in a["readers"] if name in x["methods"]]
        assert len(subset)==2 and sum(x["calls"] for x in subset)==m["calls"]
        assert round(median(x["ms"] for x in subset),3)==m["median_ms"]
    packets=steps["data"]
    ids={x["tag"]:x for x in rows}
    for case,rec in packets.items():
        refs_for_group=[set(values) for data in packets.values() if data["group"]==rec["group"] for tag,values in data["receipts"].items()]
        assert set.intersection(*refs_for_group)=={rec["ref"]}
        for tag,citations in rec["receipts"].items():
            assert ids[tag]["refs"]==citations and ids[tag]["supported"]
    for name,g in r["programs"].items():
        attempts=[q["checks"][name] for q in packets.values()]
        assert [-sum(x["hit"] for x in attempts),sum(len(x["query"] or "") for x in attempts),g["program"]]==steps["ranking"][name]
    for side,name in steps["selected"].items():
        assert name==min((s for s in steps["ranking"] if s.endswith("-"+side)),key=steps["ranking"].get)
    tail=packets["tail"]
    cited=set.intersection(*[set(x) for x in tail["receipts"].values()])
    loose={n:bool(set(tail["checks"][n]["ids"]) & {x.rsplit("/",1)[-1] for x in cited}) for n in r["programs"]}
    missed=[n for n,v in loose.items() if v and not tail["checks"][n]["hit"]]
    assert len(missed)==5 and sum(loose.values())==10
    print("sessions",len(threads),"unique readers",len(rows),"passed with references",sum(x["supported"] for x in rows))
    print("SD tail, would wrongly reward background-only delivery:",missed)
    print("hashes and recorded scores verified")

if __name__=="__main__":
    verify()
