"""Minimal financial selectors and read-only consequences, not teaching access."""
from .identity import AccessError
from .models import identifier

COMMITTED=frozenset(('approved','funds_review_required','fulfilled','refunded'))


class PointsBilling:
    def billing_classes(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            if actor.role=='teacher':
                rows=c.execute('SELECT x.*,a.display_name AS teacher_name FROM ict_classes x JOIN ict_accounts a ON a.id=x.owner_id WHERE x.owner_id=? ORDER BY x.created,x.id',(actor.id,)).fetchall()
            else:
                rows=c.execute('''SELECT x.*,a.display_name AS teacher_name,m.state AS binding_state FROM ict_memberships m
                    JOIN ict_classes x ON x.id=m.class_id JOIN ict_accounts a ON a.id=x.owner_id
                    WHERE m.student_id=? ORDER BY x.created,x.id''',(actor.id,)).fetchall()
            items=[]
            for row in rows:
                current=row['status']=='active' and (actor.role=='teacher' or row['binding_state']=='active')
                items.append(dict(id=row['id'],name=row['name'],status=row['status'],teacher_name=row['teacher_name'],billing_only=not current,can_new_activity=current))
            return dict(items=items,server_time=self._now())

    def billing_accounts(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            financial={p['student_id'] for _,p in self._entries(c,class_id)}|{p['student_id'] for _,p in self._objects(c,'point_redemption',class_id) if p['status'] in COMMITTED}
            items=[]
            for row in c.execute('''SELECT m.student_id,m.state,a.display_name,a.disabled FROM ict_memberships m
                JOIN ict_accounts a ON a.id=m.student_id WHERE m.class_id=? AND a.role='student' ORDER BY m.student_id''',(class_id,)):
                current=cl['status']=='active' and row['state']=='active' and not row['disabled']
                if not current and row['student_id'] not in financial:continue
                items.append(dict(student_id=row['student_id'],display_name=row['display_name'],current_member=current,billing_only=not current,can_adjust=current or not self.manual_only))
            return dict(items=items)

    def exit_preview(self,token,class_id,*,student_id=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,class_id)
            if actor.role=='student':
                if student_id is not None and student_id!=actor.id:raise AccessError('not_found',404)
                student_id=actor.id
            elif student_id is None:raise AccessError('points_preview_subject_required')
            try:identifier(student_id)
            except ValueError:raise AccessError('invalid_student_id') from None
            m=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(class_id,student_id)).fetchone()
            if m is None:raise AccessError('not_found',404)
            if actor.role=='teacher' and (cl['status']!='active' or m['state']!='active'):self._target(c,cl,student_id,history=True)
            try:balance=self._balance(c,class_id,student_id);balance_status='ok'
            except AccessError as error:
                if error.code!='points_integer_overflow':raise
                balance=None;balance_status=error.code
            claims=[p for _,p in self._claim_rows(c,class_id) if p['student_id']==student_id and p['membership_version']<=m['version'] and not p['point_entry_ref'] and p['status'] not in ('rejected','cancelled')]
            requests=[(r,p) for r,p in self._student_redemptions(c,class_id,student_id) if p['expires_at']>self._now()]
            pending=sum(p['status']=='pending' and p['membership_version']<=m['version'] for _,p in requests)
            promises=[dict(id=r.id,status=p['status'],cost=p['cost'],reward_name=p['reward_name'],expires_at=p['expires_at']) for r,p in requests if p['status'] in ('approved','funds_review_required')]
            return dict(class_id=class_id,student_id=student_id,can_leave=m['state']=='active' and (actor.role=='student' or cl['status']=='active'),
                balance=balance,balance_status=balance_status,pending_claims_cancelled=len(claims),pending_redemptions_cancelled=pending,
                approved_commitments=promises,earned_points_retained=True,stops_new_automatic_awards=True,requires_teacher_approval_to_leave=False)

    def processing_state(self,token,class_id,*,student_id=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,class_id)
            if actor.role=='student':
                if student_id is not None and student_id!=actor.id:raise AccessError('not_found',404)
                student_id=actor.id
            if student_id is not None:
                if actor.role=='teacher':self._target(c,cl,student_id,history=True)
                current=cl['status']=='active' and any(m['student_id']==student_id for m in self._members(c,class_id))
            else:current=cl['status']=='active'
            pending=0
            for sr,source in self._objects(c,'point_source',class_id):
                if student_id is not None and source['student_id']!=student_id or not self._source_context_valid(c,source):continue
                _,evaluation=self._evaluation(c,sr.id);oid='processing-'+sr.id
                status=self._current(c,'point_evaluation',oid)[1] if c.execute("SELECT 1 FROM ict_objects WHERE kind='point_evaluation' AND object_id=?",(oid,)).fetchone() else None
                if not evaluation or evaluation['source_ref']!=sr.to_dict() or status and status.get('status')=='pending':pending+=1
            return dict(class_id=class_id,student_id=student_id,status='closed' if not current else 'pending' if pending else 'synced',
                pending_count=pending,does_not_confirm_award=True)
