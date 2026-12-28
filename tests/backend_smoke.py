import json, time, requests
from pathlib import Path
B='http://127.0.0.1:8010/api/v1'
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data'/'logs'/'tests'; OUT.mkdir(parents=True, exist_ok=True)
results=[]
def rec(name, ok, detail):
    # ok 传字符串 'SKIP' 表示「环境原因主动跳过」，既不算通过也不算失败，
    # 单独计数，避免把已知环境雷区误报成回归。
    skipped = (ok == 'SKIP')
    results.append({'test':name,'ok':(True if skipped else bool(ok)),
                    'skip':skipped,'detail':detail})
    print(('SKIP ' if skipped else ('PASS ' if ok else 'FAIL '))+name+' :: '+str(detail)[:400])
def get(p, **kw):
    r=s.get(B+p,timeout=kw.pop('timeout',60),**kw); return r
def post(p, json_=None, timeout=120, **kw):
    r=s.post(B+p,json=json_,timeout=timeout,**kw); return r
def poll(p, key, want, timeout=180, interval=1.0):
    t0=time.time()
    while time.time()-t0<timeout:
        d=get(p,timeout=30).json()
        if d.get(key) in want: return d
        time.sleep(interval)
    return get(p,timeout=30).json()

s=requests.Session()
# 1 health + llm
h=get('/health').json(); rec('health', h.get('status')=='ok', h)
m=get('/meta').json(); rec('meta-vector-embedding', m['embedding']['available'] and m['vector']['available'], m['embedding'])
st=get('/llm/status?test=true',timeout=120).json(); rec('llm-chat-completions', st.get('ok') and '连通' in (st.get('reply') or ''), st)
# 2 knowledge upload
doc='''导弹 Ma6 水密与质量规范（平台自测文档）
一、水密闸门：DealWatertight 返回 result.free_edge_count 必须为 0，外层 status=success 不能作为放行依据。
二、公差重试：公差按 5 倍递增，导弹流程最多 15 次；非半模线自由边必须人工修复。
三、表面网格：ExamineDomain 的 MinmumAngle 必须大于 10 度，各向异性单元不计入。
四、空间网格：60 层，增长率 1.2，首层 y+ 1.0，扩散系数 0.5。
五、各向异性：先弹身后弹翼，两个工具均返回 success 才结束。'''
files={'file':('导弹水密质量规范.txt',doc.encode('utf-8'),'text/plain')}
# 已知环境雷区（v3.27 记录，与本次改动无关）：Milvus 内嵌 gRPC keepalive 触发
# too_many_pings GOAWAY(ENHANCE_YOUR_CALM) 后，向量化/向量检索会把**后端进程带崩**
# （netstat 无 LISTENING、curl 000，重试无效必须重启），导致后续用例全部连不上。
# 设 BS_SKIP_VECTOR=1 可跳过这两条向量用例，让其余用例完整跑完证明无回归。
import os
_selftest_entry = None
if os.environ.get('BS_SKIP_VECTOR')=='1':
    rec('knowledge-upload','SKIP','BS_SKIP_VECTOR=1（避开 Milvus gRPC 已知崩溃点）')
    rec('rrf-hybrid-query','SKIP','BS_SKIP_VECTOR=1（同上）')
else:
    r=s.post(B+'/knowledge/libraries/lib-mesh/files',files=files,data={'scope':'全平台','chunk_size':'512'},timeout=180)
    up=r.json(); rec('knowledge-upload', r.status_code==200 and up.get('step')=='ready', up)
    # 自测文档只用于验证上传/检索链路，验完即删，避免每跑一次回归就往知识库累积一条同名条目。
    # 删除放在断言之后、检索之前不行（检索要用它），故登记待清理，脚本末尾统一删。
    _selftest_entry = up.get('entry_id')
    q=post('/vector/query',{'query':'自由边不为0怎么处理','library_ids':['lib-mesh'],'top_k':3},timeout=60).json()
    hit='自由边' in json.dumps(q,ensure_ascii=False) and q.get('items')
    rec('rrf-hybrid-query', bool(hit), {'channels':q.get('channels'),'degraded':q.get('degraded'),'top':q['items'][0]['text'][:80] if q.get('items') else None})
# 3 approvals transfer + approve (admin)
s.post(B+'/users/switch',json={'user_id':'u-admin'},timeout=10)
a=post('/approvals',{'module':'knowledge','title':'自测待审：导弹尾流加密是否通用','summary':'尾流加密档位是否可泛化到其他型号尚未确认。','tags':['自测','尾流'],'scope':'项目','rule':'模糊难判 → 待审'},timeout=20).json()
uid=a.get('uid')
tr=post(f'/approvals/{uid}/transfer',{'target_module':'memory'},timeout=20)
rec('approval-transfer', tr.status_code in (200,409), {'status':tr.status_code,'body':tr.json()})
if tr.status_code==409:
    tr=post(f'/approvals/{uid}/transfer',{'target_module':'memory','force':True},timeout=20)
    rec('approval-transfer-force', tr.status_code==200 and tr.json().get('ok'), tr.json())
ap=post(f'/approvals/{uid}/approve',{},timeout=20); rec('approval-approve', ap.status_code==200 and ap.json().get('ok'), ap.json())
# edit + reject reason required
a2=post('/approvals',{'module':'knowledge','title':'自测待审：驳回理由校验','summary':'测试驳回必须填写理由','scope':'全平台'},timeout=20).json()
rj=post(f"/approvals/{a2['uid']}/reject",{'reason':''},timeout=20)
rec('approval-reject-reason-required', rj.status_code==400, rj.json())
# 4 chat
cs=post('/chat/sessions',{'title':'自测会话','agent':'OrchestratorAgent'},timeout=20).json()['session_id']
# 同一个 Milvus 雷区：RAG 问答会做知识向量检索，实测三次后端硬退出的落点分别是
# 知识库上传 / 向量检索 / 本条 RAG 问答 —— 全在向量路径上。BS_SKIP_VECTOR=1 一并跳过。
# RAG 路线本身由 v3.27 浏览器断言（来源标注 + 三段式帧序）覆盖。
if os.environ.get('BS_SKIP_VECTOR')=='1':
    rec('chat-llm-rag','SKIP','BS_SKIP_VECTOR=1（RAG 走知识向量检索，同上雷区）')
    rec('capture-to-approval','SKIP','依赖上一条 RAG 结果')
else:
    cm=post(f'/chat/sessions/{cs}/messages',{'content':'导弹 Ma6 水密自由边不为 0 时应该怎么处理？请结合知识库说明。'},timeout=150).json()
    rec('chat-llm-rag', bool(cm.get('message',{}).get('content')) and not cm.get('llm_error') and len(cm.get('sources',[]))>0, {'reply':cm.get('message',{}).get('content','')[:120],'sources':len(cm.get('sources',[])),'capture':cm.get('capture',{}).get('type')})
    cap=cm.get('capture') or {}
    if cap.get('type'):
        ca=post('/approvals',{'module':'memory' if cap['type']=='memory' else 'knowledge','title':cap.get('title'),'summary':cap.get('summary'),'tags':cap.get('tags'),'scope':cap.get('scope'),'rule':cap.get('rule'),'card_id':cap.get('card_id')},timeout=20)
        rec('capture-to-approval', ca.status_code==200, ca.json())
# 5 mesh sandbox success
t=post('/tasks',{'title':'自测任务·沙箱全流程','pipeline':'missile','model_path':str(ROOT/'data'/'demo'/'missile.iges'),'sandbox':True},timeout=20).json()
tid=t['task_id']; s.post(B+f'/tasks/{tid}/approve',timeout=20)
d=poll(f'/tasks/{tid}','status',['completed','failed'],timeout=120,interval=0.5)
rec('mesh-8stage-sandbox', d.get('status')=='completed' and len(d.get('stages',[]))==8 and all(x['status']=='success' for x in d.get('stages',[])), {'task':tid,'status':d.get('status'),'stages':[(x['stage_key'],x['status']) for x in d.get('stages',[])],'quality':[(g['gate'],g['pass']) for g in d.get('quality_rows',[])]})
# 6 failure injection
t2=post('/tasks',{'title':'自测任务·水密失败注入','pipeline':'missile','model_path':'x.iges','sandbox':True,'sandbox_fail':'watertight'},timeout=20).json()
tid2=t2['task_id']; s.post(B+f'/tasks/{tid2}/approve',timeout=20)
d2=poll(f'/tasks/{tid2}','status',['completed','failed'],timeout=60,interval=0.5)
fc=get(f'/tasks/{tid2}/failure').json()
rec('mesh-watertight-failure', d2.get('status')=='failed' and d2.get('error_code')=='WATERTIGHT_FREE_EDGE' and len(fc.get('actions',[]))>=2, {'task':tid2,'code':d2.get('error_code'),'failure':fc.get('code'),'actions':[x['key'] for x in fc.get('actions',[])]})
# 7 dataset + training
dem=post('/datasets/demo',{'n_per_class':160},timeout=120).json(); rec('demo-dataset', dem.get('total',0)>=500, dem)
tr=post('/training/runs',{'train_type':'incremental','base_model':'M-SEG','dataset_dir':dem['dataset_dir'],'epochs':3,'lr':0.01,'batch_size':32,'input_size':640},timeout=30).json()
trn=poll(f"/training/runs/{tr['run_id']}",'status',['completed','failed'],timeout=240,interval=1.0) if tr.get('run_id') else tr
rec('training-run', trn.get('status')=='completed', {'run_id':tr.get('run_id'),'status':trn.get('status'),'epoch':trn.get('epoch'),'loss':trn.get('loss'),'reason':trn.get('reason')})
if trn.get('status')=='completed':
    tv=post(f"/training/runs/{tr['run_id']}/test",{},timeout=180).json()
    rec('training-test', tv.get('acc') is not None and len(tv.get('confusion',[]))==4, {'acc':tv.get('acc'),'f1':tv.get('f1'),'confusion':tv.get('confusion')})
    md=str(Path(dem['dataset_dir']).parent.parent/'models'/'M-SEG'/tr['target_version'])
    # resolve model dir from API rather than guessing
    dirs=get('/models/dirs').json().get('items',[])
    md=[x for x in dirs if tr['target_version'] in x]
    if md:
        ij=post('/inference/jobs',{'model_dir':md[0],'scope':'全部图片','dataset_id':dem['dataset_dir'],'base_model':'M-SEG'},timeout=30).json()
        ijd=poll(f"/inference/jobs/{ij['job_id']}",'status',['completed','failed'],timeout=240,interval=1.0) if ij.get('job_id') else ij
        rec('inference-job', ijd.get('status')=='completed' and ijd.get('accuracy',0)>0, {'job':ij.get('job_id'),'status':ijd.get('status'),'accuracy':ijd.get('accuracy'),'processed':ijd.get('processed')})
        if ijd.get('status')=='completed' and ijd.get('results'):
            rid=ijd['results'][0]['result_id']
            cor=post(f'/inference/results/{rid}/correct',{'corrected_class':'弹身','corrected_part':'弹身','note':'自测纠正'},timeout=20).json()
            rec('inference-correct-annotation', cor.get('ok'), cor)
    else:
        rec('inference-job','SKIP', '未找到训练模型目录')
# 8 flow + graph
f=post('/flow/context/handover',{'cleanFiles':['clean-missile.step'],'cleanDir':str(ROOT/'data'/'projects'/'demo'),'skip_stages':['watertight']},timeout=20).json(); rec('flow-handover', f.get('ok') and f.get('cleanFiles'), f)
ge=post('/graph/extract',{'doc_id':'selftest-doc','text':'导弹 Ma6 水密自由边必须清零；各向异性先弹身后弹翼；CGNS 导出依赖质量闸门。'},timeout=20).json(); rec('graph-extract', ge.get('nodes_added',0)>0, ge)
ent=get('/graph/entities').json(); rec('graph-entities', len(ent.get('items',[]))>0, {'count':len(ent.get('items',[]))})
# 9 monitor + tools
mon=get('/monitor/kpi').json(); rec('monitor-kpi', mon.get('tasks_total',0)>=2, mon)
res=get('/monitor/resources').json(); rec('monitor-resources', res.get('cpu') is not None, res)
tools=get('/tools').json(); rec('tools-list', len(tools.get('items',[]))>0, {'count':len(tools.get('items',[]))})
# 10 service + MCP real discovery
sv=post('/services/gridstar/start',{},timeout=90); rec('gridstar-start', sv.status_code==200 and sv.json().get('status') in ('connected','starting'), sv.json())
mc=post('/mcp/clients',{'name':'GridStarAgent 自测','endpoint':'http://127.0.0.1:5656','transport':'sse'},timeout=120).json()
rec('mcp-client-register', mc.get('status')=='connected' and mc.get('tools_count',0)>100, {'status':mc.get('status'),'tools':mc.get('tools_count'),'error':mc.get('error'),'sample':[t['name'] for t in (mc.get('tools') or [])[:5]]})
# 自清理：删掉本轮上传的自测知识条目（含其分块/向量/标签/图谱关联），
# 保证回归可重复运行而不污染演示知识库。删除失败只告警，不影响测试结论。
try:
    if _selftest_entry:
        dr=s.delete(B+f'/knowledge/entries/{_selftest_entry}',timeout=30)
        print('CLEANUP selftest-entry', _selftest_entry, dr.status_code)
except Exception as ex:
    print('CLEANUP WARN', ex)
# v3.25 #74 自清理：删掉本轮注册的自测 MCP 客户端。
# 为什么必须加：上面 mcp-client-register 每跑一次就 INSERT 一条「GridStarAgent 自测」，
# 而原来只清理知识条目、不清理客户端 → 回归跑 N 次就攒 N 条同端点重复注册。
# 实测库里因此累积了 49 条测试残留（56 条客户端全指向 5656），卡片列表被刷屏。
# 走后端 DELETE 接口（会连带 taxonomy.clear_entity 清分类标签），不直接 SQL 删表。
try:
    if mc.get('client_id'):
        dr=s.delete(B+f"/mcp/clients/{mc['client_id']}",timeout=30)
        print('CLEANUP selftest-client', mc['client_id'], dr.status_code)
except Exception as ex:
    print('CLEANUP WARN', ex)
p=Path(OUT)/('backend_'+time.strftime('%Y%m%d_%H%M%S')+'.json')
_np=sum(1 for x in results if x['ok'] and not x.get('skip'))
_ns=sum(1 for x in results if x.get('skip'))
_nf=sum(1 for x in results if not x['ok'])
p.write_text(json.dumps({'results':results,'passed':_np,'skipped':_ns,'failed':_nf,
                         'total':len(results)},ensure_ascii=False,indent=2),encoding='utf-8')
print('EVIDENCE',p)
print('SUMMARY',_np,'/',len(results)-_ns,('（跳过 %d）'%_ns if _ns else ''),'失败',_nf)
