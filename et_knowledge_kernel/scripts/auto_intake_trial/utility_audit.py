"""Check replay, evaluation isolation and count each actual thread only once."""
from statistics import median
from pathlib import Path
from utility_select import (TRIAL,BASE,STAGE,RECHECK,OUT,validate,review,learn,inputs,scope,QUESTIONS,
      NAMES,STUDY,ROOT,HOME,ids,SYMBOL,MODEL,summary,sha,read_json,save,digest,locked)
from utility_trial import SD,PRIOR,score
from utility_outcomes import audit
from utility_dsi import HAL

def build():
    cfg,memory=validate()
    c,s,table,oracle=inputs()
    for filename,h in oracle["files"].items():
        path=next(d/filename for d in [HAL.parent/"Inc",HAL.parents[1]/"CMSIS/Device/ST/STM32F4xx/Include"] if (d/filename).is_file())
        assert sha(path)==h
    fwd=read_json(OUT/"forward.json")
    sd=read_json(OUT/"ablation.json")
    assert sd==locked(STUDY/"verified.json")
    again=audit()
    for a,b in zip(sd["rows"],again["rows"],strict=True):
        assert dict(a,grading_ms=0)==dict(b,grading_ms=0)
    probes=review(TRIAL,cfg,c,s,table,oracle)
    for row in probes:
        metrics=read_json(TRIAL/row["tag"]/"reader/metrics.json")
        row["usage"]=metrics["token_usage"]
        assert len(row["usage"])==1
    results={}
    for key,group in cfg["groups"].items():
        sig=scope(c,s,oracle,QUESTIONS[key])
        assert sig==group["scope"] and group["methods"]["learned"]==memory["records"][sig]["winner"]
        assert learn([r for r in fwd["rows"] if r["key"]==key])==memory["records"][sig]["winner"]
        sample={}
        for method,fp in group["methods"].items():
            sub=[p for p in probes if p["key"]==key and p["fp"]==fp]
            assert len(sub)==2
            sample[method]=dict(summary(sub),fp=fp,selected=sub[0]["selected"],chars=sub[0]["chars"],
                              tags=[p["tag"] for p in sub],times=[p["ms"] for p in sub],
                              median_input=median(p["usage"][0]["input_tokens"] for p in sub),
                              median_cached=median(p["usage"][0]["cached_input_tokens"] for p in sub),
                              median_record_bytes=median(p["sent"]["bytes"] for p in sub))
        results[key]=sample
    # Persist only original definitions used by at least one reader, and the header fingerprints.
    used=sorted(set(k for r in fwd["rows"]+probes for k in r["selected"]))
    sources={k:{key:table[k][key] for key in ("quote","start","end","file","sha")} for k in used}
    save(OUT/"definitions.json",sources)
    save(OUT/"sd-vectors.json",read_json(PRIOR/"sd-vectors.json"))
    save(OUT/"reuse.json",dict(trial={k:v for k,v in cfg.items() if k!="cfg"},memory=memory,
         status=locked(TRIAL/"status.json"),source=ids(s)[SYMBOL]["proposal"]["quote"],rows=probes,results=results))
    old=read_json(PRIOR/"holdout.json")["choices"]["data"]["tail"]
    progs=read_json(PRIOR/"repeat.json")["programs"]
    save(OUT/"citation-check.json",dict(receipts=old["receipts"],checks={n:old["checks"][n]["ids"] for n in progs},
         history_sha=sha(PRIOR/"holdout.json"),evidence_sha=sha(OUT/"ablation.json")))
    print("distinct",len(probes))
    for key,arms in results.items():
        print(key,[(n,v["correct"],len(v["selected"]),v["calls"],v["median_ms"],v["median_search_ms"]) for n,v in arms.items()])

def verify():
    fwd=read_json(OUT/"forward.json")
    sd=read_json(OUT/"ablation.json")
    val=read_json(OUT/"reuse.json")
    defs=read_json(OUT/"definitions.json")
    tasks=fwd["experiment"]["tasks"]
    sd_table=read_json(OUT/"sd-vectors.json")
    assert digest(sd_table)==sd["protocol"]["oracle"]
    assert val["memory"]["forward"]==sha(OUT/"forward.json")
    assert digest(val["source"])==fwd["experiment"]["cases"]["dsi"]["points"][0]["body_hash"]
    dsi=fwd["oracle"]["rows"]
    assert len(dsi["snapshot"])==576 and len(dsi["clear"])==192
    assert all(y==(old & 0xfc00fc00) | max(a,b)*65537 for (old,a,b),y in dsi["snapshot"])
    assert all(y==max(a,b)*65537 for (a,b),y in dsi["clear"])
    threads=[fwd["author"]["thread"]]+[v["thread"] for runs in fwd["generation"]["runs"].values() for v in runs.values()]
    assert fwd["author"]["release"]["removed"] and not (ROOT/".local/r"/fwd["author"]["release"]["id"]).exists()
    for dataset in (sd,fwd,val):
        for r in dataset["rows"]:
            threads.append(r["thread"])
            name,grid=("sd_blocks",sd_table) if dataset is sd else (NAMES[r["key"]],dsi[r["key"]])
            result=score(r["answer"],name,grid)
            assert result==r["score"] and r["correct"]==(result["label"]=="pass")
            assert r["sent"]["calls"]==r["calls"]==len(r["sent"]["queries"])
            # A host prefetch is included in the read log but is not a B tool call.
            off=int(bool(r["sent"]["first"]))
            assert len(r["returned"])==r["calls"]+off
            if off:
                assert r["returned"][0]==r["sent"]["first"]
            if dataset is not sd:
                assert r["chars"]==sum(len(defs[s]["quote"]) for s in r["selected"]) and r["sent"]["symbols"]==r["selected"]
    assert len(set(threads))==len(threads)
    for key,data in val["results"].items():
        training=[x for x in fwd["rows"] if x["key"]==key]
        assert learn(training)==data["learned"]["fp"]
        for method,row in data.items():
            sub=[x for x in val["rows"] if x["tag"] in row["tags"]]
            assert len(sub)==2 and all(x["fp"]==row["fp"] for x in sub)
            assert median(x["usage"][0]["input_tokens"] for x in sub)==row["median_input"]
            assert median(x["sent"]["bytes"] for x in sub)==row["median_record_bytes"]
            assert all(row[k]==v for k,v in summary(sub).items())
        for method,row in fwd["scores"][key].items():
            sub=[x for x in training if x["tag"] in row["tags"]]
            assert len(sub)==2 and all(x["fp"]==row["fp"] for x in sub)
            assert all(row[k]==v for k,v in summary(sub).items())
    for key,g in sd["summary"].items():
        sub=[x for x in sd["rows"] if x["key"]==key]
        assert len(sub)==2 and all(g[k]==v for k,v in summary(sub).items())
    prior=read_json(OUT/"citation-check.json")
    assert prior["evidence_sha"]==sha(OUT/"ablation.json")
    common={ref.split("/")[-1] for ref in set.intersection(*map(set,prior["receipts"].values()))}
    useful={sd["protocol"][k] for k in ("target","background") if all(e[k]>0 for e in sd["effects"].values())}
    naive=[n for n,items in prior["checks"].items() if common.intersection(items)]
    empiric=[n for n,items in prior["checks"].items() if useful.intersection(items)]
    print("old citation-only vs ablation-based hit proxies",len(naive),len(empiric))
    print("unique sessions",len(threads),"independent answer attempts",len(threads)-5)
    assert len(threads)==59
    return len(threads)

if __name__=="__main__":
    import sys
    assert not sys.flags.optimize
    if len(sys.argv)==1:
        build()
    else:
        for k,v in read_json(OUT/"checksums.json").items():
            assert (ROOT/k).resolve().is_relative_to(ROOT) and sha(ROOT/k)==v,k
    verify()
