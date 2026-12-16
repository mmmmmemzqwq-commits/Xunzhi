"""Common local-workflow checks. Roles and ownership always come from the DB."""
import json
import math
import time
from .identity import AccessError
from .local_store import LocalStore
from .models import ArtifactRef,identifier
from .store import _hash,_json


class WorkflowService:
    def __init__(self,store,identity,*,clock=time.time):
        if not isinstance(store,LocalStore) or store.schema_version!=3:
            raise AccessError('explicit_workflow_upgrade_required',503)
        self.store,self.auth,self.clock=store,identity,clock

    def _now(self):
        v=self.clock()
        if type(v) not in (int,float) or not math.isfinite(v):raise AccessError('server_clock_error',503)
        return v

    def _prior(self,c,actor,key,operation,request):
        try:identifier(key)
        except ValueError:raise AccessError('invalid_command_id') from None
        row=c.execute('SELECT * FROM ict_workflow_commands WHERE actor_id=? AND command_id=?',(actor.id,key)).fetchone()
        if row is None:return None
        if row['operation']!=operation or row['request_digest']!=_hash(request):raise AccessError('command_conflict',409)
        return json.loads(row['result_json'])

    def _remember(self,c,actor,key,operation,request,result):
        c.execute('INSERT INTO ict_workflow_commands VALUES(?,?,?,?,?,?)',
                  (actor.id,key,operation,_hash(request),_json(result),self._now()))

    def _current(self,c,kind,object_id):
        row=c.execute('''SELECT r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind=? AND o.object_id=?''',(kind,object_id)).fetchone()
        if row is None:raise AccessError('not_found',404)
        ref=ArtifactRef(kind,object_id,row[0],row[1])
        return ref,self.store._load(c,ref)

    def _expected(self,raw,current):
        try:ref=ArtifactRef.from_dict(raw)
        except ValueError:raise AccessError('invalid_expected_revision') from None
        if ref!=current:raise AccessError('revision_changed',409)

    def _insert_once(self,c,kind,object_id,payload,refs=()):
        row=c.execute('SELECT current_version FROM ict_objects WHERE kind=? AND object_id=?',(kind,object_id)).fetchone()
        if row:
            ref,existing=self._current(c,kind,object_id)
            if existing!=payload or set(self.store._inputs(c,ref))!=set(refs):raise AccessError('immutable_source_conflict',409)
            return ref
        return self.store._insert(c,kind,object_id,payload,refs)
