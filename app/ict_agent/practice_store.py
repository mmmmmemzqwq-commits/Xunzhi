"""Explicit prospective practice storage, never an anonymous-history importer.

The old learning engine keeps its d_*/l_* schemas. Only this dedicated sidecar
adds ownership metadata; its parent ICT instance and complete schema are checked
on every connection. Merely opening the ICT application does not create it.
"""
from contextlib import contextmanager, closing
import os
import sqlite3
import time
import uuid

from storage import Storage, SCHEMA as DAILY_SCHEMA
from learning_store import SCHEMA as LEARNING_SCHEMA, SCHEMA_V2
from .store import StoreError, _safe_path, _signature

APP_ID = 1229149235
FILENAME = 'practice-v1.sqlite3'
OWNERSHIP_SCHEMA = '''
CREATE TABLE p_metadata(
 version INTEGER NOT NULL CHECK(version=1),
 parent_instance_id TEXT NOT NULL CHECK(length(parent_instance_id)=32),
 instance_id TEXT NOT NULL UNIQUE CHECK(length(instance_id)=32),
 key_id TEXT NOT NULL CHECK(length(key_id)=64), created REAL NOT NULL);
CREATE TABLE p_bindings(
 account_id TEXT PRIMARY KEY CHECK(length(account_id)=32),
 learner_id TEXT NOT NULL UNIQUE REFERENCES d_learners(id),
 origin TEXT NOT NULL CHECK(origin='authenticated_prospective'),
 created REAL NOT NULL);
'''
DDL = (f'PRAGMA application_id={APP_ID};\n'+DAILY_SCHEMA+
       "\nALTER TABLE d_groups ADD COLUMN flow TEXT NOT NULL DEFAULT 'auto';\n"+
       LEARNING_SCHEMA+'\n'+SCHEMA_V2+'\n'+OWNERSHIP_SCHEMA)
with closing(sqlite3.connect(':memory:')) as _golden:
    _golden.executescript(DDL)
    EXPECTED_SCHEMA = _signature(_golden)


class PracticeStore(Storage):
    def __init__(self, parent, path, instance_id):
        # Intentionally do not call Storage.__init__: it can create or migrate
        # arbitrary old databases. create() below only initializes an O_EXCL file.
        self.parent_store, self.path = parent, path
        self.parent_instance_id, self.instance_id = parent._instance_id, instance_id
        self.bank_path = None
        self.demo_pending = False
        self.self_assessment = True

    @staticmethod
    def _path(parent):
        if getattr(parent,'schema_version',None)!=3:
            raise StoreError('practice_requires_local_v3')
        with parent._connection():pass  # Validate actual parent, not a supplied UUID.
        _, path = _safe_path(parent.workspace,parent.workspace/FILENAME)
        return path

    @classmethod
    def create(cls, parent):
        path=cls._path(parent)
        try:
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600)
            os.close(fd)
        except OSError:raise StoreError('practice_database_exists_or_invalid_path') from None
        nonce=uuid.uuid4().hex
        try:
            with closing(sqlite3.connect(path)) as c,c:
                c.execute('PRAGMA foreign_keys=ON')
                c.executescript(DDL)
                now=time.time()
                c.execute('INSERT INTO p_metadata VALUES(1,?,?,?,?)',
                          (parent._instance_id,nonce,parent._key_id,now))
                c.executemany('INSERT INTO l_migrations VALUES(?,?)',[(1,now),(2,now)])
        except sqlite3.Error:
            # Preserve a failed NEW file for diagnosis; never overwrite or
            # automatically repair any file on the next start.
            raise StoreError('practice_initialization_failed') from None
        return cls.open(parent)

    @classmethod
    def open(cls, parent):
        path=cls._path(parent)
        try:
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
                c.row_factory=sqlite3.Row
                row=c.execute('SELECT instance_id FROM p_metadata').fetchall()
                if len(row)!=1:raise StoreError('unknown_practice_database')
                result=cls(parent,path,row[0][0]);result._validate(c)
                return result
        except sqlite3.Error:raise StoreError('unknown_or_missing_practice_database') from None

    def _validate(self,c):
        expected=(1,self.parent_instance_id,self.instance_id,self.parent_store._key_id)
        if (c.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or
                _signature(c)!=EXPECTED_SCHEMA or
                [tuple(r) for r in c.execute('SELECT version,parent_instance_id,instance_id,key_id FROM p_metadata')]!=[expected]):
            raise StoreError('practice_identity_or_schema_changed')
        if [r[0] for r in c.execute('SELECT version FROM l_migrations ORDER BY version')]!=[1,2]:
            raise StoreError('practice_learning_schema_changed')

    @contextmanager
    def db(self,write=False):
        _,path=_safe_path(self.parent_store.workspace,self.path)
        c=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=15)
        c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA foreign_keys=ON')
            if write:c.execute('BEGIN IMMEDIATE')
            else:c.execute('PRAGMA query_only=ON')
            self._validate(c)
            with c:yield c
        finally:c.close()

    def _bind_authenticated_account(self,account_id,now):
        """Internal only: caller holds the parent's authenticated transaction."""
        if not isinstance(account_id,str) or len(account_id)!=32:
            raise StoreError('invalid_practice_account')
        with self.db(True) as c:
            old=c.execute('SELECT learner_id FROM p_bindings WHERE account_id=?',(account_id,)).fetchone()
            if old:return old[0]
            learner=uuid.uuid4().hex
            c.execute('INSERT INTO d_learners VALUES(?,?)',(learner,now))
            c.execute("INSERT INTO p_bindings VALUES(?,?,'authenticated_prospective',?)",(account_id,learner,now))
            return learner

    @staticmethod
    def _retired(*args,**kwargs):
        raise StoreError('legacy_daily_mutation_retired')

    create_learner = _retired
    create_group = _retired
    save_attempt = _retired
    reveal_answer = _retired
    assess = _retired
