"""Execute only bounded arithmetic AST nodes. No exec, imports, file access or LLM judge."""
import ast
import json
import operator as op
import re
from textwrap import dedent
from time import perf_counter
from pathlib import Path
from collections import Counter
from verified_reward_run import HOME, PAIR, verify, locked, lock, model_check, read_json, sha, digest, elapsed
from feedback_discovery import lines

OPS={ast.Add:op.add,ast.Sub:op.sub,ast.Mult:op.mul,ast.FloorDiv:op.floordiv,ast.Div:op.truediv,
     ast.Mod:op.mod,ast.BitOr:op.or_,ast.BitAnd:op.and_,ast.BitXor:op.xor,ast.RShift:op.rshift,ast.LShift:op.lshift,
     ast.USub:op.neg,ast.UAdd:op.pos,ast.Invert:op.invert,ast.Not:op.not_,
     ast.Lt:op.lt,ast.Gt:op.gt,ast.LtE:op.le,ast.GtE:op.ge,ast.Eq:op.eq,ast.NotEq:op.ne}
FUN={"int":int,"divmod":divmod,"max":max,"min":min,"abs":abs,"round":round}

def ensure(ok):
    if not ok:
        raise ValueError("outside arithmetic subset")

def binary(k,x,y):
    ensure(k in OPS and type(x) in (int,bool,float) and type(y) in (int,bool,float))
    if k in (ast.LShift,ast.RShift):
        ensure(0<=y<=128)
    return OPS[k](x,y)

def value(n,env):
    if isinstance(n,ast.Constant):
        x=n.value
    elif isinstance(n,ast.Name):
        x=env[n.id]
    elif isinstance(n,ast.BinOp):
        x=binary(type(n.op),value(n.left,env),value(n.right,env))
    elif isinstance(n,ast.UnaryOp):
        x=OPS[type(n.op)](value(n.operand,env))
    elif isinstance(n,ast.Compare):
        args=[n.left,*n.comparators]
        x=all(binary(type(k),value(a,env),value(b,env)) for k,a,b in zip(n.ops,args,args[1:]))
    elif isinstance(n,ast.BoolOp):
        for child in n.values:
            x=value(child,env)
            if bool(x)==isinstance(n.op,ast.Or):
                break
    elif isinstance(n,ast.IfExp):
        x=value(n.body if value(n.test,env) else n.orelse,env)
    elif isinstance(n,ast.Call) and isinstance(n.func,ast.Name):
        ensure(n.func.id not in env and not n.keywords and 1<=len(n.args)<=5)
        args=[value(a,env) for a in n.args]
        ensure(all(type(i) in (int,bool,float) for i in args))
        if n.func.id in ("min","max"):
            ensure(len(args)>=2)
        x=FUN[n.func.id](*args)
    else:
        raise ValueError
    ensure(type(x) is tuple or (type(x) in (int,bool,float) and abs(x)<2**192))
    return x

def block(stmts,env):
    for n in stmts:
        if isinstance(n,ast.Return):
            return value(n.value,env)
        if isinstance(n,ast.If):
            v=block(n.body if value(n.test,env) else n.orelse,env)
            if v is not None:
                return v
        elif isinstance(n,ast.Assign) and len(n.targets)==1:
            target=n.targets[0]
            x=value(n.value,env)
            if isinstance(target,ast.Tuple):
                ensure(type(x) is tuple and len(x)==len(target.elts))
                for k,v in zip(target.elts,x):
                    ensure(isinstance(k,ast.Name))
                    env[k.id]=v
            else:
                ensure(isinstance(target,ast.Name))
                env[target.id]=x
        elif isinstance(n,ast.AugAssign) and isinstance(n.target,ast.Name):
            env[n.target.id]=binary(type(n.op),env[n.target.id],value(n.value,env))
        elif isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str):
            continue
        else:
            raise ValueError
    return None

def extract(text,name):
    token=r"\bdef\s+"+re.escape(name)+r"\s*\("
    matches=list(re.finditer(token,text))
    if not matches:
        return None
    ensure(len(matches)==1 and len(text)<20000)
    blocks=[s for s in re.findall(r"(?:\x60{3}|~~~)(?:python3?|py)?[ \t]*\n(.*?)(?:\x60{3}|~~~)",text,re.I|re.S) if re.search(token,s)]
    if not blocks:
        tail=text[matches[0].start():].splitlines()
        stop=next((i for i,line in enumerate(tail[1:],1) if line.strip() and not line[0].isspace() and not line.startswith("#")),len(tail))
        blocks=["\n".join(tail[:stop])]
    tree=ast.parse(dedent(blocks[0]).strip())
    ensure(len(list(ast.walk(tree)))<=480)
    funcs=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==name]
    ensure(len(funcs)==1)
    f=funcs[0]
    ensure(not (f.decorator_list or f.args.kwonlyargs or f.args.vararg or f.args.kwarg or f.args.defaults))
    return f

def score(text,name,grid):
    try:
        f=extract(text,name)
        if f is None:
            return dict(label="missing")
        args=[x.arg for x in f.args.posonlyargs+f.args.args]
        ensure(len(args)==len(set(args))==len(grid[0][0]))
        errors=[]
        for params,expected in grid:
            actual=block(f.body,dict(zip(args,params)))
            if type(actual)!=int or actual!=expected:
                errors.append(dict(params=params,expected=expected,actual=actual))
        return dict(label="wrong" if errors else "pass",tested=len(grid),failed=len(errors),
                    counterexample=errors[0] if errors else None,body=digest(ast.dump(f)))
    except (SyntaxError,ValueError,KeyError,TypeError,ArithmeticError,RecursionError) as error:
        return dict(label="unscored",reason=type(error).__name__)

def delivered(d,card):
    first=read_json(d/"context.json")
    assert not first["history"]
    actions=[e["item"] for e in lines(d/"host.jsonl") if e["type"]=="item.completed" and e["item"]["type"]=="mcp_tool_call"]
    records=list(lines(d/"search.jsonl"))
    actual=[e["records"] for e in records if e["origin"]=="agent"]
    assert len(actions)==len(actual)
    for action,rows in zip(actions,actual):
        assert action["server"]=="project_knowledge" and action["status"]=="completed" and not action.get("error")
        assert json.loads(action["result"]["content"][0]["text"])["records"]==rows
    seen=[]
    for group in [first["records"],*actual]:
        for k,r in group.items():
            assert k==card["proposal"]["id"] and r["ref"]==card["source_ref"]
            assert r.get("macro_definitions",[])==card.get("macro_definitions",[])
            assert "\n".join(s.strip() for s in card["proposal"]["quote"].splitlines() if s.strip()) in r["text"]
            seen.append(r)
    assert all(r==seen[0] for r in seen)
    return dict(seen=bool(seen),first=bool(first["records"]),calls=len(actual),
                empty=sum(not g for g in actual),wire_bytes=sum(len(json.dumps(r,ensure_ascii=False).encode()) for r in seen),
                record=digest(seen[0]) if seen else None)

def audit(ip,folder,g,plan,oracle):
    assert locked(folder/"done.json")["answers"]==sha(folder/"answers.json")
    answers=read_json(folder/"answers.json")
    assert answers.keys()==g["variants"].keys()
    out=[]
    c=plan["cases"][ip]
    name=re.search(r"\b([a-z][a-z0-9]*_[a-z]+)\(",c["question"],re.ASCII)[1]
    for tag,side in g["variants"].items():
        d=folder/tag
        v=answers[tag]
        shelf=read_json(folder/(tag+".shelf"))
        assert digest(shelf)==g["budget"][side]["shelf"]
        assert model_check(d,"project_knowledge")==v["thread"]
        result=read_json(d/"result.json")
        assert result["answer"]==v["answer"] and list(result["refs"].values())==v["refs"]
        card,=shelf["current"]["proposals"]
        evidence=delivered(d,card)
        t=perf_counter()
        check=score(v["answer"],name,oracle["rows"][ip])
        out.append(dict(tag=tag,arm=side,check=check,score_ms=elapsed(t),delivery=evidence,
                        cited=card["source_ref"] in v["refs"],**v))
    return out

def evaluate(part,base=PAIR):
    p,a=verify()
    oracle=read_json(HOME/"oracle.json")
    assert not any(read_json(base/(part+".json"))["codes"].values())
    return {ip:audit(ip,base/ip,a["groups"][ip],p,oracle) for ip in p[part]}

def select(rows,a):
    # Repeatability first. Do not count missing evidence as a policy failure or absence as a repair.
    assert all(Counter(r["arm"] for r in v)==dict.fromkeys(("stock","write","full"),2) for v in rows.values())
    eligible={}
    for side in ("stock","write","full"):
        ok=all(r["check"]["label"]=="pass" and r["delivery"]["seen"] and r["cited"]
               for v in rows.values() for r in v if r["arm"]==side)
        if ok:
            eligible[side]=sum(a["groups"][ip]["budget"][side]["characters"] for ip in rows)
    return dict(eligible=eligible,choice=min(eligible,key=eligible.get) if eligible else "stock",
                blocked=[ip for ip,v in rows.items() if not any(r["delivery"]["seen"] for r in v)],
                scorer=sha(Path(__file__)),assignment=sha(PAIR/"assignment.json"),training=digest(rows))

def summary(rows):
    return {k:[(r["arm"],r["check"]["label"],r["delivery"]["seen"],r["cited"]) for r in v] for k,v in rows.items()}

if __name__=="__main__":
    rows=evaluate("train")
    choice=select(rows,verify()[1])
    lock(HOME/"selection.json",choice)
    print(summary(rows),choice)
