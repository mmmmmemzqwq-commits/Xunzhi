"""Private, deterministic evidence projections. No mastery or scheduling writes."""
import json

from content_catalog import content_hash, exposure_key
from learning_store import _json, _require
from learning_assessment import daily_practice, policy


def content_available(c, session):
    q=session['snapshot']; ref=session['question_ref']
    try:
        valid=(q['ref']==ref and content_hash(q)==ref['content_hash']
               and exposure_key(q)==q['exposure_key'] and q['pool']=='practice'
               and q['evaluation_only'] is False)
    except (KeyError,ValueError,TypeError):
        valid=False
    blocked=c.execute('SELECT 1 FROM l_content_blocks WHERE question_ref_json=?',(_json(ref),)).fetchone()
    return valid and not blocked


def repeated_round(c,session):
    return bool(session.get('item_id') and c.execute('''SELECT 1 FROM l_items i JOIN l_rounds r ON r.id=i.round_id
        WHERE i.id=? AND r.restarted_from IS NOT NULL''',(session['item_id'],)).fetchone())


def previous_exposure(c, learner, session):
    """Known prior actions/help only; never invent grades for legacy records."""
    if repeated_round(c,session):return True
    source=c.execute("SELECT 1 FROM l_commands WHERE learner=? AND operation IN ('bridge_session','bridge_source_evidence') AND json_extract(response_json,'$.id')=? AND json_extract(response_json,'$.source_exposed')=1",(learner,session['id'])).fetchone()
    if source:return True
    matches=c.execute('''SELECT s.id FROM l_sessions s JOIN l_events e ON e.session_id=s.id
        WHERE s.learner=? AND s.id<>? AND
        (s.question_ref_json=? OR s.instance_id=? OR s.exposure_key=?)
        AND e.outcome='accepted' AND e.kind IN ('attempt','hint_request','reveal_request') LIMIT 1''',
        (learner,session['id'],_json(session['question_ref']),session['instance_id'],session['exposure_key'])).fetchone()
    if matches: return True
    for source in session['snapshot'].get('source_refs',[]):
        if not source.get('qid') or not source.get('content_hash'): continue
        found=c.execute('''SELECT 1 FROM d_tasks t JOIN d_groups g ON g.id=t.group_id
            WHERE g.learner=? AND t.question_id=? AND t.content_hash=? AND
            (EXISTS(SELECT 1 FROM d_attempts a WHERE a.task_id=t.id AND a.learner=?) OR
             EXISTS(SELECT 1 FROM d_exposures x WHERE x.task_id=t.id AND x.learner=?)) LIMIT 1''',
            (learner,source['qid'],source['content_hash'],learner,learner)).fetchone()
        if found: return True
    return False


def empty_daily_retry():
    return dict(consecutive_wrong=0,familiarity=None,assessment_event_id=None)


def daily_retry_state(c,session):
    row=c.execute('''SELECT payload_json FROM l_events WHERE session_id=? AND outcome='accepted'
                     AND kind IN ('attempt','hint_request','reveal_request') ORDER BY client_seq DESC LIMIT 1''',
                  (session['id'],)).fetchone()
    return json.loads(row[0])['facts'].get('daily_retry',empty_daily_retry()) if row else empty_daily_retry()


def project(c, session, through_seq=None):
    if through_seq is not None:
        _require(type(through_seq) is int and through_seq>=0,'Invalid evidence watermark')
    rows=c.execute('SELECT * FROM l_events WHERE session_id=? AND (? IS NULL OR server_seq<=?) ORDER BY client_seq',
                   (session['id'],through_seq,through_seq)).fetchall()
    first=latest=None; first_facts={}; evidence=[]; help_ids=[]; help_level='none'; self_report=False
    consumed=[]; terminal_kind=None
    for row in rows:
        consumed.append(row['client_seq'])
        if row['outcome']!='accepted': continue
        record=json.loads(row['payload_json']); payload,facts=record['input'],record['facts']
        if facts.get('post_finish'): continue
        evidence.append(row['event_id'])
        if row['kind']=='attempt':
            attempt={'event_id':row['event_id'],'answer':payload['answer'],
                     'steps':payload.get('steps',''),'grading':facts['grading']}
            if first is None: first=attempt; first_facts=facts
            latest=attempt
        elif row['kind'] in ('hint_request','reveal_request'):
            help_ids.append(row['event_id'])
            if row['kind']=='reveal_request': help_level='answer'
            elif help_level=='none': help_level='hint'
        elif row['kind']=='self_report': self_report=True
        if facts.get('terminal'):
            terminal_kind=row['kind']; break
    contiguous=consumed==list(range(1,len(consumed)+1))
    receipt_ids={r[0] for r in c.execute('SELECT event_id FROM l_help_receipts WHERE session_id=?',(session['id'],))}
    if not contiguous or not set(help_ids)<=receipt_ids: help_level='unknown'
    valid=content_available(c,session)
    grade=first['grading'] if first else {'status':'unsupported','correct':None}
    subjective=policy(c,session)['assessment_mode']=='self'
    if subjective:
        if first:first=dict(first,grading={'status':'unsupported','correct':None})
        if latest:latest=dict(latest,grading={'status':'unsupported','correct':None})
    objective=grade['correct'] if grade['status']=='graded' and valid and terminal_kind!='skip' and not subjective else None
    # Retain every rule comparison in the original record, but do not turn an
    # answer submitted after help into a scored daily result or mastery signal.
    assisted=daily_practice(c,session) and first_facts.get('help_before_attempt',False)
    if assisted:objective=None
    source='rule_check' if objective is not None else 'assisted_rule_check' if assisted and grade['status']=='graded' and valid else 'student_report' if self_report else 'unknown'
    seen=bool(first_facts.get('already_seen',False))
    independent=(objective is True and not seen and not first_facts.get('help_before_attempt',False)
                 and contiguous and help_level!='unknown' and terminal_kind!='skip')
    return dict(first_attempt=first,latest_attempt=latest,help_level=help_level,objective_result=objective,
                verification_source=source,independent_pass=bool(independent),already_seen=seen,
                evidence_event_ids=evidence)


def project_session(store, learner, session_id, *, through_seq=None):
    with store.storage.db() as c:
        store._owner(c,learner)
        return project(c,store._session(c,learner,session_id),through_seq)
