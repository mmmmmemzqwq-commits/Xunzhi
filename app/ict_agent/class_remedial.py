"""Class-wide aggregate of verified errors and exact-slot local draft generation."""
from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum
import time
import uuid

from .identity import AccessError, audit
from .learning_evidence import current_answered_grades, current_confirmed_errors
from .models import ArtifactRef
from .practice_assessment_basis import current_ref
from .questions import TYPES
from .store import _hash, StoreError
from .workflow import WorkflowService

MAX_ITEMS = 256
MAX_CANDIDATES = 4096
DEFAULT_SECTIONS = ((1, 9, 'choice'), (10, 14, 'number'))


def _sections(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ITEMS:
        raise AccessError('invalid_class_remedial_template')
    start = 1
    result = []
    for row in raw:
        if (not isinstance(row, dict) or set(row) != {'start', 'end', 'question_type'}
                or type(row['start']) is not int or type(row['end']) is not int
                or not (row['start'] == start <= row['end'] <= MAX_ITEMS)
                or not isinstance(row['question_type'], str) or row['question_type'] not in TYPES):
            raise AccessError('invalid_class_remedial_template')
        result.append(dict(start=start, end=row['end'], question_type=row['question_type']))
        start = row['end'] + 1
    return result


def class_remedial_plan_current(c, store, plan):
    """A frozen template is historical; its wrong-answer witnesses must stay current."""
    owner, class_id = plan['owner_id'], plan['class_id']
    witnesses = defaultdict(set)
    for raw in plan['error_refs']:
        ref = ArtifactRef.from_dict(raw)
        item = store._load(c, ref)
        witnesses[item['learner_id']].add(ref)
    if not witnesses:
        return False
    for learner, refs in witnesses.items():
        try:
            _, errors = current_confirmed_errors(c, store, owner, class_id, learner)
        except AccessError:
            return False
        if not refs <= errors.keys():
            return False
    return True


def _select(slots, candidates):
    """Exact capacity matching: a family can fill at most one slot across all types."""
    required = Counter(slots)
    shortages = [dict(code='question_type_shortage', question_type=typ, required=count, available=len(candidates[typ]))
                 for typ, count in required.items() if len(candidates[typ]) < count]
    if shortages:
        return [], shortages

    # Candidate lists have one representative per family/type, strongest skill first.
    # Prefer free families before rearranging earlier slots to preserve that priority.
    owners, chosen = {}, {}
    def place(slot, seen):
        options = candidates[slots[slot]]
        for family, row in options:
            if family not in seen and family not in owners:
                owners[family] = slot
                chosen[slot] = row
                return True
        for family, row in options:
            if family not in seen:
                seen.add(family)
                if place(owners[family], seen):
                    owners[family] = slot
                    chosen[slot] = row
                    return True
        return False

    for i in sorted(range(len(slots)), key=lambda i: (len(candidates[slots[i]])-required[slots[i]], i)):
        place(i, set())
    if len(chosen) != len(slots):
        return [], [dict(code='question_family_conflict', required=len(slots), available=len(chosen))]
    return [chosen[i] for i in range(len(slots))], []


class ClassRemedialService(WorkflowService):
    def __init__(self, store, identity, papers, *, clock=time.time, cloud_permit=None):
        super().__init__(store, identity, clock=clock)
        self.papers = papers
        from .agentarts_context import AgentArtsContexts
        self._cloud_contexts = AgentArtsContexts(self, cloud_permit)

    def snapshot(self, token, class_id, *, expected_evidence, expected_template_ref, command_id):
        return self._cloud_contexts.snapshot(token, class_id, expected_evidence=expected_evidence,
            expected_template_ref=expected_template_ref, command_id=command_id)

    def snapshot_current(self, c, ref, payload):
        return self._cloud_contexts.current(c, ref, payload)

    def _template(self, c, actor, classroom):
        ref = current_ref(c, 'policy', 'class-remedial-template-'+classroom['id'])
        if ref is None:
            return dict(artifact_ref=None, sections=[dict(start=a, end=b, question_type=t) for a,b,t in DEFAULT_SECTIONS])
        p = self.store._load(c, ref)
        if (p.get('type') != 'class_remedial_template' or p.get('owner_id') != actor.id
                or p.get('class_id') != classroom['id'] or p.get('scope_id') != classroom['scope_id']):
            raise AccessError('class_remedial_template_scope_changed', 409)
        return dict(artifact_ref=ref.to_dict(), sections=_sections(p['sections']))

    @staticmethod
    def _expected_template(raw, template):
        if raw != template['artifact_ref']:
            raise AccessError('class_remedial_template_changed', 409)

    def save_template(self, token, class_id, sections, expected_ref, command_id):
        sections = _sections(sections)
        request = dict(class_id=class_id, sections=sections, expected_ref=expected_ref)
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role='teacher')
            classroom = self.papers._owned_class(c, actor, class_id)
            prior = self._prior(c, actor, command_id, 'save_class_remedial_template', request)
            if prior is not None:
                return prior
            self._expected_template(expected_ref, self._template(c, actor, classroom))
            ref = self.store._insert(c, 'policy', 'class-remedial-template-'+class_id,
                dict(type='class_remedial_template', class_id=class_id, owner_id=actor.id, scope_id=classroom['scope_id'],
                     sections=sections), ())
            result = dict(artifact_ref=ref.to_dict(), sections=sections)
            self._remember(c, actor, command_id, 'save_class_remedial_template', request, result)
            audit(c, actor.id, 'class_remedial_template_saved', self._now(), class_id=class_id, target_id=ref.id)
            return result

    def _evidence(self, c, actor, classroom):
        data = self.papers.questions.catalog.catalog()
        catalog = data['catalog']
        if catalog['scope_id'] != classroom['scope_id']:
            raise AccessError('class_remedial_scope_changed', 409)
        titles = {r['id']:r['title'] for r in catalog['skills']}
        class_id = classroom['id']
        members = c.execute('''SELECT m.student_id,m.version FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
            WHERE m.class_id=? AND m.state='active' AND a.role='student' AND a.disabled=0 ORDER BY m.student_id''', (class_id,)).fetchall()
        graded, affected, witnesses = defaultdict(set), defaultdict(set), defaultdict(list)
        grade_refs = []
        originals = set()
        for row in members:
            learner, version = row['student_id'], row['version']
            _, records = current_answered_grades(c, self.store, actor.id, class_id, learner, expected_version=version)
            for ref, p in records.items():
                mapped = set(p['skills']) & titles.keys()
                if not mapped:
                    continue
                grade_refs.append(ref.token)
                wrong = p['grading_state'] in ('incorrect','partial')
                if wrong:
                    originals.add(p['question_ref']['content_hash'])
                for sid in mapped:
                    graded[sid].add(learner)
                    if wrong:
                        affected[sid].add(learner)
                        witnesses[sid].append(ref)
        items = [dict(skill_id=sid, title=titles[sid], affected_students=len(affected[sid]), graded_students=len(learners))
                 for sid, learners in graded.items()]
        items.sort(key=lambda row: (-row['affected_students'], -Fraction(row['affected_students'], row['graded_students']), row['skill_id']))
        revision = _hash(dict(class_id=class_id, catalog=data['catalog_sha256'], membership=[list(r) for r in members],
                              grades=sorted(grade_refs)))
        return items, revision, witnesses, originals, data['catalog_sha256']

    def dashboard(self, token, class_id):
        # Same snapshot for the roster, releases, chart and template. The
        # identity boundary refreshes the session; no learning records change.
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role='teacher')
            classroom = self.papers._owned_class(c, actor, class_id)
            items, revision, _, _, _ = self._evidence(c, actor, classroom)
            return dict(class_id=class_id, evidence_version=revision, items=items, template=self._template(c, actor, classroom))

    def _candidates(self, c, actor, classroom, ranked, originals, catalog_sha, requested_types, *, allowed_refs=None):
        rows = c.execute('''SELECT q.id,r.version,r.digest FROM ict_teacher_questions q
            JOIN ict_objects o ON o.kind='question' AND o.object_id=q.id
            JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE q.owner_id=? AND q.scope_id=? AND json_extract(r.payload_json,'$.status')='confirmed'
            AND json_extract(r.payload_json,'$.catalog_ref.id')=? ORDER BY q.created,q.id LIMIT ?''',
            (actor.id, classroom['scope_id'], 'catalog-'+catalog_sha, MAX_CANDIDATES+1)).fetchall()
        if len(rows) > MAX_CANDIDATES:
            return None
        buckets = defaultdict(list)
        if allowed_refs is not None:
            from .agentarts_context import wire_eligible
        for index, row in enumerate(rows):
            ref = ArtifactRef('question', *row)
            if allowed_refs is not None and ref not in allowed_refs:
                continue
            q = self.papers.questions._view(c, ref)['canonical']
            hits = sorted(set(q['skills']) & ranked.keys(), key=ranked.__getitem__) if q else []
            if (q is None or q['review_scope'] != 'teacher_local' or q['review_status'] != 'approved'
                    or q['pool'] != 'practice' or q['evaluation_only'] is not False or q['mode'] != 'pilot'
                    or q['question_type'] not in requested_types or not hits or not q['family_id']
                    or q['content_version'] in originals or not self.papers._basis_current(c, ref)
                    or (allowed_refs is not None and not wire_eligible(q))):
                continue
            buckets[q['question_type']].append((ranked[hits[0]], index, q['family_id'], (ref, q, hits[0])))
        result = defaultdict(list)
        for typ, options in buckets.items():
            used = set()
            for _, _, family, item in sorted(options):
                if family not in used:
                    used.add(family)
                    result[typ].append((family, item))
        return result

    def generate(self, token, class_id, expected_ref, command_id, *, expected_evidence=None):
        try:
            return self._generate(token, class_id, expected_ref, command_id, expected_evidence=expected_evidence)
        except StoreError as error:
            if str(error) != 'lineage_limit':
                raise
            return dict(status='needs_input', paper=None, shortages=[dict(code='evidence_lineage_limit')])

    def _generate(self, token, class_id, expected_ref, command_id, *, expected_evidence):
        request = dict(class_id=class_id, expected_ref=expected_ref, expected_evidence=expected_evidence)
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role='teacher')
            classroom = self.papers._owned_class(c, actor, class_id)
            prior = self._prior(c, actor, command_id, 'generate_class_remedial_paper', request)
            if prior is not None:
                if prior['paper_id'] is None:
                    return dict(status='needs_input', paper=None, shortages=prior['shortages'])
                index, ref, p = self.papers._owned(c, actor, prior['paper_id'])
                paper = self.papers._view(c, actor, index, ref, p)
                return dict(status='needs_replan' if paper['status']=='stale' else 'draft_created', paper=paper, shortages=[])
            template = self._template(c, actor, classroom)
            self._expected_template(expected_ref, template)
            items, revision, witnesses, originals, catalog_sha = self._evidence(c, actor, classroom)
            if expected_evidence is not None and expected_evidence != revision:
                raise AccessError('class_remedial_evidence_changed', 409)
            ranked = {row['skill_id']:i for i,row in enumerate(items) if row['affected_students']}
            slots = [s['question_type'] for s in template['sections'] for _ in range(s['start'], s['end']+1)]
            selected = []
            if not ranked:
                shortages = [dict(code='no_confirmed_errors')]
            else:
                candidates = self._candidates(c, actor, classroom, ranked, originals, catalog_sha, set(slots))
                if candidates is None:
                    shortages = [dict(code='candidate_scan_limit', limit=MAX_CANDIDATES)]
                else:
                    selected, shortages = _select(slots, candidates)
            if shortages:
                self._remember(c, actor, command_id, 'generate_class_remedial_paper', request, dict(paper_id=None, shortages=shortages))
                return dict(status='needs_input', paper=None, shortages=shortages)

            skills = sorted({sid for _,_,sid in selected}, key=ranked.__getitem__)
            titles = {r['skill_id']:r['title'] for r in items}
            refs = [ref for ref,_,_ in selected]
            errors = []
            for sid in skills:
                for ref in witnesses[sid]:
                    if ref in errors:
                        break
                    if self.papers._basis_current(c, ref):
                        errors.append(ref)
                        break
                else:
                    raise AccessError('class_remedial_evidence_changed', 409)
            template_ref = ArtifactRef.from_dict(template['artifact_ref']) if template['artifact_ref'] else None
            plan = self.store._insert(c, 'policy', 'class-remedial-plan-'+uuid.uuid4().hex,
                dict(type='class_remedial_plan', class_id=class_id, owner_id=actor.id, template_ref=template['artifact_ref'],
                     sections=template['sections'], question_refs=[r.to_dict() for r in refs], error_refs=[r.to_dict() for r in errors],
                     evidence_version=revision, focus=[r for r in items if r['skill_id'] in skills]),
                tuple([*refs, *errors, *([template_ref] if template_ref else [])]))
            paper = self.papers.create(token, class_id=class_id, question_refs=[r.to_dict() for r in refs],
                title='错题巩固卷｜'+classroom['name'], teaching_goal='巩固本班已核实错题涉及的知识点：'+'、'.join(titles[sid] for sid in skills),
                requirements=dict(paper_type='unit', requested_items=len(slots), total_points=fsum(q['rubric']['max_score'] for _,q,_ in selected),
                    max_minutes=None, question_types=list(dict.fromkeys(slots)), allow_family_repeat=False, avoid_recent=False,
                    target_skills=skills), command_id='class-assembly-'+_hash([actor.id, command_id]), _class_remedial=(c,plan))
            self._remember(c, actor, command_id, 'generate_class_remedial_paper', request, dict(paper_id=paper['id'], shortages=[]))
            return dict(status='draft_created', paper=paper, shortages=[])
