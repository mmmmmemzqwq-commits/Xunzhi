"""Ordered append-only event transactions; no HTTP routes or scheduler here."""
from datetime import datetime
import hashlib
import json
import uuid

from learning_grading import evaluate_answer
from learning_assessment import daily_practice, policy, freeze, question_assessment
from learning_clock import current_day
from learning_evidence import content_available, daily_retry_state, empty_daily_retry, previous_exposure
from learning_store import StoreError, _json, _id, _require
from storage import today
import time

KINDS={'attempt','self_report','finish','skip','hint_request','reveal_request'}
LEVELS={'all_correct','method_correct','partial','cannot'}


def _receipt(event, status, consumed, next_seq, data, *, rejected=False, expected=None):
    r=dict(event_id=event.get('event_id'),status=status,outcome='rejected' if rejected else 'accepted',
           sequence_consumed=consumed,next_client_seq=next_seq,data=data)
    if expected is not None: r['expected_client_seq']=expected
    return r


def _failure(event, status, message, next_seq=None, expected=None):
    error=StoreError(status,message)
    error.receipt=_receipt(event,status,False,next_seq,{'error':message},rejected=True,expected=expected)
    raise error


def _validate(event):
    _require(isinstance(event,dict) and set(event)=={'event_id','session_id','client_seq','kind','payload','occurred_at'},'Invalid event fields')
    _require(_id(event['event_id']) and _id(event['session_id']) and type(event['client_seq']) is int
             and 1<=event['client_seq']<=2**31-1,'Invalid event identity/sequence')
    _require(isinstance(event['kind'],str) and event['kind'] in KINDS,'Unknown event kind')
    _require(isinstance(event['occurred_at'],str) and len(event['occurred_at'])<=64,'Invalid event time')
    try:
        occurred=datetime.fromisoformat(event['occurred_at'].replace('Z','+00:00'))
        _require(occurred.tzinfo is not None,'Event time needs timezone')
    except ValueError as exc: raise StoreError(400,'Invalid event time') from exc
    _require(len(_json(event).encode('utf-8'))<=18000,'Event too large')
    p=event['payload']; kind=event['kind']; _require(isinstance(p,dict),'Invalid event payload')
    if kind=='attempt':
        _require(set(p) in ({'answer'},{'answer','steps'}) and isinstance(p['answer'],(str,list)),'Invalid attempt fields')
        answer=p['answer']
        _require((isinstance(answer,str) and len(answer)<=4000) or
                 (isinstance(answer,list) and len(answer)<=26 and all(isinstance(v,str) and len(v)<=40 for v in answer)), 'Answer too long')
        _require(isinstance(p.get('steps',''),str) and len(p.get('steps',''))<=4000,'Steps too long')
    elif kind=='self_report':
        _require(set(p)=={'level'} and isinstance(p['level'],str) and p['level'] in LEVELS,'Invalid self report')
    elif kind=='hint_request':
        _require(set(p)=={'level'} and type(p['level']) is int and 1<=p['level']<=3,'Invalid hint level')
    elif kind=='skip':
        _require(set(p)=={'reason'} and isinstance(p['reason'],str) and 0<len(p['reason'].strip())<=1000,'Skip reason required')
    else:
        _require(not p,'Unexpected event payload')


def _decide(c, session, event):
    """Return status/data/private facts, without writes or private answer content."""
    kind,p=event['kind'],event['payload']; sid=session['id']; terminal=session['state']!='open'
    assessment=policy(c,session); mode=assessment['workflow_mode']; subjective=assessment['assessment_mode']=='self'
    daily=daily_practice(c,session)
    facts={'post_finish':terminal,'assessment_mode':assessment['assessment_mode']}; data={'saved':True}; status=200
    available=content_available(c,session)
    if kind in ('finish','skip') and terminal:
        return 200,{'terminal_event_id':session['terminal_event_id'],'already_finished':True},facts
    if session['state']=='skipped' or (terminal and (daily or mode=='check' or question_assessment(session['snapshot'])=='self') and kind=='attempt'):
        return 409,{'error':'Session is terminal; answer changes are not allowed'},facts
    if kind in ('hint_request','reveal_request'):
        if c.execute('SELECT 1 FROM l_content_blocks WHERE question_ref_json=?',(_json(session['question_ref']),)).fetchone():
            return 409,{'error':'题目已暂停，未发放帮助；请继续下一题。'},facts
        if mode=='check' and not terminal:
            return 403,{'error':'Check content is withheld until finish'},facts
        q=session['snapshot']
        if not available or (kind=='hint_request' and len(q.get('hints',[]))<p['level']):
            _failure(event,503,'Requested content is not available',session['last_client_seq']+1)
        data={'granted':True,'kind':'hint' if kind=='hint_request' else 'answer'}
        if kind=='hint_request': data['level']=p['level']
        if daily and not subjective:
            facts['daily_retry']=data['daily_retry']=empty_daily_retry()
    elif kind=='attempt':
        facts['grading']=evaluate_answer(session['snapshot'],p['answer']) if available and not subjective else {'status':'unsupported','correct':None}
        facts['content_available']=available
        facts['already_seen']=previous_exposure(c,session['learner'],session)
        facts['help_before_attempt']=bool(c.execute('SELECT 1 FROM l_help_receipts WHERE session_id=? LIMIT 1',(sid,)).fetchone())
        # T07 may publish this current-selection verdict; check receipts never contain it.
        if mode=='practice' and facts['grading']['status']=='graded': data['correct']=facts['grading']['correct']
        if daily and not subjective:
            retry=empty_daily_retry()
            if (facts['grading']['correct'] is False and not facts['already_seen']
                    and not facts['help_before_attempt']):
                previous=daily_retry_state(c,session)
                count=previous['consecutive_wrong']+1
                anchor=event['event_id'] if count==2 else previous['assessment_event_id']
                retry.update(consecutive_wrong=count,familiarity='unfamiliar',assessment_event_id=anchor)
            facts['daily_retry']=data['daily_retry']=retry
    elif kind=='self_report':
        if mode=='check' and not terminal:
            return 403,{'error':'Finish the check before self reporting'},facts
        if mode=='practice' and terminal:
            return 409,{'error':'Practice self report is already frozen'},facts
        if mode=='practice' and not c.execute("SELECT 1 FROM l_help_receipts WHERE session_id=? AND kind='answer'",(sid,)).fetchone():
            return 409,{'error':'Reveal the answer before self reporting'},facts
        if c.execute("SELECT 1 FROM l_events WHERE session_id=? AND kind='self_report' AND outcome='accepted'",(sid,)).fetchone():
            return 409,{'error':'Self report already recorded'},facts
    elif kind=='finish':
        if not c.execute("SELECT 1 FROM l_events WHERE session_id=? AND kind='attempt' AND outcome='accepted'",(sid,)).fetchone():
            return 409,{'error':'An attempt is required before finish'},facts
        if subjective:
            if (not c.execute("SELECT 1 FROM l_help_receipts WHERE session_id=? AND kind='answer'",(sid,)).fetchone()
                or not c.execute("SELECT 1 FROM l_events WHERE session_id=? AND kind='self_report' AND outcome='accepted'",(sid,)).fetchone()):
                return 409,{'error':'Reveal and self report before finish'},facts
        facts['terminal']=True; facts['content_available_at_finish']=available
        data={'terminal_event_id':event['event_id'],'finished':True}
    elif kind=='skip':
        facts['terminal']=True; data={'terminal_event_id':event['event_id'],'skipped':True}
    return status,data,facts


def _append(store, c, learner, event):
    try:
        store._owner(c,learner)
        _validate(event)
        session=store._session(c,learner,event['session_id'])
    except StoreError as exc:
        _failure(event if isinstance(event,dict) else {},exc.status,str(exc))
    expected=session['last_client_seq']+1
    digest=hashlib.sha256(_json(event).encode()).hexdigest()
    old=c.execute('SELECT * FROM l_events WHERE event_id=?',(event['event_id'],)).fetchone()
    if old:
        if old['learner']!=learner or old['session_id']!=session['id'] or old['payload_hash']!=digest:
            _failure(event,409,'Event id already used with different content',expected,expected)
        return json.loads(old['response_json'])
    if event['client_seq']!=expected:
        _failure(event,409,'Event sequence conflict or gap',expected,expected)
    freeze(c,session)
    status,data,facts=_decide(c,session,event)
    rejected=status>=400
    receipt=_receipt(event,status,True,expected+1,data,rejected=rejected)
    c.execute('''INSERT INTO l_events(event_id,learner,session_id,client_seq,kind,payload_json,payload_hash,
        outcome,response_status,response_json,occurred_at,received_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
        (event['event_id'],learner,session['id'],event['client_seq'],event['kind'],_json({'input':event['payload'],'facts':facts}),
         digest,receipt['outcome'],status,_json(receipt),event['occurred_at'],time.time()))
    if not rejected and event['kind'] in ('hint_request','reveal_request'):
        c.execute('INSERT INTO l_help_receipts VALUES(?,?,?,?,?,?,?,?)',
            (uuid.uuid4().hex,learner,session['id'],event['event_id'],'hint' if event['kind']=='hint_request' else 'answer',
             event['payload'].get('level'),session['question_ref']['content_hash'],time.time()))
    c.execute('UPDATE l_sessions SET last_client_seq=? WHERE id=?',(event['client_seq'],session['id']))
    if not rejected and facts.get('terminal'):
        state='skipped' if event['kind']=='skip' else 'finished'
        c.execute('UPDATE l_sessions SET state=?,terminal_event_id=?,finished_day=? WHERE id=?',
                  (state,event['event_id'],current_day(c,learner,today()),session['id']))
    return receipt


def append_event(store, learner, event, *, connection=None):
    if connection is None:
        with store.storage.db(write=True) as c:
            return append_event(store,learner,event,connection=c)
    _require(connection.in_transaction,'Event composition requires an active transaction')
    savepoint='event_'+uuid.uuid4().hex
    connection.execute('SAVEPOINT '+savepoint)
    try:
        result=_append(store,connection,learner,event)
        connection.execute('RELEASE '+savepoint)
        return result
    except Exception:
        connection.execute('ROLLBACK TO '+savepoint)
        connection.execute('RELEASE '+savepoint)
        raise
