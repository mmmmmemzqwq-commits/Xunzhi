"""Local accounts and revocable sessions. Never accepts a frontend role assertion."""
from dataclasses import dataclass
import hashlib
import hmac
import math
import re
import secrets
import threading
import time
import uuid

_HASH_SLOTS=threading.BoundedSemaphore(4)


class AccessError(ValueError):
    def __init__(self,code,status=400):self.code=code;self.status=status;super().__init__(code)


def token_hash(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]{43}',value):
        raise AccessError('authentication_required',401)
    return hashlib.sha256(value.encode('ascii')).hexdigest()


def audit(c,actor,event,now,*,class_id=None,target_id=None):
    c.execute('INSERT INTO ict_audit VALUES(?,?,?,?,?,?)',
              (uuid.uuid4().hex,actor,event,class_id,target_id,now))


def consume_limit(c,bucket,limit,window,now):
    row=c.execute('SELECT started,count FROM ict_limits WHERE bucket=?',(bucket,)).fetchone()
    if row is None or now>=row['started']+window:
        c.execute('INSERT OR REPLACE INTO ict_limits VALUES(?,?,1)',(bucket,now));return True
    if row['count']>=limit:return False
    c.execute('UPDATE ict_limits SET count=count+1 WHERE bucket=?',(bucket,));return True


def _password_ok(password):
    if not isinstance(password,str) or not 15<=len(password)<=128 or '\x00' in password:return False
    try:password.encode('utf-8');return True
    except UnicodeError:return False


def _derive(password,salt):
    with _HASH_SLOTS:
        return hashlib.scrypt(password.encode('utf-8'),salt=salt,n=32768,r=8,p=3,maxmem=134217728,dklen=32)


def _hash_password(password):
    salt=secrets.token_bytes(16)
    return 'scrypt$32768$8$3$'+salt.hex()+'$'+_derive(password,salt).hex()


def _verify_password(password,encoded):
    try:
        parts=encoded.split('$')
        if len(parts)!=6 or parts[:4]!=['scrypt','32768','8','3']:return False
        salt=bytes.fromhex(parts[4]);expected=bytes.fromhex(parts[5])
        if len(salt)!=16 or len(expected)!=32:return False
        return hmac.compare_digest(_derive(password,salt),expected)
    except (ValueError,TypeError,UnicodeError):return False


def _account(row):return {k:row[k] for k in ('id','username','display_name','role')}


@dataclass(frozen=True)
class Principal:
    id:str
    username:str
    display_name:str
    role:str
    session_hash:str
    expires_at:float

    def public(self):return {k:getattr(self,k) for k in ('id','username','display_name','role')}


@dataclass(frozen=True)
class LoginResult:
    token:str
    csrf:str
    account:dict
    expires_at:float


class IdentityService:
    def __init__(self,store,*,server_key,clock=time.time):
        if not isinstance(server_key,bytes) or len(server_key)!=32:raise ValueError('invalid_server_key')
        if hashlib.sha256(server_key).hexdigest()!=store._key_id:raise ValueError('server_key_mismatch')
        self.store,self._key,self.clock=store,server_key,clock

    def _now(self):
        now=self.clock()
        if type(now) not in (int,float) or not math.isfinite(now):raise AccessError('server_clock_error',503)
        return now

    def _csrf(self,token):return hmac.new(self._key,b'ict-csrf-v1:'+token.encode('ascii'),hashlib.sha256).hexdigest()

    def register(self,username,password,role,*,display_name=None,source='local'):
        if (not isinstance(username,str) or not re.fullmatch('[A-Za-z][A-Za-z0-9_.-]{2,31}',username)
                or not _password_ok(password) or role not in ('teacher','student')):
            raise AccessError('invalid_registration')
        if display_name is not None and not isinstance(display_name,str):raise AccessError('invalid_display_name')
        username=username.lower();display_name=username if display_name is None else display_name.strip()
        if (not 1<=len(display_name)<=40 or any(ord(ch)<32 for ch in display_name)):
            raise AccessError('invalid_display_name')
        try:display_name.encode('utf-8')
        except UnicodeError:raise AccessError('invalid_display_name') from None
        now=self._now()
        with self.store._connection(True) as c:
            now=self._now()
            allowed=consume_limit(c,'register:'+hashlib.sha256(str(source).encode()).hexdigest(),100,600,now)
        if not allowed:raise AccessError('rate_limited',429)
        hashed=_hash_password(password);id=uuid.uuid4().hex
        with self.store._connection(True) as c:
            now=self._now()
            if c.execute('SELECT 1 FROM ict_accounts WHERE username=?',(username,)).fetchone():
                raise AccessError('account_unavailable',409)
            c.execute('INSERT INTO ict_accounts VALUES(?,?,?,?,?,0,?)',(id,username,display_name,hashed,role,now))
            audit(c,id,'account_registered',now)
        return dict(id=id,username=username,display_name=display_name,role=role)

    def login(self,username,password,*,source='local'):
        if not isinstance(username,str) or not isinstance(password,str) or len(username)>32 or len(password)>128:
            raise AccessError('invalid_credentials',401)
        try:username.encode('utf-8');password.encode('utf-8')
        except UnicodeError:raise AccessError('invalid_credentials',401) from None
        username=username.lower();now=self._now()
        with self.store._connection(True) as c:
            now=self._now()
            a=consume_limit(c,'login-account:'+hashlib.sha256(username.encode()).hexdigest(),8,300,now)
            b=consume_limit(c,'login-source:'+hashlib.sha256(str(source).encode()).hexdigest(),120,300,now)
            row=c.execute('SELECT * FROM ict_accounts WHERE username=?',(username,)).fetchone()
        if not (a and b):raise AccessError('rate_limited',429)
        # Unknown usernames consume equivalent hash work, without creating a default account.
        valid=_verify_password(password,row['password_hash']) if row is not None else bool(_derive(password,b'\0'*16) and False)
        if not valid or row['disabled']:
            with self.store._connection(True) as c:audit(c,None,'login_failed',now)
            raise AccessError('invalid_credentials',401)
        token=secrets.token_urlsafe(32);csrf=self._csrf(token)
        with self.store._connection(True) as c:
            now=self._now();expires=now+8*3600
            # Recheck disabled state after password hashing rather than trusting the earlier snapshot.
            current=c.execute('SELECT * FROM ict_accounts WHERE id=?',(row['id'],)).fetchone()
            if current is None or current['disabled'] or current['password_hash']!=row['password_hash']:
                raise AccessError('invalid_credentials',401)
            c.execute('INSERT INTO ict_sessions VALUES(?,?,?,?,?,?,0)',
                      (token_hash(token),row['id'],hashlib.sha256(csrf.encode()).hexdigest(),now,now,expires))
            audit(c,row['id'],'logged_in',now)
        return LoginResult(token,csrf,_account(current),expires)

    def authenticate(self,token):
        hashed=token_hash(token);now=self._now();valid=False
        with self.store._connection(True) as c:
            now=self._now()
            row=c.execute('''SELECT a.*,s.created,s.last_seen,s.expires,s.revoked FROM ict_sessions s
                JOIN ict_accounts a ON a.id=s.account_id WHERE s.token_hash=?''',(hashed,)).fetchone()
            if row is not None:
                valid=not row['disabled'] and not row['revoked'] and now<row['expires'] and now<row['last_seen']+1800
                if valid:c.execute('UPDATE ict_sessions SET last_seen=? WHERE token_hash=?',(now,hashed))
                else:c.execute('UPDATE ict_sessions SET revoked=1 WHERE token_hash=?',(hashed,))
        if not valid:raise AccessError('authentication_required',401)
        return Principal(row['id'],row['username'],row['display_name'],row['role'],hashed,row['expires'])

    def csrf_for(self,token):
        self.authenticate(token);return self._csrf(token)

    def verify_csrf(self,token,csrf):
        token_hash(token)
        if not isinstance(csrf,str) or not re.fullmatch('[a-f0-9]{64}',csrf) or not hmac.compare_digest(self._csrf(token),csrf):
            raise AccessError('csrf_failed',403)
        actor=self.authenticate(token)
        with self.store._connection() as c:
            row=c.execute('SELECT csrf_hash FROM ict_sessions WHERE token_hash=?',(actor.session_hash,)).fetchone()
            if not row or not hmac.compare_digest(row['csrf_hash'],hashlib.sha256(csrf.encode()).hexdigest()):
                raise AccessError('csrf_failed',403)
        return actor

    def require_in_transaction(self,c,token,*,role=None):
        """For domain services: recheck auth inside the same transaction as the mutation."""
        hashed=token_hash(token);now=self._now()
        row=c.execute('''SELECT a.*,s.last_seen,s.expires,s.revoked FROM ict_sessions s
            JOIN ict_accounts a ON a.id=s.account_id WHERE s.token_hash=?''',(hashed,)).fetchone()
        if (row is None or row['disabled'] or row['revoked'] or now>=row['expires'] or now>=row['last_seen']+1800):
            raise AccessError('authentication_required',401)
        if role is not None and row['role']!=role:raise AccessError('permission_denied',403)
        c.execute('UPDATE ict_sessions SET last_seen=? WHERE token_hash=?',(now,hashed))
        return Principal(row['id'],row['username'],row['display_name'],row['role'],hashed,row['expires'])

    def logout(self,token):
        hashed=token_hash(token);now=self._now()
        with self.store._connection(True) as c:
            row=c.execute('SELECT account_id FROM ict_sessions WHERE token_hash=?',(hashed,)).fetchone()
            c.execute('UPDATE ict_sessions SET revoked=1 WHERE token_hash=?',(hashed,))
            if row:audit(c,row['account_id'],'logged_out',now)
