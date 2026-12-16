"""Session-level scoring policy; content snapshots and hashes stay immutable."""
import hashlib
import json
import time


def question_assessment(question):
    return 'auto' if question['question_type'] in ('choice','judgment','multiple_choice') else 'self'


DAILY_POLICY='daily_practice_retry_v1'


def daily_practice(c,session,*,enable=False):
    if not session.get('item_id'):return False
    if c.execute('SELECT 1 FROM l_commands WHERE learner=? AND operation=? AND request_id=?',
                 (session['learner'],DAILY_POLICY,session['id'])).fetchone():return True
    if not enable or session['state']!='open':return False
    item=c.execute('''SELECT r.stage,i.reason_json FROM l_items i JOIN l_rounds r ON r.id=i.round_id
                      WHERE i.id=? AND r.learner=?''',(session['item_id'],session['learner'])).fetchone()
    # A practice planner may call a baseline or scheduled review a "check".
    # Real explicit assessment checks are not converted by their URL or stage.
    return bool(item and item['stage']=='daily' and (
        session['mode']=='practice' or json.loads(item['reason_json']).get('code') in ('baseline','due_review')))


def freeze_daily_practice(c,session):
    if not daily_practice(c,session,enable=True):return
    text=json.dumps({'version':1,'planned_mode':session['mode']},sort_keys=True,separators=(',',':'))
    c.execute('INSERT OR IGNORE INTO l_commands VALUES(?,?,?,?,?,?,?)',
              (session['learner'],DAILY_POLICY,session['id'],hashlib.sha256(text.encode()).hexdigest(),200,text,time.time()))


def _base_policy(c,session):
    row=c.execute("SELECT response_json FROM l_commands WHERE learner=? AND operation='assessment_policy' AND request_id=?",
                  (session['learner'],session['id'])).fetchone()
    if row:return json.loads(row[0])
    # Finished pre-upgrade sessions keep their original evidence and frozen summaries.
    legacy=session['state']!='open'
    mode=('self' if session['snapshot']['grading']['kind']=='manual' else 'auto') if legacy else question_assessment(session['snapshot'])
    return dict(version=1 if legacy else 2,assessment_mode=mode,
                workflow_mode=session['mode'] if legacy or mode=='auto' else 'practice')


def policy(c,session,*,enable_daily=False):
    base=_base_policy(c,session)
    return {**base,'workflow_mode':'practice'} if daily_practice(c,session,enable=enable_daily) else base


def freeze(c,session,*,new=False):
    value=_base_policy(c,session)
    if value['version']==1:return value
    value=dict(value,switched=not new,previous_mode=session['mode'],reason='paper_self_assessment_v2')
    text=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
    c.execute("INSERT OR IGNORE INTO l_commands VALUES(?,?,?,?,?,?,?)",
              (session['learner'],'assessment_policy',session['id'],hashlib.sha256(text.encode()).hexdigest(),200,text,time.time()))
    return policy(c,session)
