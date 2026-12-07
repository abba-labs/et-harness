from pathlib import Path
import json, secrets, random, hashlib, subprocess
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'.local/tests/functional-source-handoff-20261204/holdout'; area=OUT/'blind-grade-final-natural';area.mkdir()
rubric=json.loads((OUT/'grading-only.json').read_text(encoding='utf8')); rows=[];key={}
for case in ('example','limits'):
 f=OUT/'final-natural-replay'/f'B-{case}-1'; result=json.loads((f/'result.json').read_text(encoding='utf8')); received={}
 for line in (f/'search.jsonl').read_text(encoding='utf8').splitlines(): received.update(json.loads(line)['records'])
 sources=[{k:received[x][k] for k in ('ref','text','code_span','manual') if k in received[x]} for x in result['evidence']]
 token=secrets.token_hex(8);key[token]=case
 rows.append(dict(id=token,question=(OUT/f'B-{case}.txt').read_text(encoding='utf8'),rubric=rubric[case],answer=result['answer'],cited_sources=sources))
random.SystemRandom().shuffle(rows)
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
save(area/'key-sealed.json',key);save(area/'anonymous-input.json',rows)
prompt='你是独立软件工程评审员。按匿名答复逐项评分。每个 rubric 项仅给 0 或 1，答案正确且所引用 cited_sources 实际支持才给分，禁止用常识补来源；缺项为 0。明确区分代码注释的假设与实测，不用相邻无关函数或常量充当证据。只输出 JSON 对象，键为匿名 id，值为 {"items": {rubric_id: 0或1}, "reasons": {rubric_id: "理由"}, "unsupported_assertions": ["..."], "complete": true或false}，complete 仅全部项得 1 且无无据断言。\n'+json.dumps(rows,ensure_ascii=False)
(area/'judge-prompt.txt').write_text(prompt,encoding='utf8')
with (area/'judge.stdout').open('wb') as o,(area/'judge.stderr').open('wb') as e:
 r=subprocess.run(['codex','exec','--skip-git-repo-check','--ignore-user-config','--disable','shell_tool','--disable','memories','--disable','plugins','--disable','apps','-c','web_search="disabled"','-c','project_doc_max_bytes=0','--model','gpt-6.1-terra','-c','model_reasoning_effort="medium"','-s','read-only','-o',str(area/'scores.json'),'-'],input=prompt.encode('utf8'),cwd=ROOT,stdout=o,stderr=e)
save(area/'judge-exit.json',dict(exit=r.returncode))
if r.returncode: raise RuntimeError('judge failed')
scores=json.loads((area/'scores.json').read_text(encoding='utf8'))
if set(scores)!=set(key):raise ValueError('missing score')
save(area/'score-seal.json',{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (area/'scores.json',area/'anonymous-input.json')})
