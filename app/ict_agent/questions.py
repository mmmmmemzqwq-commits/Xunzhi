"""Teacher-local curation with real rubric/mapping/source revision edges.

This is a human workflow, not a simulated A5 response or a global bank approval.
All reads below are teacher-only; student papers use paper_checks' public DTO.
"""
from copy import deepcopy
import math
from fractions import Fraction
import re
import time
from types import SimpleNamespace
import uuid

from learning_grading import evaluate_answer
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef,identifier
from .store import _hash,_json
from .workflow import WorkflowService
from .question_adoption import EDITABLE,prepare

CONTENT_FIELDS=frozenset({'stem','question_type','options','answer','explanation','skills','primary_skill',
    'family_id','variant_kind','difficulty','estimated_minutes','rubric','grading'})
REVIEW_CHECKS=frozenset({'content','answer','knowledge','rubric','source_usage'})
TYPES=frozenset({'number','linear_expression','choice','multiple_choice','judgment','written'})


def _text(value,limit,*,empty=False):
    return (isinstance(value,str) and (empty or bool(value.strip())) and len(value)<=limit
            and all(ord(ch)>=32 or ch in '\n\r\t' for ch in value)
            and not any(0xD800<=ord(ch)<=0xDFFF for ch in value))


def _number(v,*,positive=False):
    return type(v) in (int,float) and math.isfinite(v) and (v>0 if positive else v>=0)


def _content(raw):
    if not isinstance(raw,dict) or not set(raw)<=CONTENT_FIELDS:raise AccessError('unknown_question_fields')
    try:_json(raw)
    except ValueError:raise AccessError('invalid_question_content') from None
    out=deepcopy(raw)
    defaults=dict(options=[],answer='',explanation='',skills=[],primary_skill=None,family_id=None,
                  variant_kind=None,difficulty=None,estimated_minutes=None,rubric=None,grading={'kind':'manual'})
    for k,v in defaults.items():out.setdefault(k,v)
    if (not _text(out.get('stem'),30000) or not isinstance(out.get('question_type'),str)
            or out['question_type'] not in TYPES):raise AccessError('invalid_question_content')
    if (not _text(out['explanation'],30000,empty=True) or not isinstance(out['skills'],list)
            or not all(isinstance(x,str) for x in out['skills']) or len(set(out['skills']))!=len(out['skills'])
            or len(out['skills'])>64 or not isinstance(out['options'],list) or len(out['options'])>8):
        raise AccessError('invalid_question_content')
    for o in out['options']:
        if not isinstance(o,dict) or set(o)!={'id','text'} or not _text(o['text'],10000):raise AccessError('invalid_options')
        try:identifier(o['id'])
        except ValueError:raise AccessError('invalid_options') from None
    for field in ('family_id','primary_skill'):
        if out[field] is not None:
            try:identifier(out[field])
            except ValueError:raise AccessError('invalid_'+field) from None
    if not (_text(out['answer'],30000,empty=True) or
            (isinstance(out['answer'],list) and len(out['answer'])<=8 and all(_text(a,240) for a in out['answer']))):
        raise AccessError('invalid_answer')
    for field in ('difficulty','estimated_minutes'):
        if out[field] is not None and (not _number(out[field],positive=True) or out[field]>1000):raise AccessError('invalid_'+field)
    if out['variant_kind'] is not None and not _text(out['variant_kind'],100):raise AccessError('invalid_variant_kind')
    return out


def _confirmed_content(content,catalog,source):
    known={s['id'] for s in catalog['skills']};q=content
    if not q['skills'] or not set(q['skills'])<=known or q['primary_skill'] not in q['skills']:
        raise AccessError('knowledge_mapping_unconfirmed')
    if not q['answer'] or not q['family_id'] or not q['variant_kind']:raise AccessError('question_confirmation_incomplete')
    if source['origin']=='core_draft':
        original=source['snapshot']['question']
        if original.get('media'):raise AccessError('source_media_requires_verified_adapter')
        if original.get('family_id') and original['family_id']!=q['family_id']:raise AccessError('source_family_must_be_preserved')
    # Image-backed content cannot be turned into text-only content by silently
    # dropping the image list. A future verified media adapter will remove this gate.
    fields=[q['stem'],q['explanation'],*[o['text'] for o in q['options']]]
    if any(re.search(r'!\[|<\s*(?:img|svg|iframe)\b|\\includegraphics',s,re.I) for s in fields):
        raise AccessError('content_media_requires_verified_adapter')
    options=q['options'];ids=[o['id'] for o in options];typ=q['question_type']
    if len(ids)!=len(set(ids)):raise AccessError('duplicate_option')
    if typ in {'choice','multiple_choice','judgment'}:
        if not 2<=len(ids)<=8:raise AccessError('invalid_options')
        if typ=='multiple_choice':
            if not isinstance(q['answer'],list) or len(q['answer'])!=len(set(q['answer'])) or not set(q['answer'])<=set(ids):raise AccessError('answer_option_mismatch')
        elif not isinstance(q['answer'],str) or q['answer'] not in ids:raise AccessError('answer_option_mismatch')
        if typ=='judgment' and set(ids)!={'true','false'}:raise AccessError('invalid_judgment_options')
    elif options or not isinstance(q['answer'],str):raise AccessError('invalid_options_or_answer')
    rubric=q['rubric']
    if not isinstance(rubric,dict) or set(rubric)!={'max_score','criteria'} or not _number(rubric['max_score'],positive=True) or rubric['max_score']>1000:
        raise AccessError('rubric_required')
    criteria=rubric['criteria']
    if not isinstance(criteria,list) or not 1<=len(criteria)<=64:raise AccessError('rubric_required')
    seen=set()
    for r in criteria:
        if (not isinstance(r,dict) or set(r)!={'criterion_id','points','description'} or
                not _number(r['points'],positive=True) or not _text(r['description'],4000)):
            raise AccessError('invalid_rubric')
        try:identifier(r['criterion_id'])
        except ValueError:raise AccessError('invalid_rubric') from None
        if r['criterion_id'] in seen:raise AccessError('duplicate_criterion')
        seen.add(r['criterion_id'])
    if sum((Fraction(str(r['points'])) for r in criteria),Fraction())!=Fraction(str(rubric['max_score'])):
        raise AccessError('rubric_total_mismatch')
    rule=q['grading']
    if not isinstance(rule,dict):raise AccessError('grading_rule_required')
    if rule=={'kind':'manual'}:return
    if not set(rule)<={'kind','value','require_collected'} or not {'kind','value'}<=set(rule):raise AccessError('invalid_grading_rule')
    expected_kind='choice' if typ=='judgment' else typ
    if (expected_kind not in {'choice','multiple_choice','number','linear_expression'} or rule['kind']!=expected_kind
            or rule['value']!=q['answer'] or len(criteria)!=1):raise AccessError('automatic_rule_not_applicable')
    if 'require_collected' in rule and (typ!='linear_expression' or type(rule['require_collected']) is not bool):raise AccessError('invalid_grading_rule')
    result=evaluate_answer({'grading':rule,'options':options},q['answer'])
    if result!={'status':'graded','correct':True}:raise AccessError('grading_rule_not_verified')


class QuestionService(WorkflowService):
    def __init__(self,store,identity,catalog,*,clock=time.time):
        super().__init__(store,identity,clock=clock);self.catalog=catalog;self.classifier=None

    def _owned(self,c,actor,qid):
        row=c.execute('SELECT * FROM ict_teacher_questions WHERE id=? AND owner_id=?',(qid,actor.id)).fetchone()
        if row is None:raise AccessError('not_found',404)
        return self._current(c,'question',qid)

    def _view(self,c,ref):
        p=self.store._load(c,ref)
        if p['status']=='draft':content=deepcopy(p['content']);canonical=None
        else:
            content={k:deepcopy(p[k]) for k in CONTENT_FIELDS}
            content['rubric']={k:deepcopy(p['rubric'][k]) for k in ('max_score','criteria')}
            canonical=deepcopy(p);canonical['snapshot_ref']=ref.to_dict()
        return dict(id=ref.id,artifact_ref=ref.to_dict(),status=p['status'],scope_id=p['scope_id'],
                    content=content,canonical=canonical,teacher_note=p.get('teacher_note',''),
                    adoption_blocker=p.get('adoption_blocker'),classification=p.get('classification') or (p.get('review') or {}).get('classification'))

    def _scope(self,c,cat):
        payload=dict(catalog=cat['catalog'],catalog_sha256=cat['catalog_sha256'],origin='local_catalog_file')
        return self._insert_once(c,'scope','catalog-'+cat['catalog_sha256'],payload)

    def _new(self,c,actor,content,source,scope_ref):
        qid=uuid.uuid4().hex
        source_ref=self.store._insert(c,'question_source',qid+'-source',source,(scope_ref,))
        p=dict(status='draft',owner_id=actor.id,scope_id='g7-equations-demo-v1',grade=7,curriculum_id=None,
               content=content,source_ref=source_ref.to_dict(),catalog_ref=scope_ref.to_dict())
        ref=self.store._insert(c,'question',qid,p,(source_ref,scope_ref))
        c.execute('INSERT INTO ict_teacher_questions VALUES(?,?,?,?)',(qid,actor.id,p['scope_id'],self._now()))
        return ref

    def import_draft(self,token,draft_id,*,expected_hash,command_id):
        request=dict(draft_id=draft_id,expected_hash=expected_hash)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,'import_question',request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            snapshot=self.catalog.get_draft(draft_id,expected_hash=expected_hash)
            raw={k:v for k,v in snapshot['question'].items() if k in CONTENT_FIELDS}
            content=_content(raw);scope_ref=self._scope(c,{'catalog':snapshot['catalog'],'catalog_sha256':snapshot['catalog_sha256']})
            source=dict(origin='core_draft',snapshot=snapshot,catalog_ref=scope_ref.to_dict())
            ref=self._new(c,actor,content,source,scope_ref)
            self._remember(c,actor,command_id,'import_question',request,ref.to_dict())
            audit(c,actor.id,'question_imported_pending',self._now(),target_id=ref.id)
            return self._view(c,ref)

    def _already_adopted(self,c,actor,source_hash):
        for ref,p in self._source_matches(c,actor,source_hash):
            if p['status']=='confirmed':return ref
        return None

    def _source_matches(self,c,actor,source_hash):
        ids=c.execute("""SELECT q.id FROM ict_teacher_questions q JOIN ict_revisions r
              ON r.kind='question_source' AND r.object_id=q.id||'-source'
              WHERE q.owner_id=? AND json_extract(r.payload_json,'$.snapshot.source_hash')=?
              ORDER BY q.created DESC,q.id""",(actor.id,source_hash))
        for row in ids:
            yield self._current(c,'question',row[0])

    def install_reviewed_bank(self,owner_id):
        """Local maintenance only; never reachable from an unauthenticated HTTP route."""
        reviewed=self.catalog.reviewed_questions()
        report={k:[] for k in ('installed','updated','unchanged','preserved')}
        with self.store._connection(True) as c:
            account=c.execute("SELECT id FROM ict_accounts WHERE id=? AND role='teacher'",(owner_id,)).fetchone()
            if not account:raise AccessError('reviewed_release_teacher_required')
            actor=SimpleNamespace(id=account['id'])
            for row in reviewed:
                snap=row['snapshot'];qid=snap['draft_id'];source_hash=snap['source_hash']
                source=dict(origin='core_draft',snapshot=snap)
                content=_content(row['content']);cat=snap['catalog']
                _confirmed_content(content,cat,source)
                item_hash=_hash({'source_hash':source_hash,'content':content,'reason':row['reason']})
                prior=list(self._source_matches(c,actor,source_hash))
                def edited(q):
                    r=q.get('review') or {}
                    return bool(q.get('teacher_note') or q.get('adoption_blocker') or
                                r.get('method') not in {None,'teacher_selected_source','curated_local_release'})
                if any(edited(q) for _,q in prior):
                    report['preserved'].append(qid);continue
                if prior:
                    current,p=prior[0]
                    if (p.get('review') or {}).get('review_item_sha256')==item_hash:
                        report['unchanged'].append(qid);continue
                    scope_ref=ArtifactRef.from_dict(p['catalog_ref'])
                    source_ref=ArtifactRef.from_dict(p['source_ref'])
                    action='updated'
                else:
                    scope_ref=self._scope(c,{'catalog':cat,'catalog_sha256':snap['catalog_sha256']})
                    source['catalog_ref']=scope_ref.to_dict()
                    current=self._new(c,actor,content,source,scope_ref);p=self.store._load(c,current)
                    source_ref=ArtifactRef.from_dict(p['source_ref'])
                    action='installed'
                review=dict(method='curated_local_release',classification='curated_source_review',
                    checks=sorted(REVIEW_CHECKS),reason=row['reason'],at=self._now(),
                    draft_id=qid,source_hash=source_hash,release_sha256=row['release_sha256'],review_item_sha256=item_hash)
                self._canonical(c,actor,current,p,content,cat,source_ref,scope_ref,review)
                audit(c,None,'question_reviewed_local_release_installed',self._now(),target_id=current.id)
                report[action].append(qid)
        return report

    def adopt_source(self,token,draft_id,*,expected_hash,command_id):
        request=dict(draft_id=draft_id,expected_hash=expected_hash)
        operation='adopt_question_source'
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,operation,request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            snapshot=self.catalog.get_draft(draft_id,expected_hash=expected_hash)
            existing=self._already_adopted(c,actor,expected_hash)
            if existing:
                self._remember(c,actor,command_id,operation,request,existing.to_dict())
                return self._view(c,existing)
        raw={k:v for k,v in snapshot['question'].items() if k in CONTENT_FIELDS}
        # A model cannot certify missing media or change source content.
        classifier=None if snapshot['question'].get('media') else self.classifier
        content,via=prepare(_content(raw),snapshot['catalog'],classifier=classifier,retain_mapping=True)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,operation,request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            self.catalog.get_draft(draft_id,expected_hash=expected_hash)
            existing=self._already_adopted(c,actor,expected_hash)
            if existing:ref=existing
            else:
                scope_ref=self._scope(c,{'catalog':snapshot['catalog'],'catalog_sha256':snapshot['catalog_sha256']})
                source=dict(origin='core_draft',snapshot=snapshot,catalog_ref=scope_ref.to_dict())
                ref=self._new(c,actor,content,source,scope_ref)
                ref=self._finish_adoption(c,actor,ref,self.store._load(c,ref),content,via,'','teacher_selected_source')
            self._remember(c,actor,command_id,operation,request,ref.to_dict())
            return self._view(c,ref)

    def save_for_use(self,token,*,content,teacher_note,command_id,question_id=None,expected_ref=None):
        if not isinstance(content,dict) or not set(content)<=EDITABLE or not _text(teacher_note,2000,empty=True):
            raise AccessError('invalid_question_editor_input')
        request=dict(content=content,teacher_note=teacher_note,question_id=question_id,expected_ref=expected_ref)
        operation='save_question_for_use'
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,operation,request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            if question_id is None:
                if expected_ref is not None:raise AccessError('unexpected_revision')
                cat=self.catalog.catalog();base={}
            else:
                current,p=self._owned(c,actor,question_id);self._expected(expected_ref,current)
                base=self._view(c,current)['content']
                scope=self.store._load(c,ArtifactRef.from_dict(p['catalog_ref']))
                cat={'catalog':scope['catalog'],'catalog_sha256':scope['catalog_sha256']}
        candidate=_content({**base,**content})
        unchanged=bool(base) and all(base[k]==candidate[k] for k in ('stem','question_type','options','answer','explanation'))
        if not unchanged:candidate['grading']={'kind':'manual'}
        candidate,via=prepare(candidate,cat['catalog'],classifier=self.classifier,retain_mapping=unchanged)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,operation,request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            if question_id is None:
                scope_ref=self._scope(c,cat)
                source=dict(origin='teacher_manual',created_by=actor.id,initial_content=candidate,catalog_ref=scope_ref.to_dict())
                current=self._new(c,actor,candidate,source,scope_ref);p=self.store._load(c,current)
            else:
                current,p=self._owned(c,actor,question_id);self._expected(expected_ref,current)
            ref=self._finish_adoption(c,actor,current,p,candidate,via,teacher_note.strip(),'teacher_saved_for_use')
            self._remember(c,actor,command_id,operation,request,ref.to_dict())
            return self._view(c,ref)

    def _finish_adoption(self,c,actor,current,p,content,via,note,method):
        source_ref=ArtifactRef.from_dict(p['source_ref']);source=self.store._load(c,source_ref)
        scope_ref=ArtifactRef.from_dict(p['catalog_ref']);cat=self.store._load(c,scope_ref)['catalog']
        try:_confirmed_content(content,cat,source)
        except AccessError as e:
            payload={k:p[k] for k in ('owner_id','scope_id','grade','curriculum_id','source_ref','catalog_ref')}
            payload.update(status='draft',content=content,teacher_note=note,classification=via,adoption_blocker=e.code)
            ref=self.store._insert(c,'question',current.id,payload,(source_ref,scope_ref))
            audit(c,actor.id,'question_saved_pending_validation',self._now(),target_id=current.id)
            return ref
        review=dict(actor_id=actor.id,checks=[],reason='',at=self._now(),method=method,classification=via,
                    validation='local_structure_and_source_checks')
        ref=self._canonical(c,actor,current,p,content,cat,source_ref,scope_ref,review,note=note)
        audit(c,actor.id,'question_teacher_selected_for_use',self._now(),target_id=current.id)
        return ref

    def save_manual(self,token,*,content,command_id,question_id=None,expected_ref=None):
        content=_content(content)
        request=dict(content=content,question_id=question_id,expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,'save_question',request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            if question_id is None:
                if expected_ref is not None:raise AccessError('unexpected_revision')
                cat=self.catalog.catalog();scope_ref=self._scope(c,cat)
                source=dict(origin='teacher_manual',created_by=actor.id,initial_content=content,catalog_ref=scope_ref.to_dict())
                ref=self._new(c,actor,content,source,scope_ref)
            else:
                current,p=self._owned(c,actor,question_id);self._expected(expected_ref,current)
                source_ref=ArtifactRef.from_dict(p['source_ref'])
                scope_ref=ArtifactRef.from_dict(p['catalog_ref'])
                payload=dict(status='draft',owner_id=actor.id,scope_id=p['scope_id'],grade=p['grade'],curriculum_id=p['curriculum_id'],
                             content=content,source_ref=source_ref.to_dict(),catalog_ref=scope_ref.to_dict())
                ref=self.store._insert(c,'question',current.id,payload,(source_ref,scope_ref))
            self._remember(c,actor,command_id,'save_question',request,ref.to_dict())
            audit(c,actor.id,'question_draft_saved',self._now(),target_id=ref.id)
            return self._view(c,ref)

    def confirm(self,token,question_id,*,expected_ref,checks,review_reason,command_id):
        if (not isinstance(checks,list) or not all(isinstance(x,str) for x in checks) or len(checks)!=len(REVIEW_CHECKS)
                or set(checks)!=REVIEW_CHECKS or not _text(review_reason,2000) or len(review_reason.strip())<5):
            raise AccessError('explicit_teacher_checks_and_reason_required')
        request=dict(question_id=question_id,expected_ref=expected_ref,checks=sorted(checks),review_reason=review_reason.strip())
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            prior=self._prior(c,actor,command_id,'confirm_question',request)
            if prior:return self._view(c,ArtifactRef.from_dict(prior))
            current,p=self._owned(c,actor,question_id);self._expected(expected_ref,current)
            if p['status']!='draft':raise AccessError('question_already_confirmed',409)
            source_ref=ArtifactRef.from_dict(p['source_ref']);source=self.store._load(c,source_ref)
            scope_ref=ArtifactRef.from_dict(p['catalog_ref']);scope=self.store._load(c,scope_ref);cat=scope['catalog']
            content=p['content'];_confirmed_content(content,cat,source)
            review=dict(actor_id=actor.id,checks=sorted(checks),reason=review_reason.strip(),at=self._now(),method='teacher_manual')
            ref=self._canonical(c,actor,current,p,content,cat,source_ref,scope_ref,review,note=p.get('teacher_note',''))
            self._remember(c,actor,command_id,'confirm_question',request,ref.to_dict())
            audit(c,actor.id,'question_teacher_confirmed',self._now(),target_id=ref.id)
            return self._view(c,ref)

    def _canonical(self,c,actor,current,p,content,cat,source_ref,scope_ref,review,*,note=''):
        scope=self.store._load(c,scope_ref)
        skill_refs=[]
        for skill in cat['skills']:
            if skill['id'] in content['skills']:
                skill_refs.append(self._insert_once(c,'skill','skill-'+scope['catalog_sha256']+'-'+skill['id'],
                    dict(node=skill,scope_id=p['scope_id'],catalog_ref=scope_ref.to_dict()),(scope_ref,)))
        rubric=self.store._insert(c,'rubric',current.id+'-rubric',dict(**content['rubric'],review=review,source_ref=source_ref.to_dict()),(source_ref,))
        mapping=self.store._insert(c,'skill_mapping',current.id+'-mapping',dict(skills=content['skills'],primary_skill=content['primary_skill'],
            catalog_ref=scope_ref.to_dict(),skill_refs=[r.to_dict() for r in skill_refs],review=review),tuple([scope_ref,*skill_refs]))
        answer=self.store._insert(c,'answer_key',current.id+'-answer',dict(answer=content['answer'],review=review,source_ref=source_ref.to_dict()),(source_ref,))
        explanation_refs=[]
        if content['explanation']:
            explanation_refs=[self.store._insert(c,'explanation',current.id+'-explanation',dict(text=content['explanation'],answer_ref=answer.to_dict(),review=review),(answer,))]
        rule=self.store._insert(c,'grading_rule',current.id+'-rule',dict(grading=content['grading'],automatic=content['grading']['kind']!='manual',
            rubric_ref=rubric.to_dict(),answer_ref=answer.to_dict(),review=review),(rubric,answer))
        payload=dict(**content,status='confirmed',owner_id=actor.id,scope_id=p['scope_id'],grade=p['grade'],curriculum_id=p['curriculum_id'],
            mode='pilot',review_scope='teacher_local',review_status='approved',pool='practice',evaluation_only=False,
            source_ref=source_ref.to_dict(),catalog_ref=scope_ref.to_dict(),scope_refs=[scope_ref.to_dict()],
            skill_refs=[r.to_dict() for r in skill_refs],mapping_ref=mapping.to_dict(),mapping_status='confirmed',
            grading_rule_ref=rule.to_dict(),answer_ref=answer.to_dict(),explanation_refs=[r.to_dict() for r in explanation_refs],
            figure_refs=[],assets_verified=True,exposure_state='unknown',recently_exposed=None,review=review)
        payload['rubric']=dict(**content['rubric'],ref=rubric.to_dict(),reviewed=True)
        if note:payload['teacher_note']=note
        content_hash=_hash(payload)
        payload.update(content_version=content_hash,ref=QuestionRef('teacher-'+actor.id,current.id,content_hash).to_dict())
        refs=tuple([source_ref,scope_ref,rubric,mapping,answer,rule,*skill_refs,*explanation_refs])
        ref=self.store._insert(c,'question',current.id,payload,refs)
        return ref

    def get(self,token,question_id):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            ref,_=self._owned(c,actor,question_id)
            return self._view(c,ref)

    def list(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            return [self._view(c,self._current(c,'question',r[0])[0]) for r in
                    c.execute('SELECT id FROM ict_teacher_questions WHERE owner_id=? ORDER BY created,id',(actor.id,)).fetchall()]

    def list_candidates(self,token):return [q for q in self.list(token) if q['status']=='confirmed']
