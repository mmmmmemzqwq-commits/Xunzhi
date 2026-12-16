"""Explainable rule suggestions from verified records, never mastery probabilities."""
from copy import deepcopy

DEFAULT_SETTINGS=dict(independent_families=2,stable_families=3,retest_gap_seconds=86400)
LABELS=dict(unexplored='尚未探索',practicing='正在练习',independent='初步独立完成',
            stable_retest='复测表现稳定',needs_practice='需要巩固')


def independent_first(attempt):
    first=attempt.get('first_answer');events=attempt.get('events')
    context=attempt.get('independence_context')
    if context is not None and (context.get('captured') is not True or context.get('sources')):return False
    return (first not in (None,'',[]) and first==attempt.get('final_answer') and isinstance(events,list) and len(events)==1
            and attempt.get('assistance_recorded') is False and 'self_assessment' in attempt and attempt['self_assessment'] is None)


def assess_node(records,settings):
    # One attempt may support multiple skills, but never becomes two records in
    # the same skill. Question families, not successful retry count, qualify.
    rows=sorted({r['key']:r for r in records if r['has_activity']}.values(),key=lambda r:(r['occurred_at'],r['key']))
    positive=[r for r in rows if r['state']=='correct' and r['independent'] and r['family_id']]
    families={r['family_id'] for r in positive};minimum=settings['independent_families']
    errors=[r for r in rows if r['state'] in ('incorrect','partial')]
    last_error=max((r['occurred_at'] for r in errors),default=None)
    def stable(after=None):
        return (len(families)>=settings['stable_families'] and positive and any(
            r['paper_type']=='retest' and r['occurred_at']-positive[0]['occurred_at']>=settings['retest_gap_seconds']
            and (after is None or r['occurred_at']>after) for r in positive))
    milestone='stable_retest' if stable() else 'independent' if len(families)>=minimum else 'practicing' if rows else 'unexplored'
    fresh={r['family_id'] for r in positive if last_error is not None and r['occurred_at']>last_error}
    if last_error is not None and len(fresh)<minimum:state='needs_practice';reason='confirmed_error_needs_followup'
    elif stable(last_error):state='stable_retest';reason='spaced_retest_met'
    elif len(families)>=minimum:state='independent';reason='independent_threshold_met'
    elif rows:state='practicing';reason='insufficient_independent_evidence'
    else:state='unexplored';reason='no_evidence'
    return dict(state=state,state_label=LABELS[state],milestone=milestone,milestone_label=LABELS[milestone],
                independent_families=len(families),confirmed_errors=len(errors),practice_records=len(rows),
                reason_codes=[reason],evidence_keys=[r['key'] for r in rows])
