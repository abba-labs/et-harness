"""Freeze anonymous observations and a separate expert key from archived receipts."""
import copy
import hashlib
import json
import pathlib
import re
import sys
from urllib.parse import quote

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE = ROOT / '.local/tests/retrieval-feedback-20261204'
OUT = ROOT / '.local/tests/feedback-location-20261204/attribution'

def load(p):
    return json.loads(p.read_text(encoding='utf-8'))

def lines(p):
    return [json.loads(s) for s in p.read_text(encoding='utf-8').splitlines() if s]

def clean(s):
    s = re.sub(r'et6001', 'device', str(s), flags=re.I)
    return re.sub(r'rtc', 'unit', s, flags=re.I)

def ref(s):
    # Opaque stable identity; source names and digests cannot disclose the case.
    return 'r-' + hashlib.sha256(s.encode()).hexdigest()[:16]

def stage(refs=(), texts=(), available=True):
    return {'available': available, 'refs': [ref(x) for x in refs],
            'texts': [clean(x) for x in texts]}

def main():
    author = BASE/'holdout/author/A'
    a = load(author/'submission.json')
    kernel = lines(author/'kernel.jsonl')
    contrib = [x['request'] for x in kernel if x['request'].get('op') == 'contribute']
    inventory = load(BASE/'holdout/author/after-A.json')['proposals']
    invrefs = [p['source_ref'] for p in inventory]
    # Raw source path mentions in A's answer are preserved as anonymized text;
    # inventory uses stable source identities rather than unverified path equivalence.
    citation_paths = re.findall(r'\]\(<([^>]+)>\)', a['answer'])
    common = {'a_citations': stage(citation_paths, [a['answer']]),
              'a_submitted': stage([x['source_ref'] for x in contrib],
                                   [x.get('fact','') for x in contrib]),
              'inventory': stage(invrefs, [p['proposal'].get('claim','') for p in inventory])}
    cases=[]; gold=[]
    def add(folder, role, symbol, probes, causes, note, n):
        d = BASE/folder
        context = load(d/'context.json')
        records = list(context['records'].values())
        searches = lines(d/'search.jsonl') if (d/'search.jsonl').exists() else None
        later = [v for event in (searches or [])[1:] for v in event['records'].values()]
        draft = load(d/'submission.json') if (d/'submission.json').exists() else None
        final = load(d/'result.json') if (d/'result.json').exists() else None
        obs = copy.deepcopy(common)
        obs['b_first'] = stage([v['ref'] for v in records], [v.get('text','') for v in records])
        obs['b_later'] = stage([v['ref'] for v in later], [v.get('text','') for v in later], searches is not None)
        obs['b_draft'] = stage(texts=[draft['answer']] if draft else [], available=draft is not None)
        obs['b_final'] = stage(texts=[final['answer']] if final else [], available=final is not None)
        matches = [r for r in invrefs if symbol and symbol in r]
        cid = 'q%02d'%n
        cases.append({'id':cid, 'reference':{'source':ref(matches[0]) if matches else None,
            'role':role, 'locator':clean(symbol) if symbol else None,
            'trusted_literals':[], 'probes':[clean(x) for x in probes]}, 'observations':obs})
        gold.append({'id':cid,'causes':causes,'rationale':note,
                     'evidence':[str((d/p).relative_to(ROOT)).replace('\\','/') for p in
                                 ('context.json','search.jsonl','submission.json','result.json')]})
    add('controls/narrow-old','test','RTC_IRQHandler',['处理程序先置标志，再执行可选回调，最后清中断'],['retrieval'],
        '首批仅驱动，未见后续取回测试函数；草稿不能回答顺序。',1)
    add('controls/narrow-new','test','RTC_IRQHandler',['处理程序先置标志，再执行可选回调，最后清中断'],['answer'],
        '后续取得测试函数且草稿说明顺序，但最终仅输出源码；不能把源码中出现符号当成读者解释了语义。',2)
    add('controls/default-old','test','RTC_IRQHandler',['处理程序先置标志，再执行可选回调，最后清中断'],['answer'],
        '首批包含测试函数且草稿说明顺序，最终仅输出源码。',3)
    add('controls/missing-old','board_record',None,['现有资料不能确认真实板测通过'],['source_absence'],
        '资料范围内没有板测回执，回答保持不可确认；不是归因错误。',4)
    add('evaluation/r1-direct-old','driver','RTC_SetAlarm',['早于当前计数返回 DRV_INVALID，且失败路径不恢复先前使能'],['answer'],
        '驱动代码在首批，草稿说明失败语义，最终仅交付源码。',5)
    # Controlled alterations: derived, never presented as historic observed receipts.
    def control(base, n, mutate, causes, note):
        c=copy.deepcopy(cases[base-1]); c['id']='q%02d'%n; mutate(c)
        cases.append(c); gold.append({'id':c['id'],'causes':causes,'rationale':note,
            'evidence':['synthetic control derived from q%02d'%base]})
    def withdraw(c):
        target=c['reference']['source']
        for key in ('a_submitted','inventory','b_first','b_later'):
            st=c['observations'][key]
            pairs=[(r,t) for r,t in zip(st['refs'],st['texts']) if r != target]
            st['refs']=[p[0] for p in pairs]; st['texts']=[p[1] for p in pairs]
        for key in ('b_draft','b_final'): c['observations'][key]=stage(texts=['现有材料无法确定处理顺序。'])
    control(3,6,withdraw,['authoring'],'构造对照：从提交及库存撤去目标资料，读者无法确认。')
    def missing(c): c['observations']['b_first']=stage(available=False)
    control(1,7,missing,['undetermined'],'构造对照：首批记录不可得，不能由空值断言未交付。')
    def rewrite(c):
        c['observations']['b_final']=stage(texts=['先设置软件标志，若回调存在则执行，最后清除中断。'])
    control(3,8,rewrite,[],'构造对照：保留完整语义的改写。')
    def reverse(c):
        c['observations']['b_draft']=stage(texts=['先清除中断，然后设置软件标志。'])
        c['observations']['b_final']=stage(texts=['先清除中断，然后设置软件标志。'])
    control(3,9,reverse,['answer'],'构造对照：已收到源码，回答顺序反向。')
    OUT.mkdir(parents=True,exist_ok=True)
    for name,data in [('input.json',{'version':1,'cases':cases}),('gold.json',{'version':1,'cases':gold})]:
        (OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def supplemental():
    base = load(OUT/'input.json')['cases'][4]
    author = load(BASE/'holdout/author/A/submission.json')
    paths = re.findall(r'\]\(<([^>]+)>\)', author['answer'])
    manual_path = next(p for p in paths if '#page=11' in p)
    driver_path = next(p for p in paths if 'et6x_rtc.c:428' in p)
    reg = load(BASE/'holdout/author/registration.json')
    manual_key, manual_digest = next(iter(reg['manual_pins'].items()))
    candidate = 'manual:sha256:' + manual_digest + '#' + manual_key + '/p11-L10-L16'
    inventory = load(BASE/'holdout/author/after-A.json')['proposals']
    driver = next(p['source_ref'] for p in inventory if p['source_ref'].endswith('/RTC_SetAlarm'))
    aliases = [
        {'physical_ref':ref(manual_path),'canonical_ref':ref(candidate),
         'source_sha256':manual_digest,'physical_page':11,'line_start':10,'line_end':16,
         'verification':'同版本同页，作者链接仅指向整页；行 10–16 为作者的显示文字。此规范引用是候选，未发现写入回执。'},
        {'physical_ref':ref(driver_path),'canonical_ref':ref(driver),
         'source_sha256':reg['code_pins'][next(k for k in reg['code_pins'] if '/driver/' in k)],
         'physical_line':428,'span_start':428,'span_end':464,
         'verification':'同版本且引用行落在已写入的函数范围内。'}]
    m=copy.deepcopy(base); m['id']='s01'; m['group']='g01'
    m['reference']={'source':ref(candidate),'role':'manual','locator':'p11-L10-L16',
                    'trusted_literals':['DRV_ERROR'],
                    'probes':['指南称早于当前时间的闹钟返回 DRV_ERROR；须与驱动实现分开']}
    m['equivalent_anchors']=aliases
    d=copy.deepcopy(base); d['id']='s02'; d['group']='g01'; d['equivalent_anchors']=aliases
    gold={'version':1,'cases':[
        {'id':'s01','causes':['authoring'],
         'rationale':'作者引用指南但没有提交该手册材料，库存与首批均未见；此范围内最终未解释指南返回值。',
         'evidence':['.local/tests/retrieval-feedback-20261204/holdout/author/A/submission.json',
                     '.local/tests/retrieval-feedback-20261204/holdout/author/A/kernel.jsonl',
                     '.local/tests/retrieval-feedback-20261204/holdout/author/after-A.json',
                     '.local/tests/retrieval-feedback-20261204/evaluation/r1-direct-old/result.json']},
        {'id':'s02','causes':['answer'],
         'rationale':'驱动函数入库且首批交付，草稿解释了失败路径，最终只返回代码而未解释。',
         'evidence':['.local/tests/retrieval-feedback-20261204/evaluation/r1-direct-old/context.json',
                     '.local/tests/retrieval-feedback-20261204/evaluation/r1-direct-old/submission.json',
                     '.local/tests/retrieval-feedback-20261204/evaluation/r1-direct-old/result.json']} ]}
    dest=OUT/'supplemental'; dest.mkdir(exist_ok=True)
    for name,data in [('input.json',{'version':1,'cases':[m,d]}),('gold.json',gold)]:
        (dest/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def pga():
    from hashlib import sha256
    hold = ROOT/'.local/tests/feedback-location-20261204/holdout'
    # Fixed pseudonyms with no arm or IP hints in the classifier input.
    specs=[('baseline-retry-3','B-trim-1','u13','manual'),
           ('baseline-retry-3','B-trim-2','u27','manual'),
           ('baseline-retry-3','B-example-1','u31','example'),
           ('baseline-retry-3','B-example-2','u48','example'),
           ('candidate-retry-1','B-trim-1','u52','manual'),
           ('candidate-retry-1','B-trim-2','u66','manual'),
           ('candidate-retry-1','B-example-1','u74','example'),
           ('candidate-retry-1','B-example-2','u89','example')]
    a=load(hold/'baseline-retry-1/A/submission.json')
    manual=next(x['source_ref'] for x in load(hold/'candidate-retry-1/after-A.json')['proposals'] if x['source_ref'].startswith('manual:'))
    def anon(s): return re.sub(r'pga','unit',clean(s),flags=re.I)
    def st(refs=(),texts=(),available=True):
        return {'available':available,'refs':[ref(x) for x in refs], 'texts':[anon(x) for x in texts]}
    cases=[];gold=[]
    for arm,name,cid,kind in specs:
        root=hold/arm; d=root/name
        inv=load(root/'after-A.json')['proposals']
        contrib=[e['request'] for e in lines(root/'A/kernel.jsonl') if e['request'].get('op')=='contribute']
        first=list(load(d/'context.json')['records'].values())
        searched=lines(d/'search.jsonl'); later=[v for event in searched[1:] for v in event['records'].values()]
        draft=load(d/'submission.json'); final=load(d/'result.json')
        obs={'a_citations':st(a.get('evidence',[]),[a['answer']]),
             'a_submitted':st([x['source_ref'] for x in contrib],[x.get('fact','') for x in contrib]),
             'inventory':st([x['source_ref'] for x in inv],[x['proposal'].get('quote','') for x in inv]),
             'b_first':st([x['ref'] for x in first],[x.get('text','') for x in first]),
             'b_later':st([x['ref'] for x in later],[x.get('text','') for x in later]),
             'b_draft':st(texts=[draft['answer']]),'b_final':st(texts=[final['answer']])}
        if kind=='manual':
            reference={'source':ref(manual),'role':'manual','locator':'physical page 6 lines 23–27',
                       'trusted_literals':['trimOSP','trimOSN','6 bit','bit5'],
                       'probes':['trimOSP 为 P 管、trimOSN 为 N 管，两者均 6 位且 bit5 为符号位']}
            causes=['authoring'] if arm.startswith('baseline') else []
            why='作者引用手册；本次重放提交与库存未含手册。' if causes else '手册入库并在首批提供，最终答案表达了定义。'
        else:
            reference={'source':None,'role':'example','locator':'示例比较器初始化函数',
                       'trusted_literals':['2482'],
                       'probes':['示例比较器正端选该模块，负端选内部 DAC；代码值 2482 的 2V 是注释而非实测']}
            causes=['authoring']; why='作者引用示例，但本次重放提交和库存未包含该示例；读者未断言配置。'
        cases.append({'id':cid,'reference':reference,'observations':obs})
        gold.append({'id':cid,'causes':causes,'rationale':why,'evidence':[str((d/x).relative_to(ROOT)).replace('\\','/') for x in ('context.json','search.jsonl','submission.json','result.json')]})
    out=OUT/'holdout'; out.mkdir(exist_ok=True)
    for name,data in [('input.json',{'version':1,'cases':cases}),('gold.json',{'version':1,'cases':gold})]:
        (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

def pga_physical():
    hold=ROOT/'.local/tests/feedback-location-20261204/holdout'
    original=load(OUT/'holdout/input.json'); gold=load(OUT/'holdout/gold.json')
    a=load(hold/'baseline-retry-1/A/submission.json')
    specs=[('baseline-retry-3','B-trim-1'),('baseline-retry-3','B-trim-2'),
           ('baseline-retry-3','B-example-1'),('baseline-retry-3','B-example-2'),
           ('candidate-retry-1','B-trim-1'),('candidate-retry-1','B-trim-2'),
           ('candidate-retry-1','B-example-1'),('candidate-retry-1','B-example-2')]
    def physical(sha,start,end,page=None):
        return {'sha256':sha,'page':page,'start':int(start),'end':int(end)}
    def cited(s):
        path,_,loc=s.partition('#'); p=pathlib.Path(path)
        if not p.is_file(): return []
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        m=re.fullmatch(r'(?:page=(\d+):)?L(\d+)-L(\d+)',loc)
        return [physical(digest,m[2],m[3],int(m[1]) if m[1] else None)] if m else []
    def dbrefs(record):
        source=record.get('source_ref',record.get('ref',''))
        m=re.match(r'(?:manual|code):sha256:([0-9a-f]{64})#',source)
        if not m: return []
        digest=m[1]
        if source.startswith('manual:'):
            return [physical(digest,lo,hi,int(page)) for page,lo,hi in
                    re.findall(r'p(\d+)-L(\d+)-L(\d+)',source)]
        code=record.get('code_span',record.get('verification',{}))
        if code.get('start') is not None and code.get('end') is not None:
            return [physical(digest,code['start'],code['end'])]
        return [physical(digest,lo,hi,int(page)) for page,lo,hi in
                re.findall(r'p(\d+)-L(\d+)-L(\d+)',source)]
    for case,(arm,name) in zip(original['cases'],specs):
        root=hold/arm; d=root/name
        inv=load(root/'after-A.json')['proposals']
        con=[x['request'] for x in lines(root/'A/kernel.jsonl') if x['request'].get('op')=='contribute']
        first=load(d/'context.json')['records']; searches=lines(d/'search.jsonl')
        later={k:v for e in searches[1:] for k,v in e['records'].items()}
        allrecs=dict(first); allrecs.update(later)
        observations=case['observations']
        observations['a_citations']['physical_refs']=[v for s in a['evidence'] for v in cited(s)]
        observations['a_citations']['physical_refs_complete']=all(bool(cited(s)) for s in a['evidence'])
        # Contribution request supplies canonical source_ref; code bounds must come
        # from the matched persisted record, not a guessed symbol range.
        byref={x['source_ref']:x for x in inv}
        observations['a_submitted']['physical_refs']=[v for x in con if x['source_ref'] in byref for v in dbrefs(byref[x['source_ref']])]
        observations['a_submitted']['physical_refs_complete']=all(x['source_ref'] in byref and bool(dbrefs(byref[x['source_ref']])) for x in con)
        observations['inventory']['physical_refs']=[v for x in inv for v in dbrefs(x)]
        observations['inventory']['physical_refs_complete']=all(bool(dbrefs(x)) for x in inv)
        observations['b_first']['physical_refs']=[v for x in first.values() for v in dbrefs(x)]
        observations['b_first']['physical_refs_complete']=all(bool(dbrefs(x)) for x in first.values())
        observations['b_later']['physical_refs']=[v for x in later.values() for v in dbrefs(x)]
        observations['b_later']['physical_refs_complete']=all(bool(dbrefs(x)) for x in later.values())
        for key,file in [('b_draft','submission.json'),('b_final','result.json')]:
            obj=load(d/file); keys=obj.get('evidence',[])
            observations[key]['physical_refs']=[v for k in keys if k in allrecs for v in dbrefs(allrecs[k])]
            observations[key]['physical_refs_complete']=all(k in allrecs and dbrefs(allrecs[k]) for k in keys)
        if case['reference']['role']=='manual':
            case['reference']['physical_ref']=physical('b3f23c1bcf03f7b2eb3d2331431fb97742709f57cb83a925a9bb16e3dc4895c3',23,27,6)
        else:
            case['reference']['physical_ref']=physical('836362c92b1cf243232a7d0412f07961df3ab456bf75594e107472b5313ac04a',120,137)
    out=OUT/'holdout-physical-v2';out.mkdir(exist_ok=True)
    for name,data in [('input.json',original),('gold.json',gold)]:
        (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')

def rtc_inventory_scopes():
    original = load(OUT/'input.json')
    inventory = load(BASE/'holdout/author/after-A.json')['proposals']
    scopes = {ref(p['source_ref']):p.get('verification_scope') for p in inventory}
    for case in original['cases']:
        stock = case['observations']['inventory']
        stock['verification_scopes'] = {r:scopes[r] for r in stock['refs'] if r in scopes}
    out = OUT/'rtc-scoped'
    out.mkdir(exist_ok=False)
    (out/'input.json').write_text(json.dumps(original,ensure_ascii=False,indent=2),encoding='utf8')
    (out/'gold.json').write_bytes((OUT/'gold.json').read_bytes())


if __name__ == '__main__':
    if sys.argv[1:] == ['--supplemental']: supplemental()
    elif sys.argv[1:] == ['--pga']: pga()
    elif sys.argv[1:] == ['--pga-physical']: pga_physical()
    elif sys.argv[1:] == ['--rtc-inventory-scopes']: rtc_inventory_scopes()
    else: main()
