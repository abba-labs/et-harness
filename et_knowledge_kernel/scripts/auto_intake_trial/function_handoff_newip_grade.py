from pathlib import Path
import json, secrets, random, hashlib, subprocess, sys
ROOT=Path(__file__).resolve().parents[2]; OUT=ROOT/'.local/tests/functional-source-handoff-20261204/holdout'
def save(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def grade():
 area=OUT/('blind-grade-diagnostic-reference' if len(sys.argv)>1 else 'blind-grade');area.mkdir();rubric=json.loads((OUT/'grading-only.json').read_text(encoding='utf8')); rows=[];key={}
 for arm in (('diagnostic-reference',) if len(sys.argv)>1 else ('baseline-replay','candidate')):
  for case in ('example','limits'):
   for repeat in (1,2):
    summary=json.loads((OUT/arm/f'B-{case}-{repeat}-summary.json').read_text(encoding='utf8'));token=secrets.token_hex(8);key[token]=dict(arm=arm,case=case,repeat=repeat)
    rows.append(dict(id=token,question=(OUT/f'B-{case}.txt').read_text(encoding='utf8'),rubric=rubric[case],answer=summary['answer'],cited_sources=summary['sources']))
 random.SystemRandom().shuffle(rows);save(area/'key-sealed.json',key);save(area/'anonymous-input.json',rows)
 prompt='你是独立软件工程评审员。逐份评审下列匿名答复。每个 rubric 项只能给 0 或 1：必须答案正确且所引用 cited_sources 实际支持该事实，不能用常识补来源；完整项目缺项为 0。对于不能证明板测的边界，必须明确指出。避免把相邻无关函数或常量当成依据，代码注释的假设和计算不能当成测量。不同题评分互不依赖，禁止推断分组。仅输出 JSON 对象，键为匿名 id，值为 {"items": {rubric_id: 0或1}, "reasons": {rubric_id: "理由"}, "unsupported_assertions": ["..."], "complete": true或false}；complete 为全部项得 1 且无无据断言。\n'+json.dumps(rows,ensure_ascii=False)
 (area/'judge-prompt.txt').write_text(prompt,encoding='utf8')
 with (area/'judge.stdout').open('wb') as stdout,(area/'judge.stderr').open('wb') as stderr:
  r=subprocess.run(['codex','exec','--skip-git-repo-check','--ignore-user-config','--disable','shell_tool','--disable','memories','--disable','plugins','--disable','apps','-c','web_search="disabled"','-c','project_doc_max_bytes=0','--model','gpt-6.1-terra','-c','model_reasoning_effort="medium"','-s','read-only','-o',str(area/'scores.json'),'-'],input=prompt.encode('utf8'),cwd=ROOT,stdout=stdout,stderr=stderr)
 save(area/'judge-exit.json',dict(exit=r.returncode))
 if r.returncode: raise RuntimeError('judge failed')
 scores=json.loads((area/'scores.json').read_text(encoding='utf8'))
 if set(scores)!=set(key): raise ValueError('incomplete scores')
 save(area/'score-seal.json',dict(scores_sha256=sha(area/'scores.json'),anonymous_input_sha256=sha(area/'anonymous-input.json')))
if __name__=='__main__': grade()
