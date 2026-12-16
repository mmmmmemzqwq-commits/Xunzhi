"""Atomic roster evidence and binding closure; never an academic judgment."""
from copy import deepcopy
from .identity import AccessError
from .models import ArtifactRef


class PointsLifecycle:
    def _roster_members(self,c,cid):
        return [dict(student_id=r['student_id'],membership_version=r['version'],joined_at=r['joined_at'],
            display_name=r['display_name'],account_enabled=not bool(r['disabled'])) for r in c.execute('''
            SELECT m.student_id,m.version,m.joined_at,a.display_name,a.disabled FROM ict_memberships m
            JOIN ict_accounts a ON a.id=m.student_id WHERE m.class_id=? AND m.state='active'
            AND a.role='student' ORDER BY m.student_id''',(cid,))]

    def capture_class_roster(self,c,cid,*,transition=None,created=False):
        """Internal only, using the SAME connection as the canonical class write."""
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(cid,)).fetchone()
        if cl is None:raise AccessError('not_found',404)
        oid='point-roster-'+cid;existing=self._objects(c,'point_roster',cid);previous,old=existing[0] if existing else (None,None)
        members=self._roster_members(c,cid);now=self._now()
        same=bool(old and old.get('roster_schema')==2 and old['members']==members and old['class_status']==cl['status'])
        if same and transition is None:return previous
        if old and old.get('coverage'):
            coverage=deepcopy(old['coverage'])
        elif old:
            first=c.execute("SELECT version,digest FROM ict_revisions WHERE kind='point_roster' AND object_id=? ORDER BY version LIMIT 1",(oid,)).fetchone()
            initial=self.store._load(c,ArtifactRef('point_roster',oid,first['version'],first['digest']))
            coverage=dict(started_at=initial['recorded_at'],complete_since_creation=False,origin='legacy_observation',gaps=[])
        else:coverage=dict(started_at=cl['created'] if created else now,complete_since_creation=bool(created),origin='instrumented_creation' if created else 'first_observation',gaps=[])
        if old and old.get('roster_schema')==2 and not same and transition is None:
            coverage['gaps'].append(now)
        event=deepcopy(transition) if transition is not None else dict(kind='observed_state',occurred_at=now)
        payload=dict(type='point_roster',class_id=cid,owner_id=cl['owner_id'],class_status=cl['status'],roster_schema=2,
            class_created_at=cl['created'],members=members,recorded_at=now,coverage=coverage,transition=event,
            previous_roster_ref=previous.to_dict() if previous else None)
        return self._point_save(c,'point_roster',oid,payload)

    def close_point_binding(self,c,cid,student_id,membership_version,*,actor_id,reason):
        """Cancel unconfirmed candidates, not earned money or approved promises."""
        cl=c.execute('SELECT * FROM ict_classes WHERE id=?',(cid,)).fetchone()
        member=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(cid,student_id)).fetchone()
        if cl is None or member is None:raise AccessError('points_binding_missing',409)
        if cl['status']=='active' and member['state']=='active' and member['version']==membership_version:
            raise AccessError('points_binding_not_closed',409)
        for ref,p in self._claim_rows(c,cid):
            if p['student_id']==student_id and p['membership_version']<=membership_version and not p['point_entry_ref'] and p['status'] not in ('rejected','cancelled'):
                code=reason if p['membership_version']==membership_version else 'prior_closed_binding_cleanup'
                self._change_claim(c,ref,p,status='cancelled',reason_codes=[code],closed_at=self._now(),closed_membership_version=p['membership_version'],closure_observed_by_membership_version=membership_version)
        # No wallet/shortfall calculation here: even invalid legacy numeric data
        # or negative balances must never turn a leave into a permission gate.
        self._expire_redemptions(c,cid,student_id)
        for ref,p in self._student_redemptions(c,cid,student_id):
            if p['membership_version']<=membership_version and p['status']=='pending':
                code=reason if p['membership_version']==membership_version else 'prior_closed_binding_cleanup'
                self._redemption_change(c,ref,p,'cancelled',actor_id,code,closed_at=self._now(),closure_observed_by_membership_version=membership_version)
        for sr,source in self._objects(c,'point_source',cid):
            if source['student_id']!=student_id or source['membership_version']>membership_version:continue
            oid='processing-'+sr.id
            if not c.execute("SELECT 1 FROM ict_objects WHERE kind='point_evaluation' AND object_id=?",(oid,)).fetchone():continue
            _,p=self._current(c,'point_evaluation',oid)
            if p.get('purpose')=='source_processing' and p.get('status')=='pending':
                p.update(status='closed',reason_code=reason if source['membership_version']==membership_version else 'prior_closed_binding_cleanup',recorded_at=self._now())
                self._point_save(c,'point_evaluation',oid,p)
