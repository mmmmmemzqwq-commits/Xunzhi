"""Closed declarative predicates; unknown/private facts are not false or success."""
import math
from copy import deepcopy
from .identity import AccessError
from .questions import _text
from .points_common import signed_integer,timestamp,MAX_INTEGER

LIMITS=('max_awards_per_student','per_day_count','per_week_count','daily_positive','weekly_positive','daily_negative','weekly_negative')
TRIGGERS=('task_submitted','unit_completed','feedback_released','classroom_participation','reflection_confirmed','weekly_review_confirmed')
BOOL_FIELDS={'full_unit','teacher_confirmed','feedback_public','has_learning_refs','linked_completed_unit'}
GRADE_FIELDS={'correct_count','graded_count','score_ratio'}
FIELDS=BOOL_FIELDS|GRADE_FIELDS
RULE_FIELDS={'name','description','mode','trigger','signed_delta','enabled','starts_at','ends_at','student_ids','task_ids','conditions','requires_confirmation','limits','stack_group','priority'}

def number(v):return type(v) in (int,float) and math.isfinite(v) and abs(v)<=MAX_INTEGER

def normalize_rule(raw):
    if not isinstance(raw,dict) or set(raw)!=RULE_FIELDS:raise AccessError('invalid_points_rule_fields')
    r=deepcopy(raw)
    if not _text(r['name'],80) or not r['name'].strip() or not _text(r['description'],2000,empty=True):raise AccessError('invalid_points_rule_text')
    if r['mode'] not in ('manual','automatic') or r['trigger'] not in (('manual',) if r['mode']=='manual' else TRIGGERS):raise AccessError('invalid_points_trigger')
    signed_integer(r['signed_delta']);signed_integer(r['priority'])
    if type(r['enabled']) is not bool or type(r['requires_confirmation']) is not bool:raise AccessError('invalid_points_rule_flags')
    for k in ('starts_at','ends_at'):
        if r[k] is not None:timestamp(r[k])
    if r['starts_at'] is not None and r['ends_at'] is not None and r['starts_at']>=r['ends_at']:raise AccessError('invalid_points_rule_period')
    for k in ('student_ids','task_ids'):
        if not isinstance(r[k],list) or len(r[k])>256 or not all(isinstance(s,str) for s in r[k]) or len(r[k])!=len(set(r[k])):raise AccessError('invalid_points_rule_scope')
        r[k]=sorted(r[k])
    if r['stack_group'] is not None and (not _text(r['stack_group'],80) or not r['stack_group'].strip()):raise AccessError('invalid_points_stack_group')
    if not isinstance(r['limits'],dict) or set(r['limits'])!=set(LIMITS):raise AccessError('invalid_points_rule_limits')
    for v in r['limits'].values():
        if v is not None and (type(v) is not int or not 0<=v<=MAX_INTEGER):raise AccessError('invalid_points_rule_limits')
    if not isinstance(r['conditions'],list) or len(r['conditions'])>16:raise AccessError('invalid_points_conditions')
    for p in r['conditions']:
        if not isinstance(p,dict) or set(p)!={'field','op','value'} or not isinstance(p['field'],str) or not isinstance(p['op'],str) or p['field'] not in FIELDS or p['op'] not in ('eq','ne','gt','gte','lt','lte'):raise AccessError('invalid_points_condition')
        if p['field'] in BOOL_FIELDS:
            if type(p['value']) is not bool or p['op'] not in ('eq','ne'):raise AccessError('invalid_points_condition')
        elif not number(p['value']):raise AccessError('invalid_points_condition')
    r['name']=r['name'].strip();return r

def validate_facts(facts,available):
    if not isinstance(facts,dict) or not set(facts)<=FIELDS or not isinstance(available,list) or not all(isinstance(k,str) for k in available) or len(available)!=len(set(available)) or not set(available)<=set(facts):raise AccessError('invalid_points_facts')
    for k,v in facts.items():
        if k in BOOL_FIELDS and type(v) is not bool or k in GRADE_FIELDS and not number(v):raise AccessError('invalid_points_facts')
        if k in ('correct_count','graded_count') and (type(v) is not int or v<0) or k=='score_ratio' and not 0<=v<=1:raise AccessError('invalid_points_facts')

def outcome(rule,source):
    unknown=False;facts=source['facts'];available=set(source['available_fields'])
    for p in rule['conditions']:
        key=p['field']
        if key not in available or key in GRADE_FIELDS and ('feedback_public' not in available or facts.get('feedback_public') is not True):
            unknown=True;continue
        a,b=facts[key],p['value'];op=p['op'];ok=(a==b if op=='eq' else a!=b if op=='ne' else a>b if op=='gt' else a>=b if op=='gte' else a<b if op=='lt' else a<=b)
        if not ok:return False
    return None if unknown else True
