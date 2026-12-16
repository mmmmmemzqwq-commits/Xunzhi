"""Learning v1 service: transactional disclosure and public projections only."""
from copy import deepcopy
import hashlib
import json
import mimetypes
from pathlib import Path
import time
from urllib.parse import urlencode

from content_catalog import ContentCatalog, _path
from learning_config import validate_learning_config
from learning_store import LearningStore, StoreError, _json, _require
from learning_evidence import project, content_available, daily_retry_state, empty_daily_retry
from learning_assessment import daily_practice, freeze_daily_practice, policy
from learning_events import _failure, _validate
from storage import today
from learning_clock import current_day
from practice_settings import get_settings, save_settings


class LearningService:
    def __init__(self, storage, config, *, catalog=None, core_root=None, enable_daily_practice=False):
        self.storage=storage; self.config=validate_learning_config(config); self.catalog=catalog
        self.enable_daily_practice=enable_daily_practice
        self.root=Path(core_root or (catalog.root if catalog else Path(__file__).parent/'core')).resolve()

    def _catalog(self):
        if self.catalog is None:
            try: self.catalog=ContentCatalog(self.root,self.config['release_id'],content_mode=self.config['content_mode'])
            except (ValueError,TypeError,OSError) as exc: raise StoreError(503,'核心内容尚未准备好，请先完成内容发布。') from exc
        return self.catalog

    def _exists(self):
        with self.storage.db() as c:
            return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='l_migrations'").fetchone() is not None

    def _store(self,create=False):
        if create:
            _require(self.config['enabled'],'新学习入口尚未启用。',503)
            catalog=self._catalog()
            _require(catalog.mode==self.config['content_mode'] and catalog.release_id==self.config['release_id'], '内容配置不一致。',503)
            return LearningStore(self.storage,catalog=catalog,config=self.config)
        _require(self._exists(),'尚无新学习记录。',503)
        return LearningStore(self.storage,catalog=self.catalog,config=self.config)

    def home(self,learner):
        available=False;reason='新学习入口尚未启用。'
        if self.config['enabled']:
            try:
                catalog=self._catalog()
                available=any(q['review']['status']=='approved' for q in catalog.candidates(self.config['scope_id'],self.config['skill_ids']))
                reason=None if available else '暂无可用的已批准题目，请继续原练习入口。'
            except StoreError as exc: reason=str(exc)
        current=None;due_count=0;day=today()
        if self._exists():
            with self.storage.db() as c:
                day=current_day(c,learner,today())
                columns={r[1] for r in c.execute('PRAGMA table_info(l_rounds)')}
                ordering=' ORDER BY generation DESC' if 'generation' in columns else ''
                row=c.execute("SELECT id FROM l_rounds WHERE learner=? AND day=? AND stage='daily'"+ordering+' LIMIT 1',(learner,day)).fetchone()
                current=row['id'] if row else None
                due_count=c.execute('SELECT count(*) FROM l_skill_state WHERE learner=? AND scope=? AND due_day<=?',(learner,self.config['scope_id'],day)).fetchone()[0]
        return dict(schema_version=1,learner=learner,day=day,real_day=today(),can_simulate_next_day=bool(self.storage.demo_pending),enabled=self.config['enabled'],
                    content_available=available,content_reason=reason,round_id=current,legacy_url='/',due_count=due_count,
                    settings=get_settings(self.storage,learner,default=self.config['max_daily_items']))

    def settings(self,learner,request):
        _require(isinstance(request,dict) and set(request)=={'daily_count'},'仅接受每日题量。')
        try:return save_settings(self.storage,learner,request['daily_count'])
        except ValueError as exc:raise StoreError(400,str(exc)) from exc

    def daily_config(self,learner,connection):
        config=deepcopy(self.config)
        config['max_daily_items']=get_settings(self.storage,learner,default=config['max_daily_items'],connection=connection)['daily_count']
        return config

    def create_round(self,learner,request):
        from learning_planner import LearningPlanner
        from learning_store import _id
        _require(isinstance(request,dict) and request.get('stage') in ('daily','remedial'),'需要有效题组类型。')
        fields={'request_id','stage'}|({'parent_id'} if request['stage']=='remedial' else set())
        _require(set(request)==fields and _id(request.get('request_id')),'题组仅接受request_id、stage及补练parent_id。')
        if request['stage']=='remedial':_require(_id(request['parent_id']),'需要有效parent_id。')
        store=self._store(create=True);planner=LearningPlanner(store,self._catalog())
        def create(c):
            day=current_day(c,learner,today());stage=request['stage'];parent=request.get('parent_id')
            config=self.daily_config(learner,c)
            if stage=='daily':
                old=c.execute("SELECT id FROM l_rounds WHERE learner=? AND day=? AND stage='daily' ORDER BY generation DESC LIMIT 1",(learner,day)).fetchone()
                if old:return {'id':old[0]}
                decision=planner.plan_daily(learner,day,config['scope_id'],config,connection=c)
            else:
                p=store._round(c,learner,parent)
                _require(p['day']==day,'补练仅适用于今日题组。',409)
                _require(not c.execute('SELECT 1 FROM l_rounds WHERE parent_id=?',(parent,)).fetchone(),'本轮补练已创建，请继续原补练。',409)
                decision=planner.plan_remedial(learner,parent,self.config,connection=c)
            if not decision['items']:
                return dict(schema_version=1,state='content_unavailable',items=[],shortage=decision['shortage'],policy_version=decision['policy_version'])
            items=[dict(question_ref=i['ref'],snapshot=self._catalog().get(i['ref']),mode=i['mode'],reason=i['reason']) for i in decision['items']]
            items[0]['reason']['plan_shortage']=decision['shortage']
            r=store.create_round(learner,day,stage,config['release_id'],config['scope_id'],config,items,
                                 request['request_id'],parent_id=parent,connection=c)
            return dict(id=r['id'],shortage=decision['shortage'])
        saved=store._command(learner,'plan_round',request['request_id'],request,create)
        if 'id' not in saved:return saved
        return self.public_round(learner,saved['id'])

    def next_day(self,learner,request):
        from datetime import date,timedelta
        from learning_store import _id
        from learning_planner import LearningPlanner
        _require(isinstance(request,dict) and set(request)=={'request_id','expected_day'} and _id(request.get('request_id')),'需要有效的操作编号和当前学习日期。')
        try:
            expected=date.fromisoformat(request['expected_day'])
            _require(expected.isoformat()==request['expected_day'],'学习日期格式不正确。')
        except (ValueError,TypeError):raise StoreError(400,'学习日期格式不正确。')
        _require(self.storage.demo_pending,'正式模式不开放模拟下一天。',403)
        store=self._store(create=True);planner=LearningPlanner(store,self._catalog())
        def advance(c):
            day=current_day(c,learner,today())
            _require(day==request['expected_day'],'学习日期已变化，请刷新后再操作；本次没有重复推进。',409)
            target=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
            config=self.daily_config(learner,c)
            decision=planner.plan_daily(learner,target,config['scope_id'],config,connection=c)
            _require(bool(decision['items']),'当前没有尚未出过的可用新题，学习日期没有推进。',503)
            items=[dict(question_ref=i['ref'],snapshot=self._catalog().get(i['ref']),mode=i['mode'],reason=i['reason']) for i in decision['items']]
            items[0]['reason']['plan_shortage']=decision['shortage']
            r=store.create_round(learner,target,'daily',config['release_id'],config['scope_id'],config,items,
                'next-day-'+hashlib.sha256(request['request_id'].encode()).hexdigest(),connection=c)
            return dict(id=r['id'],day=target)
        saved=store._command(learner,'advance_learning_day',request['request_id'],request,advance)
        return self.public_round(learner,saved['id'])

    def restart_round(self,learner,request):
        from learning_store import _id
        _require(isinstance(request,dict) and set(request)=={'request_id','round_id'}
                 and _id(request.get('request_id')) and _id(request.get('round_id')),'需要有效的题组和操作编号。')
        store=self._store(create=True)
        def restart(c):
            original=store._round(c,learner,request['round_id'])
            day=current_day(c,learner,today())
            _require(original['day']==day and original['stage']=='daily','仅支持重置今日学习题组。',409)
            _require(original['release_id']==self.config['release_id'] and original['scope_id']==self.config['scope_id'],'题库范围已更新，请回到首页开始新题组。',409)
            items=[]
            for item in original['items']:
                q=item['snapshot']
                _require(content_available(c,dict(snapshot=q,question_ref=item['question_ref'])),'本组有题目已暂停发放，请先报告题目问题。',409)
                _require(q['review']['status']=='approved','本组题目尚未完成审核。',409)
                items.append(dict(question_ref=item['question_ref'],snapshot=q,mode='practice',
                    reason=dict(code='repeat_practice',text='重新练习本组题；首次记录保留，不计作未见新题的独立检验。',evidence_event_ids=[])))
            result=store.create_round(learner,day,'daily',original['release_id'],original['scope_id'],
                original['config_snapshot'],items,'restart-'+hashlib.sha256(request['request_id'].encode()).hexdigest(),connection=c,restarted_from=original['id'])
            return {'id':result['id']}
        saved=store._command(learner,'restart_round',request['request_id'],request,restart)
        return self.public_round(learner,saved['id'])

    def _question(self,session):
        q=ContentCatalog.public_question(session['snapshot'])
        q['media']=self._public_media(session,q.get('media',[]))
        return q

    def _public_media(self,session,media):
        return [{k:m[k] for k in ('owner','sha256','order') if k in m}|{
            'path':'/api/learning/media?'+urlencode({'session_id':session['id'],'path':m['path']})} for m in media]

    def _public(self,c,session,*,include_progress=True):
        result={k:deepcopy(session[k]) for k in ('id','question_ref','mode','state','last_client_seq','assigned_day','finished_day','release_id','scope_id')}
        result.update(schema_version=1,question=self._question(session))
        assessment=policy(c,session,enable_daily=self.enable_daily_practice)
        result.update(assessment_mode=assessment['assessment_mode'],mode=assessment['workflow_mode'])
        available=content_available(c,session)
        if not available:result['content_state']='paused'
        if daily_practice(c,session,enable=self.enable_daily_practice):
            result.update(daily_practice=True,planned_mode=session['mode'])
            if assessment['assessment_mode']=='auto':
                result['daily_retry']=daily_retry_state(c,session) if include_progress and available else empty_daily_retry()
        if include_progress:
            evidence=project(c,session)
            latest=evidence['latest_attempt']
            if result['mode']=='practice':
                row=c.execute("SELECT payload_json FROM l_events WHERE session_id=? AND kind='attempt' AND outcome='accepted' ORDER BY client_seq DESC LIMIT 1",(session['id'],)).fetchone()
                if row:
                    record=json.loads(row['payload_json'])
                    latest={'answer':record['input']['answer'],'grading':record['facts']['grading']}
            result['progress']={'has_attempt':evidence['first_attempt'] is not None,
                'has_self_report':bool(c.execute("SELECT 1 FROM l_events WHERE session_id=? AND kind='self_report' AND outcome='accepted'",(session['id'],)).fetchone()),
                'revealed':bool(c.execute("SELECT 1 FROM l_help_receipts WHERE session_id=? AND kind='answer'",(session['id'],)).fetchone())}
            if latest: result['progress']['user_answer']=deepcopy(latest['answer'])
            if latest and (result['mode']=='practice' or session['state']=='finished'):
                result['feedback']=deepcopy(latest['grading']) if available and assessment['assessment_mode']=='auto' else {'status':'unsupported','correct':None}
        return result

    def create_session(self,learner,request):
        store=self._store(create=True); session=store.create_session(learner,request)
        # Creation command replay retains its initial response; use GET for current progress.
        with self.storage.db() as c: return self._public(c,session,include_progress=False)

    def _bridge_ref(self,source_ref,c=None):
        if not self.config['enabled']:return None
        try:catalog=self._catalog()
        except StoreError:return None
        if catalog.release_id!=self.config['release_id'] or catalog.mode!=self.config['content_mode'] or catalog.catalog['scope_id']!=self.config['scope_id']:return None
        blocked=[]
        if c is not None:blocked=[json.loads(r[0]) for r in c.execute('SELECT question_ref_json FROM l_content_blocks')]
        ref=self.library.core_mapping(source_ref,catalog,blocked)
        if ref and catalog.get(ref)['primary_skill'] not in self.config['skill_ids']:return None
        return ref

    def bridge(self,learner,source_id,source_hash):
        source=dict(namespace='collected',question_id=source_id,content_hash=source_hash)
        if self._exists():
            with self.storage.db() as c:ref=self._bridge_ref(source,c)
        else:ref=self._bridge_ref(source)
        if not ref:return dict(schema_version=1,available=False,source_ref=source,reason='此来源版本没有唯一且可用的人审映射，可继续原题库练习。')
        q=ContentCatalog.public_question(self._catalog().get(ref))
        q['media']=[{**m,'path':'/api/learning/bridge-media?'+urlencode({'source_id':source_id,'source_hash':source_hash,'path':m['path']})} for m in q['media']]
        return dict(schema_version=1,available=True,source_ref=source,core_ref=ref,release_id=self.config['release_id'],question=q)

    def bridge_media(self,learner,source_id,source_hash,path):
        preview=self.bridge(learner,source_id,source_hash);_require(preview['available'],'映射已不可用。',409)
        q=self._catalog().get(preview['core_ref'])
        media=[m for m in q['media'] if m['path']==path and (m['owner']=='stem' or m['owner'].startswith('option:'))]
        _require(media,'仅可读取审定预览的题面图片。',403)
        return self._asset_bytes(media[0])

    def create_bridge_session(self,learner,request):
        from learning_store import _id
        _require(isinstance(request,dict) and set(request)=={'request_id','source_ref','core_ref','release_id'} and _id(request.get('request_id')),'需要来源版本和预览过的审定版本。')
        store=self._store(create=True)
        def create(c):
            ref=self._bridge_ref(request['source_ref'],c)
            _require(ref is not None and ref==request['core_ref'] and request['release_id']==self.config['release_id'],'映射或版本已变化，请重新查看审定题面。',409)
            sid='bridge-'+hashlib.sha256(request['request_id'].encode()).hexdigest()
            session=store.create_session(learner,dict(request_id=sid,core_ref=ref),connection=c)
            return {'id':session['id'],'source_ref':request['source_ref'],'source_exposed':self.library.source_exposed(learner,request['source_ref'])}
        result=store._command(learner,'bridge_session',request['request_id'],request,create)
        return self.public_session(learner,result['id'])

    def public_session(self,learner,id):
        store=self._store()
        with self.storage.db() as c:
            store._owner(c,learner);return self._public(c,store._session(c,learner,id))

    def public_round(self,learner,id):
        store=self._store()
        with self.storage.db() as c:
            store._owner(c,learner);r=store._round(c,learner,id)
            result={k:r[k] for k in ('id','day','stage','state','scope_id','release_id','generation','restarted_from')}
            result.update(schema_version=1,items=[],completed=0,skipped=0,total=len(r['items']))
            result['shortage']=r['items'][0]['reason'].get('plan_shortage',[]) if r['items'] else []
            for item in r['items']:
                public={k:item[k] for k in ('id','position','mode','state')}
                found=c.execute('SELECT id FROM l_sessions WHERE item_id=?',(item['id'],)).fetchone()
                if found:
                    public['session']=self._public(c,store._session(c,learner,found['id']))
                    public['question']=public['session']['question']
                else:
                    # No session yet: a stem-only question cannot expose private help assets.
                    public['question']=ContentCatalog.public_question(item['snapshot'])
                    public['question']['media']=[]
                if isinstance(item['reason'].get('text'),str):public['question']['plan_reason']=item['reason']['text']
                result['items'].append(public)
                result['completed']+=item['state']=='submitted';result['skipped']+=item['state']=='skipped'
            return result

    def _asset_bytes(self,media):
        try:
            path=_path(self.root,media['path']);raw=path.read_bytes()
            _require(hashlib.sha256(raw).hexdigest()==media['sha256'],'题图内容暂不可用。',503)
            return raw,mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        except (ValueError,OSError,KeyError) as exc:
            if isinstance(exc,StoreError):raise
            raise StoreError(503,'题图内容暂不可用。') from exc

    def _granted_content(self,c,session,event):
        q=session['snapshot'];kind=event['kind']
        if kind=='hint_request':
            level=event['payload']['level'];content={'text':q['hints'][level-1]};owner='hint:'+str(level)
        else:content={'answer':deepcopy(q['answer']),'explanation':q['explanation']};owner='explanation'
        media=[m for m in q['media'] if m['owner']==owner]
        for m in media:self._asset_bytes(m)
        content['media']=self._public_media(session,media)
        return content

    def media(self,learner,session_id,path):
        store=self._store()
        with self.storage.db() as c:
            store._owner(c,learner);session=store._session(c,learner,session_id)
            allowed={'stem'}|{'option:'+o['id'] for o in session['snapshot']['options']}
            for receipt in c.execute('SELECT kind,level FROM l_help_receipts WHERE session_id=?',(session_id,)):
                allowed.add('explanation' if receipt['kind']=='answer' else 'hint:'+str(receipt['level']))
            candidates=[m for m in session['snapshot']['media'] if m['path']==path and m['owner'] in allowed]
            _require(candidates,'该题图尚未授权。',403)
            return self._asset_bytes(candidates[0])

    def history(self,learner):
        if not self._exists():return dict(schema_version=1,rounds=[])
        store=self._store()
        with self.storage.db() as c:
            store._owner(c,learner)
            rows=c.execute('''SELECT r.id,r.day,r.stage,r.state,r.generation,r.restarted_from,count(i.id) AS total,
                sum(i.state='submitted') AS completed,sum(i.state='skipped') AS skipped
                FROM l_rounds r JOIN l_items i ON i.round_id=r.id WHERE r.learner=?
                GROUP BY r.id ORDER BY r.day DESC,r.created DESC LIMIT 50''',(learner,)).fetchall()
            return dict(schema_version=1,rounds=[dict(row) for row in rows])

    def _reports(self):
        from learning_reports import LearningReports
        def resolve(c,learner,ref):
            if ref['namespace']=='core':
                try:self._catalog().get(ref)
                except ValueError as exc:raise StoreError(400,'题目版本不存在。') from exc
            elif ref['namespace']=='legacy':
                _require(c.execute('SELECT 1 FROM d_tasks t JOIN d_groups g ON g.id=t.group_id WHERE g.learner=? AND t.question_id=? AND t.content_hash=?',(learner,ref['question_id'],ref['content_hash'])).fetchone(),'原练习题目不属于当前学习记录。',403)
            else:
                try:q=self.library.raw(ref['question_id'])
                except (ValueError,KeyError,AttributeError):raise StoreError(400,'来源题目不存在。')
                _require(q['content_hash']==ref['content_hash'],'来源题目版本不匹配。')
        return LearningReports(LearningStore(self.storage,catalog=self.catalog,config=self.config),resolve)

    def submit_report(self,learner,request):return self._reports().submit_report(learner,request)
    def reports(self):return self._reports().list_reports() if self._exists() else dict(schema_version=1,reports=[])
    def triage_report(self,admin,request):
        _require(self._exists(),'尚无待处理报告。',404)
        return self._reports().triage_report(admin,request)

    def summary(self,learner,round_id,revision=None):
        from learning_summary import LearningSummary
        if self.config['enabled'] and self.catalog is None:
            try:self._catalog()
            except StoreError:pass  # Reading saved history does not require current content to exist.
        summary=LearningSummary(self._store(),self.catalog)
        result=summary.get_summary(learner,round_id,revision=revision)
        with self.storage.db() as c:
            r=summary.store._round(c,learner,round_id)
            result['available_actions']=summary.actions(c,learner,r) if result['state']=='ready' else []
        result['current_skills']=summary.skill_history(learner,r['scope_id'])
        return result

    def skills(self,learner,scope_id=None,skill_id=None):
        from learning_summary import LearningSummary
        return LearningSummary(self._store(),self.catalog).skill_history(learner,scope_id or self.config['scope_id'],skill_id)

    def evidence(self,learner,event_id):
        from learning_summary import LearningSummary
        return LearningSummary(self._store(),self.catalog).evidence(learner,event_id)

    def _link_terminal(self,c,session,store):
        if not session['item_id'] or session['state']=='open':return
        state='skipped' if session['state']=='skipped' else 'submitted'
        c.execute('UPDATE l_items SET state=? WHERE id=?',(state,session['item_id']))
        item=c.execute('SELECT round_id FROM l_items WHERE id=?',(session['item_id'],)).fetchone()
        rid=item['round_id']
        if c.execute("SELECT 1 FROM l_items WHERE round_id=? AND state='open'",(rid,)).fetchone():return
        r=c.execute('SELECT * FROM l_rounds WHERE id=?',(rid,)).fetchone()
        if r['state']=='finished':return
        watermark=c.execute('''SELECT COALESCE(MAX(e.server_seq),0) FROM l_events e JOIN l_sessions s ON s.id=e.session_id
            JOIN l_items i ON i.id=s.item_id WHERE i.round_id=?''',(rid,)).fetchone()[0]
        config=json.loads(r['config_snapshot_json'])
        from learning_summary import LearningSummary
        c.execute("UPDATE l_rounds SET state='finished' WHERE id=?",(rid,))
        basis=LearningSummary(store,self.catalog).build_summary(session['learner'],rid,watermark,connection=c)
        c.execute('INSERT INTO l_summary_snapshots VALUES(?,?,?,?,?,?,?,?)',
                  (rid,1,watermark,config['policy_version'],r['config_snapshot_json'],_json(basis),None,time.time()))
        c.execute("UPDATE l_rounds SET state='finished' WHERE id=?",(rid,))

    def submit_event(self,learner,event):
        store=self._store()
        with self.storage.db(write=True) as c:
            try:
                store._owner(c,learner)
                _validate(event)
            except StoreError as exc:
                _failure(event if isinstance(event,dict) else {},exc.status,str(exc))
            # append_event performs full validation and ownership before replay.
            before_seq=None
            if isinstance(event,dict):
                row=c.execute('SELECT last_client_seq FROM l_sessions WHERE id=? AND learner=?',(event.get('session_id'),learner)).fetchone()
                before_seq=row[0]+1 if row else None
            old=c.execute('SELECT event_id FROM l_events WHERE event_id=?',(event.get('event_id') if isinstance(event,dict) else None,)).fetchone()
            try:
                if not old and event['kind']=='attempt':
                    # Freeze mapped old-source exposure before the first new attempt, without dual-writing old progress.
                    sid=event['session_id'];store._session(c,learner,sid)
                    bridge=c.execute("SELECT response_json FROM l_commands WHERE learner=? AND operation='bridge_session' AND json_extract(response_json,'$.id')=?",(learner,sid)).fetchone()
                    if bridge:
                        source=json.loads(bridge[0])['source_ref']
                        store._command(learner,'bridge_source_evidence',sid,{'session_id':sid,'source_ref':source},
                            lambda c:dict(id=sid,source_exposed=self.library.source_exposed(learner,source)),connection=c)
                if self.enable_daily_practice and not old:
                    freeze_daily_practice(c,store._session(c,learner,event['session_id']))
                receipt=store.append_event(learner,event,connection=c)
                if old:return {'schema_version':1,**receipt}
                session=store._session(c,learner,event['session_id'])
                receipt={'schema_version':1,**receipt}
                if receipt['outcome']=='accepted':
                    if event['kind'] in ('hint_request','reveal_request'):
                        receipt['data']['content']=self._granted_content(c,session,event)
                    if event['kind']=='finish' and session['mode']=='check':
                        evidence=project(c,session);latest=evidence['latest_attempt']
                        receipt['data']['feedback']=deepcopy(latest['grading']) if latest and content_available(c,session) else {'status':'unsupported','correct':None}
                    if session['terminal_event_id']==event['event_id']:
                        from learning_scheduler import LearningScheduler
                        LearningScheduler(store).apply_terminal_evidence(learner,session['id'],
                            as_of_day=session['finished_day'],config=session['config_snapshot'],connection=c)
                    self._link_terminal(c,session,store)
                c.execute('UPDATE l_events SET response_json=? WHERE event_id=?',(_json(receipt),event['event_id']))
                return receipt
            except StoreError as exc:
                if not hasattr(exc,'receipt'):
                    _failure(event if isinstance(event,dict) else {},exc.status,str(exc),before_seq)
                raise

    def finish_session(self,learner,event):
        _require(isinstance(event,dict) and event.get('kind')=='finish','需要显式finish事件。')
        return self.submit_event(learner,event)
