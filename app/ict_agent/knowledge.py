"""Authorized local rule-driven knowledge graph; no AI, scores, or task publication."""
from copy import deepcopy
import time
from .identity import AccessError,audit
from .learning_evidence import learner_binding
from .models import ArtifactRef,identifier
from .questions import _text
from .store import StoreError,_refs,_hash,_validate_payload
from .workflow import WorkflowService
from .knowledge_evidence import collect_evidence
from .knowledge_rules import assess_node,DEFAULT_SETTINGS,LABELS


class KnowledgeService(WorkflowService):
    def __init__(self,store,identity,tasks,catalog,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if store._instance_id!=tasks.store._instance_id or store._instance_id!=identity.store._instance_id:
            raise AccessError('knowledge_store_mismatch')
        self.tasks,self.catalog=tasks,catalog

    def _class(self,c,actor,cid,*,teacher=False):
        if teacher and actor.role!='teacher':raise AccessError('permission_denied',403)
        row=c.execute("SELECT * FROM ict_classes WHERE id=? AND status='active'",(cid,)).fetchone()
        if row is None or actor.role=='teacher' and row['owner_id']!=actor.id:raise AccessError('not_found',404)
        if actor.role=='student':learner_binding(c,row['owner_id'],cid,actor.id)
        return row

    def _context(self,c,token,cid,sid):
        actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,cid)
        if actor.role=='student' and actor.id!=sid:raise AccessError('not_found',404)
        member=learner_binding(c,cl['owner_id'],cid,sid)
        return actor,dict(class_id=cid,owner_id=cl['owner_id'],learner_id=sid,scope_id=cl['scope_id'],membership_version=member['version'])

    def _save(self,c,kind,oid,payload,roots):
        closure=self.store._closure(c,_refs(tuple(roots)));_validate_payload(kind,payload)
        return self.store._insert(c,kind,oid,payload,closure)

    def _maybe(self,c,kind,oid):
        if not c.execute('SELECT 1 FROM ict_objects WHERE kind=? AND object_id=?',(kind,oid)).fetchone():return None,None
        return self._current(c,kind,oid)

    def _catalog(self,c,cl):
        data=self.catalog.catalog();cat=data['catalog']
        if cat['scope_id']!=cl['scope_id']:raise AccessError('knowledge_scope_unavailable',409)
        payload=dict(type='ict_knowledge_catalog',**data);oid='knowledge-catalog-'+data['catalog_sha256']
        ref=self._insert_once(c,'scope',oid,payload)
        return ref,cat

    def _configuration(self,c,cl):
        cat_ref,cat=self._catalog(c,cl);pid='knowledge-policy-'+cl['id'];tid='knowledge-types-'+cl['id']
        pref,p=self._maybe(c,'policy',pid)
        if pref is None:
            p=dict(type='ict_knowledge_policy',class_id=cl['id'],scope_id=cl['scope_id'],settings=deepcopy(DEFAULT_SETTINGS),
                   reason='初始证据规则；不是掌握概率。',method='local_rules',catalog_ref=cat_ref.to_dict())
            pref=self._save(c,'policy',pid,p,[cat_ref])
        tref,t=self._maybe(c,'policy',tid)
        if tref is None:
            t=dict(type='ict_knowledge_taxonomy',class_id=cl['id'],scope_id=cl['scope_id'],types=[],catalog_ref=cat_ref.to_dict(),reason='尚无已确认数学题型。')
            tref=self._save(c,'policy',tid,t,[cat_ref])
        return cat_ref,cat,pref,p,tref,t

    def policy(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,teacher=True)
            _,_,ref,p,_,_=self._configuration(c,cl)
            return dict(policy_ref=ref.to_dict(),settings=p['settings'],reason=p['reason'],method='local_rules')

    def types(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,teacher=True)
            _,_,_,_,ref,p=self._configuration(c,cl)
            return dict(taxonomy_ref=ref.to_dict(),types=p['types'],reason=p['reason'])

    def configure_policy(self,token,class_id,*,expected_ref,settings,reason,command_id):
        if (not isinstance(settings,dict) or set(settings)!=set(DEFAULT_SETTINGS)
                or any(type(v) is not int for v in settings.values()) or not 2<=settings['independent_families']<=8
                or not settings['independent_families']<settings['stable_families']<=12
                or not 3600<=settings['retest_gap_seconds']<=30*86400):raise AccessError('invalid_knowledge_policy')
        return self._configure(token,class_id,expected_ref,reason,command_id,settings=settings)

    def configure_types(self,token,class_id,*,expected_ref,types,reason,command_id):
        if not isinstance(types,list) or len(types)>64:raise AccessError('invalid_knowledge_types')
        return self._configure(token,class_id,expected_ref,reason,command_id,types=types)

    def _configure(self,token,cid,expected,reason,key,**change):
        if not _text(reason,2000) or len(reason.strip())<5:raise AccessError('knowledge_change_reason_required')
        request=dict(class_id=cid,expected_ref=expected,reason=reason,**change);operation='knowledge_policy' if 'settings' in change else 'knowledge_types'
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,cid,teacher=True)
            prior=self._prior(c,actor,key,operation,request)
            if prior:return prior
            cat_ref,cat,pref,p,tref,t=self._configuration(c,cl);ref= pref if 'settings' in change else tref
            self._expected(expected,ref);payload=deepcopy(p if 'settings' in change else t);roots=[cat_ref]
            if 'types' in change:
                ids=set();known={s['id'] for s in cat['skills']};total=0
                for v in change['types']:
                    if not isinstance(v,dict) or set(v)!={'id','title','description','skill_ids','question_refs'}:raise AccessError('invalid_knowledge_type')
                    try:identifier(v['id'])
                    except ValueError:raise AccessError('invalid_knowledge_type') from None
                    if (len(v['id'])>64 or v['id'] in ids or not _text(v['title'],80) or not _text(v['description'],1000,empty=True)
                            or not isinstance(v['skill_ids'],list) or not v['skill_ids'] or not all(isinstance(s,str) for s in v['skill_ids'])
                            or len(v['skill_ids'])!=len(set(v['skill_ids'])) or not set(v['skill_ids'])<=known
                            or not isinstance(v['question_refs'],list) or not v['question_refs']):raise AccessError('invalid_knowledge_type')
                    ids.add(v['id']);seen=set();total+=len(v['question_refs'])
                    if total>128:raise AccessError('knowledge_type_mapping_limit')
                    for raw in v['question_refs']:
                        try:qref=ArtifactRef.from_dict(raw)
                        except ValueError:raise AccessError('invalid_knowledge_question_mapping') from None
                        current,q=self.tasks.papers.questions._owned(c,actor,qref.id)
                        canonical=self.tasks.papers.questions._view(c,qref)['canonical'] if current==qref and qref.kind=='question' else None
                        if (qref in seen or current!=qref or canonical is None or q['scope_id']!=cl['scope_id']
                                or not set(canonical['skills'])&set(v['skill_ids'])):raise AccessError('knowledge_question_mapping_not_confirmed',409)
                        seen.add(qref);roots.append(qref)
            payload.update(deepcopy(change),reason=reason.strip(),changed_by=actor.id,catalog_ref=cat_ref.to_dict())
            new=self._save(c,'policy',ref.id,payload,roots)
            result=dict(policy_ref=new.to_dict(),settings=payload['settings'],reason=payload['reason'],method='local_rules') if 'settings' in change else dict(taxonomy_ref=new.to_dict(),types=payload['types'],reason=payload['reason'])
            self._remember(c,actor,key,operation,request,result)
            audit(c,actor.id,operation,self._now(),class_id=cid,target_id=ref.id)
            return result

    def _materialize(self,c,cl,ctx):
        cat_ref,cat,pref,policy,tref,tax=self._configuration(c,cl)
        records,roots,completion=collect_evidence(c,self.store,self.tasks,ctx,cat)
        roots.update((cat_ref,pref,tref));by_key={r['key']:r for r in records};scope=cat['scope_id']
        root='course:'+scope;grade='range:'+scope;nodes=[dict(id=root,parent_id=None,kind='course',title='数学',state='overview'),
            dict(id=grade,parent_id=root,kind='range',title='七年级 · 示范范围',state='overview')]
        for skill in cat['skills']:
            sid=skill['id'];nid='skill:'+scope+':'+sid;own=[r for r in records if sid in r['skills']]
            result=assess_node(own,policy['settings'])
            nodes.append(dict(id=nid,parent_id=grade,kind='skill',skill_id=sid,title=skill['title'],description=skill['description'],
                prerequisites=skill['prerequisites'],evidence=[by_key[k] for k in result['evidence_keys']],**result))
            for t in tax['types']:
                if sid not in t['skill_ids']:continue
                mapped={ArtifactRef.from_dict(v) for v in t['question_refs']}
                selected=[r for r in own if ArtifactRef.from_dict(r['question_snapshot']) in mapped
                    or r.get('source')=='reviewed_practice' and r.get('question_type_id')==t['id']]
                result=assess_node(selected,policy['settings'])
                nodes.append(dict(id='type:'+scope+':'+sid+':'+t['id'],parent_id=nid,kind='problem_type',skill_id=sid,problem_type_id=t['id'],
                    title=t['title'],description=t['description'],evidence=[by_key[k] for k in result['evidence_keys']],**result))
        skills=[n for n in nodes if n['kind']=='skill'];distribution={s:sum(n['state']==s for n in skills) for s in LABELS}
        summary=dict(unique_attempts=len({r['key'] for r in records if r['attempt_ref']}),
            explored_skills=sum(n['state']!='unexplored' for n in skills),skill_count=len(skills),state_distribution=distribution,**completion)
        reviewed_practice=any(r['source']=='reviewed_practice' for r in records)
        coverage=dict(included=['teacher_task']+(['reviewed_practice'] if reviewed_practice else []),
            included_answer_origins=['online','reviewed_paper_scan'],
            not_included=['learning_group_identity_pending','free_library_identity_pending','unprocessed_paper_upload'])
        if reviewed_practice:
            coverage.update(not_included=['practice_without_current_authorization_or_released_mapping','unprocessed_paper_upload'],
                practice_condition='explicit_teacher_release_and_current_record_authorization')
        body=dict(type='ict_knowledge_snapshot',**ctx,curriculum_id=cat['curriculum_id'],chapter_id=None,
            catalog_ref=cat_ref.to_dict(),taxonomy_ref=tref.to_dict(),policy=dict(policy_ref=pref.to_dict(),settings=policy['settings'],method='local_rules'),
            root_id=root,focus_root_id=grade,nodes=nodes,links=[dict(source=n['parent_id'],target=n['id']) for n in nodes if n['parent_id']],
            summary=summary,source_coverage=coverage,
            evaluation_version='knowledge-photo-exposure-v1',evaluation_label='本地规则评估 · 依据教师已发布反馈，不是掌握概率。')
        fingerprint=_hash(body);oid='knowledge-'+ctx['class_id']+'-'+ctx['learner_id']+'-'+str(ctx['membership_version'])
        old_ref,old=self._maybe(c,'progress',oid)
        if old is not None and old['fingerprint']==fingerprint:return old_ref,old
        old_nodes={n['id']:n for n in old['nodes']} if old else {}
        changes=[]
        for n in nodes:
            if n['kind'] not in ('skill','problem_type'):continue
            previous=old_nodes.get(n['id'],{}).get('state','unexplored')
            if previous!=n['state']:changes.append(dict(node_id=n['id'],from_state=previous,to_state=n['state'],reason_codes=n['reason_codes'],evidence_keys=n['evidence_keys']))
        body.update(fingerprint=fingerprint,materialized_at=self._now(),changes=changes)
        return self._save(c,'progress',oid,body,roots),body

    def _public(self,ref,p,actor):
        result=deepcopy(p)
        for k in ('type','owner_id','fingerprint'):result.pop(k,None)
        result.update(snapshot_ref=ref.to_dict(),can_manage=actor.role=='teacher')
        return result

    def graph(self,token,class_id,learner_id):
        try:
            with self.store._connection(True) as c:
                actor,ctx=self._context(c,token,class_id,learner_id);cl=self._class(c,actor,class_id)
                ref,p=self._materialize(c,cl,ctx);return self._public(ref,p,actor)
        except StoreError as exc:
            if str(exc) in ('lineage_limit','payload_size'):raise AccessError('knowledge_capacity_exceeded',503) from None
            raise

    def observe_task(self,token,task_id,learner_id):
        """Internal post-commit projection. The task grants no new membership."""
        try:
            with self.store._connection(True) as c:
                actor=self.auth.require_in_transaction(c,token);task=self.tasks._task(c,task_id)
                if actor.role=='teacher':self.tasks._teacher(c,actor,task)
                elif actor.id!=learner_id:raise AccessError('not_found',404)
                recipient=c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',(task_id,learner_id)).fetchone()
                if recipient is None or not self.tasks._active_recipient(c,task,recipient):raise AccessError('student_binding_inactive',404)
                actor,ctx=self._context(c,token,task['class_id'],learner_id);cl=self._class(c,actor,task['class_id'])
                if ctx['membership_version']!=recipient['membership_version']:raise AccessError('student_binding_inactive',404)
                ref,p=self._materialize(c,cl,ctx);return self._public(ref,p,actor)
        except StoreError as exc:
            if str(exc) in ('lineage_limit','payload_size'):raise AccessError('knowledge_capacity_exceeded',503) from None
            raise

    def history(self,token,class_id,learner_id,*,before_version=None):
        if before_version is not None and (type(before_version) is not int or before_version<1):raise AccessError('invalid_history_cursor')
        current=self.graph(token,class_id,learner_id);ref=ArtifactRef.from_dict(current['snapshot_ref'])
        with self.store._connection(True) as c:
            _,ctx=self._context(c,token,class_id,learner_id)
            if ctx['membership_version']!=current['membership_version']:raise AccessError('not_found',404)
            rows=c.execute('''SELECT version,digest FROM ict_revisions WHERE kind='progress' AND object_id=? AND version<?
                ORDER BY version DESC LIMIT 21''',(ref.id,before_version or ref.version+1)).fetchall()
            items=[]
            for row in rows[:20]:
                old=ArtifactRef('progress',ref.id,*row);p=self.store._load(c,old)
                items.append(dict(snapshot_ref=old.to_dict(),materialized_at=p['materialized_at'],changes=p['changes'],summary=p['summary'],
                    current=old==ref,historical_notice='当时的证据快照；当前状态请查看最新导图。',policy_ref=p['policy']['policy_ref'],taxonomy_ref=p['taxonomy_ref']))
            return dict(items=items,next_before_version=rows[19]['version'] if len(rows)>20 else None,current_snapshot_ref=ref.to_dict())

    def overview(self,token,class_id):
        try:
            with self.store._connection(True) as c:
                actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,teacher=True)
                members=c.execute('''SELECT m.student_id,m.version,a.display_name FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
                    WHERE m.class_id=? AND m.state='active' AND a.disabled=0 ORDER BY a.display_name,m.student_id''',(class_id,)).fetchall()
                students=[];summary=dict(assigned=0,submitted=0,not_submitted=0,awaiting_feedback=0)
                for member in members:
                    ctx=dict(class_id=class_id,owner_id=actor.id,learner_id=member['student_id'],scope_id=cl['scope_id'],membership_version=member['version'])
                    ref,p=self._materialize(c,cl,ctx)
                    students.append(dict(student_id=member['student_id'],display_name=member['display_name'],snapshot_ref=ref.to_dict(),
                        summary=p['summary'],skills=[{k:n[k] for k in ('id','skill_id','title','state','state_label','reason_codes')} for n in p['nodes'] if n['kind']=='skill']))
                    for key in summary:summary[key]+=p['summary'][key]
                distribution=[]
                for skill in students[0]['skills'] if students else []:
                    counts={state:sum(any(n['skill_id']==skill['skill_id'] and n['state']==state for n in s['skills']) for s in students) for state in LABELS}
                    distribution.append(dict(skill_id=skill['skill_id'],title=skill['title'],states=counts))
                return dict(class_id=class_id,students=students,summary=summary,knowledge_distribution=distribution,source_coverage=dict(included=['teacher_task']),
                            note='仅当前班级绑定周期的真实任务；未交与待反馈不计零分，节点分布不是掌握率。')
        except StoreError as exc:
            if str(exc) in ('lineage_limit','payload_size'):raise AccessError('knowledge_capacity_exceeded',503) from None
            raise
