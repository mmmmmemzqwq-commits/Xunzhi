"""Synthetic local class/point fixtures. Never uses a live workspace or cloud."""
from tests.ict_local_fixtures import setup_local,KEY,PASSWORD
from ict_agent.identity import IdentityService
from ict_agent.classes import ClassService
try:
 from ict_agent.points import PointsService
except ModuleNotFoundError:PointsService=None

class PointsFixtureMixin:
 def setup_points(self):
  self.assertIsNotNone(PointsService,'A real teacher-controlled points service is required, not UI-only balances')
  self.root,self.store,self.clock=setup_local(self);self.clock.now=1794470000.0
  self.auth=IdentityService(self.store,server_key=KEY,clock=self.clock);self.users={};self.tokens={}
  for name,role in [('teacher1','teacher'),('teacher2','teacher'),('student1','student'),('student2','student'),('student3','student')]:
   self.users[name]=self.auth.register(name,PASSWORD,role);self.tokens[name]=self.auth.login(name,PASSWORD).token
  self.classes=ClassService(self.store,self.auth,server_key=KEY,clock=self.clock);self.cl=self.classes.create(self.token('teacher1'),'积分合成验收班',command_id='class');self.cid=self.cl['id'];self.other=self.classes.create(self.token('teacher2'),'另一教师的班级',command_id='other-class')
  self.join('student1');self.join('student2');self.join('student3');self.points=PointsService(self.store,self.auth,clock=self.clock)
 def token(self,name):return self.tokens[name]
 def sid(self,name='student1'):return self.users[name]['id']
 def join(self,name,*,key=None):
  code=self.classes.get_invite(self.token('teacher1'),self.cid)['code'];intent=self.classes.preview_join(self.token(name),code)
  return self.classes.confirm_join(self.token(name),intent['intent_token'],command_id=key or 'join-'+name)
 def give(self,delta,*,students=None,key='give',period_at=None):
  return self.points.adjust(self.token('teacher1'),self.cid,student_ids=students or [self.sid()],signed_delta=delta,reason='合成验收教师明确记录课堂参与，不改学业成绩。',command_id=key,period_at=period_at)
 def balance(self,name='student1'):return self.points.wallet(self.token(name),self.cid,self.sid(name))['balance']
