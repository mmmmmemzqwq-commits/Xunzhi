"""Durable rule claims, three-valued groups, optional quota and append-only awards."""
from copy import deepcopy
from datetime import datetime,timedelta
from .identity import AccessError,audit
from .models import ArtifactRef
from .store import _hash
from .points_common import SHANGHAI,MAX_INTEGER,reason_text
from .points_conditions import outcome

class PointsClaims:
    def _claim_rows(self,c,cid):return self._objects(c,'point_claim',cid)

    def _claim_view(self,ref,p):
        keys=('class_id','student_id','rule_ref','source_ref','signed_delta','status','sequence','reason_codes','source_review_required','point_entry_ref')
        extra=('checked_source_ref','source_review_resolution_ref','review_adjustment_entry_ref','source_review_reversal_entry_ref')
        return dict(id=ref.id,claim_ref=ref.to_dict(),**{k:deepcopy(p[k]) for k in keys},**{k:deepcopy(p[k]) for k in extra if k in p})

    def _change_claim(self,c,ref,p,**changes):
        if all(p.get(k)==v for k,v in changes.items()):return ref,p
        p=deepcopy(p);p.update(changes,updated_at=self._now());new=self._point_save(c,'point_claim',ref.id,p);return new,p

    def _ensure_claim(self,c,sref,source,rref,rule):
        oid='claim-'+_hash([source['class_id'],rref.id,source['student_id'],source['source_key']])
        found=next(((r,p) for r,p in self._claim_rows(c,source['class_id']) if r.id==oid),None)
        if found:return found
        seq=max((p['sequence'] for _,p in self._claim_rows(c,source['class_id'])),default=0)+1
        r=rule['rule'];payload=dict(type='point_claim',class_id=source['class_id'],student_id=source['student_id'],membership_version=source['membership_version'],
            rule_ref=rref.to_dict(),source_ref=sref.to_dict(),source_key=source['source_key'],occurred_at=source['occurred_at'],signed_delta=r['signed_delta'],
            status='observing',sequence=seq,reason_codes=[],source_review_required=False,point_entry_ref=None,created_at=self._now(),updated_at=self._now(),
            stack_key='group:'+r['stack_group'] if r['stack_group'] else 'rule:'+rref.id)
        return self._point_save(c,'point_claim',oid,payload),payload

    def _evaluation(self,c,sid):
        row=c.execute("SELECT 1 FROM ict_objects WHERE kind='point_evaluation' AND object_id=?",('eval-'+sid,)).fetchone()
        return self._current(c,'point_evaluation','eval-'+sid) if row else (None,None)

    def _evaluate_source(self,c,sref,source,*,explicit=False):
        if self.manual_only:return
        cid=source['class_id'];_,old=self._evaluation(c,sref.id);groups={}
        for raw in source['rule_refs']:
            rr=ArtifactRef.from_dict(raw);rp=self.store._load(c,rr);r=rp['rule'];key='group:'+r['stack_group'] if r['stack_group'] else 'rule:'+rr.id
            groups.setdefault(key,[]).append((rr,rp))
        output={};valid=source['valid'] and self._source_context_valid(c,source)
        for key,candidates in groups.items():
            ranked=sorted(candidates,key=lambda pair:(-pair[1]['rule']['priority'],pair[1]['created_seq'],pair[0].id))
            previous=(old or {}).get('groups',{}).get(key,{})
            settled=[p for _,p in self._claim_rows(c,cid) if p['source_key']==source['source_key'] and p['student_id']==source['student_id'] and p['stack_key']==key and p['point_entry_ref']]
            locked=settled[0]['rule_ref']['id'] if settled else None if explicit else previous.get('winner_rule_id')
            results={r.id:outcome(p['rule'],source) for r,p in ranked};unknown=any(v is None for v in results.values())
            fresh_winner=None if unknown else next((r.id for r,_ in ranked if results[r.id] is True),None)
            winner=locked or fresh_winner
            output[key]=dict(candidate_refs=[r.to_dict() for r,_ in ranked],winner_rule_id=winner,state='source_invalid' if not valid else 'group_pending' if unknown else 'selected' if winner else 'not_eligible')
            for rr,rp in ranked:
                ref,p=self._ensure_claim(c,sref,source,rr,rp)
                if p['point_entry_ref']:
                    changed_basis=not source['valid'] or unknown or results[rr.id] is not True or fresh_winner is not None and fresh_winner!=rr.id
                    reviewed=p.get('review_resolved_source_ref')==sref.to_dict()
                    self._change_claim(c,ref,p,checked_source_ref=sref.to_dict(),source_review_required=p['source_review_required'] or changed_basis and not reviewed)
                    continue
                _,current=self._rule_owned(c,cid,rr.id)
                if current['status']=='deleted':
                    self._change_claim(c,ref,p,status='cancelled',reason_codes=['rule_deleted']);continue
                if p['status']=='rejected' and not explicit or p['status']=='cancelled' and p['reason_codes']!=['source_invalid'] and not explicit:continue
                updates=dict(source_ref=sref.to_dict(),source_review_required=False)
                if explicit:updates.update(rule_ref=rr.to_dict(),signed_delta=rp['rule']['signed_delta'])
                if not valid:updates.update(status='cancelled',reason_codes=['source_invalid'])
                elif unknown:updates.update(status='group_pending',reason_codes=['facts_not_public_or_complete'])
                elif rr.id!=winner:updates.update(status='not_selected' if winner else 'not_eligible',reason_codes=['another_rule_selected' if winner else 'conditions_not_met'])
                elif results[rr.id] is not True:updates.update(status='cancelled',reason_codes=['source_invalid'])
                elif p['status'] not in ('pending','settled','blocked') or explicit:updates.update(status='ready',reason_codes=['conditions_met'])
                self._change_claim(c,ref,p,**updates)
        payload=dict(type='point_evaluation',class_id=cid,source_ref=sref.to_dict(),groups=output)
        if old!=payload:self._point_save(c,'point_evaluation','eval-'+sref.id,payload)

    def _claim_context(self,c,p):
        try:sref,source=self._current(c,'point_source',p['source_ref']['id'])
        except AccessError:return False
        return bool(source['valid'] and self._source_context_valid(c,source) and sref.to_dict()==p['source_ref'])

    def _bucket(self,when):
        dt=datetime.fromtimestamp(when,SHANGHAI);return dt.date().isoformat(),(dt.date()-timedelta(days=dt.weekday())).isoformat()

    def _fits_quota(self,c,cid,oid,p):
        rp=self.store._load(c,ArtifactRef.from_dict(p['rule_ref']));limits=rp['rule']['limits'];day,week=self._bucket(p['occurred_at'])
        used=[v for r,v in self._claim_rows(c,cid) if r.id!=oid and v['student_id']==p['student_id'] and v['rule_ref']['id']==p['rule_ref']['id'] and (v['point_entry_ref'] or v['status']=='pending')]
        daily=[v for v in used if self._bucket(v['occurred_at'])[0]==day];weekly=[v for v in used if self._bucket(v['occurred_at'])[1]==week]
        for name,value in [('max_awards_per_student',len(used)+1),('per_day_count',len(daily)+1),('per_week_count',len(weekly)+1)]:
            if limits[name] is not None and value>limits[name]:return False
        sign='positive' if p['signed_delta']>=0 else 'negative'
        for prefix,rows in [('daily',daily),('weekly',weekly)]:
            cap=limits[prefix+'_'+sign]
            if cap is not None:
                total=sum(abs(v['signed_delta']) for v in rows if (v['signed_delta']>=0)==(p['signed_delta']>=0))+abs(p['signed_delta'])
                if total>cap:return False
        return True

    def _settle_claim(self,c,ref,p):
        if p['point_entry_ref']:return ref,p
        cid=p['class_id'];sid=p['student_id'];delta=p['signed_delta']
        capacity=self._entry_capacity_reason(c,cid,sid,delta,delta,p['occurred_at'])
        if capacity:return self._change_claim(c,ref,p,status='blocked',reason_codes=[capacity])
        oid='award-'+ref.id
        if c.execute("SELECT 1 FROM ict_objects WHERE kind='point_entry' AND object_id=?",(oid,)).fetchone():raise AccessError('points_settlement_inconsistent',409)
        rp=self.store._load(c,ArtifactRef.from_dict(p['rule_ref']));seq=max((v['sequence'] for _,v in self._entries(c,cid)),default=0)+1
        entry=dict(type='point_entry',class_id=cid,student_id=sid,membership_version=p['membership_version'],actor_id=rp['owner_id'],claim_ref=ref.to_dict(),rule_ref=p['rule_ref'],source_ref=p['source_ref'],
            signed_delta=delta,contribution_delta=delta,category='automatic_rule',sequence=seq,reason='按教师规则「'+rp['rule']['name']+'」记账',occurred_at=self._now(),period_at=p['occurred_at'])
        er=self._point_save(c,'point_entry',oid,entry);new,p=self._change_claim(c,ref,p,status='settled',point_entry_ref=er.to_dict(),checked_source_ref=p['source_ref'],reason_codes=['teacher_rule_settled'])
        if hasattr(self,'_reconcile_redemptions'):self._reconcile_redemptions(c,cid,sid)
        audit(c,rp['owner_id'],'points_rule_settled',self._now(),class_id=cid,target_id=ref.id);return new,p

    def _rebalance_claims(self,c,cid):
        if self.manual_only:return
        # A newer trusted source is not proof of invalid work. Re-evaluate it
        # before releasing a reservation, including maintenance from another
        # student's read, so arrival order cannot steal an earlier queue slot.
        refresh={}
        for _,p in self._claim_rows(c,cid):
            sr,source=self._current(c,'point_source',p['source_ref']['id'])
            if p.get('checked_source_ref',p['source_ref'])!=sr.to_dict():refresh[sr.id]=(sr,source)
        for sr,source in refresh.values():self._evaluate_source(c,sr,source)
        for ref,p in sorted(self._claim_rows(c,cid),key=lambda pair:pair[1]['sequence']):
            if p['point_entry_ref'] or p['status'] in ('rejected','cancelled','not_selected','not_eligible'):continue
            _,current=self._rule_owned(c,cid,p['rule_ref']['id'])
            if current['status']=='deleted':self._change_claim(c,ref,p,status='cancelled',reason_codes=['rule_deleted']);continue
            if not self._claim_context(c,p):self._change_claim(c,ref,p,status='cancelled',reason_codes=['source_invalid']);continue
            if p['status'] not in ('ready','blocked'):continue
            if not self._fits_quota(c,cid,ref.id,p):self._change_claim(c,ref,p,status='blocked',reason_codes=['configured_quota_blocked']);continue
            rule=self.store._load(c,ArtifactRef.from_dict(p['rule_ref']))['rule']
            if rule['requires_confirmation']:self._change_claim(c,ref,p,status='pending',reason_codes=['teacher_confirmation_required'])
            else:self._settle_claim(c,ref,p)

    def _cancel_rule_claims(self,c,cid,rid):
        for ref,p in self._claim_rows(c,cid):
            if p['rule_ref']['id']==rid and not p['point_entry_ref']:self._change_claim(c,ref,p,status='cancelled',reason_codes=['rule_deleted'])

    def claims(self,token,class_id,*,student_id=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);self._class(c,actor,class_id)
            if actor.role=='student':
                if student_id is not None and student_id!=actor.id:raise AccessError('not_found',404)
                student_id=actor.id
            self._drain_sources(c,class_id,student_id=student_id)
            self._rebalance_claims(c,class_id)
            return dict(items=[self._claim_view(r,p) for r,p in sorted(self._claim_rows(c,class_id),key=lambda x:x[1]['sequence']) if student_id is None or p['student_id']==student_id])

    def _teacher_claim_action(self,token,class_id,claim_id,*,expected_ref,command_id,reject=False,reason=None):
        self._require_legacy_points()
        if reject:reason=reason_text(reason)
        request=dict(class_id=class_id,claim_id=claim_id,expected_ref=expected_ref,reject=reject,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_claim_action',request)
            if prior:return prior
            ref,p=self._current(c,'point_claim',claim_id)
            if p['class_id']!=class_id:raise AccessError('not_found',404)
            self._expected(expected_ref,ref);sr,source=self._current(c,'point_source',p['source_ref']['id']);self._evaluate_source(c,sr,source);ref,p=self._current(c,'point_claim',claim_id);self._expected(expected_ref,ref)
            if p['status']!='pending' or not self._claim_context(c,p):raise AccessError('points_claim_not_confirmable',409)
            if reject:ref,p=self._change_claim(c,ref,p,status='rejected',reason_codes=['teacher_rejected'],rejection_reason=reason)
            else:ref,p=self._settle_claim(c,ref,p)
            self._rebalance_claims(c,class_id);result=self._claim_view(ref,p);self._remember(c,actor,command_id,'points_claim_action',request,result);return result

    def confirm_claim(self,token,class_id,claim_id,*,expected_ref,command_id):return self._teacher_claim_action(token,class_id,claim_id,expected_ref=expected_ref,command_id=command_id)
    def reject_claim(self,token,class_id,claim_id,*,expected_ref,reason,command_id):return self._teacher_claim_action(token,class_id,claim_id,expected_ref=expected_ref,command_id=command_id,reject=True,reason=reason)
