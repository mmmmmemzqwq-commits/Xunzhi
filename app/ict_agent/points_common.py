"""Dedicated point-domain authority and immutable data, not learning judgments."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from .identity import AccessError,audit
from .models import ArtifactRef,identifier
from .questions import _text
from .store import _embedded_refs,_validate_payload
from .workflow import WorkflowService

MAX_INTEGER=2**53-1
SHANGHAI=timezone(timedelta(hours=8))
DEFAULT_SETTINGS=dict(period='week',starts_at=None,ends_at=None,show_to_students=True)


def signed_integer(value):
    if type(value) is not int or abs(value)>MAX_INTEGER:raise AccessError('invalid_points_integer')
    return value


def timestamp(value):
    import math
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=253402300799:
        raise AccessError('invalid_points_time')
    return value


def reason_text(value):
    if not _text(value,2000) or not value.strip():raise AccessError('points_reason_required')
    return value.strip()


class PointsCommon(WorkflowService):
    def _require_legacy_points(self):
        if self.manual_only:raise AccessError('points_manual_only',403)

    def _class(self,c,actor,cid,*,active=False):
        try:identifier(cid)
        except ValueError:raise AccessError('invalid_class_id') from None
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(cid,)).fetchone()
        if cl is None:raise AccessError('not_found',404)
        if actor.role=='teacher':
            if cl['owner_id']!=actor.id:raise AccessError('not_found',404)
        elif actor.role=='student':
            member=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(cid,actor.id)).fetchone()
            if member is None:raise AccessError('not_found',404)
            if active and member['state']!='active':raise AccessError('points_binding_inactive',403)
        else:raise AccessError('permission_denied',403)
        if active and cl['status']!='active':raise AccessError('class_archived',409)
        return cl

    def _objects(self,c,kind,cid):
        rows=c.execute('''SELECT o.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind=? AND json_extract(r.payload_json,'$.class_id')=? ORDER BY o.object_id''',(kind,cid)).fetchall()
        return [(ref,self.store._load(c,ref)) for r in rows for ref in [ArtifactRef(kind,*tuple(r))]]

    def _point_save(self,c,kind,oid,payload):
        if not kind.startswith('point_') or payload.get('type')!=kind:raise AccessError('invalid_points_record')
        _validate_payload(kind,payload)
        if kind=='point_entry':
            if self.manual_only and (payload.get('category') not in ('teacher_adjustment','redemption_fulfillment','redemption_refund') or 'manual_rule_ref' in payload):
                raise AccessError('points_manual_only',403)
            self._require_entry_capacity(c,payload)
        return self.store._insert(c,kind,oid,payload,tuple(_embedded_refs(payload)))

    def _members(self,c,cid):
        return [dict(r) for r in c.execute('''SELECT m.student_id,m.version AS membership_version,m.joined_at,a.display_name
            FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
            WHERE m.class_id=? AND m.state='active' AND a.role='student' AND a.disabled=0 ORDER BY m.student_id''',(cid,))]

    def _target(self,c,cl,sid,*,history=False):
        try:identifier(sid)
        except ValueError:raise AccessError('invalid_student_id') from None
        row=c.execute('''SELECT m.*,a.disabled,a.role FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
            WHERE m.class_id=? AND m.student_id=?''',(cl['id'],sid)).fetchone()
        if row and row['role']=='student':
            if cl['status']=='active' and row['state']=='active' and not row['disabled']:return dict(row)
            if history:
                earned=any(p['student_id']==sid for _,p in self._objects(c,'point_entry',cl['id']))
                promised=any(p['student_id']==sid and p['status'] in ('approved','funds_review_required','fulfilled','refunded') for _,p in self._objects(c,'point_redemption',cl['id']))
                if earned or promised:return dict(row)
        raise AccessError('points_target_not_available',404)

    def _account_context(self,c,token,cid,sid):
        actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,cid)
        if actor.role=='student' and actor.id!=sid:raise AccessError('not_found',404)
        # Students retain their own zero/history statement after leaving. Teachers
        # get only necessary former billing, not a revived teaching relationship.
        if actor.role=='student':
            if sid!=actor.id:raise AccessError('not_found',404)
        else:self._target(c,cl,sid,history=True)
        return actor,cl

    def _ensure_roster(self,c,cl):
        return self.capture_class_roster(c,cl['id'])

    def _policy(self,c,cl):
        rows=self._objects(c,'point_policy',cl['id'])
        if rows:return rows[0]
        ref=self._point_save(c,'point_policy','point-policy-'+cl['id'],dict(type='point_policy',class_id=cl['id'],
            settings=deepcopy(DEFAULT_SETTINGS),reason='系统默认周榜；未启用任何自动积分模板。',created_at=self._now(),updated_at=self._now(),
            roster_ref=self._ensure_roster(c,cl).to_dict(),created_by='system_default_not_teacher_decision'))
        return ref,self.store._load(c,ref)

    def _policy_view(self,ref,p):return dict(policy_ref=ref.to_dict(),settings=deepcopy(p['settings']),reason=p['reason'])

    def policy(self,token,class_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id)
            return self._policy_view(*self._policy(c,cl))

    def configure_policy(self,token,class_id,*,expected_ref,settings,reason,command_id):
        self._require_legacy_points()
        reason=reason_text(reason)
        if not isinstance(settings,dict) or set(settings)!=set(DEFAULT_SETTINGS) or settings['period'] not in ('week','month','all','fixed') or type(settings['show_to_students']) is not bool:
            raise AccessError('invalid_points_policy')
        if settings['period']=='fixed':
            start,end=timestamp(settings['starts_at']),timestamp(settings['ends_at'])
            if start>=end:raise AccessError('invalid_points_period')
        elif settings['starts_at'] is not None or settings['ends_at'] is not None:raise AccessError('invalid_points_period')
        request=dict(class_id=class_id,expected_ref=expected_ref,settings=settings,reason=reason)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._class(c,actor,class_id,active=True)
            prior=self._prior(c,actor,command_id,'points_policy',request)
            if prior:return prior
            ref,p=self._policy(c,cl);self._expected(expected_ref,ref)
            p.update(settings=deepcopy(settings),reason=reason,changed_by=actor.id,updated_at=self._now())
            new=self._point_save(c,'point_policy',ref.id,p);result=self._policy_view(new,p)
            self._remember(c,actor,command_id,'points_policy',request,result);audit(c,actor.id,'points_policy_changed',self._now(),class_id=class_id)
            return result

    def _period(self,settings):
        now=timestamp(self._now());kind=settings['period']
        try:
            dt=datetime.fromtimestamp(now,SHANGHAI);midnight=dt.replace(hour=0,minute=0,second=0,microsecond=0)
            if kind=='week':start=midnight-timedelta(days=dt.weekday());end=start+timedelta(days=7)
            elif kind=='month':
                start=midnight.replace(day=1);end=start.replace(year=start.year+1,month=1) if start.month==12 else start.replace(month=start.month+1)
            elif kind=='all':return dict(kind=kind,starts_at=0,ends_at=None,timezone='Asia/Shanghai',key='all')
            else:return dict(kind=kind,starts_at=settings['starts_at'],ends_at=settings['ends_at'],timezone='Asia/Shanghai',key='fixed:'+str(settings['starts_at'])+':'+str(settings['ends_at']))
            return dict(kind=kind,starts_at=start.timestamp(),ends_at=end.timestamp(),timezone='Asia/Shanghai',key=kind+':'+start.strftime('%Y-%m-%d'))
        except (ValueError,OverflowError,OSError):raise AccessError('points_period_out_of_range',503) from None
