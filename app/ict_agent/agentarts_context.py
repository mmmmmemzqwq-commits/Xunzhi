"""Assemble an immutable, synthetic-only P3 context from current local evidence.

The first-test permit is server configuration, not an API parameter. A local
teacher review or feedback release does not by itself approve cloud transfer.
Only the projected `context` travels through the P2 envelope; the origin and
revision map remains in the local scope record. This module has no transport.
"""
from collections import defaultdict
from dataclasses import dataclass
import re
from types import SimpleNamespace
import uuid

from .agentarts_contracts import CloudContractError, TASK, make_cloud_request
from .agentarts_runs import SNAPSHOT
from .agentarts_tools import APPROVED_CANDIDATE, APPROVED_WITNESS, IDENT, MAX_CANDIDATES, MAX_EVIDENCE
from .identity import AccessError
from .models import ArtifactRef
from .practice_assessment_basis import current_ref
from .store import StoreError, _hash


OPERATION = 'agentarts_context_snapshot'
MATH_ANSWER = re.compile(r'[0-9xyXY+−\-*/×÷=(). ^²³]+')
CHOICE_TYPES = frozenset({'choice', 'multiple_choice', 'judgment'})


@dataclass(frozen=True)
class SyntheticCloudPermit:
    """Explicit authorization for this synthetic class and only these exact local revisions."""
    class_id: str
    approval_id: str
    knowledge_version: str
    released_grades: frozenset[ArtifactRef]
    approved_questions: frozenset[ArtifactRef]

    def __post_init__(self):
        if any(type(v) is not str or not IDENT.fullmatch(v)
               for v in (self.class_id, self.approval_id, self.knowledge_version)):
            raise ValueError('invalid_synthetic_cloud_permit')
        for refs, kind in ((self.released_grades, 'grading'), (self.approved_questions, 'question')):
            if type(refs) is not frozenset or len(refs)>4096 or any(type(r) is not ArtifactRef or r.kind != kind for r in refs):
                raise ValueError('invalid_synthetic_cloud_permit')

    def seal(self):
        return _hash(dict(class_id=self.class_id, approval_id=self.approval_id, knowledge_version=self.knowledge_version,
                          grades=sorted(r.token for r in self.released_grades),
                          questions=sorted(r.token for r in self.approved_questions)))


def _needs(*shortages):
    return dict(status='needs_input', shortages=[dict(code=s) if isinstance(s,str) else s for s in shortages])


def _refs(rows, *, kind):
    result = {ArtifactRef.from_dict(r) for r in rows}
    if not result or len(result) != len(rows) or any(r.kind != kind for r in result):
        raise ValueError('bad_snapshot_lineage')
    return result


def wire_eligible(q):
    """Don't turn an approved image-dependent question into an incomplete text one."""
    return (not q.get('figure_refs') and 0 < len(q['stem']) <= 8192 and len(q['options']) <= 10
            and all(IDENT.fullmatch(o['id']) and len(o['text']) <= 4096 for o in q['options']))


class AgentArtsContexts:
    def __init__(self, remedial, permit):
        if permit is not None and type(permit) is not SyntheticCloudPermit:
            raise TypeError('expected server SyntheticCloudPermit')
        self.remedial, self.permit, self.store = remedial, permit, remedial.store

    def _witness(self, c, ref):
        grade = self.store._load(c, ref)
        # Paper scans, arbitrary text, practice imports and unreleased or blank
        # items cannot be converted into a witness by guessing their contents.
        if (grade['type'] != 'teacher_item_grade' or grade.get('confirmed') is not True
                or grade.get('feedback_released') is not True or grade.get('invalidated') is not False
                or grade.get('grading_state') not in ('incorrect', 'partial') or grade.get('source_scan_ref')):
            return None
        attempt = self.store._load(c, ArtifactRef.from_dict(grade['attempt_ref']))
        if (attempt.get('source') != 'teacher_task' or attempt.get('attachment_refs')
                or attempt.get('learner_id') != grade['learner_id'] or attempt.get('number') != grade['number']
                or attempt.get('question_snapshot') != grade.get('question_snapshot')
                or attempt.get('final_response_kind') == 'declared_unknown'):
            return None
        q = self.remedial.papers.questions._view(c, ArtifactRef.from_dict(grade['question_snapshot']))['canonical']
        if not q or q.get('figure_refs') or not 0 < len(q['stem']) <= 1600:
            return None
        value, kind = attempt.get('final_answer'), q['question_type']
        extra = ''
        if kind in CHOICE_TYPES:
            options = q['options']
            ids = {o['id'] for o in options}
            chosen = value if type(value) is list and kind == 'multiple_choice' else [value]
            if (not chosen or any(type(x) is not str or x not in ids for x in chosen)
                    or len(set(chosen)) != len(chosen)):
                return None
            value = '、'.join(chosen)
            extra = '\n选项：' + '；'.join(f"{row['id']}：{row['text']}" for row in options)
        elif (kind not in ('number', 'linear_expression') or type(value) is not str or not 0 < len(value) <= 96
                or not MATH_ANSWER.fullmatch(value) or not any(ch in '0123456789xyXY' for ch in value)):
            return None
        grading = '错误' if grade['grading_state']=='incorrect' else '部分正确'
        text = f"题目：{q['stem']}{extra}\n实际提交：{value}\n教师已发布判定：{grading}。未提供解题步骤；不据此断言错误原因。"
        return text if len(text) <= 4096 else None

    def snapshot(self, token, class_id, *, expected_evidence, expected_template_ref, command_id):
        service = self.remedial
        request = dict(class_id=class_id, expected_evidence=expected_evidence, expected_template_ref=expected_template_ref)
        try:
            with self.store._connection(True) as c:
                actor = service.auth.require_in_transaction(c, token, role='teacher')
                classroom = service.papers._owned_class(c, actor, class_id)
                if self.permit is None or self.permit.class_id != class_id:
                    return _needs('synthetic_cloud_permit_required')
                prior = service._prior(c, actor, command_id, OPERATION, request)
                if prior is not None:
                    ref = ArtifactRef.from_dict(prior['context_ref'])
                    if not self.current(c, ref, self.store._load(c, ref)):
                        raise AccessError('class_remedial_cloud_snapshot_stale', 409)
                    return prior
                template = service._template(c, actor, classroom)
                service._expected_template(expected_template_ref, template)
                items, evidence, witnesses, originals, catalog_sha = service._evidence(c, actor, classroom)
                if expected_evidence != evidence:
                    raise AccessError('class_remedial_evidence_changed', 409)
                slots = [row['question_type'] for row in template['sections'] for _ in range(row['start'], row['end']+1)]
                if len(slots) > MAX_CANDIDATES:
                    return _needs('cloud_slot_limit')
                if not witnesses:
                    return _needs('no_confirmed_errors')
                used, by_skill, text = defaultdict(set), {}, {}
                for item in items:
                    skill = item['skill_id']
                    for ref in sorted(witnesses[skill], key=lambda r:r.token):
                        if ref not in self.permit.released_grades:
                            continue
                        if ref not in text:
                            text[ref] = self._witness(c, ref)
                        if text[ref] is not None:
                            by_skill[skill] = ref
                            used[ref].add(skill)
                            break
                if not by_skill:
                    return _needs('approved_released_answer_required')
                if any(item['affected_students'] and item['skill_id'] not in by_skill for item in items):
                    return _needs('approved_released_answer_coverage_incomplete')
                if len(by_skill) > MAX_EVIDENCE or len(used)>MAX_EVIDENCE:
                    return _needs('cloud_witness_limit')
                ranked = {skill:i for i,skill in enumerate(by_skill)}
                candidates = service._candidates(c, actor, classroom, ranked, originals, catalog_sha, set(slots),
                                                 allowed_refs=self.permit.approved_questions)
                if candidates is None:
                    return _needs('candidate_scan_limit')
                from .class_remedial import _select
                _, shortages = _select(slots, candidates)
                if shortages:
                    return _needs(*shortages)
                if sum(map(len,candidates.values()))>MAX_CANDIDATES:
                    return _needs('cloud_candidate_limit')
                context_id = 'ctx-' + uuid.uuid4().hex
                scope_id = 'scope-' + uuid.uuid4().hex
                errors, refmap, qs, families = [], {}, [], {}
                for ref, mapped in used.items():
                    opaque = 'e-' + uuid.uuid4().hex
                    errors.append(dict(ref=opaque, skill_refs=sorted(mapped), observation=text[ref], authority=APPROVED_WITNESS))
                    refmap[opaque] = ref.to_dict()
                for typ in dict.fromkeys(slots):
                    for family, (ref,q,_) in candidates[typ]:
                        opaque = 'q-' + uuid.uuid4().hex
                        if family not in families:
                            families[family] = 'f-' + uuid.uuid4().hex
                        qs.append(dict(ref=opaque, version='v'+str(ref.version), family=families[family], question_type=typ,
                                       skills=sorted(set(q['skills']) & ranked.keys()), stem=q['stem'],
                                       options=[dict(id=o['id'],text=o['text']) for o in q['options']], admission=APPROVED_CANDIDATE))
                        refmap[opaque] = ref.to_dict()
                context = dict(context_ref=context_id, scope_ref=scope_id, source_refs=[r['ref'] for r in errors],
                               requirements=dict(slot_types=slots, target_skills=list(ranked), max_candidates=MAX_CANDIDATES),
                               errors=errors, candidates=qs, knowledge_version=self.permit.knowledge_version)
                make_cloud_request('snapshot-shape-validation', TASK, context)
                payload = dict(purpose=SNAPSHOT, owner_id=actor.id, class_id=class_id, context=context,
                               evidence_version=evidence, template_ref=template['artifact_ref'],
                               permit_seal=self.permit.seal(), origins=refmap)
                inputs = [ArtifactRef.from_dict(raw) for raw in refmap.values()]
                if template['artifact_ref']:
                    inputs.append(ArtifactRef.from_dict(template['artifact_ref']))
                ref = self.store._insert(c, 'scope', context_id, payload, tuple(inputs))
                result = dict(status='ready', context_ref=ref.to_dict())
                service._remember(c, actor, command_id, OPERATION, request, result)
                return result
        except CloudContractError:
            return _needs('cloud_context_shape_limit')
        except StoreError as err:
            if str(err) == 'lineage_limit':
                return _needs('evidence_lineage_limit')
            raise

    def current(self, c, ref, payload):
        service, permit = self.remedial, self.permit
        try:
            if (permit is None or ref.kind!='scope' or payload['purpose']!=SNAPSHOT or payload['class_id']!=permit.class_id
                    or payload['permit_seal']!=permit.seal() or current_ref(c,'scope',ref.id)!=ref
                    or self.store._load(c,ref)!=payload or payload['context']['knowledge_version']!=permit.knowledge_version):
                return False
            actor = SimpleNamespace(id=payload['owner_id'])
            if not c.execute("SELECT 1 FROM ict_accounts WHERE id=? AND role='teacher' AND disabled=0", (actor.id,)).fetchone():
                return False
            classroom = service.papers._owned_class(c, actor, permit.class_id)
            template = service._template(c, actor, classroom)
            if payload['template_ref'] != template['artifact_ref']:
                return False
            _, version, witnesses, originals, catalog_sha = service._evidence(c, actor, classroom)
            if payload['evidence_version'] != version:
                return False
            context, origins = payload['context'], payload['origins']
            grades = _refs([origins[name] for name in context['source_refs']],kind='grading')
            if not grades <= permit.released_grades or any(not any(ref in w for w in witnesses.values()) for ref in grades):
                return False
            questions = _refs([origins[row['ref']] for row in context['candidates']],kind='question')
            if not questions <= permit.approved_questions:
                return False
            required = context['requirements']
            ranked = {s:i for i,s in enumerate(required['target_skills'])}
            allowed = service._candidates(c, actor, classroom, ranked, originals, catalog_sha, set(required['slot_types']),
                                          allowed_refs=permit.approved_questions)
            return allowed is not None and questions == {r for rows in allowed.values() for _,(r,_,_) in rows}
        except (AccessError, StoreError, TypeError, KeyError, ValueError, AttributeError):
            return False
