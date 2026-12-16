"""Class ownership and time/generation-bound, multi-use invitations."""
import base64
import hashlib
import hmac
import json
import math
import secrets
import time
import uuid
from cryptography.fernet import Fernet,InvalidToken
from .identity import AccessError,audit,consume_limit,token_hash
from .models import identifier
from .store import _hash,_json

SCOPE='g7-equations-demo-v1'
ALPHABET='ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


class ClassService:
    def __init__(self,store,identity,*,server_key,clock=time.time,points=None):
        if hashlib.sha256(server_key).hexdigest()!=store._key_id:raise ValueError('server_key_mismatch')
        self.store,self.auth,self.clock=store,identity,clock
        self._key=server_key;self._fernet=Fernet(base64.urlsafe_b64encode(server_key))
        self.points=None
        if points is not None:self.bind_points(points)

    def bind_points(self,points):
        if points.store is not self.store or points.auth is not self.auth:raise ValueError('points_context_mismatch')
        self.points=points

    def _point_roster(self,c,cid,**kwargs):
        return self.points.capture_class_roster(c,cid,**kwargs) if self.points is not None else None

    def _point_transition(self,c,cid,kind,actor_id,before,*,old_member=None,new_member=None):
        self._point_roster(c,cid,transition=dict(kind=kind,actor_id=actor_id,occurred_at=self._now(),
            before_roster_ref=before.to_dict() if before else None,old_member=old_member,new_member=new_member))

    def _now(self):
        now=self.clock()
        if type(now) not in (int,float) or not math.isfinite(now):raise AccessError('server_clock_error',503)
        return now

    def _owned(self,c,actor,cid):
        if actor.role!='teacher':raise AccessError('permission_denied',403)
        row=c.execute('SELECT * FROM ict_classes WHERE id=? AND owner_id=?',(cid,actor.id)).fetchone()
        if row is None:raise AccessError('not_found',404)
        return row

    def _card(self,c,cid):
        row=c.execute('''SELECT x.*,a.display_name AS teacher_name FROM ict_classes x
            JOIN ict_accounts a ON a.id=x.owner_id WHERE x.id=?''',(cid,)).fetchone()
        if row is None:raise AccessError('not_found',404)
        out={k:row[k] for k in ('id','name','scope_id','curriculum_id','grade','status','join_enabled','created','teacher_name')}
        out['member_count']=c.execute("SELECT count(*) FROM ict_memberships WHERE class_id=? AND state='active'",(cid,)).fetchone()[0]
        return out

    def _prior(self,c,actor,key,operation,request):
        try:identifier(key)
        except ValueError:raise AccessError('invalid_command_id') from None
        row=c.execute('SELECT * FROM ict_class_commands WHERE actor_id=? AND command_id=?',(actor.id,key)).fetchone()
        if row:
            if row['operation']!=operation or row['request_digest']!=_hash(request):raise AccessError('command_conflict',409)
            return json.loads(row['result_json'])
        return None

    def _remember(self,c,actor,key,operation,request,result,now):
        c.execute('INSERT INTO ict_class_commands VALUES(?,?,?,?,?,?)',
                  (actor.id,key,operation,_hash(request),_json(result),now))

    def create(self,token,name,*,command_id,scope_id=SCOPE):
        if (not isinstance(name,str) or not 1<=len(name.strip())<=60 or any(ord(x)<32 for x in name)
                or scope_id!=SCOPE):raise AccessError('invalid_class')
        try:name.encode('utf-8')
        except UnicodeError:raise AccessError('invalid_class') from None
        name=name.strip();request=dict(name=name,scope_id=scope_id);now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            now=self._now()
            prior=self._prior(c,actor,command_id,'create',request)
            if prior:return self._card(c,prior['class_id'])
            cid=uuid.uuid4().hex
            c.execute('INSERT INTO ict_classes VALUES(?,?,?,?,NULL,7,\'active\',1,0,?)',(cid,actor.id,name,scope_id,now))
            self._point_roster(c,cid,created=True,transition=dict(kind='class_created',actor_id=actor.id,occurred_at=now))
            audit(c,actor.id,'class_created',now,class_id=cid)
            self._remember(c,actor,command_id,'create',request,{'class_id':cid},now)
            return self._card(c,cid)

    def list(self,token):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            if actor.role=='teacher':ids=[r[0] for r in c.execute('SELECT id FROM ict_classes WHERE owner_id=? ORDER BY created,id',(actor.id,))]
            else:ids=[r[0] for r in c.execute("SELECT class_id FROM ict_memberships WHERE student_id=? AND state='active' ORDER BY joined_at,class_id",(actor.id,))]
            return [self._card(c,id) for id in ids]

    def _expire(self,c,now):
        c.execute('UPDATE ict_invites SET revoked=1,encrypted_code=NULL WHERE expires<=?',(now,))

    def _digest_code(self,code):return hmac.new(self._key,b'ict-invite-v1:'+code.encode('ascii'),hashlib.sha256).hexdigest()

    def _new_invite(self,c,cid,now):
        self._expire(c,now)
        c.execute('UPDATE ict_invites SET revoked=1,encrypted_code=NULL WHERE class_id=? AND revoked=0',(cid,))
        generation=c.execute('SELECT invite_generation FROM ict_classes WHERE id=?',(cid,)).fetchone()[0]+1
        for _ in range(16):
            code=''.join(secrets.choice(ALPHABET) for _ in range(8));digest=self._digest_code(code)
            if not c.execute('SELECT 1 FROM ict_invites WHERE code_digest=?',(digest,)).fetchone():break
        else:raise AccessError('invite_allocation_failed',503)
        c.execute('INSERT INTO ict_invites VALUES(?,?,?,?,?,?,0)',
                  (cid,generation,digest,self._fernet.encrypt(code.encode('ascii')),now,now+600))
        c.execute('UPDATE ict_classes SET invite_generation=? WHERE id=?',(generation,cid))
        return generation

    def get_invite(self,token,cid):
        now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');row=self._owned(c,actor,cid)
            now=self._now()
            self._expire(c,now)
            if row['status']!='active' or not row['join_enabled']:
                return dict(class_id=cid,enabled=False,code=None,generation=row['invite_generation'],issued_at=None,expires_at=None,server_time=now)
            invite=c.execute('SELECT * FROM ict_invites WHERE class_id=? AND revoked=0',(cid,)).fetchone()
            if invite is None:
                self._new_invite(c,cid,now)
                invite=c.execute('SELECT * FROM ict_invites WHERE class_id=? AND revoked=0',(cid,)).fetchone()
            try:code=self._fernet.decrypt(invite['encrypted_code']).decode('ascii')
            except (InvalidToken,TypeError,UnicodeError):raise AccessError('invite_key_unavailable',503) from None
            return dict(class_id=cid,enabled=True,code=code,generation=invite['generation'],
                        issued_at=invite['issued'],expires_at=invite['expires'],server_time=now)

    def rotate_invite(self,token,cid,*,command_id):
        now=self._now();request={'class_id':cid}
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');row=self._owned(c,actor,cid)
            now=self._now()
            prior=self._prior(c,actor,command_id,'rotate',request)
            if not prior:
                if row['status']!='active' or not row['join_enabled']:raise AccessError('class_not_accepting',409)
                generation=self._new_invite(c,cid,now)
                self._remember(c,actor,command_id,'rotate',request,{'generation':generation},now)
                audit(c,actor.id,'invite_rotated',now,class_id=cid)
        return self.get_invite(token,cid)

    def _rate(self,token,source,kind):
        now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            now=self._now()
            a=consume_limit(c,kind+':user:'+actor.id,20,60,now)
            b=consume_limit(c,kind+':source:'+hashlib.sha256(str(source).encode()).hexdigest(),120,60,now)
        if not(a and b):raise AccessError('rate_limited',429)

    def preview_join(self,token,code,*,source='local'):
        self._rate(token,source,'preview');now=self._now()
        if not isinstance(code,str):raise AccessError('invalid_invite')
        code=code.strip().upper()
        if len(code)!=8 or any(ch not in ALPHABET for ch in code):raise AccessError('invalid_invite')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student');now=self._now();self._expire(c,now)
            row=c.execute('''SELECT i.*,x.name,x.scope_id,x.curriculum_id,x.status,x.join_enabled,
                x.invite_generation,a.display_name AS teacher_name FROM ict_invites i
                JOIN ict_classes x ON x.id=i.class_id JOIN ict_accounts a ON a.id=x.owner_id
                WHERE i.code_digest=?''',(self._digest_code(code),)).fetchone()
            if (row is None or row['revoked'] or row['status']!='active' or not row['join_enabled']
                    or row['generation']!=row['invite_generation'] or not row['issued']<=now<row['expires']):
                raise AccessError('invite_updated',410)
            intent=secrets.token_urlsafe(32);expires=min(now+120,row['expires'])
            c.execute('INSERT INTO ict_join_intents VALUES(?,?,?,?,?,0)',
                      (token_hash(intent),actor.id,row['class_id'],row['generation'],expires))
            member=c.execute('SELECT state FROM ict_memberships WHERE class_id=? AND student_id=?',(row['class_id'],actor.id)).fetchone()
            return dict(intent_token=intent,expires_at=expires,already_joined=bool(member and member['state']=='active'),
                classroom=dict(id=row['class_id'],name=row['name'],scope_id=row['scope_id'],teacher_name=row['teacher_name']))

    def _member(self,c,cid,student):
        row=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(cid,student)).fetchone()
        if row is None:raise AccessError('not_found',404)
        return dict(row)

    def confirm_join(self,token,intent,*,command_id,source='local'):
        intent_hash=token_hash(intent);request={'intent_hash':intent_hash}
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            prior=self._prior(c,actor,command_id,'join',request)
            if prior:return self._member(c,prior['class_id'],actor.id)
        self._rate(token,source,'confirm');now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            now=self._now()
            prior=self._prior(c,actor,command_id,'join',request)
            if prior:return self._member(c,prior['class_id'],actor.id)
            p=c.execute('SELECT * FROM ict_join_intents WHERE token_hash=? AND student_id=?',(intent_hash,actor.id)).fetchone()
            if p is None or now>=p['expires']:raise AccessError('join_intent_expired',410)
            row=c.execute('''SELECT i.*,x.status,x.join_enabled,x.invite_generation FROM ict_invites i
                JOIN ict_classes x ON x.id=i.class_id WHERE i.class_id=? AND i.generation=?''',(p['class_id'],p['generation'])).fetchone()
            if (row is None or row['revoked'] or row['status']!='active' or not row['join_enabled']
                    or row['invite_generation']!=p['generation'] or not row['issued']<=now<row['expires']):
                raise AccessError('invite_updated',410)
            old=c.execute('SELECT * FROM ict_memberships WHERE class_id=? AND student_id=?',(p['class_id'],actor.id)).fetchone()
            if p['used'] and (old is None or old['state']!='active'):raise AccessError('join_intent_used',409)
            changing=old is None or old['state']!='active'
            before=self._point_roster(c,p['class_id']) if changing else None
            if old is None:
                c.execute("INSERT INTO ict_memberships VALUES(?,?,'active',?,NULL,1)",(p['class_id'],actor.id,now))
            elif old['state']!='active':
                c.execute("UPDATE ict_memberships SET state='active',joined_at=?,ended_at=NULL,version=version+1 WHERE class_id=? AND student_id=?",(now,p['class_id'],actor.id))
            if changing:self._point_transition(c,p['class_id'],'joined' if old is None else 'rejoined',actor.id,before,
                old_member=dict(old) if old else None,new_member=self._member(c,p['class_id'],actor.id))
            c.execute('UPDATE ict_join_intents SET used=1 WHERE token_hash=?',(intent_hash,))
            self._remember(c,actor,command_id,'join',request,{'class_id':p['class_id']},now)
            if old is None or old['state']!='active':audit(c,actor.id,'class_joined',now,class_id=p['class_id'])
            return self._member(c,p['class_id'],actor.id)

    def set_join_enabled(self,token,cid,enabled,*,command_id):
        if type(enabled) is not bool:raise AccessError('invalid_join_setting')
        request=dict(class_id=cid,enabled=enabled);now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');row=self._owned(c,actor,cid)
            if self._prior(c,actor,command_id,'join_setting',request):return self._card(c,cid)
            if row['status']!='active':raise AccessError('class_archived',409)
            c.execute('UPDATE ict_classes SET join_enabled=? WHERE id=?',(int(enabled),cid))
            if not enabled:c.execute('UPDATE ict_invites SET revoked=1,encrypted_code=NULL WHERE class_id=?',(cid,))
            self._remember(c,actor,command_id,'join_setting',request,{'class_id':cid},now)
            audit(c,actor.id,'join_setting_changed',now,class_id=cid)
            return self._card(c,cid)

    def _end_membership(self,token,cid,student,*,command_id,teacher):
        now=self._now()
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher' if teacher else 'student')
            if teacher:
                if self._owned(c,actor,cid)['status']!='active':raise AccessError('class_archived',409)
            else:student=actor.id
            operation='remove' if teacher else 'leave';request=dict(class_id=cid,student_id=student)
            if self._prior(c,actor,command_id,operation,request):return self._member(c,cid,student)
            old=self._member(c,cid,student);before=self._point_roster(c,cid) if old['state']=='active' else None
            c.execute("UPDATE ict_memberships SET state=?,ended_at=?,version=version+1 WHERE class_id=? AND student_id=? AND state='active'",('removed' if teacher else 'left',now,cid,student))
            if old['state']=='active':
                if self.points is not None:self.points.close_point_binding(c,cid,student,old['version'],actor_id=actor.id,reason='binding_'+operation)
                self._point_transition(c,cid,operation,actor.id,before,old_member=old,new_member=self._member(c,cid,student))
            self._remember(c,actor,command_id,operation,request,{'class_id':cid},now)
            audit(c,actor.id,'member_'+operation+('' if old['state']=='active' else '_noop'),now,class_id=cid,target_id=student)
            return self._member(c,cid,student)

    def leave(self,token,cid,*,command_id):return self._end_membership(token,cid,None,command_id=command_id,teacher=False)
    def remove_member(self,token,cid,student,*,command_id):return self._end_membership(token,cid,student,command_id=command_id,teacher=True)

    def archive(self,token,cid,*,command_id):
        now=self._now();request={'class_id':cid}
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');cl=self._owned(c,actor,cid)
            if self._prior(c,actor,command_id,'archive',request):return self._card(c,cid)
            changing=cl['status']=='active';before=self._point_roster(c,cid) if changing else None
            members=c.execute("SELECT * FROM ict_memberships WHERE class_id=? AND state='active'",(cid,)).fetchall() if changing else []
            c.execute("UPDATE ict_classes SET status='archived',join_enabled=0 WHERE id=?",(cid,))
            c.execute('UPDATE ict_invites SET revoked=1,encrypted_code=NULL WHERE class_id=?',(cid,))
            if changing:
                if self.points is not None:
                    for m in members:self.points.close_point_binding(c,cid,m['student_id'],m['version'],actor_id=actor.id,reason='class_archived')
                self._point_transition(c,cid,'archived',actor.id,before)
            self._remember(c,actor,command_id,'archive',request,{'class_id':cid},now)
            audit(c,actor.id,'class_archived' if changing else 'class_archive_noop',now,class_id=cid)
            return self._card(c,cid)

    def list_members(self,token,cid):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            if self._owned(c,actor,cid)['status']!='active':raise AccessError('class_archived',409)
            return [dict(r) for r in c.execute('''SELECT m.student_id,m.joined_at,m.version,a.display_name
                FROM ict_memberships m JOIN ict_accounts a ON a.id=m.student_id
                WHERE m.class_id=? AND m.state='active' ORDER BY m.joined_at,m.student_id''',(cid,))]
