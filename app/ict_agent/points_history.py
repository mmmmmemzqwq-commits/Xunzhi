"""Versioned point rankings, projected through current financial authority."""
import uuid
from copy import deepcopy
from datetime import datetime,timedelta
from .identity import AccessError,audit
from .models import ArtifactRef
from .points_common import timestamp,SHANGHAI,MAX_INTEGER
from .points_history_roster import inside,roster_evidence
from .points_billing import COMMITTED
from .store import _hash


def history_period(raw,now):
    if not isinstance(raw,dict) or set(raw)!={'kind','starts_at','ends_at'} or raw['kind'] not in ('week','month','fixed','all'):
        raise AccessError('invalid_points_history_period')
    kind=raw['kind'];start=float(timestamp(raw['starts_at']))
    if start>now:raise AccessError('points_history_period_in_future')
    if kind=='all':
        if start!=0 or raw['ends_at'] is not None:raise AccessError('invalid_points_history_period')
        end=None
    else:
        end=float(timestamp(raw['ends_at']))
        if end<=start:raise AccessError('invalid_points_history_period')
        if kind in ('week','month'):
            try:
                dt=datetime.fromtimestamp(start,SHANGHAI)
                if (dt.hour,dt.minute,dt.second,dt.microsecond)!=(0,0,0,0):raise ValueError()
                if kind=='week':
                    if dt.weekday()!=0 or end!=(dt+timedelta(days=7)).timestamp():raise ValueError()
                else:
                    following=dt.replace(year=dt.year+1,month=1) if dt.month==12 else dt.replace(month=dt.month+1)
                    if dt.day!=1 or end!=following.timestamp():raise ValueError()
            except (ValueError,OverflowError,OSError):raise AccessError('invalid_points_history_period') from None
    return dict(kind=kind,starts_at=start,ends_at=end,timezone='Asia/Shanghai')


class PointsHistory:
    def _history_ref(self,c,oid,version=None):
        row=c.execute("SELECT version,digest FROM ict_revisions WHERE kind='point_evaluation' AND object_id=? "+
            ('ORDER BY version DESC LIMIT 1' if version is None else 'AND version=?'),(oid,) if version is None else (oid,version)).fetchone()
        return ArtifactRef('point_evaluation',oid,row['version'],row['digest']) if row else None

    def _history_snapshot(self,c,cl,period,actor):
        self._ensure_roster(c,cl);evidence=roster_evidence(self,c,cl,period);cid=cl['id']
        entries=[(r,p) for r,p in self._entries(c,cid) if inside(period,p['period_at'])]
        entries.sort(key=lambda row:(row[1]['sequence'],row[0].id))
        # Explicit zero awards/corrections are real contribution records. Currency
        # fulfillment/refund, however, cannot create later-period participation.
        people=set(evidence['participants'])|{p['student_id'] for _,p in entries if p['contribution_delta']!=0 or p['category'] not in ('redemption_fulfillment','redemption_refund')};scores={sid:0 for sid in people}
        for _,p in entries:
            if p['student_id'] in scores:scores[p['student_id']]+=p['contribution_delta']
        for value in scores.values():self._exact_total(value,contribution=True)
        oid='point-history-'+_hash([cid,period]);previous=self._history_ref(c,oid);old=self.store._load(c,previous) if previous else None
        signature=_hash(dict(period=period,entries=[r.to_dict() for r,_ in entries],rosters=[r.to_dict() for r in evidence['roster_refs']],
            audits=evidence['audits'],coverage=evidence['coverage']))
        if old and old['input_digest']==signature:return previous,old
        aliases={r['student_id']:r['alias'] for r in old['rows']} if old else {};rows=[];last=None;rank=0
        for i,sid in enumerate(sorted(people,key=lambda sid:(-scores[sid],sid)),1):
            if scores[sid]!=last:rank=i
            name=evidence['names'].get(sid)
            if name is None:
                account=c.execute('SELECT display_name FROM ict_accounts WHERE id=?',(sid,)).fetchone();name=account['display_name'] if account else '原班级学员'
            rows.append(dict(student_id=sid,display_name=name,contribution=scores[sid],rank=rank if evidence['coverage']['complete'] else None,
                alias=aliases.get(sid) or uuid.uuid4().hex,participated=True));last=scores[sid]
        p=dict(type='point_evaluation',purpose='historical_board',class_id=cid,period=period,input_digest=signature,rows=rows,
            coverage=evidence['coverage'],entry_refs=[r.to_dict() for r,_ in entries],roster_refs=[r.to_dict() for r in evidence['roster_refs']],
            lifecycle_audit_ids=[r['id'] for r in evidence['audits']],recorded_at=self._now(),previous_board_ref=previous.to_dict() if previous else None)
        ref=self._point_save(c,'point_evaluation',oid,p)
        audit(c,actor.id,'points_history_version_created',self._now(),class_id=cid,target_id=oid)
        return ref,p

    def history(self,token,class_id,*,period,version=None):
        period=history_period(period,self._now())
        if version is not None and (type(version) is not int or not 1<=version<=MAX_INTEGER):raise AccessError('invalid_points_history_version')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);cl=self._class(c,actor,class_id);_,policy=self._policy(c,cl)
            oid='point-history-'+_hash([class_id,period])
            if version is None:ref,p=self._history_snapshot(c,cl,period,actor)
            else:
                ref=self._history_ref(c,oid,version)
                if ref is None:raise AccessError('not_found',404)
                p=self.store._load(c,ref)
            if p.get('purpose')!='historical_board' or p.get('class_id')!=class_id or p['period']!=period:raise AccessError('not_found',404)
            active={m['student_id'] for m in self._members(c,class_id)} if cl['status']=='active' else set()
            own_only=actor.role=='student' and (actor.id not in active or not policy['settings']['show_to_students'])
            rows=p['rows']
            if actor.role=='teacher':
                financial={e['student_id'] for _,e in self._entries(c,class_id)}|{r['student_id'] for _,r in self._objects(c,'point_redemption',class_id) if r['status'] in COMMITTED}
                rows=[r for r in rows if r['student_id'] in active|financial]
            if own_only:rows=[next((r for r in rows if r['student_id']==actor.id),dict(student_id=actor.id,display_name=actor.display_name,contribution=0,rank=None,participated=False))]
            items=[]
            for r in rows:
                self._exact_total(r['contribution'],contribution=True)
                item={k:deepcopy(r[k]) for k in ('contribution','rank','participated')}
                if actor.role=='teacher' or r['student_id'] in active or r['student_id']==actor.id:
                    item.update(student_id=r['student_id'],display_name=r['display_name'])
                else:item.update(row_key=r['alias'],display_name='已离班学员')
                items.append(item)
            versions=[dict(version=r['version'],recorded_at=self.store._load(c,ArtifactRef('point_evaluation',oid,r['version'],r['digest']))['recorded_at']) for r in c.execute(
                "SELECT version,digest FROM ict_revisions WHERE kind='point_evaluation' AND object_id=? ORDER BY version",(oid,))]
            return dict(class_id=class_id,board_ref=ref.to_dict(),period=deepcopy(period),coverage=deepcopy(p['coverage']),items=items,own_only=own_only,
                versions=versions,is_latest=ref.version==versions[-1]['version'],updated_at=p['recorded_at'],method='class_points_not_academic_mastery')
