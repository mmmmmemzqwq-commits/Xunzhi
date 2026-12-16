"""Engine-only synthetic sources, not proof of real TaskService completion."""
import uuid
from tests.ict_points_fixtures import PointsFixtureMixin
from ict_agent.models import ArtifactRef

LIMIT_NAMES=('max_awards_per_student','per_day_count','per_week_count','daily_positive','weekly_positive','daily_negative','weekly_negative')
def point_rule(**changes):
    r=dict(name='完整参与',description='教师选择的本班过程规则。',mode='automatic',trigger='unit_completed',signed_delta=4,enabled=True,
        starts_at=None,ends_at=None,student_ids=[],task_ids=[],conditions=[dict(field='full_unit',op='eq',value=True)],
        requires_confirmation=False,limits={n:None for n in LIMIT_NAMES},stack_group=None,priority=0)
    r.update(changes);return r

class PointRulesFixtureMixin(PointsFixtureMixin):
    def setup_rule_engine(self):
        self.setup_points();self.assertTrue(callable(getattr(self.points,'create_rule',None)),'Teacher-defined versioned rules are not implemented yet');self.rule_seq=0
    def rule(self,**changes):
        self.rule_seq+=1;return self.points.create_rule(self.token('teacher1'),self.cid,rule=point_rule(**changes),command_id='rule-'+str(self.rule_seq))
    def source(self,key='source1',facts=None,*,valid=True,kind='unit_completed',student='student1',when=None,available=None):
        facts=dict(full_unit=True) if facts is None else facts
        # These are explicitly synthetic trusted-provider inputs; HTTP clients
        # must never be allowed to submit this structure to award themselves.
        ref=self.store.save_revision('submission','engine-basis-'+uuid.uuid4().hex,payload=dict(type='synthetic_engine_basis',class_id=self.cid,learner_id=self.sid(student),facts=facts),input_refs=(),idempotency_key='basis-'+uuid.uuid4().hex)
        with self.store._connection(True) as c:
            member=c.execute('SELECT version FROM ict_memberships WHERE class_id=? AND student_id=?',(self.cid,self.sid(student))).fetchone()[0]
            result=self.points._capture_source(c,class_id=self.cid,teacher_id=self.sid('teacher1'),student_id=self.sid(student),membership_version=member,
                source_key=key,source_type=kind,occurred_at=self.clock.now if when is None else when,facts=facts,available_fields=list(facts) if available is None else available,basis_refs=(ref,),valid=valid)
        self.points.process_pending(self.token('teacher1'),self.cid)
        return result
    def claims(self,student=None):return self.points.claims(self.token('teacher1'),self.cid,student_id=self.sid(student) if student else None)['items']
    def claim_for(self,rule):return next(c for c in self.claims() if c['rule_ref']['id']==rule['rule_ref']['id'])
