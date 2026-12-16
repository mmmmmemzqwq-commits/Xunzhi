"""Known binding intervals and explicit gaps, never fabricated legacy cycles."""
from .models import ArtifactRef


def inside(period,when):
    return period['starts_at']<=when and (period['ends_at'] is None or when<period['ends_at'])


def overlaps(period,start,end):
    return (period['ends_at'] is None or start<period['ends_at']) and (end is None or end>period['starts_at'])


def roster_evidence(service,c,cl,period):
    cid=cl['id'];oid='point-roster-'+cid
    refs=[ArtifactRef('point_roster',oid,r['version'],r['digest']) for r in c.execute(
        "SELECT version,digest FROM ict_revisions WHERE kind='point_roster' AND object_id=? ORDER BY version",(oid,))]
    rows=[service.store._load(c,r) for r in refs];bindings={};names={};versions={};expected=set();reasons=set();previous=None;archived_at=None
    event_names={'class_created':'class_created','joined':'class_joined','rejoined':'class_joined','leave':'member_leave','remove':'member_remove','archived':'class_archived'}
    for ref,p in zip(refs,rows):
        when=p['recorded_at'];event=p.get('transition') or {};kind=event.get('kind');actor=event.get('actor_id')
        if kind in event_names:expected.add((event_names[kind],actor,event.get('occurred_at',when)))
        current=set()
        for member in p['members']:
            sid=member['student_id'];version=member['membership_version'];key=(sid,version);current.add(key)
            names.setdefault(sid,member['display_name']);versions[sid]=max(versions.get(sid,0),version)
            b=bindings.setdefault(key,dict(student_id=sid,starts_at=member['joined_at'],ends_at=None,join_order=None,end_order=None))
            new=event.get('new_member')
            if kind in ('joined','rejoined') and new and new['student_id']==sid and new['version']==version:b['join_order']=ref.version
        for label in ('old_member','new_member'):
            m=event.get(label)
            if m:versions[m['student_id']]=max(versions.get(m['student_id'],0),m['version'])
        old=event.get('old_member')
        if kind in ('leave','remove') and old:
            key=(old['student_id'],old['version'])
            if key in bindings:bindings[key].update(ends_at=event.get('occurred_at',when),end_order=ref.version)
        if p.get('class_status')=='archived' and archived_at is None:archived_at=event.get('occurred_at',when)
        if previous:
            old_keys={(m['student_id'],m['membership_version']) for m in previous['members']}
            missing=old_keys-current
            if kind not in ('leave','remove','archived'):
                for key in missing:
                    if key in bindings:bindings[key].update(ends_at=when,end_order=ref.version)
            if kind=='observed_state' and (old_keys!=current or previous.get('class_status','active')!=p.get('class_status','active')):
                if overlaps(period,previous['recorded_at'],when):reasons.add('untracked_roster_interval')
        previous=p
    participants=set()
    for b in bindings.values():
        end=b['ends_at']
        if archived_at is not None:end=min(end,archived_at) if end is not None else archived_at
        normal=overlaps(period,b['starts_at'],end)
        real_zero_length=(end==b['starts_at'] and b['join_order'] is not None and
            (b['end_order'] is None or b['join_order']<b['end_order']) and inside(period,b['starts_at']))
        if normal or real_zero_length:participants.add(b['student_id'])
    if not rows:reasons.add('roster_evidence_missing');started=None
    else:
        first=rows[0];complete_creation=first.get('coverage',{}).get('complete_since_creation') is True
        started=cl['created'] if complete_creation else first['recorded_at']
        if not complete_creation and period['starts_at']<started:reasons.add('pre_instrumentation_coverage')
    # Class audit is authoritative even when a legacy standalone writer omitted
    # points hooks. Do not reconstruct its overwritten membership cycles.
    events=[]
    for r in c.execute("SELECT id,event,actor_id,target_id,occurred FROM ict_audit WHERE class_id=? ORDER BY id",(cid,)):
        if r['event'] not in event_names.values() or not inside(period,r['occurred']):continue
        events.append(dict(r))
        if (r['event'],r['actor_id'],r['occurred']) not in expected:reasons.add('missing_lifecycle_roster_evidence')
    for m in c.execute('SELECT * FROM ict_memberships WHERE class_id=?',(cid,)):
        when=m['joined_at'] if m['state']=='active' else m['ended_at']
        if m['version']>versions.get(m['student_id'],0) and when is not None and inside(period,when):reasons.add('missing_lifecycle_roster_evidence')
    coverage=dict(complete=not reasons,reason_codes=sorted(reasons),started_at=started,source='versioned_roster_and_ledger_not_current_roster_only')
    return dict(participants=participants,names=names,coverage=coverage,roster_refs=refs,audits=events)
