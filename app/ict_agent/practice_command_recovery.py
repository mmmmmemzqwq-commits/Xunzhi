"""Read-only classification of the original teacher command against current authority."""
from .identity import AccessError
from .practice_evidence_http import fields

TARGET={'class_id','learner_id','observation_ref'}
BASE=TARGET|{'expected_grant_ref','expected_draft_ref','expected_release_ref'}
DRAFT=BASE|{'mapping','rubric','criteria_scores','teacher_comment','review_reason'}
RELEASE=BASE|{'confirmed'}


def assessment_status(service,token,operation,command_id,instance_id,request):
    if operation not in ('draft','release'):raise AccessError('invalid_practice_command_operation')
    fields(request,DRAFT if operation=='draft' else RELEASE)
    if instance_id!=service.evidence.practice.instance_id:raise AccessError('practice_command_instance_changed',409)
    if not isinstance(request['expected_grant_ref'],dict):raise AccessError('invalid_practice_grant')
    raw=dict(request)
    if operation=='draft':
        if not isinstance(raw['review_reason'],str):raise AccessError('practice_review_reason_required')
        raw['review_reason']=raw['review_reason'].strip()
    elif raw['confirmed'] is not True:raise AccessError('explicit_practice_release_required')
    with service.store._connection(True) as c:
        actor=service.auth.require_in_transaction(c,token,role='teacher')
        _,_,_,_,_,_,draft,_,release=service._context(c,actor,raw['class_id'],raw['learner_id'],raw['observation_ref'],raw['expected_grant_ref'])
        dr,gr=service._revision(draft,release);dr=dr.to_dict() if dr else None;gr=gr.to_dict() if gr else None
        prior=service._prior(c,actor,command_id,'practice_review_draft' if operation=='draft' else 'practice_release',raw)
        if prior:
            matches=(prior['draft_ref']==dr and prior['published_ref']==gr) if operation=='draft' else (prior['grading_ref']==gr and raw['expected_draft_ref']==dr)
            status='confirmed_current' if matches else 'superseded'
        else:status='retry_original' if raw['expected_draft_ref']==dr and raw['expected_release_ref']==gr else 'superseded'
        out=dict(schema_version=1,command_id=command_id,status=status)
        if status=='confirmed_current':out['result']=dict(draft_ref=dr,published_ref=gr) if operation=='draft' else dict(grading_ref=gr)
        return out
