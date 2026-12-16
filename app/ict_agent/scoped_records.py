"""Scoped access to immutable records. No client-facing arbitrary attach/write endpoint."""
from copy import deepcopy
import time
import math
from jsonschema import Draft202012Validator
from .models import ArtifactRef,QuestionRef
from .contracts import _validator
from .identity import AccessError,audit
from .paper_checks import student_paper_view
from .classes import SCOPE


class ScopedRecords:
    def __init__(self,store,identity,*,clock=time.time):self.store,self.auth,self.clock=store,identity,clock

    def attach(self,token,ref,*,learner_id,class_id,scope_id,student_visible,shared_to_teacher):
        """Internal domain operation. Visibility is set only after domain release checks.

        Stage2 must call this from its verified task/feedback release transaction, not
        expose it as a 'set visibility' JSON endpoint. Existing bindings never move.
        """
        if (not isinstance(ref,ArtifactRef) or scope_id!=SCOPE or type(student_visible) is not bool
                or type(shared_to_teacher) is not bool):raise AccessError('invalid_record_scope')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);now=self.clock();membership_version=None
            target=c.execute("SELECT 1 FROM ict_accounts WHERE id=? AND role='student'",(learner_id,)).fetchone()
            if target is None:raise AccessError('not_found',404)
            if class_id is None:
                if actor.role!='student' or actor.id!=learner_id or shared_to_teacher:
                    raise AccessError('permission_denied',403)
            else:
                classroom=c.execute('SELECT * FROM ict_classes WHERE id=?',(class_id,)).fetchone()
                member=c.execute("SELECT * FROM ict_memberships WHERE class_id=? AND student_id=? AND state='active'",(class_id,learner_id)).fetchone()
                if (classroom is None or member is None or classroom['status']!='active'
                        or classroom['scope_id']!=scope_id or now<member['joined_at']
                        or not((actor.role=='teacher' and classroom['owner_id']==actor.id)
                               or (actor.role=='student' and actor.id==learner_id))):
                    raise AccessError('not_found',404)
                membership_version=member['version']
            self.store._load(c,ref)
            binding=(learner_id,class_id,scope_id,int(student_visible),int(shared_to_teacher),membership_version)
            prior=c.execute('SELECT * FROM ict_record_access WHERE kind=? AND object_id=? AND version=?',
                            (ref.kind,ref.id,ref.version)).fetchone()
            if prior:
                previous=tuple(prior[k] for k in ('learner_id','class_id','scope_id','student_visible','shared_to_teacher','membership_version'))
                if previous!=binding:raise AccessError('record_binding_conflict',409)
                return
            c.execute('INSERT INTO ict_record_access VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                      (ref.kind,ref.id,ref.version,ref.digest,*binding[:5],now,membership_version))
            audit(c,actor.id,'record_bound',now,class_id=class_id,target_id=ref.id)

    def _allowed(self,c,actor,row):
        if actor.role=='student':return row['learner_id']==actor.id and row['student_visible']==1
        if row['class_id'] is None or not row['shared_to_teacher']:return False
        relation=c.execute('''SELECT x.owner_id,x.scope_id,x.status,m.state,m.joined_at,m.version
            FROM ict_classes x JOIN ict_memberships m ON m.class_id=x.id
            WHERE x.id=? AND m.student_id=?''',(row['class_id'],row['learner_id'])).fetchone()
        return bool(relation and relation['owner_id']==actor.id and relation['scope_id']==row['scope_id']
                    and relation['status']=='active' and relation['state']=='active' and row['created']>=relation['joined_at']
                    and row['membership_version']==relation['version'])

    def _project(self,actor,kind,payload):
        if actor.role=='teacher':return payload
        if kind=='paper':
            try:
                projected=student_paper_view(payload)
                schema=_validator('A4').schema['properties']['result']['properties']['student_paper']
                if not Draft202012Validator(schema).is_valid(projected):raise ValueError('invalid_public_paper')
                return projected
            except (KeyError,ValueError,TypeError):raise AccessError('not_found',404) from None
        if kind in {'attempt','submission'}:
            keys=('question_ref','paper_ref','answer','steps','submitted_at','state')
        elif kind=='grading' and payload.get('feedback_released') is True:
            keys=('question_ref','score','max_score','grading_state','teacher_comment')
            if payload.get('grading_state') not in {'correct','incorrect','partial','ungraded','disputed'}:
                raise AccessError('not_found',404)
        else:raise AccessError('not_found',404)
        public={}
        try:
            for key in keys:
                if key not in payload:continue
                value=payload[key]
                if value is None:public[key]=None;continue
                if key=='question_ref':public[key]=QuestionRef.from_dict(value).to_dict()
                elif key=='paper_ref':
                    ref=ArtifactRef.from_dict(value)
                    if ref.kind!='paper':raise ValueError('not_paper')
                    public[key]=ref.to_dict()
                elif key in {'score','max_score'}:
                    if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise ValueError('not_score')
                    public[key]=value
                elif key=='submitted_at' and type(value) in (int,float) and math.isfinite(value):public[key]=value
                elif key=='answer' and isinstance(value,list) and all(isinstance(v,str) for v in value):public[key]=deepcopy(value)
                elif isinstance(value,str):public[key]=value
                else:raise ValueError('unexpected_public_type')
        except (ValueError,TypeError):raise AccessError('not_found',404) from None
        return public

    def _read(self,c,actor,row):
        if row is None or not self._allowed(c,actor,row):raise AccessError('not_found',404)
        ref=ArtifactRef(row['kind'],row['object_id'],row['version'],row['digest'])
        return dict(ref=ref.to_dict(),data=self._project(actor,ref.kind,self.store._load(c,ref)))

    def read(self,token,ref):
        if not isinstance(ref,ArtifactRef):raise AccessError('invalid_reference')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            row=c.execute('SELECT * FROM ict_record_access WHERE kind=? AND object_id=? AND version=? AND digest=?',
                          (ref.kind,ref.id,ref.version,ref.digest)).fetchone()
            return self._read(c,actor,row)

    def lookup(self,token,kind,object_id,version):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            row=c.execute('SELECT * FROM ict_record_access WHERE kind=? AND object_id=? AND version=?',
                          (kind,object_id,version)).fetchone()
            return self._read(c,actor,row)

    def list(self,token,*,class_id=None):
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token)
            if actor.role=='teacher':
                if not class_id or not c.execute('SELECT 1 FROM ict_classes WHERE id=? AND owner_id=?',(class_id,actor.id)).fetchone():
                    raise AccessError('not_found',404)
                rows=c.execute('SELECT * FROM ict_record_access WHERE class_id=? ORDER BY created,object_id,version',(class_id,)).fetchall()
            else:
                rows=c.execute('SELECT * FROM ict_record_access WHERE learner_id=? ORDER BY created,object_id,version',(actor.id,)).fetchall()
                if class_id:rows=[r for r in rows if r['class_id']==class_id]
            result=[]
            for row in rows:
                try:
                    public=self._read(c,actor,row)
                    result.append(dict(ref=public['ref'],class_id=row['class_id'],scope_id=row['scope_id'],created=row['created']))
                except AccessError:pass
            return result
