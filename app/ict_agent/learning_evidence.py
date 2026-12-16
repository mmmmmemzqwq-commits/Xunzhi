"""Internal evidence adapters; callers authenticate before passing an actor ID.

Only current class bindings and actual current feedback releases can supply error
basis. This module does not call AI, infer causes, or import anonymous history.
"""
from .identity import AccessError
from .models import ArtifactRef
from .scan_context import photo_review_valid
from .practice_assessment_basis import current_practice_grades


def learner_binding(c,owner_id,class_id,learner_id,*,expected_version=None):
    if not isinstance(learner_id,str):raise AccessError('learner_binding_required')
    row=c.execute('''SELECT m.version,x.scope_id FROM ict_classes x JOIN ict_memberships m ON m.class_id=x.id
        JOIN ict_accounts a ON a.id=m.student_id WHERE x.id=? AND x.owner_id=? AND x.status='active'
        AND m.student_id=? AND m.state='active' AND a.role='student' AND a.disabled=0''',
        (class_id,owner_id,learner_id)).fetchone()
    if row is None or (expected_version is not None and row['version']!=expected_version):
        raise AccessError('student_binding_inactive',404)
    return row


def current_answered_grades(c,store,owner_id,class_id,learner_id,*,expected_version=None):
    """Current, released teacher marks on answered items; no suggestions or blanks."""
    member=learner_binding(c,owner_id,class_id,learner_id,expected_version=expected_version)
    records={}
    for task in c.execute('''SELECT t.id FROM ict_tasks t JOIN ict_task_recipients r ON r.task_id=t.id
        WHERE t.class_id=? AND t.owner_id=? AND r.student_id=? AND r.membership_version=?
        ORDER BY t.published,t.id''',(class_id,owner_id,learner_id,member['version'])).fetchall():
        released=c.execute('''SELECT grading_kind,grading_id,grading_version,grading_digest FROM ict_feedback_releases
            WHERE task_id=? AND student_id=? ORDER BY release_version DESC LIMIT 1''',(task['id'],learner_id)).fetchone()
        if released is None:continue
        ref=ArtifactRef(*tuple(released))
        row=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(ref.kind,ref.id)).fetchone()
        if row is None or row[0]!=ref.version:continue  # A pending correction withdraws old error basis.
        p=store._load(c,ref)
        if p.get('type')!='teacher_grading' or p.get('task_id')!=task['id'] or p.get('learner_id')!=learner_id:continue
        submission=c.execute('''SELECT submission_kind,submission_id,submission_version,submission_digest FROM ict_task_submissions
            WHERE task_id=? AND student_id=? ORDER BY submission_version DESC LIMIT 1''',(task['id'],learner_id)).fetchone()
        if submission is None or p.get('submission_ref')!=ArtifactRef(*tuple(submission)).to_dict():continue
        for raw in p['items']:
            item_ref=ArtifactRef.from_dict(raw['grading_ref']);item=store._load(c,item_ref)
            current=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(item_ref.kind,item_ref.id)).fetchone()
            if (current and current[0]==item_ref.version and item.get('type')=='teacher_item_grade'
                    and item.get('learner_id')==learner_id and item.get('task_id')==task['id']
                    and item.get('scope_id')==member['scope_id'] and item.get('confirmed') is True
                    and item.get('feedback_released') is True and item.get('invalidated') is False
                    and item.get('grading_state') in ('correct','incorrect','partial') and photo_review_valid(c,store,item)):
                records[item_ref]=item
    records.update({ref:p for ref,p in current_practice_grades(c,store,owner_id,class_id,learner_id,member).items()
        if p.get('confirmed') is True and p.get('grading_state') in ('correct','incorrect','partial')})
    return member,records


def current_confirmed_errors(c,store,owner_id,class_id,learner_id,*,expected_version=None):
    member,records=current_answered_grades(c,store,owner_id,class_id,learner_id,expected_version=expected_version)
    return member,{r:p for r,p in records.items() if p['grading_state'] in ('incorrect','partial')}


def confirmed_error_basis(c,store,owner_id,class_id,learner_id,source_error_refs,*,expected_version=None):
    if not isinstance(source_error_refs,list) or not 1<=len(source_error_refs)<=256:
        raise AccessError('confirmed_error_references_required')
    try:refs=tuple(ArtifactRef.from_dict(raw) for raw in source_error_refs)
    except ValueError:raise AccessError('invalid_confirmed_error_reference') from None
    if len(set(refs))!=len(refs) or any(ref.kind!='grading' for ref in refs):raise AccessError('invalid_confirmed_error_reference')
    member,records=current_confirmed_errors(c,store,owner_id,class_id,learner_id,expected_version=expected_version)
    if not set(refs)<=set(records):raise AccessError('confirmed_error_basis_changed',409)
    return member,{r:records[r] for r in refs}
