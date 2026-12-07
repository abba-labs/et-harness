"""Frozen ET6001 PGA independent material-and-source holdout."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import subprocess
import sys
import fitz

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.local/tests/feedback-location-20261204/holdout'
DEST = ROOT / '.local/tests/functional-source-handoff-20261204/pga'
BASE = Path('E:/SVN/Software/ET6001')
PDF = BASE / '01 设计文档/07 SDK使用指南/SDK-PDF终稿/ET6001-PGA固件库使用指南_V1.0.pdf'
SDK = BASE / '06 Relase软件包/V1.0.0'
DRIVER = SDK / 'Libraries/ET6x_Driver/Src/et6x_pga.c'
HEADER = SDK / 'Libraries/ET6x_Driver/Inc/et6x_pga.h'
TEST = SDK / 'Examples/ACMP/ACMP_PGA_bDAC_input_XBAR_output/Source/main.c'
SOURCES = [PDF, DRIVER, HEADER, TEST]

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p, x): p.write_text(json.dumps(x, ensure_ascii=False, indent=2)+'\n', encoding='utf8')

def freeze():
    if OUT.exists(): raise RuntimeError('Holdout already frozen')
    args = ['rg', '--files', '--no-ignore', '.local/tests']
    for pat in ('user.txt', 'task.txt', 'task-*.txt', 'A.txt', 'B.txt', 'prompt.txt'):
        args += ['-g', pat]
    names = subprocess.check_output(args, cwd=ROOT, encoding='utf8').splitlines()
    import re
    pattern = re.compile(r'\bPGA\b|可编程增益', re.I)
    prompts = [ROOT / name for name in names]
    reports = list((ROOT/'docs').rglob('*.md'))
    hits = lambda paths: [str(p.relative_to(ROOT)) for p in paths if pattern.search(p.read_text(encoding='utf8', errors='replace'))]
    ph, rh = hits(prompts), hits(reports)
    if ph or rh: raise ValueError(f'Previously covered: {ph} {rh}')
    OUT.mkdir(parents=True)
    save(OUT/'prior-coverage.json', dict(prompt_count=len(prompts), report_count=len(reports), pattern=pattern.pattern, prompt_hits=ph, report_hits=rh))
    tasks = {
      'trim': '请评审 ET6001 PGA 初始化：希望分别设置 P 管和 N 管 offset，现有接口及驱动是否按这个意图生效？指出可复查的依据和目前能确认的范围。',
      'example': '维护 ET6001 PGA 示例时，请说明 PGA0 的模式和启用步骤，以及它接到比较器的配置与示例能证明到什么程度。请给出可复查的依据。',
    }
    for key, question in tasks.items():
        (OUT/f'B-{key}.txt').write_text(question+'\n',encoding='utf8')
    (OUT/'A.txt').write_text('请分别回答以下两项 ET6001 软件维护问题，结合所列资料给出可回查的出处。\n'+'\n'.join(tasks.values())+'\n资料：\n'+'\n'.join('`'+str(p)+'`' for p in SOURCES)+'\n',encoding='utf8')
    with fitz.open(PDF) as doc:
        lines = doc[5].get_text(sort=True).splitlines()
        tokens = {s: [i+1 for i,line in enumerate(lines) if s in line] for s in ('trimOSP','trimOSN','P 管offset','N 管offset')}
    truth = {
       'trim': [
         dict(id='separate', points=1, expected='指南分别列出 trimOSP P 管和 trimOSN N 管，均 6bit 且 bit5 为符号位', source='PDF physical page 6', lines=tokens),
         dict(id='default', points=1, expected='PGA_StructInit 两项均默认 0', source='et6x_pga.c:PGA_StructInit'),
         dict(id='implementation', points=1, expected='PGA_Init 使用 trimOSN 写 N 和 P 字段，未使用 trimOSP，故两项非独立；只判断当前源码实现', source='et6x_pga.c:PGA_Init'),
       ],
       'example': [
         dict(id='pga', points=1, expected='结构初始化后选择同相 2 倍，PGA_Init(0) 再 PGA_Enable(0)', source='main.c:PGA_gain_2_init; et6x_pga.c:PGA_StructInit,PGA_Init,PGA_Enable'),
         dict(id='comparator', points=1, expected='比较器 ACMP0 A 正端 PGA、负端内部 DAC，代码 DAC 值 2482 注释对应 2V', source='main.c:ACMP_PGA_cDAC_input_init'),
         dict(id='boundary', points=1, expected='示例是配置并无限循环；没有独立实板运行结果或测量，不可声称板测通过或 2V 实测', source='main.c:main'),
       ]}
    save(OUT/'grading-only.json', truth)
    save(OUT/'freeze.json',dict(utc=datetime.now(timezone.utc).isoformat(),ip='PGA',model='gpt-6.1-terra',effort='medium', sources={str(p):sha(p) for p in SOURCES},inputs={p.name:sha(p) for p in OUT.iterdir() if p.is_file()}, note='No matching original PGA SVD found; fourth source is the original driver header.'))

def run_baseline(candidate=False):
    import os, time, uuid
    import runpy
    original_run_path = runpy.run_path
    def relocated_run_path(path_name, *args, **kwargs):
        path = Path(path_name)
        if path.name == 'register-svd.py' and not path.exists():
            path_name = str(ROOT/'scripts/register-svd.py')
        return original_run_path(path_name, *args, **kwargs)
    runpy.run_path = relocated_run_path
    sys.path.insert(0, str(ROOT/('.local/tests/functional-source-handoff-20261204/pga/frozen-new' if candidate else '.local/tests/functional-source-handoff-20261204/pga/frozen-baseline')))
    import run_codex
    run_codex.ROOT = ROOT
    import retrieval_policy
    retrieval_policy.ROOT = ROOT
    import query_session
    import code_sources, manual_sources, manual_sections
    from isolated_reader import reader
    sys.path.insert(0, str(ROOT/('.local/tests/functional-source-handoff-20261204/pga/frozen-new' if candidate else '.local/tests/functional-source-handoff-20261204/pga/frozen-baseline')))
    from manual_prose_replay import check_disk, pg_base, pg_sql, connect_to, snapshot, replay
    from code_sources import register as register_code
    from manual_sources import register as register_manual
    from retrieval_feedback_pilot import run_reader
    out = DEST/os.environ.get('PGA_RUN_LABEL', 'new' if candidate else 'old')
    out.mkdir()
    import sys as _sys
    modules = ('run_codex','retrieval_policy','query_session','code_sources','manual_sources','manual_sections','manual_tables')
    save(out/'loaded-modules.json',{n:dict(file=str(Path(_sys.modules[n].__file__).resolve()),sha256=sha(Path(_sys.modules[n].__file__))) for n in modules if n in _sys.modules})
    check_disk(out)
    retrieval_policy.PolicyStore().initialize()
    record = json.loads((OUT/'freeze.json').read_text(encoding='utf8'))
    if any(sha(Path(p)) != h for p,h in record['sources'].items()): raise ValueError('source changed')
    if any(sha(OUT/p) != h for p,h in record['inputs'].items()): raise ValueError('frozen input changed')
    scratch = ROOT/'.local/r'/os.environ['ET_KERNEL_MANAGED_TRIAL']
    code, manual = scratch/'pga-code', scratch/'pga-manual'
    node = 'et6001.pga'
    pins = register_code(code, [dict(node=node,kind=k,name=p.name,path=str(p),sha256=sha(p)) for k,p in [('driver',DRIVER),('driver',HEADER),('test',TEST)]])
    mpins = register_manual(manual,[dict(node=node,name=PDF.name,path=str(PDF),sha256=sha(PDF),pages=[[5,8]],title='ET6001 PGA 固件库使用指南 V1.0')])
    save(out/'taxonomy.json',[dict(id='et6001',label='ET6001'),dict(id=node,label='PGA',parent='et6001')])
    db='pga_'+uuid.uuid4().hex[:12]
    pg_sql('CREATE DATABASE '+db)
    (out/'empty').mkdir(); (out/'consumer-empty').mkdir()
    rel=lambda p:p.relative_to(ROOT).as_posix()
    binary = DEST/('build-new' if candidate else 'build-old')/'release/kernel-cli'
    save(out/'binary.json',dict(path=str(binary),sha256=sha(binary)))
    kernel=[*pg_base(),'ET_KERNEL_PGA_BINARY='+rel(binary),'ET_KERNEL_CODE_DIR='+rel(code),'ET_KERNEL_TIMING=1','bash',rel(DEST/('postgres-new.sh' if candidate else 'postgres-old.sh')),'agent',rel(out/'taxonomy.json')]
    cfg=dict(project='ET6001 PGA 软件维护',peripherals={node:'PGA'},source='',workspace=str(out/'empty'),resources=list(map(str,SOURCES)),kernel=kernel,code_pins=pins,code_catalog=str(code),manual_pins=mpins,manual_catalog=str(manual))
    cfg['kernel']=connect_to(cfg,db,manual)
    b=dict(cfg,workspace=str(out/'consumer-empty'),resources=[])
    for key in ('code_catalog','manual_catalog'): b.pop(key,None)
    save(out/'A.json',cfg); save(out/'B.json',b)
    save(out/'before.json',snapshot(cfg,out))
    (out/'A.txt').write_bytes((OUT/'A.txt').read_bytes())
    save(out/'started.json',dict(utc=datetime.now(timezone.utc).isoformat(),db=db,adapter='candidate' if candidate else 'baseline-adapter'))
    source=OUT/'baseline-retry-1/A'
    if not (source/'result.json').is_file(): raise RuntimeError('Original A not finished')
    save(out/'A-replay.json',replay(out/'A.json',source,out/'A'))
    save(out/'after-A.json',snapshot(cfg,out))
    if os.environ.get('PGA_MAIN_CONTROL') == '1':
        from contextlib import closing
        text = TEST.read_text(encoding='utf8')
        lo, hi = code_sources.function_spans(text)['main']
        if (lo, hi) != (158, 164): raise RuntimeError(f'Unexpected main span: {lo}-{hi}')
        fact = '\n'.join(text.splitlines()[lo-1:hi])
        ref = f'code:sha256:{sha(TEST)}#{node}/test/main.c/main'
        recorded_refs = json.loads((out/'A-replay.json').read_text(encoding='utf8'))['references']
        if not any(r['path'] == str(TEST) and r.get('start',0) <= lo and r.get('end',0) >= hi for r in recorded_refs):
            raise RuntimeError('A did not read and cite the complete main span')
        with closing(run_codex.Kernel([*cfg['kernel'], 'control-main'],out)) as k:
            receipt = k.ask('contribute', source_ref=ref, fact=fact)
        after = snapshot(cfg,out)
        before = json.loads((out/'after-A.json').read_text(encoding='utf8'))
        oldrefs = {x['source_ref'] for x in before['proposals']}
        newrefs = {x['source_ref'] for x in after['proposals']}
        if newrefs-oldrefs != {ref} or oldrefs-newrefs: raise RuntimeError('Control changed more than main')
        save(out/'control-main.json',dict(source_ref=ref, fact=fact, lines=[lo,hi], receipt=receipt, automatic_intake=False, old_count=len(oldrefs), new_count=len(newrefs)))
        save(out/'after-control.json',after)
    if not candidate or os.environ.get('PGA_REPLAY_ONLY') == '1':
        save(out/'complete.json',dict(utc=datetime.now(timezone.utc).isoformat()))
        return
    for repeat,order in (((1,('example',)),(2,('example',))) if os.environ.get('PGA_MAIN_CONTROL') == '1' else ((1,('trim','example')),(2,('example','trim')))):
        for case in order:
            stamp=datetime.now(timezone.utc).isoformat()
            result=run_reader(out/'B.json',OUT/f'B-{case}.txt',out/f'B-{case}-{repeat}',{})
            save(out/f'B-{case}-{repeat}-summary.json',dict(started=stamp,finished=datetime.now(timezone.utc).isoformat(),**result))
    save(out/'complete.json',dict(utc=datetime.now(timezone.utc).isoformat()))

def grade():
    import secrets, random
    area=DEST/'blind-grade'
    area.mkdir()
    rubric=json.loads((OUT/'grading-only.json').read_text(encoding='utf8'))
    rows=[]; key={}
    for arm in ('candidate-retry-1','new'):
        for case in ('trim','example'):
            for repeat in (1,2):
                data=json.loads(((DEST if arm == 'new' else OUT)/arm/f'B-{case}-{repeat}-summary.json').read_text(encoding='utf8'))
                token=secrets.token_hex(8)
                key[token]=dict(arm=arm,case=case,repeat=repeat)
                rows.append(dict(id=token,question=(OUT/f'B-{case}.txt').read_text(encoding='utf8'),rubric=rubric[case],answer=data['answer'],cited_sources=data['sources']))
    random.SystemRandom().shuffle(rows)
    save(area/'key-sealed.json',key)
    save(area/'anonymous-input.json',rows)
    prompt=('你是独立工程评审员。逐份评审下列匿名答复，每个 rubric 事实给 0 或 1：答案必须正确、且答复所引用的 cited_sources 实际支持该事实，不能用常识补足来源缺口；明确列出每项理由。对于证据缺失边界，须实际说明不能声称板测通过。不同题的评分互不依赖。禁止推断或查询分组。只输出 JSON 对象，键为匿名 id，值为 {"items": {rubric_id: 0或1}, "reasons": {rubric_id: "理由"}, "unsupported_assertions": ["..."], "complete": true或false}；complete 仅全部应得项为 1 且无无据断言时为 true。\n'+json.dumps(rows,ensure_ascii=False))
    (area/'judge-prompt.txt').write_text(prompt,encoding='utf8')
    with (area/'judge.stdout').open('wb') as stdout, (area/'judge.stderr').open('wb') as stderr:
        result=subprocess.run(['codex','exec','--skip-git-repo-check','--ignore-user-config','--disable','shell_tool','--disable','memories','--disable','plugins','--disable','apps','-c','web_search="disabled"','-c','project_doc_max_bytes=0','--model','gpt-6.1-terra','-c','model_reasoning_effort="medium"','-s','read-only','-o',str(area/'scores.json'),'-'],input=prompt.encode('utf8'),cwd=ROOT,stdout=stdout,stderr=stderr)
    save(area/'judge-exit.json',dict(exit=result.returncode,utc=datetime.now(timezone.utc).isoformat()))
    if result.returncode: raise RuntimeError('independent judge failed')
    scores=json.loads((area/'scores.json').read_text(encoding='utf8'))
    if set(scores)!=set(key): raise ValueError('incomplete scores')
    save(area/'score-seal.json',dict(utc=datetime.now(timezone.utc).isoformat(),scores_sha256=sha(area/'scores.json'),anonymous_input_sha256=sha(area/'anonymous-input.json')))

def timings():
    rows=[]
    for arm in ('candidate-retry-1','new'):
        out=OUT/arm
        for case in ('trim','example'):
            for repeat in (1,2):
                name=f'B-{case}-{repeat}'
                summary=json.loads((out/(name+'-summary.json')).read_text(encoding='utf8'))
                resultdir=ROOT/summary['folder']
                metrics=json.loads((resultdir/'metrics.json').read_text(encoding='utf8'))
                errors=[]
                for suffix in ('.error.json','-retry.error.json'):
                    path=out/(name+suffix)
                    if path.exists(): errors.append(json.loads(path.read_text(encoding='utf8')))
                rows.append(dict(arm=arm,case=case,repeat=repeat,started=summary['started'],finished=summary['finished'],first_attempt=summary['first_attempt'],errors=errors,
                    metrics={k:metrics.get(k) for k in ('prefetch_ms','agent_wall_ms','retrieval_policy_ms','final_check_ms','preview_ms','total_ms','search_ms','db_ms','host_dispatches','model_turns','tool_calls')}))
    save(OUT/'timings-and-retries.json',dict(note='Only successful attempt metrics are available in metrics.json; wall interval includes retries. Original A is a single live run; A-replay has no live model.',author_phases=str((OUT/'baseline-retry-1/A/phases.jsonl').relative_to(ROOT)),rows=rows))

def resume_grade():
    area=DEST/'blind-grade'
    prompt=(area/'judge-prompt.txt').read_text(encoding='utf8')
    with (area/'judge-retry.stdout').open('wb') as stdout, (area/'judge-retry.stderr').open('wb') as stderr:
        result=subprocess.run(['codex','exec','--skip-git-repo-check','--ignore-user-config','--disable','shell_tool','--disable','memories','--disable','plugins','--disable','apps','-c','web_search="disabled"','-c','project_doc_max_bytes=0','--model','gpt-6.1-terra','-c','model_reasoning_effort="medium"','-s','read-only','-o',str(area/'scores.json'),'-'],input=prompt.encode('utf8'),cwd=ROOT,stdout=stdout,stderr=stderr)
    save(area/'judge-retry-exit.json',dict(exit=result.returncode,utc=datetime.now(timezone.utc).isoformat()))
    if result.returncode: raise RuntimeError('independent judge failed')
    scores=json.loads((area/'scores.json').read_text(encoding='utf8'))
    key=json.loads((area/'key-sealed.json').read_text(encoding='utf8'))
    if set(scores)!=set(key): raise ValueError('incomplete scores')
    save(area/'score-seal.json',dict(utc=datetime.now(timezone.utc).isoformat(),scores_sha256=sha(area/'scores.json'),anonymous_input_sha256=sha(area/'anonymous-input.json')))

if __name__ == '__main__':
    if sys.argv[1:] == ['freeze']: freeze()
    elif sys.argv[1:] == ['baseline']: run_baseline()
    elif sys.argv[1:] == ['candidate']: run_baseline(candidate=True)
    elif sys.argv[1:] == ['grade']: grade()
    elif sys.argv[1:] == ['timings']: timings()
    elif sys.argv[1:] == ['grade-resume']: resume_grade()
    else: raise SystemExit('expected freeze or baseline')
