"""Evidence-driven graph, not test scores wrapped as precise mastery probabilities."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import unittest
from ict_agent.identity import AccessError
from ict_agent.local_store import LocalStore
from ict_agent.models import ArtifactRef
from tests.ict_local_fixtures import KEY,PASSWORD
from tests.ict_knowledge_fixtures import KnowledgeFixtureMixin,KnowledgeService
try:
    from ict_agent.knowledge_rules import assess_node,independent_first,DEFAULT_SETTINGS
except ImportError:assess_node=independent_first=DEFAULT_SETTINGS=None


class KnowledgeRuleTests(unittest.TestCase):
    def setUp(self):self.assertIsNotNone(assess_node,'Explainable knowledge rules required')
    def row(self,key,family,at,**changes):
        v=dict(key=key,family_id=family,occurred_at=at,state='correct',independent=True,paper_type='unit',has_activity=True)
        v.update(changes);return v
    def test_one_question_never_claims_skill_or_parent_mastery(self):
        self.assertEqual(assess_node([],DEFAULT_SETTINGS)['state'],'unexplored')
        self.assertEqual(assess_node([self.row('a','f1',1)],DEFAULT_SETTINGS)['state'],'practicing')
        self.assertEqual(assess_node([self.row('a','f1',1),self.row('b','f2',2)],DEFAULT_SETTINGS)['state'],'independent')
    def test_repeated_family_and_same_record_never_supply_two_independent_questions(self):
        a=self.row('a','same',1);b=self.row('b','same',2)
        self.assertEqual(assess_node([a,a,b],DEFAULT_SETTINGS)['independent_families'],1)
    def test_stability_requires_real_retest_and_spacing_not_only_more_correct(self):
        rows=[self.row('a','f1',1),self.row('b','f2',2),self.row('c','f3',3)]
        self.assertEqual(assess_node(rows,DEFAULT_SETTINGS)['state'],'independent')
        rows[-1].update(paper_type='retest',occurred_at=86400)
        self.assertEqual(assess_node(rows,DEFAULT_SETTINGS)['state'],'independent')
        rows[-1]['occurred_at']=86401
        self.assertEqual(assess_node(rows,DEFAULT_SETTINGS)['state'],'stable_retest')
    def test_new_error_reminds_without_erasing_valid_earlier_milestone(self):
        rows=[self.row('a','f1',1),self.row('b','f2',2),self.row('c','f3',3,state='incorrect',independent=False)]
        r=assess_node(rows,DEFAULT_SETTINGS);self.assertEqual(r['state'],'needs_practice');self.assertEqual(r['milestone'],'independent')
        rows += [self.row('d','f4',4),self.row('e','f5',5)]
        self.assertEqual(assess_node(rows,DEFAULT_SETTINGS)['state'],'independent')
    def test_independence_requires_known_first_only_no_help_or_self_report(self):
        a=dict(first_answer='5',final_answer='5',events=[{'answer':'5'}],assistance_recorded=False,self_assessment=None)
        self.assertTrue(independent_first(a))
        for changes in (dict(first_answer='4'),dict(events=[{'answer':'4'},{'answer':'5'}]),dict(assistance_recorded=True),
                        dict(assistance_recorded=None),dict(self_assessment=4),dict(first_answer='',final_answer='')):
            self.assertFalse(independent_first({**a,**changes}))
        del a['assistance_recorded'];self.assertFalse(independent_first(a))
    def test_pending_unanswered_and_self_assessment_do_not_become_errors(self):
        rows=[self.row('a','f1',1,state='pending',independent=False),self.row('b','f2',2,state='unanswered',independent=False,has_activity=False)]
        r=assess_node(rows,DEFAULT_SETTINGS);self.assertEqual(r['state'],'practicing');self.assertEqual(r['confirmed_errors'],0)


class KnowledgeTests(KnowledgeFixtureMixin,unittest.TestCase):
    def setUp(self):self.setup_knowledge()
    def test_empty_graph_has_stable_scope_ids_no_fabricated_curriculum_or_mastery(self):
        a=self.graph();b=self.graph(self.t)
        self.assertEqual(a['snapshot_ref'],b['snapshot_ref']);self.assertIsNone(a['curriculum_id'])
        self.assertEqual(len([n for n in a['nodes'] if n['kind']=='skill']),6)
        self.assertEqual(self.node(a)['state'],'unexplored');self.assertEqual(a['source_coverage']['included'],['teacher_task'])
        self.assertNotIn('mastery_probability',json.dumps(a));self.assertNotIn('mastery_rate',json.dumps(a))
    def test_actual_feedback_updates_same_student_teacher_snapshot_and_deduplicates_reads(self):
        a=self.learning_task('first');first=self.graph();self.assertEqual(self.node(first)['state'],'practicing')
        self.clock.now+=1;self.learning_task('second');second=self.graph()
        self.assertEqual(self.node(second)['state'],'independent');self.assertNotEqual(first['snapshot_ref'],second['snapshot_ref'])
        for _ in range(3):self.assertEqual(self.graph(self.t)['snapshot_ref'],second['snapshot_ref'])
        self.assertEqual(second['summary']['unique_attempts'],2)
        self.assertEqual(self.node(second)['independent_families'],2)
        self.assertEqual({e['task_id'] for e in self.node(second)['evidence']}&{a['task']['id']},{a['task']['id']})
    def test_saved_modified_and_unreleased_work_is_practice_not_independent_or_wrong(self):
        self.learning_task('edited',edited=True);self.learning_task('unreleased',release=False)
        n=self.node();self.assertEqual(n['state'],'practicing');self.assertEqual(n['independent_families'],0)
        self.assertEqual(n['confirmed_errors'],0);self.assertTrue(any(e['state']=='pending' for e in n['evidence']))
    def test_correction_withdraws_old_conclusion_then_new_release_changes_both_views(self):
        self.learning_task('positive-a');self.clock.now+=1;row=self.learning_task('positive-b');old=self.graph()
        self.assertEqual(self.node(old)['state'],'independent')
        current=self.grading.get(self.t.token,row['task']['id'],self.s.account['id'])['grading']
        changed=self.grading.correct_feedback(self.t.token,row['task']['id'],self.s.account['id'],
            expected_submission_ref=row['submission']['submission_ref'],expected_grading_ref=current['grading_ref'],
            items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=0)],teacher_comment='修正误判及关联知识。',knowledge_skills=['S02'])],
            review_reason='复核发现原先评分和知识点有误。',command_id='correct-knowledge-feedback')
        pending=self.graph();self.assertEqual(self.node(pending)['state'],'practicing');self.assertEqual(self.node(pending,'S02')['confirmed_errors'],0)
        self.grading.release_feedback(self.t.token,row['task']['id'],self.s.account['id'],expected_grading_ref=changed['grading_ref'],include_answers=False,command_id='release-corrected-knowledge')
        revised=self.graph(self.t);self.assertEqual(revised['snapshot_ref'],self.graph()['snapshot_ref'])
        self.assertEqual(self.node(revised,'S02')['state'],'needs_practice');self.assertEqual(self.node(revised)['independent_families'],1)
        history=self.knowledge.history(self.s.token,self.cl['id'],self.s.account['id'])
        self.assertTrue(any(h['snapshot_ref']==old['snapshot_ref'] for h in history['items']))
    def test_answer_disclosure_does_not_add_an_attempt_or_change_learning_state(self):
        row=self.learning_task('disclose');before=self.graph()
        current=self.grading.get(self.t.token,row['task']['id'],self.s.account['id'])['grading']
        self.grading.release_feedback(self.t.token,row['task']['id'],self.s.account['id'],expected_grading_ref=current['grading_ref'],include_answers=True,command_id='only-disclose-answer')
        after=self.graph();self.assertEqual(after['summary']['unique_attempts'],1)
        self.assertEqual(self.node(after)['independent_families'],1);self.assertEqual(self.node(after)['state'],self.node(before)['state'])
    def test_multi_skill_question_is_not_two_global_learning_achievements(self):
        self.learning_task('multi-knowledge',skills=['S01','S02']);g=self.graph()
        self.assertEqual(self.node(g)['independent_families'],1);self.assertEqual(self.node(g,'S02')['independent_families'],1)
        self.assertEqual(g['summary']['unique_attempts'],1)
    def test_actual_retest_after_gap_is_required_and_traceable(self):
        self.learning_task('original-error',correct=False);self.clock.now+=1
        self.learning_task('repair-a');self.clock.now+=1;self.learning_task('repair-b')
        self.assertEqual(self.node()['state'],'independent')
        self.clock.now+=86401;self.t=self.auth.login('teacher1',PASSWORD);self.s=self.auth.login('student1',PASSWORD)
        row=self.learning_task('spaced-retest',paper_type='retest');n=self.node()
        self.assertEqual(n['state'],'stable_retest');self.assertTrue(any(e['task_id']==row['task']['id'] and e['paper_type']=='retest' for e in n['evidence']))
    def test_owner_class_membership_and_rejoin_never_reuse_old_evidence(self):
        self.learning_task('binding-data');old=self.graph()
        for who,sid in ((self.s2,self.s.account['id']),(self.accounts['teacher2'],self.s.account['id']),(self.s,self.s2.account['id'])):
            with self.assertRaises(AccessError):self.graph(who,sid)
        self.classes.remove_member(self.t.token,self.cl['id'],self.s.account['id'],command_id='remove-knowledge-student')
        with self.assertRaises(AccessError):self.graph(self.t)
        code=self.classes.get_invite(self.t.token,self.cl['id'])['code'];preview=self.classes.preview_join(self.s.token,code)
        self.classes.confirm_join(self.s.token,preview['intent_token'],command_id='knowledge-rejoin')
        new=self.graph();self.assertEqual(self.node(new)['state'],'unexplored')
        self.assertNotEqual(old['membership_version'],new['membership_version'])
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(old['snapshot_ref']))['summary']['unique_attempts'],1)
    def test_archive_revokes_current_teacher_and_student_graph_access(self):
        self.graph();self.classes.archive(self.t.token,self.cl['id'],command_id='archive-knowledge')
        for who in (self.t,self.s):
            with self.assertRaises(AccessError):self.graph(who)

    def test_history_rechecks_exact_membership_cycle_between_its_two_transactions(self):
        self.learning_task('history-binding');old=self.graph();original=self.knowledge.graph
        def rejoin_between_transactions(*a,**kw):
            graph=original(*a,**kw)
            self.classes.remove_member(self.t.token,self.cl['id'],self.s.account['id'],command_id='history-gap-remove')
            code=self.classes.get_invite(self.t.token,self.cl['id'])['code'];preview=self.classes.preview_join(self.s.token,code)
            self.classes.confirm_join(self.s.token,preview['intent_token'],command_id='history-gap-rejoin')
            return graph
        self.knowledge.graph=rejoin_between_transactions
        with self.assertRaises(AccessError):self.knowledge.history(self.t.token,self.cl['id'],self.s.account['id'])
        self.knowledge.graph=original
        new=self.graph();self.assertNotEqual(old['membership_version'],new['membership_version'])
        self.assertEqual(self.node(new)['state'],'unexplored')
    def test_policy_is_versioned_configurable_bounded_teacher_only_and_replay_safe(self):
        p=self.knowledge.policy(self.t.token,self.cl['id']);settings={**p['settings'],'independent_families':3,'stable_families':4}
        kw=dict(expected_ref=p['policy_ref'],settings=settings,reason='依据本班情况提高证据数量要求。',command_id='knowledge-policy-change')
        changed=self.knowledge.configure_policy(self.t.token,self.cl['id'],**kw)
        self.assertEqual(self.knowledge.configure_policy(self.t.token,self.cl['id'],**kw),changed)
        self.assertEqual(self.graph()['policy']['settings']['independent_families'],3)
        for who,values in ((self.s,settings),(self.t,{**settings,'independent_families':1}),(self.accounts['teacher2'],settings)):
            with self.assertRaises(AccessError):self.knowledge.configure_policy(who.token,self.cl['id'],**{**kw,'settings':values,'command_id':'invalid-policy-'+who.account['id']})
    def test_types_are_confirmed_math_categories_not_answer_formats_and_student_sees_no_candidate_map(self):
        tax=self.knowledge.types(self.t.token,self.cl['id'])
        types=[dict(id='signed-addition',title='异号数相加',description='比较绝对值再确定符号。',skill_ids=['S01'],question_refs=[self.q['artifact_ref']])]
        changed=self.knowledge.configure_types(self.t.token,self.cl['id'],expected_ref=tax['taxonomy_ref'],types=types,
            reason='已核对该题考查的具体数学题型。',command_id='confirm-problem-type')
        g=self.graph();nodes=[n for n in g['nodes'] if n['kind']=='problem_type']
        self.assertEqual([n['title'] for n in nodes],['异号数相加']);self.assertNotIn('question_refs',json.dumps(g))
        self.assertNotEqual(changed['taxonomy_ref'],tax['taxonomy_ref'])
        with self.assertRaises(AccessError):self.knowledge.types(self.s.token,self.cl['id'])
        with self.assertRaises(AccessError):self.knowledge.configure_types(self.t.token,self.cl['id'],expected_ref=changed['taxonomy_ref'],
            types=[{**types[0],'skill_ids':['invented']}],reason='不应接受猜测的知识点。',command_id='bad-type')
    def test_public_graph_contains_no_answers_private_review_or_rule_inputs(self):
        self.learning_task('private');wire=json.dumps(self.graph(),ensure_ascii=False)
        for key in ('"answer":','"first_answer":','"final_answer":','"private_review_reason":','"criteria_scores":','"grading_rule_ref":','"raw":'):
            self.assertNotIn(key,wire)
    def test_class_overview_uses_same_graph_and_real_completion_not_zero_scores(self):
        self.learning_task('overview',release=False);o=self.knowledge.overview(self.t.token,self.cl['id'])
        self.assertEqual(o['summary']['submitted'],1);self.assertEqual(o['summary']['awaiting_feedback'],1)
        student=next(x for x in o['students'] if x['student_id']==self.s.account['id'])
        self.assertEqual(student['snapshot_ref'],self.graph()['snapshot_ref']);self.assertNotIn('score',student)
        with self.assertRaises(AccessError):self.knowledge.overview(self.s.token,self.cl['id'])
    def test_concurrent_reads_and_cold_reopen_preserve_single_snapshot(self):
        self.learning_task('cold-read')
        with ThreadPoolExecutor(max_workers=2) as p:rows=list(p.map(lambda _:self.graph(),range(2)))
        self.assertEqual(rows[0]['snapshot_ref'],rows[1]['snapshot_ref'])
        reopened=LocalStore.open(self.root,db_path=self.store.path,key_id=hashlib.sha256(KEY).hexdigest())
        k=KnowledgeService(reopened,self.auth,self.tasks,self.questions.catalog,clock=self.clock)
        self.assertEqual(k.graph(self.s.token,self.cl['id'],self.s.account['id'])['snapshot_ref'],rows[0]['snapshot_ref'])
    def test_capacity_error_never_overwrites_old_snapshot_as_current_success(self):
        old=self.graph();self.learning_task('lineage-capacity');limit=self.store._lineage_limit;self.store._lineage_limit=5
        try:
            with self.assertRaises(AccessError) as caught:self.graph()
            self.assertEqual(caught.exception.code,'knowledge_capacity_exceeded')
        finally:self.store._lineage_limit=limit
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(old['snapshot_ref']))['summary']['unique_attempts'],0)

    def test_actual_same_family_across_tasks_does_not_inflate_independent_evidence(self):
        self.learning_task('repeat-a',family='same-math-family');self.learning_task('repeat-b',family='same-math-family')
        g=self.graph();self.assertEqual(self.node(g)['independent_families'],1);self.assertEqual(self.node(g)['state'],'practicing')
        self.assertEqual(g['summary']['unique_attempts'],2)

    def test_policy_recompute_and_history_pagination_are_version_bound(self):
        self.learning_task('policy-a');self.learning_task('policy-b');old=self.graph()
        self.assertEqual(self.node(old)['state'],'independent')
        p=self.knowledge.policy(self.t.token,self.cl['id'])
        for i in range(22):
            settings=dict(independent_families=3,stable_families=4,retest_gap_seconds=86400+i)
            p=self.knowledge.configure_policy(self.t.token,self.cl['id'],expected_ref=p['policy_ref'],settings=settings,
                reason='版本化调整当前班级证据要求。',command_id='policy-history-'+str(i));self.graph()
        self.assertEqual(self.node()['state'],'practicing')
        first=self.knowledge.history(self.s.token,self.cl['id'],self.s.account['id']);self.assertEqual(len(first['items']),20)
        next_page=self.knowledge.history(self.s.token,self.cl['id'],self.s.account['id'],before_version=first['next_before_version'])
        versions=[v['snapshot_ref']['version'] for v in first['items']+next_page['items']]
        self.assertEqual(len(versions),len(set(versions)));self.assertIn(old['snapshot_ref']['version'],versions)

    def test_type_evidence_uses_actual_confirmed_question_mapping(self):
        row=self.learning_task('type-evidence');tax=self.knowledge.types(self.t.token,self.cl['id'])
        self.knowledge.configure_types(self.t.token,self.cl['id'],expected_ref=tax['taxonomy_ref'],
            types=[dict(id='signed-addition',title='异号数相加',description='已审题映射。',skill_ids=['S01'],question_refs=[row['question']['artifact_ref']])],
            reason='确认本次任务题目的数学题型。',command_id='type-evidence-map')
        g=self.graph();n=next(n for n in g['nodes'] if n['kind']=='problem_type')
        self.assertEqual(n['independent_families'],1);self.assertEqual(n['evidence'][0]['task_id'],row['task']['id'])
        self.assertEqual(g['summary']['unique_attempts'],1)

    def test_foreign_or_draft_question_does_not_become_confirmed_type_mapping(self):
        from tests.test_ict_questions import reviewed_content
        foreign=self.questions.save_manual(self.accounts['teacher2'].token,content=reviewed_content(),command_id='foreign-knowledge-q')
        draft=self.questions.save_manual(self.t.token,content=reviewed_content(),command_id='draft-knowledge-q')
        tax=self.knowledge.types(self.t.token,self.cl['id'])
        for i,q in enumerate((foreign,draft)):
            with self.assertRaises(AccessError):self.knowledge.configure_types(self.t.token,self.cl['id'],expected_ref=tax['taxonomy_ref'],
                types=[dict(id='not-confirmed',title='不应采纳',description='',skill_ids=['S01'],question_refs=[q['artifact_ref']])],
                reason='未审定或别人的候选不应映射。',command_id='bad-mapping-'+str(i))
        self.assertEqual(self.knowledge.types(self.t.token,self.cl['id'])['types'],[])

    def test_empty_submitted_answer_never_becomes_confirmed_error_or_exploration(self):
        task=self.publish();event=self.tasks.save_answer(self.s.token,task['id'],'1','',client_event_id='empty-answer')
        sub=self.tasks.submit(self.s.token,task['id'],last_event_id=event['event_id'],command_id='empty-submit')
        mark=self.grading.grade(self.t.token,task['id'],self.s.account['id'],expected_submission_ref=sub['submission_ref'],expected_grading_ref=None,
            items=[dict(number='1',criteria_scores=[dict(criterion_id='final',score=0)],teacher_comment='未作答，不等于识别错误。')],
            review_reason='确认留空，不作为学生知识错误证据。',command_id='empty-grade')
        self.grading.release_feedback(self.t.token,task['id'],self.s.account['id'],expected_grading_ref=mark['grading_ref'],include_answers=False,command_id='empty-release')
        n=self.node();self.assertEqual(n['state'],'unexplored');self.assertEqual(n['confirmed_errors'],0)

    def test_catalog_revision_preserves_ids_and_policy_updates_bind_new_catalog(self):
        from ict_agent.source_catalog import SourceCatalog
        old=self.graph();folder=self.root/'catalog-revision';(folder/'core').mkdir(parents=True)
        data=self.questions.catalog.catalog()['catalog'];data['skills'][0]['title']='有理数运算（修订名称）'
        (folder/'core/catalog.json').write_text(json.dumps(data,ensure_ascii=False),'utf-8')
        service=KnowledgeService(self.store,self.auth,self.tasks,SourceCatalog(folder),clock=self.clock)
        g=service.graph(self.s.token,self.cl['id'],self.s.account['id'])
        self.assertEqual(self.node(old)['id'],self.node(g)['id']);self.assertNotEqual(old['catalog_ref'],g['catalog_ref'])
        p=service.policy(self.t.token,self.cl['id'])
        changed=service.configure_policy(self.t.token,self.cl['id'],expected_ref=p['policy_ref'],settings=p['settings'],
            reason='目录版本更新后保留本班评估阈值。',command_id='rebind-policy-catalog')
        self.assertEqual(self.store.load_revision(ArtifactRef.from_dict(changed['policy_ref']))['catalog_ref'],g['catalog_ref'])

if __name__=='__main__':unittest.main()
