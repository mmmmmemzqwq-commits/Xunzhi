"""Breaks caught: authorless approvals, incomplete scoring, provenance loss and stale writes."""
from copy import deepcopy
from pathlib import Path
import unittest

from ict_agent.identity import IdentityService,AccessError
from ict_agent.models import ArtifactRef,QuestionRef
from ict_agent.source_catalog import SourceCatalog
from tests.ict_local_fixtures import setup_local,KEY,PASSWORD

try:
    from ict_agent.questions import QuestionService
except ImportError:
    QuestionService=None

APP=Path(__file__).resolve().parents[1]
CHECKS=['content','answer','knowledge','rubric','source_usage']


def reviewed_content():
    return dict(stem='计算：−7＋12＝____。',question_type='number',options=[],answer='5',
                explanation='异号相加，12−7＝5。',skills=['S01'],primary_skill='S01',
                family_id='P-S01-FORWARD',variant_kind='foundation',difficulty=1,estimated_minutes=2,
                rubric={'max_score':2,'criteria':[{'criterion_id':'final','points':2,'description':'结果为5，得2分；否则不得分。'}]},
                grading={'kind':'number','value':'5'})


class QuestionTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(QuestionService,'Real teacher-curated versioned questions required')
        self.root,self.store,self.clock=setup_local(self)
        self.auth=IdentityService(self.store,server_key=KEY,clock=self.clock)
        self.auth.register('teacher1',PASSWORD,'teacher')
        self.auth.register('teacher2',PASSWORD,'teacher')
        self.auth.register('student1',PASSWORD,'student')
        self.teacher=self.auth.login('teacher1',PASSWORD)
        self.other=self.auth.login('teacher2',PASSWORD)
        self.student=self.auth.login('student1',PASSWORD)
        self.catalog=SourceCatalog(APP)
        self.service=QuestionService(self.store,self.auth,self.catalog,clock=self.clock)

    def draft(self):
        return self.service.save_manual(self.teacher.token,content=reviewed_content(),command_id='new1')

    def confirm(self,q,**kw):
        args=dict(expected_ref=q['artifact_ref'],checks=CHECKS,review_reason='已独立核对题面、答案、知识点和评分细则。',command_id='confirm1')
        args.update(kw)
        return self.service.confirm(self.teacher.token,q['id'],**args)

    def test_manual_confirm_creates_actual_versioned_lineage_not_global_approval(self):
        q=self.draft();self.assertEqual(q['status'],'draft')
        self.assertEqual(self.service.list_candidates(self.teacher.token),[])
        confirmed=self.confirm(q);c=confirmed['canonical']
        self.assertEqual(confirmed['status'],'confirmed');self.assertEqual(c['review_status'],'approved')
        self.assertEqual(c['review_scope'],'teacher_local');self.assertEqual(c['mode'],'pilot')
        self.assertEqual(c['answer'],'5');self.assertEqual(c['rubric']['max_score'],2)
        self.assertEqual(c['skills'],['S01']);self.assertIsNone(c['curriculum_id'])
        self.assertIsNone(c['recently_exposed']);self.assertEqual(c['exposure_state'],'unknown')
        qref=QuestionRef.from_dict(c['ref']);snapshot=ArtifactRef.from_dict(confirmed['artifact_ref'])
        self.assertEqual(c['snapshot_ref'],snapshot.to_dict());self.assertEqual(qref.content_hash,c['content_version'])
        inputs=set(self.store.input_refs(snapshot))
        for field in ['source_ref','mapping_ref','grading_rule_ref','answer_ref']:
            self.assertIn(ArtifactRef.from_dict(c[field]),inputs)
        self.assertIn(ArtifactRef.from_dict(c['rubric']['ref']),inputs)
        self.assertEqual(len(self.service.list_candidates(self.teacher.token)),1)
        self.assertEqual(self.confirm(q),confirmed)  # lost receipt retry does not append revisions
        self.assertEqual(len(self.store.list_versions('question',q['id'])),2)

    def test_real_pending_source_import_preserves_original_and_requires_manual_confirmation(self):
        source=self.catalog.drafts()[0]
        draft_file=APP/source['source_path'];before=draft_file.read_bytes()
        q=self.service.import_draft(self.teacher.token,source['draft_id'],expected_hash=source['source_hash'],command_id='import1')
        self.assertEqual(q['status'],'draft');self.assertEqual(self.service.list_candidates(self.teacher.token),[])
        with self.assertRaises(AccessError):self.confirm(q)
        restored=reviewed_content();restored['family_id']=source['question'].get('family_id') or restored['family_id']
        updated=self.service.save_manual(self.teacher.token,content=restored,question_id=q['id'],expected_ref=q['artifact_ref'],command_id='edit1')
        result=self.confirm(updated);c=result['canonical']
        provenance=self.store.load_revision(ArtifactRef.from_dict(c['source_ref']))
        self.assertEqual(provenance['snapshot']['question']['review']['status'],'pending')
        self.assertEqual(provenance['snapshot']['source_hash'],source['source_hash'])
        self.assertEqual(before,draft_file.read_bytes())
        self.assertEqual(c['family_id'],restored['family_id'])

    def test_adopt_equation_source_in_one_action_with_honest_offline_provenance(self):
        # Keep the original eight-point parsing check without requiring a collected worksheet.
        import json
        sandbox = self.root / 'sample'
        draft = sandbox / 'core' / 'drafts' / 'synthetic' / 'draft.json'
        draft.parent.mkdir(parents=True)
        course = self.catalog.catalog()['catalog']
        item = deepcopy(next(r['question'] for r in self.catalog.drafts() if r['draft_id']=='S05-P01'))
        item['stem'] = '（8分）' + item['stem']
        (sandbox / 'core' / 'catalog.json').write_text(json.dumps(course), encoding='utf-8')
        draft.write_text(json.dumps(dict(schema_version=1, catalog=course, questions=[item])), encoding='utf-8')
        self.service.catalog = self.catalog = SourceCatalog(sandbox)
        row, = self.catalog.drafts()
        args=dict(draft_id=row['draft_id'],expected_hash=row['source_hash'],command_id='quick-source')
        q=self.service.adopt_source(self.teacher.token,**args)
        self.assertEqual(q['status'],'confirmed')
        self.assertEqual(q['content']['rubric']['max_score'],8)
        self.assertEqual(q['canonical']['review']['classification'],'source_metadata')
        self.assertEqual(q['canonical']['review']['checks'],[])
        self.assertEqual(q['content']['family_id'],row['question']['family_id'])
        self.assertEqual(self.service.adopt_source(self.teacher.token,**args)['id'],q['id'])
        self.assertEqual(self.service.adopt_source(self.teacher.token,**dict(args,command_id='quick-source-repeat'))['id'],q['id'])

    def test_ai_classification_is_catalog_bound_and_teacher_note_is_separate(self):
        self.service.classifier=lambda content,catalog:{'skills':['S01'],'primary_skill':'S01','variant_kind':'foundation'}
        fields={k:reviewed_content()[k] for k in ('stem','question_type','options','answer','explanation','rubric')}
        q=self.service.save_for_use(self.teacher.token,content=fields,teacher_note='仅教师可见',command_id='quick-ai')
        self.assertEqual(q['status'],'confirmed')
        self.assertEqual(q['canonical']['review']['classification'],'local_ai')
        self.assertEqual(q['teacher_note'],'仅教师可见')
        self.assertNotIn('teacher_note',q['content'])
        self.service.classifier=lambda *_:{'skills':['unknown'],'primary_skill':'unknown','variant_kind':'foundation'}
        with self.assertRaises(AccessError):
            self.service.save_for_use(self.teacher.token,content=fields,teacher_note='',command_id='bad-ai')
        self.assertEqual(len(self.service.list_candidates(self.teacher.token)),1)

    def test_permissions_and_revoked_session_checked_for_every_operation(self):
        q=self.draft()
        for token in [self.other.token,self.student.token]:
            with self.assertRaises(AccessError):self.service.get(token,q['id'])
            with self.assertRaises(AccessError):self.service.confirm(token,q['id'],expected_ref=q['artifact_ref'],checks=CHECKS,review_reason='独立核查已完成。',command_id='deny1')
        with self.assertRaises(AccessError):self.service.save_manual(self.student.token,content=reviewed_content(),command_id='deny2')
        self.assertEqual(self.service.list_candidates(self.other.token),[])
        self.auth.logout(self.teacher.token)
        with self.assertRaises(AccessError):self.service.get(self.teacher.token,q['id'])

    def test_missing_check_reason_or_inconsistent_rubric_never_appends_confirmation(self):
        q=self.draft()
        for kwargs in [{'checks':['content']},{'review_reason':''}]:
            with self.subTest(kwargs=kwargs),self.assertRaises(AccessError):self.confirm(q,**kwargs)
        content=reviewed_content();content['rubric']['max_score']=3
        q=self.service.save_manual(self.teacher.token,content=content,command_id='bad-rubric')
        before=len(self.store.list_versions('question',q['id']))
        with self.assertRaises(AccessError):self.confirm(q,command_id='bad-confirm')
        self.assertEqual(len(self.store.list_versions('question',q['id'])),before)
        self.assertEqual(self.service.list_candidates(self.teacher.token),[])

    def test_unknown_skills_duplicate_options_and_contradictory_rules_are_rejected(self):
        cases=[]
        content=reviewed_content();content['skills']=['invented'];content['primary_skill']='invented';cases.append(content)
        content=reviewed_content();content['grading']['value']='4';cases.append(content)
        content=reviewed_content();content['question_type']='choice';content['options']=[{'id':'A','text':'5'},{'id':'A','text':'4'}];content['answer']='A';content['grading']={'kind':'choice','value':'A'};cases.append(content)
        for i,content in enumerate(cases):
            with self.subTest(case=i):
                try:q=self.service.save_manual(self.teacher.token,content=content,command_id=f'bad{i}')
                except AccessError:continue
                with self.assertRaises(AccessError):self.confirm(q,command_id=f'confirm-bad{i}')
        self.assertEqual(self.service.list_candidates(self.teacher.token),[])

    def test_process_rubric_is_manual_not_automatically_graded_from_final_answer(self):
        content=reviewed_content();content['question_type']='written';content['grading']={'kind':'manual'}
        content['rubric']={'max_score':2,'criteria':[{'criterion_id':'method','points':1,'description':'写出合理计算步骤。'},
                                                  {'criterion_id':'result','points':1,'description':'结果为5。'}]}
        q=self.service.save_manual(self.teacher.token,content=content,command_id='written')
        c=self.confirm(q)['canonical']
        rule=self.store.load_revision(ArtifactRef.from_dict(c['grading_rule_ref']))
        self.assertEqual(rule['grading'],{'kind':'manual'})
        self.assertFalse(rule['automatic']);self.assertEqual(len(c['rubric']['criteria']),2)

    def test_edit_requires_current_version_and_invalidates_candidate_without_overwriting_history(self):
        original=self.draft();confirmed=self.confirm(original)
        content=reviewed_content();content['answer']='6';content['grading']['value']='6'
        with self.assertRaises(AccessError):self.service.save_manual(self.teacher.token,content=content,question_id=original['id'],expected_ref=original['artifact_ref'],command_id='stale')
        edited=self.service.save_manual(self.teacher.token,content=content,question_id=original['id'],expected_ref=confirmed['artifact_ref'],command_id='edit')
        self.assertEqual(edited['status'],'draft');self.assertEqual(self.service.list_candidates(self.teacher.token),[])
        old=self.store.load_revision(ArtifactRef.from_dict(confirmed['artifact_ref']))
        self.assertEqual(old['answer'],'5')
        again=self.confirm(edited,command_id='confirm-edited')
        self.assertNotEqual(again['canonical']['content_version'],confirmed['canonical']['content_version'])
        self.assertEqual(again['canonical']['answer'],'6')

    def test_closed_fields_and_replayed_command_cannot_change_content(self):
        content=reviewed_content();content['review_status']='approved'
        with self.assertRaises(AccessError):self.service.save_manual(self.teacher.token,content=content,command_id='fake')
        q=self.draft();self.assertEqual(self.draft(),q)
        content=reviewed_content();content['answer']='4'
        with self.assertRaises(AccessError):self.service.save_manual(self.teacher.token,content=content,command_id='new1')
        self.assertEqual(len(self.store.list_versions('question',q['id'])),1)

    def test_malformed_type_and_image_dependent_text_never_become_confirmed_candidates(self):
        content=reviewed_content();content['question_type']={'kind':'number'}
        with self.assertRaises(AccessError):self.service.save_manual(self.teacher.token,content=content,command_id='bad-type')
        content=reviewed_content();content['stem']='观察下图：![题图](missing.png)'
        q=self.service.save_manual(self.teacher.token,content=content,command_id='image')
        with self.assertRaises(AccessError):self.confirm(q)
        self.assertEqual(self.service.list_candidates(self.teacher.token),[])

    def test_multiple_process_criteria_cannot_use_final_answer_only_automatic_rule(self):
        content=reviewed_content()
        content['rubric']['criteria']=[{'criterion_id':'method','points':1,'description':'过程完整'},
                                     {'criterion_id':'final','points':1,'description':'结果正确'}]
        q=self.service.save_manual(self.teacher.token,content=content,command_id='process')
        with self.assertRaises(AccessError):self.confirm(q)
        self.assertEqual(self.service.list_candidates(self.teacher.token),[])


    def test_decimal_rubric_uses_exact_declared_point_total_not_float_tolerance(self):
        c=reviewed_content();c.update(grading={'kind':'manual'},rubric=dict(max_score=.3,
            criteria=[dict(criterion_id='a',points=.1,description='第一点评分'),dict(criterion_id='b',points=.2,description='第二点评分')]))
        valid=self.service.save_manual(self.teacher.token,content=c,command_id='decimal-exact');self.confirm(valid)
        c=deepcopy(c);c['rubric']['max_score']=.3000000001
        draft=self.service.save_manual(self.teacher.token,content=c,command_id='decimal-not-exact')
        with self.assertRaisesRegex(AccessError,'rubric_total_mismatch'):self.confirm(draft,command_id='decimal-not-exact-confirm')


if __name__=='__main__':unittest.main()
