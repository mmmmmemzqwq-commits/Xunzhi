"""Prospective, source-versioned collected practice in the shared ICT ledger.

Source review/rule comparison is not teacher-confirmed grading, a skill mapping,
points or mastery. Those projections consume the original immutable facts later.
"""
from copy import deepcopy
from datetime import datetime
import re
import time

from library import LEVELS
from .identity import AccessError
from .models import ArtifactRef,QuestionRef,identifier
from .store import _hash,_embedded_refs
from .practice_library_contexts import validate_event_context,response_context_status
from .workflow import WorkflowService

TYPE='practice_library_event'
MAX_SOURCE_EVENTS=20000
PROTOCOL='ict-library-intent-v1'


class PracticeSequenceError(AccessError):
    def __init__(self,expected_client_seq):
        super().__init__('practice_sequence_conflict',409)
        self.expected_client_seq=expected_client_seq


class PracticeLibraryService(WorkflowService):
    def __init__(self,store,identity,practice_store,catalog,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if identity.store is not store or practice_store.parent_store is not store:
            raise AccessError('practice_parent_mismatch',503)
        self.practice,self.catalog=practice_store,catalog

    def _actor(self,c,token):
        actor=self.auth.require_in_transaction(c,token,role='student')
        learner=self.practice._bind_authenticated_account(actor.id,self._now())
        return actor,learner

    def _identity(self,actor,learner):
        return dict(version='ict-practice-identity-v1',account_id=actor.id,learner_id=learner,
            practice_instance_id=self.practice.instance_id,history_policy='prospective_only')

    def _source(self,raw):
        try:ref=QuestionRef.from_dict(raw)
        except ValueError:raise AccessError('invalid_practice_source') from None
        if ref.namespace!='collected':raise AccessError('invalid_practice_source')
        q=self.catalog.raw(ref.question_id)
        if q['id']!=ref.question_id or q['content_hash']!=ref.content_hash:
            raise AccessError('practice_source_version_changed',409)
        if not self.catalog.allowed(q):raise AccessError('practice_source_unavailable',409)
        return ref,q

    def _snapshot(self,c,ref,q):
        return self._insert_once(c,'question_source','practice-collected-'+_hash(ref.to_dict()),
            dict(type='practice_collected_snapshot_v1',source_ref=ref.to_dict(),snapshot=q))

    def _events(self,c,account,ref):
        rows=c.execute('''SELECT o.object_id,r.version,r.digest,r.rowid AS cursor FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')=?
            AND json_extract(r.payload_json,'$.account_id')=?
            AND json_extract(r.payload_json,'$.practice_instance_id')=?
            AND json_extract(r.payload_json,'$.source_ref.question_id')=?
            AND json_extract(r.payload_json,'$.source_ref.content_hash')=?
            ORDER BY r.rowid LIMIT ?''',(TYPE,account,self.practice.instance_id,ref.question_id,ref.content_hash,MAX_SOURCE_EVENTS+1)).fetchall()
        if len(rows)>MAX_SOURCE_EVENTS:raise AccessError('practice_source_event_limit',409)
        result=[]
        for row in rows:
            item=ArtifactRef('run',row['object_id'],row['version'],row['digest']);p=self.store._load(c,item)
            if (p['source_ref']!=ref.to_dict() or item.version!=1 or p.get('protocol_version')!=PROTOCOL
                    or type(p.get('client_seq')) is not int or p['client_seq']!=len(result)+1):
                raise AccessError('practice_event_identity_changed',409)
            result.append((item,p))
        return result

    @staticmethod
    def _progress(events,notice):
        if not events:return None
        p=dict(first_answer=None,answer=None,correct=None,revealed=False,rating=None,updated=events[-1][1]['received_at'],
               last_client_seq=events[-1][1]['client_seq'])
        for _,event in events:
            raw=event['input'];action=raw['action']
            if action in ('draft','check'):
                p['answer']=raw['answer'];p['correct']=None
                if action=='check':
                    if p['first_answer'] is None:p['first_answer']=raw['answer']
                    p['correct']=event['facts']['grading']['correct'] if event['facts']['content_notice']==notice else None
            elif action=='reveal':
                if event['facts']['content_notice']==notice:p['revealed']=True
            elif action=='rate':p['rating']=raw['rating']
            elif action=='paper_attempt':p['paper_attempted']=True
        return p

    def bootstrap(self,token,*,include_stats=True):
        with self.store._connection(True) as c:
            actor,learner=self._actor(c,token)
            result=dict(schema_version=1,learner=learner,
                authenticated_identity=self._identity(actor,learner),intent_protocol=PROTOCOL)
            if include_stats:result['stats']=self.catalog.stats()
        result['csrf']=self.auth.csrf_for(token)
        return result

    def search(self,token,params):
        with self.store._connection(True) as c:
            self._actor(c,token);return dict(schema_version=1,**self.catalog.search(params))

    def question(self,token,qid):
        with self.store._connection(True) as c:
            actor,learner=self._actor(c,token);q=self.catalog.raw(qid)
            ref,q=self._source(dict(namespace='collected',question_id=q['id'],content_hash=q['content_hash']))
            self._snapshot(c,ref,q);notice=self.catalog.content_notice(q)
            events=self._events(c,actor.id,ref);progress=self._progress(events,notice)
            out=self.catalog.public(q);out.update(schema_version=1,source_ref=ref.to_dict(),progress=progress,
                next_client_seq=len(events)+1,intent_protocol=PROTOCOL,authenticated_identity=self._identity(actor,learner))
            if progress and progress['revealed']:
                out.update(answer=q['answer'],explanation=q['explanation'],media=deepcopy(q.get('media',[])))
            return out

    def _request(self,request):
        base={'event_id','source_ref','action','client_seq'}
        if not isinstance(request,dict) or not base<=set(request):
            raise AccessError('invalid_practice_event')
        fields={'check':{'answer'},'draft':{'answer'},'rate':{'rating'},'reveal':set(),'paper_attempt':set()}
        action=request['action']
        if (not isinstance(action,str) or action not in fields or not base|fields[action]<=set(request)
                or not set(request)<=base|fields[action]|{'occurred_at','class_context_ref'}):
            raise AccessError('invalid_practice_event')
        if type(request['client_seq']) is not int or not 1<=request['client_seq']<=2147483647:
            raise AccessError('invalid_practice_sequence')
        if 'occurred_at' in request:
            stamp=request['occurred_at']
            if not isinstance(stamp,str) or len(stamp)>64 or not re.fullmatch(
                    r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})',stamp):
                raise AccessError('invalid_practice_client_time')
            try:datetime.fromisoformat(stamp.replace('Z','+00:00'))
            except ValueError:raise AccessError('invalid_practice_client_time') from None
        try:identifier(request['event_id']);ref=QuestionRef.from_dict(request['source_ref'])
        except ValueError:raise AccessError('invalid_practice_event') from None
        if ref.namespace!='collected':raise AccessError('invalid_practice_source')
        return action,ref

    def _replay(self,c,prior):
        event=self.store._load(c,ArtifactRef.from_dict(prior['event_ref']))
        try:
            ref,q=self._source(event['source_ref']);self._snapshot(c,ref,q)
            if self.catalog.content_notice(q)!=event['facts']['content_notice']:
                raise AccessError('practice_source_review_changed',409)
        except AccessError:
            return dict(schema_version=1,event_id=prior['event_id'],event_ref=prior['event_ref'],acknowledged=True,
                delivery_state='unavailable',grading_state='withdrawn',reason='practice_source_unavailable_or_changed',
                source_ref=prior['source_ref'],client_seq=prior['client_seq'],next_client_seq=prior['next_client_seq'],
                sequence_consumed=True,authenticated_identity=prior['authenticated_identity'])
        return prior

    def respond(self,token,request):
        action,ref=self._request(request)
        with self.store._connection(True) as c:
            actor,learner=self._actor(c,token)
            prior=self._prior(c,actor,request['event_id'],'practice_library',request)
            if prior:
                event=self.store._load(c,ArtifactRef.from_dict(prior['event_ref']))
                return response_context_status(self,c,self._replay(c,prior),event)
            ref,q=self._source(ref.to_dict());snapshot=self._snapshot(c,ref,q)
            events=self._events(c,actor.id,ref);now=self._now()
            if request['client_seq']!=len(events)+1:raise PracticeSequenceError(len(events)+1)
            class_context,class_state=validate_event_context(self,c,actor,learner,ref,snapshot,request,now)
            if events and now<events[-1][1]['received_at']:raise AccessError('practice_clock_before_event',503)
            if len(events)>=MAX_SOURCE_EVENTS:raise AccessError('practice_source_event_limit',409)
            notice=self.catalog.content_notice(q);progress=self._progress(events,notice)
            helped=any(e['input']['action']=='reveal' for _,e in events)
            raw={'action':action};grading=dict(status='ungraded',correct=None)
            result={}
            if action in ('check','draft'):
                answer=request['answer'];options={o['id'] for o in q['options']}
                if (q['question_type'] not in ('choice','judgment','multiple_choice') or not isinstance(answer,str)
                        or len(answer)>30 or len(set(answer))!=len(answer) or any(x not in options for x in answer)
                        or (action=='check' and not answer) or (q['question_type']!='multiple_choice' and len(answer)!=1)):
                    raise AccessError('invalid_practice_answer')
                raw['answer']=answer
                if action=='check':
                    match=set(answer)==set(q['answer'].strip())
                    grading=dict(status='needs_review' if notice else 'rule_checked',correct=None if notice else match)
                    result=dict(correct=grading['correct'],grading_state=grading['status'])
                    if notice:result['reference_match']=match
            elif action=='reveal':
                result=dict(answer=q['answer'],explanation=q['explanation'],media=deepcopy(q.get('media',[])))
            elif action=='rate':
                if not isinstance(request['rating'],str) or request['rating'] not in LEVELS or not progress or not progress['revealed']:
                    raise AccessError('practice_reveal_before_rating')
                raw['rating']=request['rating'];result['rating']=raw['rating']
            elif action=='paper_attempt':
                if q['question_type'] in ('choice','judgment','multiple_choice'):raise AccessError('paper_practice_type_required')
            if notice:result['content_notice']=notice
            facts=dict(grading=grading,content_notice=notice,help_before_action=helped,
                first_checked_answer=bool(action=='check' and not any(e['input']['action']=='check' for _,e in events)),
                independent=False if helped or action!='check' else None,
                independence_reason='help_provided' if helped else 'cross_source_exposure_not_yet_linked',
                mapping_state='unconfirmed',teacher_confirmed=False)
            payload=dict(type=TYPE,account_id=actor.id,learner_id=learner,practice_instance_id=self.practice.instance_id,
                source_ref=ref.to_dict(),source_snapshot=snapshot.to_dict(),event_id=request['event_id'],
                input=raw,facts=facts,received_at=now,protocol_version=PROTOCOL,client_seq=request['client_seq'],
                client_occurred_at=request.get('occurred_at'),activity_time_basis='server_received')
            if class_context:payload.update(class_context_ref=class_context.to_dict(),class_sharing_state_at_acceptance=class_state)
            event=self._insert_once(c,'run','practice-lib-event-'+_hash(dict(account=actor.id,instance=self.practice.instance_id,event_id=request['event_id'])),payload,tuple(_embedded_refs(payload)))
            response=dict(schema_version=1,event_id=request['event_id'],event_ref=event.to_dict(),acknowledged=True,
                delivery_state='available',source_ref=ref.to_dict(),client_seq=request['client_seq'],next_client_seq=request['client_seq']+1,
                sequence_consumed=True,authenticated_identity=self._identity(actor,learner),**result)
            self._remember(c,actor,request['event_id'],'practice_library',request,response)
            return response_context_status(self,c,response,payload)

    def history(self,token,*,limit=50,before=None):
        if type(limit) is not int or not 1<=limit<=100 or (before is not None and (type(before) is not int or not 1<=before<2**63)):
            raise AccessError('invalid_practice_history_page')
        with self.store._connection(True) as c:
            actor,_=self._actor(c,token)
            rows=c.execute('''SELECT o.object_id,r.version,r.digest,r.rowid AS cursor FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')=?
                AND json_extract(r.payload_json,'$.account_id')=? AND json_extract(r.payload_json,'$.practice_instance_id')=?
                AND (? IS NULL OR r.rowid<?) ORDER BY r.rowid DESC LIMIT ?''',
                (TYPE,actor.id,self.practice.instance_id,before,before,limit+1)).fetchall()
            items=[]
            for row in rows[:limit]:
                ref=ArtifactRef('run',row['object_id'],row['version'],row['digest']);p=self.store._load(c,ref)
                if ref.version!=1:raise AccessError('practice_event_identity_changed',409)
                items.append(dict(event_ref=ref.to_dict(),**p,assessment_status='historical_unconfirmed'))
            return dict(schema_version=1,items=items,next_cursor=rows[limit-1]['cursor'] if len(rows)>limit else None)

    def media(self,token,source_ref,path):
        with self.store._connection(True) as c:
            actor,_=self._actor(c,token);ref,q=self._source(source_ref);self._snapshot(c,ref,q)
            item=next((m for m in q.get('media',[]) if m.get('path')==path),None)
            if item is None:raise AccessError('practice_media_not_found',404)
            if item.get('role')!='question':
                progress=self._progress(self._events(c,actor.id,ref),self.catalog.content_notice(q))
                if item.get('role')!='solution' or not progress or not progress['revealed']:
                    raise AccessError('practice_answer_withheld',403)
            raw,mime=self.catalog.asset(path)
        self.auth.authenticate(token)
        return raw,mime
