from pathlib import Path
from datetime import datetime,timezone
import json, hashlib, subprocess, sys, os, re, time
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'.local/tests/functional-source-handoff-20261204/holdout'
SDK=Path('E:/SVN/Software/ET6001/06 Relase软件包/V1.0.0')
DRIVER=SDK/'Libraries/ET6x_Driver/Src/et6x_ptimer.c'
HEADER=SDK/'Libraries/ET6x_Driver/Inc/et6x_ptimer.h'
TEST=SDK/'Examples/PTIMER/PTIMER_IT_Time/Source/main.c'
SOURCES=[DRIVER,HEADER,TEST]
BASE=ROOT/'.local/tests/functional-source-handoff-20261204/pga/frozen-baseline'
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def now(): return datetime.now(timezone.utc).isoformat()
def freeze():
 if OUT.exists(): raise RuntimeError('already exists')
 prompts=[p for p in (ROOT/'.local/tests').rglob('*.txt') if p.name.lower() in ('a.txt','b.txt','user.txt','task.txt','prompt.txt') or p.name.lower().startswith(('b-','task-'))]
 reports=list((ROOT/'docs').rglob('*.md')); pattern=re.compile(r'\bPTIM(?:ER)?\b|\bPIT[0-3]\b',re.I)
 hits=[str(p.relative_to(ROOT)) for p in prompts+reports if pattern.search(p.read_text(encoding='utf8',errors='replace'))]
 if hits: raise RuntimeError('prior coverage: '+str(hits))
 OUT.mkdir(parents=True)
 save(OUT/'prior-coverage.json',dict(prompt_count=len(prompts),report_count=len(reports),pattern=pattern.pattern,hits=hits))
 qs={'example':'维护 ET6001 PTIMER 中断示例，请梳理 PIT2 的初始化、启动、中断处理到主循环的执行链，解释示例中的时间以及可确认的范围。给出可复查依据。', 'limits':'评审 ET6001 PTIMER 初始化的预分频和超 32 位周期输入：驱动实际检查了什么，有什么使用风险？请引用可复查的依据，并说明结论边界。'}
 for k,q in qs.items(): (OUT/f'B-{k}.txt').write_text(q+'\n',encoding='utf8')
 (OUT/'A.txt').write_text('请完成以下 ET6001 软件维护工作，结合所列资料给出可回查的出处。\n'+'\n'.join(qs.values())+'\n资料：\n'+'\n'.join('`'+str(p)+'`' for p in SOURCES)+'\n',encoding='utf8')
 rubric={'example':[{'id':'setup','expected':'PTIM_StructInit，prescaler=0、period=0x100000000、one-shot、immediate，PTIM_Init(PIT2)，开中断及 NVIC，PTIM_Enable','source':'main.c:PTIMER_peripheral_init'}, {'id':'irq','expected':'PIT64_0_IRQHandler 检查 PIT2 状态，清中断、关闭中断和计数，设置 PIT3_IT_Flag；main 检查标志打印后清零','source':'main.c:main,PIT64_0_IRQHandler'}, {'id':'time','expected':'注释假定 100 MHz，计算 42.94967296 秒；这是注释和计算而非实测','source':'main.c:PTIMER_peripheral_init,main'}, {'id':'boundary','expected':'源码没有板测或实际测量，不能宣称中断按时发生；变量名 PIT3_IT_Flag 并不代表操作 PIT3','source':'main.c'}], 'limits':[{'id':'prescaler','expected':'MAX_PRESCALER_VALUE 为 65534，IS_PRESCALER_VALUE 用 <= 比较，PTIM_Init 以 assert_param 检查','source':'et6x_ptimer.c:40-46,PTIM_Init'}, {'id':'width','expected':'period 大于 0xFFFFFFFF 时断言 IS_PTIM_32_PERIPH；该宏匹配 PIT0 或 PIT1，64 位宏则匹配 PIT2 或 PIT3，示例使用 PIT2 大周期，与断言存在冲突','source':'et6x_ptimer.c:42-43,PTIM_Init; main.c:PTIMER_peripheral_init'}, {'id':'boundary','expected':'这是源码中的断言条件，不证明硬件实际能力或断言关闭时运行结果；应核查断言构建配置，不能宣称板测通过','source':'et6x_ptimer.c:PTIM_Init'}, {'id':'scope','expected':'周期写入分成低 32 位和右移 32 位高字，禁止把无关函数或常量当作该检查的依据','source':'et6x_ptimer.c:PTIM_Init'}]}
 save(OUT/'grading-only.json',rubric)
 save(OUT/'freeze.json',dict(utc=now(),ip='PTIMER',model='gpt-6.1-terra',effort='medium',sources={str(p):sha(p) for p in SOURCES},inputs={p.name:sha(p) for p in OUT.iterdir() if p.is_file()},scope='同一 ET6001 SDK V1.0.0 发行包的驱动、头文件、示例；仅静态源码，无板测记录。'))
def run(arm):
 import runpy
 original_run_path=runpy.run_path
 def relocated(path_name,*args,**kwargs):
  if str(path_name).endswith('functional-source-handoff-20261204\\scripts\\register-svd.py'):
   path_name=str(ROOT/'scripts/register-svd.py')
  return original_run_path(path_name,*args,**kwargs)
 runpy.run_path=relocated
 adapter=BASE if arm in ('baseline','baseline-replay') else (OUT/'reference-adapter' if arm=='diagnostic-reference' else (OUT/'final-adapter' if arm=='final-natural-replay' else ROOT/'.local/tests/functional-source-handoff-20261204/pga/frozen-new'))
 sys.path.insert(0,str(adapter))
 import run_codex, retrieval_policy, code_sources, query_session
 run_codex.ROOT=ROOT; retrieval_policy.ROOT=ROOT
 from isolated_reader import reader
 from manual_prose_replay import check_disk,pg_base,pg_sql,connect_to,snapshot,replay
 from retrieval_feedback_pilot import run_reader
 area=OUT/arm; area.mkdir()
 modules=['run_codex','retrieval_policy','query_session','code_sources','project_plugin','project_files']
 save(area/'loaded-modules.json',{n:dict(path=str(Path(sys.modules[n].__file__).resolve()),sha256=sha(Path(sys.modules[n].__file__))) for n in modules if n in sys.modules})
 check_disk(area); retrieval_policy.PolicyStore().initialize()
 frozen=json.loads((OUT/'freeze.json').read_text(encoding='utf8'))
 if any(sha(Path(p))!=h for p,h in frozen['sources'].items()) or any(sha(OUT/p)!=h for p,h in frozen['inputs'].items()): raise RuntimeError('input drift')
 scratch=ROOT/'.local/r'/os.environ['ET_KERNEL_MANAGED_TRIAL']; code=scratch/'ptimer-code'; node='et6001.ptimer'
 pins=code_sources.register(code,[dict(node=node,kind=k,name=p.name,path=str(p),sha256=sha(p)) for k,p in [('driver',DRIVER),('driver',HEADER),('test',TEST)]])
 save(area/'taxonomy.json',[dict(id='et6001',label='ET6001'),dict(id=node,label='PTIMER',parent='et6001')])
 import uuid
 db='ptimer_'+uuid.uuid4().hex[:12]; pg_sql('CREATE DATABASE '+db)
 (area/'empty').mkdir();(area/'consumer-empty').mkdir()
 rel=lambda p:p.relative_to(ROOT).as_posix()
 binary=ROOT/'.local/tests/functional-source-handoff-20261204/pga/build-old/release/kernel-cli' if arm in ('baseline','baseline-replay') else ROOT/'.local/tests/functional-source-handoff-20261204/pga/build-new/release/kernel-cli'
 if not binary.is_file(): raise RuntimeError('frozen binary missing '+str(binary))
 save(area/'binary.json',dict(path=str(binary),sha256=sha(binary)))
 kernel=[*pg_base(),'ET_KERNEL_DATABASE='+db,'ET_KERNEL_CODE_DIR='+rel(code),'ET_KERNEL_TIMING=1','bash','scripts/postgres-local.sh','run',rel(binary),rel(area/'taxonomy.json'),'--postgres']
 cfg=dict(project='ET6001 PTIMER 软件维护',peripherals={node:'PTIMER'},source='',workspace=str(area/'empty'),resources=list(map(str,SOURCES)),kernel=kernel,code_pins=pins,code_catalog=str(code))
 b=dict(cfg,workspace=str(area/'consumer-empty'),resources=[]);b.pop('code_catalog')
 save(area/'A.json',cfg);save(area/'B.json',b);save(area/'before.json',snapshot(cfg,area))
 (area/'A.txt').write_bytes((OUT/'A.txt').read_bytes()); save(area/'started.json',dict(utc=now(),db=db))
 if arm in ('baseline','diagnostic-natural'):
  status=reader(area,'A',area/'A'); save(area/'author-exit.json',dict(status=status,utc=now()))
  if status: raise RuntimeError('A failed')
 else: save(area/'A-replay.json',replay(area/'A.json',OUT/('diagnostic-natural/A' if arm=='final-natural-replay' else 'baseline/A'),area/'A'))
 save(area/'after-A.json',snapshot(cfg,area))
 for repeat,order in (((1,('example','limits')), ) if arm=='final-natural-replay' else ((1,('example','limits')),(2,('limits','example')))):
  for case in order:
   start=now(); tick=time.perf_counter(); folder=area/f'B-{case}-{repeat}'
   try: result=run_reader(area/'B.json',OUT/f'B-{case}.txt',folder,{})
   except Exception as err:
    raw=folder/'result.json'
    result=dict(invalid=True,error=repr(err),answer=json.loads(raw.read_text(encoding='utf8')).get('answer','') if raw.exists() else '',sources=[],folder=str(folder.relative_to(ROOT)),first_attempt=True)
   save(area/f'B-{case}-{repeat}-summary.json',dict(started=start,finished=now(),wall_s=time.perf_counter()-tick,**result))
 save(area/'after-B.json',snapshot(cfg,area)); save(area/'complete.json',dict(utc=now()))
if __name__=='__main__':
 {'freeze':freeze,'baseline':lambda:run('baseline'),'baseline-replay':lambda:run('baseline-replay'),'candidate':lambda:run('candidate'),'diagnostic-natural':lambda:run('diagnostic-natural'),'diagnostic-reference':lambda:run('diagnostic-reference'),'final-natural-replay':lambda:run('final-natural-replay')}[sys.argv[1]]()

