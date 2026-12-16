"""Explicit, version-checked backfill. No silent retroactive rule reassignment."""
import uuid
from copy import deepcopy
from .identity import AccessError,audit
from .models import ArtifactRef
from .store import _hash
from .points_common import reason_text
from .points_conditions import outcome

class PointsBackfill:
    def backfill_sources(self,token,class_id):
        """Teacher selection metadata only; never expose facts or raw grading bases."""
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            rows=[(r,p) for r,p in self._objects(c,'point_source',class_id) if p['valid'] and self._source_context_valid(c,p)]
            return dict(items=[dict(source_id=r.id,student_id=p['student_id'],source_type=p['source_type'],occurred_at=p['occurred_at'],task_id=p.get('task_id')) for r,p in sorted(rows,key=lambda x:(x[1]['occurred_at'],x[0].id))])

    def _backfill_stamp(self,c,cid):
        return _hash([[r.to_dict() for r,_ in self._objects(c,k,cid)] for k in ('point_rule','point_claim','point_entry')])

    def preview_backfill(self,token,class_id,*,source_ids,reason,command_id):
        self._require_legacy_points()
        reason=reason_text(reason)
        if not isinstance(source_ids,list) or not 1<=len(source_ids)<=64 or not all(isinstance(s,str) for s in source_ids) or len(source_ids)!=len(set(source_ids)):raise AccessError('invalid_points_backfill_sources')
        request=dict(class_id=class_id,source_ids=sorted(source_ids),reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_backfill_preview',request)
            if prior:return prior
            sources=[];items=[]
            for sid in sorted(source_ids):
                ref,p=self._current(c,'point_source',sid)
                if p['class_id']!=class_id or not self._source_context_valid(c,p):raise AccessError('not_found',404)
                refs=self._applicable_rules(c,p,backfill=True);sources.append(dict(source_ref=ref.to_dict(),rule_refs=[r.to_dict() for r in refs]))
                items.append(dict(source_id=sid,candidates=[dict(rule_ref=r.to_dict(),signed_delta=self.store._load(c,r)['rule']['signed_delta'],condition=outcome(self.store._load(c,r)['rule'],p)) for r in refs]))
            payload=dict(type='point_evaluation',purpose='backfill_preview',class_id=class_id,actor_id=actor.id,sources=sources,state_stamp=self._backfill_stamp(c,class_id),reason=reason,created_at=self._now())
            ref=self._point_save(c,'point_evaluation','backfill-'+uuid.uuid4().hex,payload);result=dict(preview_ref=ref.to_dict(),items=items,applied=False)
            self._remember(c,actor,command_id,'points_backfill_preview',request,result);return result

    def apply_backfill(self,token,class_id,preview_id,*,expected_ref,confirmed,command_id):
        self._require_legacy_points()
        if confirmed is not True:raise AccessError('points_backfill_confirmation_required')
        request=dict(class_id=class_id,preview_id=preview_id,expected_ref=expected_ref,confirmed=confirmed)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_backfill_apply',request)
            if prior:return prior
            ref,p=self._current(c,'point_evaluation',preview_id)
            if p.get('purpose')!='backfill_preview' or p['class_id']!=class_id or p['actor_id']!=actor.id:raise AccessError('not_found',404)
            self._expected(expected_ref,ref)
            if p['state_stamp']!=self._backfill_stamp(c,class_id):raise AccessError('points_backfill_state_changed',409)
            for item in p['sources']:
                raw=ArtifactRef.from_dict(item['source_ref']);current,source=self._current(c,'point_source',raw.id)
                if current!=raw or not self._source_context_valid(c,source):raise AccessError('points_backfill_source_changed',409)
            for item in p['sources']:
                source=self.store._load(c,ArtifactRef.from_dict(item['source_ref']));source.update(rule_refs=deepcopy(item['rule_refs']),backfill_ref=ref.to_dict())
                sr=self._point_save(c,'point_source',item['source_ref']['id'],source);self._evaluate_source(c,sr,source,explicit=True)
            self._rebalance_claims(c,class_id);result=dict(preview_ref=ref.to_dict(),applied=True)
            self._remember(c,actor,command_id,'points_backfill_apply',request,result);audit(c,actor.id,'points_explicit_backfill',self._now(),class_id=class_id,target_id=ref.id);return result
