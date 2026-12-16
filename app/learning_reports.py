"""Version-bound issue reports and audited local-admin holds; no evidence rewriting."""
import hashlib,json,re,time,uuid
from learning_store import _require,_id,_json,StoreError

REASONS={'missing_image','missing_option','answer_suspect','unclear_explanation','other'}

class LearningReports:
    def __init__(self,store,resolve_ref):self.store=store;self.resolve_ref=resolve_ref

    def submit_report(self,learner,request):
        _require(isinstance(request,dict) and {'request_id','ref','reason'}<=set(request)<= {'request_id','ref','reason','session_id','note'},'报错字段无效。')
        ref=request['ref'];reason=request['reason'];note=request.get('note','')
        _require(isinstance(ref,dict) and set(ref)=={'namespace','question_id','content_hash'},'需要完整题目版本。')
        _require(isinstance(ref['namespace'],str) and ref['namespace'] in ('core','legacy','collected') and _id(ref['question_id']) and isinstance(ref['content_hash'],str) and re.fullmatch('[a-f0-9]{64}',ref['content_hash']),'题目引用无效。')
        _require(isinstance(reason,str) and reason in REASONS and isinstance(note,str) and len(note)<=1000,'原因或说明无效（最多1000字）。')
        if 'session_id' in request:_require(_id(request['session_id']),'会话编号无效。')
        def create(c):
            if 'session_id' in request:
                s=self.store._session(c,learner,request['session_id']);_require(s['question_ref']==ref,'题目与会话不一致。')
            else:self.resolve_ref(c,learner,ref)
            fingerprint=hashlib.sha256(_json([ref,reason]).encode()).hexdigest()
            old=c.execute("SELECT id,state FROM l_issue_reports WHERE learner=? AND fingerprint=? AND state IN ('open','triaged') ORDER BY created LIMIT 1",(learner,fingerprint)).fetchone()
            if old:return dict(schema_version=1,report_id=old['id'],state=old['state'],duplicate=True)
            id=uuid.uuid4().hex
            c.execute('INSERT INTO l_issue_reports VALUES(?,?,?,?,?,?,?,?,?)',(id,learner,_json(ref),request.get('session_id'),reason,note,fingerprint,'open',time.time()))
            return dict(schema_version=1,report_id=id,state='open',duplicate=False)
        return self.store._command(learner,'report',request.get('request_id'),request,create)

    def list_reports(self):
        with self.store.storage.db() as c:
            rows=[]
            for r in c.execute('SELECT * FROM l_issue_reports ORDER BY created DESC LIMIT 200'):
                item=dict(r);item['ref']=json.loads(item.pop('question_ref_json'));item.pop('fingerprint')
                block=c.execute('SELECT state,reason,reviewer FROM l_content_blocks WHERE question_ref_json=?',(_json(item['ref']),)).fetchone()
                item['block']=dict(block) if block else None;rows.append(item)
            return dict(schema_version=1,reports=rows)

    def triage_report(self,admin,request):
        _require(isinstance(request,dict) and set(request)=={'request_id','report_id','action','note'},'校对字段无效。')
        _require(_id(request['report_id']) and isinstance(request['action'],str) and request['action'] in ('hold','resolve','withdraw'),'校对动作无效。')
        _require(isinstance(request['note'],str) and 0<len(request['note'].strip())<=1000,'请填写校对原因（最多1000字）。')
        def create(c):
            row=c.execute('SELECT * FROM l_issue_reports WHERE id=?',(request['report_id'],)).fetchone();_require(row is not None,'报告不存在。',404)
            action=request['action'];state='resolved' if action=='resolve' else 'triaged'
            _require(action=='resolve' or json.loads(row['question_ref_json'])['namespace']=='core','来源题报告请在原内容审核流程处理；本入口只暂停或撤回审定版本。',409)
            block=c.execute('SELECT state FROM l_content_blocks WHERE question_ref_json=?',(row['question_ref_json'],)).fetchone()
            if action!='resolve':
                blocked='withdrawn' if action=='withdraw' or block and block['state']=='withdrawn' else 'held'
                c.execute('INSERT OR REPLACE INTO l_content_blocks VALUES(?,?,?,?,?)',(row['question_ref_json'],request['note'],blocked,'local-demo-admin:'+admin,time.time()))
            c.execute('UPDATE l_issue_reports SET state=? WHERE id=?',(state,row['id']))
            # l_commands atomically preserves actor, exact payload/action/reason and response.
            return dict(schema_version=1,report_id=row['id'],state=state,action=action,note=request['note'],reviewer='local-demo-admin:'+admin)
        return self.store._command(admin,'report_action',request.get('request_id'),request,create)
