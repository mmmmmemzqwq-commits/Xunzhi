"""Explicit, backed-up upgrade of a verified local v2 store only.

The caller must stop the owned service before using the returned v3 handle. A stale
v2 process fails closed; this module never opens or upgrades legacy learning DBs.
"""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .local_store import LocalStore, _golden, _metadata_ddl
from .store import StoreError, _safe_path, _signature


def _workflow_ddl():
    return (Path(__file__).parent/'workflow_schema.sql').read_text('utf-8')


def _execute_ddl(c, sql):
    # executescript would implicitly COMMIT, destroying the atomic rollback guarantee.
    statement=''
    for char in sql:
        statement+=char
        if char==';' and sqlite3.complete_statement(statement):
            c.execute(statement); statement=''
    if statement.strip():raise StoreError('incomplete_migration_sql')


def _backup(store):
    folder=store.workspace/'backups'
    _safe_path(store.workspace,folder/'path-check')
    folder.mkdir(exist_ok=True)
    path=folder/('ict-v2-'+uuid.uuid4().hex+'.sqlite3')
    _safe_path(store.workspace,path)
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600);os.close(fd)
    # A separate read connection sees the committed pre-upgrade state, while the
    # caller's RESERVED lock excludes every other writer throughout backup + DDL.
    with closing(sqlite3.connect(store.path.as_uri()+'?mode=ro',uri=True)) as src:
        src.execute('PRAGMA query_only=ON')
        with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True)) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA quick_check').fetchone()[0]!='ok' or not store._metadata_valid(dst):
                raise StoreError('migration_backup_invalid')
    return path


def upgrade_to_v3(store):
    if not isinstance(store,LocalStore) or store.schema_version!=2:
        raise StoreError('upgrade_requires_verified_local_v2')
    try:
        with store._connection(True) as c:
            if not store._metadata_valid(c):raise StoreError('migration_source_changed')
            backup=_backup(store)
            metadata=c.execute('SELECT mode,instance_id,created,key_id FROM ict_metadata').fetchone()
            _execute_ddl(c,_workflow_ddl())
            c.execute('ALTER TABLE ict_metadata RENAME TO ict_metadata_v2')
            c.execute(_metadata_ddl(3))
            c.execute('INSERT INTO ict_metadata VALUES(3,?,?,?,?)',tuple(metadata))
            c.execute('DROP TABLE ict_metadata_v2')
            c.execute('INSERT INTO ict_migration_history VALUES(3,2,?,?,?)',
                      (backup.name,hashlib.sha256(backup.read_bytes()).hexdigest(),time.time()))
            if _signature(c)!=_golden(3) or c.execute('PRAGMA foreign_key_check').fetchall():
                raise StoreError('migration_verification_failed')
        return backup
    except (OSError,sqlite3.Error):raise StoreError('local_upgrade_failed_backup_preserved') from None
