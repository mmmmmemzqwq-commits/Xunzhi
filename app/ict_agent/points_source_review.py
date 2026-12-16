"""Explicit financial resolution of revised evidence, never an academic edit."""
import uuid
from .identity import AccessError,audit
from .points_common import signed_integer,reason_text,MAX_INTEGER

class PointsSourceReview:
    def resolve_source_review(self,token,class_id,claim_id,*,expected_ref,expected_source_ref,decision,reason,command_id,signed_delta=None):
        self._require_legacy_points()
        reason=reason_text(reason)
        if decision not in ('keep','reverse','adjust') or decision!='adjust' and signed_delta is not None:raise AccessError('invalid_points_source_resolution')
        if decision=='adjust':signed_integer(signed_delta)
        request=dict(class_id=class_id,claim_id=claim_id,expected_ref=expected_ref,expected_source_ref=expected_source_ref,decision=decision,reason=reason,signed_delta=signed_delta)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            prior=self._prior(c,actor,command_id,'points_source_resolve',request)
            if prior:return prior
            ref,p=self._current(c,'point_claim',claim_id)
            if p['class_id']!=class_id:raise AccessError('not_found',404)
            self._expected(expected_ref,ref);sr,source=self._current(c,'point_source',p['source_ref']['id']);self._expected(expected_source_ref,sr)
            if p.get('checked_source_ref')!=sr.to_dict():raise AccessError('points_source_review_changed',409)
            if not p['point_entry_ref'] or not p['source_review_required']:raise AccessError('points_source_review_not_pending',409)
            self._target(c,cl,p['student_id'],history=True)
            if decision=='reverse' and p.get('source_review_reversal_entry_ref'):raise AccessError('points_grant_already_reversed',409)
            delta=0 if decision=='keep' else -p['signed_delta'] if decision=='reverse' else signed_delta
            if abs(self._balance(c,class_id,p['student_id'])+delta)>MAX_INTEGER:raise AccessError('points_integer_overflow',409)
            oid=uuid.uuid4().hex
            review=self._point_save(c,'point_evaluation','resolution-'+oid,dict(type='point_evaluation',purpose='source_review_resolution',class_id=class_id,
                actor_id=actor.id,claim_ref=ref.to_dict(),source_ref=sr.to_dict(),original_entry_ref=p['point_entry_ref'],decision=decision,signed_delta=delta,reason=reason,occurred_at=self._now()))
            changes=dict(source_review_required=False,review_resolved_source_ref=sr.to_dict(),source_review_resolution_ref=review.to_dict())
            if decision!='keep':
                seq=max((v['sequence'] for _,v in self._entries(c,class_id)),default=0)+1
                entry=self._point_save(c,'point_entry','resolution-entry-'+oid,dict(type='point_entry',class_id=class_id,student_id=p['student_id'],membership_version=p['membership_version'],actor_id=actor.id,
                    claim_ref=ref.to_dict(),source_ref=sr.to_dict(),resolution_ref=review.to_dict(),original_entry_ref=p['point_entry_ref'],signed_delta=delta,contribution_delta=delta,
                    category='source_review_reversal' if decision=='reverse' else 'source_review_adjustment',sequence=seq,reason=reason,occurred_at=self._now(),period_at=p['occurred_at']))
                changes['review_adjustment_entry_ref']=entry.to_dict()
                if decision=='reverse':changes['source_review_reversal_entry_ref']=entry.to_dict()
            new,p=self._change_claim(c,ref,p,**changes);self._reconcile_redemptions(c,class_id,p['student_id']);result=self._claim_view(new,p)
            self._remember(c,actor,command_id,'points_source_resolve',request,result);audit(c,actor.id,'points_source_review_resolved',self._now(),class_id=class_id,target_id=claim_id);return result
