"""Authorized document snapshots, not papers, grades, publication or AI output.

The HTTP layer must never expose an arbitrary snapshot. Jobs consume this same
projection again at execution and delivery, so a queued private body is not an
authorization grant. References are real immutable question/paper/task/feedback
versions; selecting a bank question does not create a fake approved paper.
"""
from copy import deepcopy
import re
import time

from .grading import _aggregate, student_feedback_view
from .identity import AccessError
from .models import ArtifactRef, QuestionRef
from .printing import PrintingService
from .workflow import WorkflowService
from .document_display import display_flags,apply_display


def _reference(raw):
    try:
        ref=ArtifactRef.from_dict(raw)
    except (TypeError,ValueError):
        raise AccessError('invalid_document_reference') from None
    if ref.kind!='question':raise AccessError('invalid_document_reference')
    return ref


def _source(raw):
    if not isinstance(raw,dict) or not isinstance(raw.get('kind'),str):
        raise AccessError('invalid_document_source')
    kind=raw['kind']
    options={'display':display_flags(raw['display'])} if 'display' in raw else {}
    raw={k:v for k,v in raw.items() if k!='display'}
    if kind=='bank':
        if set(raw)!={'kind','question_refs'}:raise AccessError('invalid_document_source')
        rows=raw['question_refs']
        if not isinstance(rows,list) or not 1<=len(rows)<=64:raise AccessError('invalid_document_selection')
        refs=[_reference(r) for r in rows]
        if len(refs)!=len(set(refs)) or len({r.id for r in refs})!=len(refs):
            raise AccessError('duplicate_document_question')
        return dict(kind=kind,question_refs=[r.to_dict() for r in refs],**options)
    if kind not in ('paper','task') or set(raw) not in ({'kind',kind+'_id','numbers'},{'kind',kind+'_id','whole'}):
        raise AccessError('invalid_document_source')
    oid=raw[kind+'_id']
    if not isinstance(oid,str) or re.fullmatch(r'[a-f0-9]{32}',oid) is None:
        raise AccessError('invalid_document_source')
    if 'whole' in raw:
        if raw['whole'] is not True:raise AccessError('invalid_document_selection')
        return dict(kind=kind,**{kind+'_id':oid},whole=True,**options)
    numbers=raw['numbers']
    if (not isinstance(numbers,list) or not 1<=len(numbers)<=64
            or not all(isinstance(n,str) and re.fullmatch(r'[1-9][0-9]{0,3}',n) for n in numbers)
            or len(set(numbers))!=len(numbers)):
        raise AccessError('invalid_document_selection')
    return dict(kind=kind,**{kind+'_id':oid},numbers=list(numbers),**options)


def _key(number,question):
    return dict(number=number,answer=deepcopy(question['answer']),
                criteria=deepcopy(question['rubric']['criteria']),
                explanation_refs=deepcopy(question['explanation_refs']),
                knowledge_skills=list(question['skills']),primary_skill=question['primary_skill'])


class DocumentService(WorkflowService):
    def __init__(self,store,identity,printing,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if (not isinstance(printing,PrintingService) or printing.store is not store
                or printing.auth is not identity):
            raise ValueError('document_context_mismatch')
        self.printing=printing
        self.tasks,self.papers=printing.tasks,printing.papers

    def prepare(self,token,*,source,variant):
        """Server-side service boundary only; not a raw HTTP snapshot endpoint."""
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            return self._context(c,actor,source,variant)

    def render_input(self,token,*,source,variant,generated_at):
        """Freshly authorized snapshot + offline HTML, consumed by the local worker."""
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            document=self._context(c,actor,source,variant)
            return document,self._html(c,document,generated_at=generated_at)

    def _html(self,c,document,*,generated_at):
        from .document_layout import build_document_html
        from .printing import PrintError
        media={}
        explanations={}
        try:
            for section in document['sections']:
                for item in section['items']:
                    for fig in item['figure_refs']:
                        if fig['role'] not in ('question','figure'):raise PrintError('private_media_in_student_paper')
                        ref=ArtifactRef.from_dict(fig['image_ref'])
                        media[ref.token]=self.printing._media(c,ref,expected_sha=fig['sha256'])
            if document['variant']=='teacher':
                for key in document['teacher_key']:
                    for raw in key['explanation_refs']:
                        ref=ArtifactRef.from_dict(raw)
                        if ref.kind!='explanation':raise PrintError('print_explanation_unavailable')
                        ex=self.store._load(c,ref);text=ex.get('text',ex.get('explanation'))
                        if not isinstance(text,str):raise PrintError('print_explanation_unavailable')
                        entry=dict(text=text,figures=[])
                        for mr in ex.get('media_refs',[]):
                            m=ArtifactRef.from_dict(mr);media[m.token]=self.printing._media(c,m)
                            entry['figures'].append(dict(image_ref=m.to_dict(),role='figure'))
                        explanations[ref.token]=entry
            return build_document_html(document,generated_at=generated_at,media=media,explanations=explanations)
        except (OSError,KeyError,TypeError,ValueError) as error:
            if isinstance(error,PrintError):raise
            raise PrintError('document_render_input_invalid') from None

    def _context(self,c,actor,source,variant):
        source=_source(source)
        if not isinstance(variant,str) or variant not in ('student','teacher','feedback'):
            raise AccessError('invalid_document_variant')
        if 'display' in source and (actor.role!='teacher' or source['kind']=='task' or variant!='student'):
            raise AccessError('permission_denied',403)
        settings=source.get('display');task=None
        if source['kind']=='bank':
            if actor.role!='teacher' or variant=='feedback':raise AccessError('permission_denied',403)
            return self._bank(c,actor,source,variant)
        if source['kind']=='paper':
            if actor.role!='teacher' or variant=='feedback':raise AccessError('permission_denied',403)
            ctx=self.printing._teacher_source(c,actor,source['paper_id'])
            authority={}
            feedback=None
            submission=None
        else:
            if actor.role!='student' or variant=='teacher':raise AccessError('permission_denied',403)
            task=self.tasks._task(c,source['task_id'])
            recipient=self.tasks._recipient(c,actor,task)
            if not self.tasks._active_recipient(c,task,recipient):
                raise AccessError('document_binding_inactive',403)
            ctx=self.printing._student_source(c,actor,source['task_id'])
            view=self.tasks._student_view(c,actor,task)
            if variant=='student':settings=(view.get('classroom') or {}).get('settings',{}).get('student_display',view.get('student_display'))
            authority=dict(membership_version=recipient['membership_version'],task_status=task['status'],
                           related_thinking=deepcopy(view.get('related_thinking')),
                           classroom_configuration_ref=deepcopy((view.get('classroom') or {}).get('configuration_ref')))
            feedback=None
            submission=self.tasks._submission(c,task['id'],actor.id)
            if variant=='feedback':
                feedback=student_feedback_view(c,self.store,task['id'],actor.id)
                if submission is None or feedback is None:raise AccessError('document_feedback_not_released',409)
                if feedback['correction_pending']:raise AccessError('document_feedback_correction_pending',409)
        paper=ctx['paper']
        original=self.tasks._items(paper)
        selected=set(original) if source.get('whole') is True else set(source['numbers'])
        if not selected<=set(original):raise AccessError('document_item_not_found',404)
        types={row['section_id']:row['question_type'] for row in paper['blueprint']}
        sections=[]
        snapshots=[]
        for section in paper['student_paper']['sections']:
            items=[]
            for item in section['items']:
                if item['number'] not in selected:continue
                snapshot=ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
                snapshots.append(snapshot.to_dict())
                row=deepcopy(item)
                row.update(question_snapshot=snapshot.to_dict(),question_type=types[section['section_id']])
                items.append(row)
            if items:sections.append(dict(title=section['title'],items=items))
        basis=[ctx['paper_ref'].to_dict()]
        if ctx['source_ref']!=ctx['paper_ref']:basis.append(ctx['source_ref'].to_dict())
        basis.extend(snapshots)
        doc=dict(type='pdf_document_snapshot_v1',source=deepcopy(source),variant=variant,
                 title=paper['student_paper']['title'],banner=ctx['banner'],
                 instructions=deepcopy(paper['student_paper']['instructions']),
                 sections=sections,basis_refs=basis,authority=authority)
        if variant=='teacher':
            keys={QuestionRef.from_dict(row['question_ref']).token:row for row in paper['teacher_key']['items']}
            doc['teacher_key']=[]
            for section in sections:
                for item in section['items']:
                    row=keys[QuestionRef.from_dict(item['question_ref']).token]
                    q=self.store._load(c,ArtifactRef.from_dict(item['question_snapshot']))
                    doc['teacher_key'].append(dict(number=item['number'],answer=deepcopy(row['answer']),
                        criteria=deepcopy(row['criteria']),explanation_refs=deepcopy(row['explanation_refs']),
                        knowledge_skills=list(q['skills']),primary_skill=q['primary_skill']))
        if variant=='feedback':
            feedback=deepcopy(feedback)
            feedback['items']=[r for r in feedback['items'] if r['number'] in selected]
            if {r['number'] for r in feedback['items']}!=selected:
                raise AccessError('document_feedback_incomplete',409)
            feedback.update(_aggregate(feedback['items']))
            doc['feedback']=feedback
            doc['basis_refs'].extend([submission.to_dict(),feedback['grading_ref']])
        if variant=='student':apply_display(self,c,actor,doc,settings,paper=paper,task=task)
        return doc

    def _bank(self,c,actor,source,variant):
        items=[]
        teacher=[]
        for number,raw in enumerate(source['question_refs'],1):
            expected=_reference(raw)
            current,q=self.papers.questions._owned(c,actor,expected.id)
            if expected!=current:raise AccessError('document_question_changed',409)
            if q.get('status')!='confirmed':raise AccessError('document_question_not_confirmed',409)
            typ=q['question_type']
            items.append(dict(number=str(number),question_ref=deepcopy(q['ref']),question_snapshot=expected.to_dict(),
                              stem=q['stem'],options=deepcopy(q['options']),figure_refs=deepcopy(q['figure_refs']),
                              points=q['rubric']['max_score'],question_type=typ,
                              answer_area=dict(kind='choice' if typ in ('choice','multiple_choice','judgment') else 'written',
                                               lines=2 if typ in ('number','linear_expression') else 6)))
            if variant=='teacher':teacher.append(_key(str(number),q))
        doc=dict(type='pdf_document_snapshot_v1',source=deepcopy(source),variant=variant,
                 title='题库选题资料',banner='题库确认版本，不代表完整试卷复核或发布许可',instructions=[],
                 sections=[dict(title='选定题目',items=items)],basis_refs=deepcopy(source['question_refs']),authority={})
        if variant=='teacher':doc['teacher_key']=teacher
        if variant=='student':apply_display(self,c,actor,doc,source.get('display'))
        return doc
