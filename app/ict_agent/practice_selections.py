"""Immutable core selection audit, separate from the untouched learning event wire.

Selecting/changing an option is not an attempt, rule verdict or mastery evidence.
Only existing owned prospective sessions are eligible; no UUID/history adoption.
"""
from copy import deepcopy
from datetime import datetime
import time

from learning_evidence import content_available
from learning_store import StoreError as LearningError
from .identity import AccessError
from .models import ArtifactRef,QuestionRef,identifier
from .practice_course_provenance import _contexts
from .store import _hash,_embedded_refs
from .workflow import WorkflowService

TYPE='practice_core_selection_v1'
PROTOCOL='ict-core-selection-v1'
MAX_EVENTS=20000


class SelectionSequenceError(AccessError):
    def __init__(self,expected):
        super().__init__('selection_sequence_conflict',409);self.expected_client_seq=expected


class PracticeSelectionService(WorkflowService):
    def __init__(self,evidence,*,clock=time.time):
        super().__init__(evidence.store,evidence.auth,clock=clock)
        self.evidence,self.learning,self.practice=evidence,evidence.learning,evidence.practice

    def _learner(self,account):
        with self.practice.db() as source:
            row=source.execute('SELECT learner_id FROM p_bindings WHERE account_id=?',(account,)).fetchone()
        if row is None:raise AccessError('selection_source_not_found',404)
        return row[0]

    def _owned(self,account,sid):
        try:identifier(sid)
        except ValueError:raise AccessError('invalid_selection_source') from None
        learner=self._learner(account)
        try:
            engine_store=self.learning.engine._store()
            with self.practice.db() as source:session=engine_store._session(source,learner,sid)
        except LearningError as e:raise AccessError('selection_source_not_found',e.status) from None
        return learner,session

    @staticmethod
    def _request(request):
        if not isinstance(request,dict) or set(request)!={'event_id','session_id','question_ref','client_seq','answer','occurred_at'}:
            raise AccessError('invalid_selection_fields')
        try:
            identifier(request['event_id']);identifier(request['session_id']);ref=QuestionRef.from_dict(request['question_ref'])
            stamp=request['occurred_at']
            if not isinstance(stamp,str) or len(stamp)>64:raise ValueError()
            parsed=datetime.fromisoformat(stamp.replace('Z','+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError()
            if ref.namespace!='core' or type(request['client_seq']) is not int or not 1<=request['client_seq']<=2147483647:raise ValueError()
            if not isinstance(request['answer'],str) or len(request['answer'])>26:raise ValueError()
        except (ValueError,TypeError,KeyError,OverflowError):raise AccessError('invalid_selection_intent') from None
        return ref

    def _rows(self,c,account,sid):
        rows=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
            AND json_extract(r.payload_json,'$.type')=? AND json_extract(r.payload_json,'$.learner_id')=?
            AND json_extract(r.payload_json,'$.practice_instance_id')=? AND json_extract(r.payload_json,'$.source_session_id')=?
            ORDER BY r.rowid LIMIT ?''',(TYPE,account,self.practice.instance_id,sid,MAX_EVENTS+1)).fetchall()
        if len(rows)>MAX_EVENTS:raise AccessError('selection_event_limit',409)
        result=[]
        for row in rows:
            ref=ArtifactRef('run',*row);p=self.store._load(c,ref)
            if ref.version!=1 or p['protocol']!=PROTOCOL or type(p['client_seq']) is not int or p['client_seq']!=len(result)+1:
                raise AccessError('selection_identity_changed',409)
            result.append((ref,p))
        return result

    def _available(self,session):
        engine=self.learning.engine;config=engine.config
        with self.practice.db() as source:available=content_available(source,session)
        try:
            current=engine._catalog().get(session['question_ref'])
            available=available and config['enabled'] and engine._catalog().mode==config['content_mode'] and current['review']['status']=='approved' and current['ref']==session['question_ref'] and session['release_id']==config['release_id'] and session['scope_id']==config['scope_id'] and current['primary_skill'] in config['skill_ids']
        except (LearningError,ValueError,KeyError):available=False
        if not available:raise AccessError('selection_source_unavailable',409)

    def respond(self,token,request):
        qref=self._request(request)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');learner,session=self._owned(actor.id,request['session_id'])
            if session['question_ref']!=qref.to_dict():raise AccessError('selection_source_version_changed',409)
            prior=self._prior(c,actor,request['event_id'],'practice_core_selection',request)
            if prior:return prior  # Original content-free ACK; no source/session mutation.
            self._available(session)
            if session['state']!='open':raise AccessError('selection_source_closed',409)
            q=session['snapshot'];answer=request['answer'];options={o['id'] for o in q['options']}
            if q['question_type'] not in ('choice','judgment','multiple_choice') or len(set(answer))!=len(answer) or any(a not in options for a in answer) or q['question_type']!='multiple_choice' and len(answer)!=1:
                raise AccessError('invalid_selection_answer')
            rows=self._rows(c,actor.id,session['id'])
            if request['client_seq']!=len(rows)+1:raise SelectionSequenceError(len(rows)+1)
            if len(rows)>=MAX_EVENTS:raise AccessError('selection_event_limit',409)
            now=self._now()
            if rows and now<rows[-1][1]['received_at']:raise AccessError('selection_clock_before_event',503)
            snapshot=self._insert_once(c,'question_source','practice-selection-source-'+_hash(dict(ref=qref.to_dict(),config=session['config_snapshot'])),
                dict(type='practice_core_selection_snapshot_v1',question_ref=qref.to_dict(),snapshot=q,config_snapshot=session['config_snapshot']))
            p=dict(type=TYPE,protocol=PROTOCOL,learner_id=actor.id,source_learner_id=learner,practice_instance_id=self.practice.instance_id,
                source_kind='learning_v1',source_session_id=session['id'],question_ref=qref.to_dict(),source_snapshot=snapshot.to_dict(),
                event_id=request['event_id'],client_seq=request['client_seq'],input=dict(action='draft',answer=answer),
                legacy_client_seq_at_receipt=session['last_client_seq'],received_at=now,client_occurred_at=request['occurred_at'],
                activity_time_basis='server_received',selection_only=True,independent=False,accepted=True)
            event=self._insert_once(c,'run','practice-core-selection-'+_hash(dict(account=actor.id,instance=self.practice.instance_id,event_id=request['event_id'])),p,tuple(_embedded_refs(p)))
            result=dict(schema_version=1,protocol=PROTOCOL,authenticated_identity=self.evidence.library._identity(actor,learner),
                session_id=session['id'],question_ref=qref.to_dict(),event_id=request['event_id'],client_seq=request['client_seq'],next_client_seq=request['client_seq']+1,
                event_ref=event.to_dict(),sequence_consumed=True,selection_only=True)
            self._remember(c,actor,request['event_id'],'practice_core_selection',request,result)
            return result

    @staticmethod
    def _public(ref,p):
        return dict(event_ref=ref.to_dict(),session_id=p['source_session_id'],question_ref=deepcopy(p['question_ref']),input=deepcopy(p['input']),
            event_id=p['event_id'],client_seq=p['client_seq'],received_at=p['received_at'],client_occurred_at=p['client_occurred_at'],
            legacy_client_seq_at_receipt=p['legacy_client_seq_at_receipt'],assessment_state='selection_only_not_submitted')

    def history(self,token,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');learner,session=self._owned(actor.id,session_id)
            rows=self._rows(c,actor.id,session_id)
            return dict(schema_version=1,protocol=PROTOCOL,authenticated_identity=self.evidence.library._identity(actor,learner),
                session_id=session_id,question_ref=session['question_ref'],next_client_seq=len(rows)+1,items=[self._public(r,p) for r,p in rows])

    def teacher_history(self,token,class_id,learner_id,session_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self.evidence._binding(c,class_id,learner_id,actor.id)
            self._owned(learner_id,session_id);items=[]
            for ref,p in self._rows(c,learner_id,session_id):
                if any(ctx['class_id']==class_id and ctx['teacher_id']==actor.id for _,ctx in _contexts(self.evidence,c,p)):
                    items.append(self._public(ref,p))
            return dict(schema_version=1,protocol=PROTOCOL,items=items)
