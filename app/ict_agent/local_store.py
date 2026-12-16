"""Explicit local-mode store. No implicit migration of fixture/legacy databases."""
import os
from pathlib import Path
import sqlite3
import time
import uuid
from .store import IctStore,StoreError,_safe_path,_signature
from .models import digest

APP_ID=1229149234


def _metadata_ddl(version):
    return (f"CREATE TABLE ict_metadata(version INTEGER NOT NULL CHECK(version={version}), "
        "mode TEXT NOT NULL CHECK(mode='local'), instance_id TEXT UNIQUE NOT NULL, "
        "created REAL NOT NULL, key_id TEXT NOT NULL CHECK(length(key_id)=64));")


def _ddl(version=3):
    if type(version) is not int or version not in (2,3):raise StoreError('unsupported_local_schema')
    root=Path(__file__).parent
    core=(root/'schema.sql').read_text('utf-8')
    core='CREATE TABLE ict_objects'+core.split('CREATE TABLE ict_objects',1)[1]
    return (f'PRAGMA application_id={APP_ID};\n'+_metadata_ddl(version)+'\n'+
        core+'\n'+(root/'identity_schema.sql').read_text('utf-8')+
        ('\n'+(root/'workflow_schema.sql').read_text('utf-8') if version==3 else ''))


def _golden(version=3):
    c=sqlite3.connect(':memory:')
    try:c.executescript(_ddl(version));return _signature(c)
    finally:c.close()


class LocalStore(IctStore):
    # Full-paper submissions, per-item rule receipts and released grading retain
    # every dependency. Fixture budgets stay unchanged; local work is still bounded.
    _lineage_limit=4096
    def __init__(self,workspace,path,instance_id,signature,key_id,schema_version=3):
        super().__init__(workspace,path,instance_id,signature)
        self.schema_version=schema_version
        self._expected_metadata=(schema_version,'local',instance_id);self._key_id=key_id

    @staticmethod
    def _continuous_checkpoint(kind,payload):
        return (kind=='point_roster' and payload.get('roster_schema')==2 or
                kind=='point_evaluation' and payload.get('purpose')=='historical_board')

    def _check_insert_lineage(self,c,kind,payload,refs):
        if not self._continuous_checkpoint(kind,payload):
            return super()._check_insert_lineage(c,kind,payload,refs)
        # Continuous class/financial history is a chain of immutable checkpoint
        # receipts, not one ever-growing academic inference DAG. Retain ALL
        # canonical input edges. Verify every parent segment, stopping only at a
        # registered, digest-checked checkpoint whose ancestors were verified on
        # insertion. Ordinary segments and every nonarchive insert keep the
        # original recursive budget. Never skip a missing/corrupt parent.
        for root in refs:
            found=set();pending=[root]
            while pending:
                ref=pending.pop()
                if ref.token in found:continue
                if len(found)>=self._lineage_limit:raise StoreError('lineage_limit')
                parent=self._load(c,ref);found.add(ref.token)
                if not self._continuous_checkpoint(ref.kind,parent):pending.extend(self._inputs(c,ref))

    def _metadata_valid(self,c):
        return (super()._metadata_valid(c) and c.execute('PRAGMA application_id').fetchone()[0]==APP_ID
                and c.execute('SELECT key_id FROM ict_metadata').fetchone()[0]==self._key_id)

    @classmethod
    def create(cls,workspace,*,db_path,key_id,schema_version=3):
        ddl=_ddl(schema_version)  # Validate the requested schema before creating any file.
        try:
            digest(key_id);root,path=_safe_path(workspace,db_path)
            fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600);os.close(fd)
        except (OSError,ValueError):raise StoreError('local_database_exists_or_invalid_path') from None
        c=None;nonce=uuid.uuid4().hex
        try:
            c=sqlite3.connect(path);c.execute('PRAGMA foreign_keys=ON');c.executescript(ddl)
            c.execute('INSERT INTO ict_metadata VALUES(?,?,?,?,?)',(schema_version,'local',nonce,time.time(),key_id));c.commit()
            signature=_signature(c)
        except sqlite3.Error:raise StoreError('local_initialization_failed') from None
        finally:
            if c is not None:c.close()
        return cls(root,path,nonce,signature,key_id,schema_version)

    @classmethod
    def open(cls,workspace,*,db_path,key_id):
        c=None
        try:
            digest(key_id);root,path=_safe_path(workspace,db_path)
            c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True);c.execute('PRAGMA query_only=ON')
            if c.execute('PRAGMA application_id').fetchone()[0]!=APP_ID:raise StoreError('unknown_local_database')
            rows=c.execute('SELECT version,mode,instance_id,key_id FROM ict_metadata').fetchall()
            if len(rows)!=1 or rows[0][0] not in (2,3):raise StoreError('local_schema_or_key_mismatch')
            version=rows[0][0];signature=_golden(version)
            if (rows[0][1]!='local' or rows[0][3]!=key_id or _signature(c)!=signature):
                raise StoreError('local_schema_or_key_mismatch')
            nonce=rows[0][2]
        except (OSError,sqlite3.Error,ValueError) as exc:
            if isinstance(exc,StoreError):raise
            raise StoreError('local_database_unavailable') from None
        finally:
            if c is not None:c.close()
        return cls(root,path,nonce,signature,key_id,version)
