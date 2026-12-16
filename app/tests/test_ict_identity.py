import unittest
from contextlib import closing
import sqlite3
from tests.ict_local_fixtures import setup_local,PASSWORD,KEY

try:
    from ict_agent.identity import IdentityService,AccessError
except ModuleNotFoundError:
    IdentityService=None
    AccessError=ValueError


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(IdentityService,'Real server-side identity required')
        self.root,self.store,self.clock=setup_local(self)
        self.auth=IdentityService(self.store,server_key=KEY,clock=self.clock)

    def register(self,name='student1',role='student'):
        return self.auth.register(name,PASSWORD,role,display_name='测试昵称')

    def test_registration_stores_salted_hash_not_password_or_role_switch(self):
        user=self.register();self.assertEqual(user['role'],'student')
        self.assertNotIn('password_hash',user)
        self.assertNotIn(PASSWORD,self.store.path.read_bytes().decode('latin1'))
        with closing(sqlite3.connect(self.store.path)) as c:
            hashed=c.execute('SELECT password_hash FROM ict_accounts').fetchone()[0]
        self.assertTrue(hashed.startswith('scrypt$32768$8$3$'))
        with self.assertRaises(AccessError):self.auth.register('STUDENT1',PASSWORD,'teacher')
        with self.assertRaises(AccessError):self.auth.register('admin1',PASSWORD,'admin')

    def test_password_policy_rejects_short_and_overlong_without_truncation(self):
        for pw in ['short','a'*129]:
            with self.assertRaises(AccessError):self.auth.register('student1',pw,'student')
        self.auth.register('student1','好'*15,'student')
        self.auth.login('student1','好'*15)
        with self.assertRaises(AccessError):self.auth.login('student1','好'*15+'x')

    def test_login_unknown_and_wrong_password_have_same_error(self):
        self.register();codes=[]
        for username,pw in [('unknown','not the correct passphrase'),('student1','not the correct passphrase')]:
            with self.assertRaises(AccessError) as error:self.auth.login(username,pw)
            codes.append((error.exception.code,error.exception.status))
        self.assertEqual(codes[0],codes[1]);self.assertEqual(codes[0][1],401)

    def test_session_hashed_csrf_stable_logout_immediate(self):
        self.register();login=self.auth.login('student1',PASSWORD)
        actor=self.auth.authenticate(login.token)
        self.assertEqual(actor.role,'student')
        self.assertEqual(self.auth.csrf_for(login.token),login.csrf)
        self.auth.verify_csrf(login.token,login.csrf)
        with self.assertRaises(AccessError):self.auth.verify_csrf(login.token,'wrong')
        with closing(sqlite3.connect(self.store.path)) as c:
            dump=' '.join(str(tuple(r)) for r in c.execute('SELECT * FROM ict_sessions'))
        self.assertNotIn(login.token,dump)
        self.auth.logout(login.token)
        with self.assertRaises(AccessError):self.auth.authenticate(login.token)

    def test_idle_and_absolute_deadlines_and_disabled_accounts(self):
        self.register();login=self.auth.login('student1',PASSWORD)
        self.clock.now+=1800
        with self.assertRaises(AccessError):self.auth.authenticate(login.token)
        login=self.auth.login('student1',PASSWORD)
        for i in range(15):self.clock.now+=1700;self.auth.authenticate(login.token)
        self.clock.now=login.expires_at
        with self.assertRaises(AccessError):self.auth.authenticate(login.token)
        login=self.auth.login('student1',PASSWORD)
        with self.store._connection(True) as c:c.execute('UPDATE ict_accounts SET disabled=1')
        with self.assertRaises(AccessError):self.auth.authenticate(login.token)

    def test_role_is_read_from_database_and_login_attempts_are_throttled(self):
        self.register();login=self.auth.login('student1',PASSWORD)
        with self.assertRaises(AccessError):self.auth.authenticate({'role':'teacher','id':'student1'})
        for i in range(8):
            try:self.auth.login('student1','not the correct passphrase')
            except AccessError:pass
        with self.assertRaises(AccessError) as error:self.auth.login('student1',PASSWORD)
        self.assertEqual(error.exception.status,429)
        self.clock.now+=301;self.auth.login('student1',PASSWORD)

    def test_invalid_unicode_and_nonstring_fields_fail_cleanly(self):
        for display in [{},'\ud800']:
            with self.assertRaises(AccessError):self.auth.register('student1',PASSWORD,'student',display_name=display)
        with self.assertRaises(AccessError):self.auth.register('student1','\ud800'*15,'student')
        self.register();login=self.auth.login('student1',PASSWORD)
        with self.assertRaises(AccessError):self.auth.verify_csrf(login.token,'非ASCII')

    def test_deadline_rechecked_after_database_lock_acquisition(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        self.register();login=self.auth.login('student1',PASSWORD)
        original=self.store._connection
        @contextmanager
        def delayed(*a,**kw):
            with original(*a,**kw) as c:
                self.clock.now+=1800
                yield c
        with patch.object(self.store,'_connection',delayed):
            with self.assertRaises(AccessError):self.auth.authenticate(login.token)


if __name__=='__main__':unittest.main()
