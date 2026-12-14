"""Read-only checks of verifier and retrieval boundaries. Run separately from blind sessions."""
import ast
from unittest.mock import patch
from verified_reward_rescue import reserve, stable, HOME, ROOT, PAIR, sha, read_json, verify, locked
import verified_reward_score as score

def review(text,name,grid):
    # Secondary sensitivity check. Keep the actual pre-holdout decision frozen.
    current=score.value
    def basic(n,env):
        if (isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="isinstance"
            and not n.keywords and len(n.args)==2 and isinstance(n.args[1],ast.Name)
            and n.args[1].id=="int" and "int" not in env and "isinstance" not in env):
            return isinstance(current(n.args[0],env),int)
        return current(n,env)
    with patch.object(score,"value",basic):
        return score.score(text,name,grid)

def previous():
    folder=ROOT/"docs/evidence/truth-shift"
    meta=read_json(folder/"checksums.json")
    def read(file):
        path=folder/file
        assert sha(path)==meta[path.relative_to(ROOT).as_posix()]
        return read_json(path)
    old={}
    for file in ("assignment.json","followup-assignment.json"):
        for k,g in read(file)["groups"].items():
            old[k]=dict(learned=g["gate"]["adaptive"],any_macro=g["count"]>0,n=g["count"])
    checks=read("stability.json")["checks"]
    return dict(actions=old,disagreements=[k for k,v in old.items() if v["any_macro"]!=v["learned"]],
                stability_points=sum(len(c["which"]) for c in checks),
                changed=[{k:c[k] for k in ("key","tag","old","repeat")} for c in checks if c["old"]!=c["repeat"]])

def selftest():
    p,a=verify()
    assert __debug__
    tests={}
    def test(key,condition):
        assert condition,key
        tests[key]=True
    grid=[[[8,4],2],[[6,2],3]]
    def label(body):
        return score.score("def f(x,y):\n    "+body,"f",grid)["label"]
    test("complete",label("return x//y")=="pass")
    test("lucky_constant",label("return 2")=="wrong")
    test("float",label("return x/y")=="wrong")
    test("uncertain",score.score("unknown","f",grid)["label"]=="missing")
    test("arithmetic_error_no_credit",label("return x//0")=="unscored")
    test("no_side_effects",label("return open('x')")=="unscored")
    test("unbounded_shift",label("return x << 1000000")=="unscored")
    test("unsupported_guard",label("if not isinstance(x,int): return 4\n    return x//y")=="unscored")
    test("secondary_guard",review("def f(x,y):\n    if not isinstance(x,int): return 4\n    return x//y","f",grid)["label"]=="pass")
    test("guard_not_ignored",review("def f(x,y):\n    if isinstance(x,int): return 4\n    return x//y","f",grid)["label"]=="wrong")
    def trial(size,query="FUNC",copies=1,**kwargs):
        r=dict(ref="code:sha256:000#node/FUNC",code_span={"start":1},text="x"*(size-1))
        return reserve([("k",dict(r,**kwargs))]*copies,query,12,4000)
    test("boundary4000",bool(trial(4000)))
    test("boundary4001",bool(trial(4001)))
    test("boundary6000",bool(trial(6000)))
    test("boundary6001",not trial(6001))
    test("prefix_conflict",not trial(4100,"FUNC_EXTRA"))
    test("multiple",not trial(4100,copies=2))
    test("not_source",not trial(4100,ref="svd:fake"))
    test("no_span",not trial(4100,code_span={}))
    test("payload_bound",not trial(4100,extra="x"*65536))
    test("existing_match_kept",bool(trial(3999,"other")))
    def fake(s,w,f):
        return {ip:[dict(arm=arm,delivery=dict(seen=True),cited=True,check=dict(label=label))
                    for arm,label in zip(("stock","write","full"),(s,w,f)) for _ in range(2)] for ip in p["train"]}
    test("no_gain",stable(fake("pass","pass","pass"),a)["choice"]=="stock")
    test("prefer_less",stable(fake("missing","pass","pass"),a)["choice"]=="write")
    test("refuse_wrong",stable(fake("missing","wrong","pass"),a)["choice"]=="full")
    test("no_supported_choice",not stable(fake("wrong","missing","unscored"),a)["eligible"])
    bad=fake("missing","pass","pass")
    bad["uart"][2]["cited"]=False
    test("citation_needed",stable(bad,a)["choice"]=="full")
    return tests

if __name__=="__main__":
    print(len(selftest()),previous())
