"""Class-aware creation around the existing source engine, with durable preparation."""
from copy import deepcopy
import time
import uuid
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .store import _hash,_embedded_refs
from .workflow import WorkflowService
from .practice_course_provenance import source_proof,reconcile_context


class PracticeCourseService(WorkflowService):
    def __init__(self,store,identity,evidence,knowledge,*,clock=time.time):
        super().__init__(store,identity,clock=clock)
        if evidence.store is not store or evidence.auth is not identity or knowledge.store is not store or knowledge.auth is not identity:
            raise AccessError('practice_course_identity_mismatch',503)
        self.evidence,self.learning,self.practice,self.knowledge=evidence,evidence.learning,evidence.practice,knowledge

    @staticmethod
    def _class_id(value):
        if not isinstance(value,str) or len(value)!=32 or any(ch not in '0123456789abcdef' for ch in value):
            raise AccessError('invalid_practice_course_class')

    def _catalog(self,c,member):
        ref,course,_,_,_,_=self.knowledge._configuration(c,member)
        core=self.learning.engine._catalog()
        if (core.catalog!=course or core.catalog['scope_id']!=member['scope_id']
                or core.release_id!=self.learning.engine.config['release_id'] or core.mode!=self.learning.engine.config['content_mode']):
            raise AccessError('practice_course_catalog_unconfirmed',409)
        return ref,course,core

    def _prepare(self,token,class_id,operation,request,key):
        self._class_id(class_id)
        req=dict(class_id=class_id,operation=operation,request=request)
        with self.store._connection(True) as c:
            actor,learner=self.evidence._student(c,token);member=self.evidence._binding(c,class_id,actor.id)
            catalog_ref,course,core=self._catalog(c,member)
            if operation=='create_session':
                try:
                    qref=QuestionRef.from_dict(request['core_ref']);q=core.get(qref.to_dict())
                    if qref.namespace!='core' or q['review']['status']!='approved' or q['pool']!='practice' or q['evaluation_only'] is not False:
                        raise ValueError('not_approved_core')
                except (ValueError,KeyError,TypeError):raise AccessError('practice_course_question_unconfirmed',409) from None
            prior=self._prior(c,actor,key,'practice_course_prepare',req)
            if prior:
                ref=ArtifactRef.from_dict(prior['intent_ref']);p=self.store._load(c,ref)
                if (p['source_learner_id']!=learner or p['membership_version']!=member['membership_version']
                        or p['joined_at']!=member['joined_at'] or p['catalog_ref']!=catalog_ref.to_dict()
                        or p['source_manifest_digest']!=_hash(core.manifest)):
                    raise AccessError('practice_course_context_changed',409)
                return ref,p
            table='l_sessions' if operation=='create_session' else 'l_rounds'
            with self.practice.db() as source:
                watermark=source.execute('SELECT COALESCE(MAX(rowid),0) FROM '+table+' WHERE learner=?',(learner,)).fetchone()[0]
            p=dict(type='practice_course_prepare_v1',learner_id=actor.id,source_learner_id=learner,
                practice_instance_id=self.practice.instance_id,class_id=class_id,teacher_id=member['owner_id'],scope_id=member['scope_id'],
                membership_version=member['membership_version'],joined_at=member['joined_at'],catalog_ref=catalog_ref.to_dict(),
                course_catalog_digest=_hash(course),source_catalog_sha256=core.manifest['catalog_sha256'],
                source_manifest_digest=_hash(core.manifest),source_release_id=core.release_id,source_content_mode=core.mode,
                operation=operation,request=deepcopy(request),source_request_id=uuid.uuid4().hex,source_watermark=watermark,prepared_at=self._now())
            ref=self.store._insert(c,'run','practice-course-intent-'+uuid.uuid4().hex,p,tuple(_embedded_refs(p)))
            self._remember(c,actor,key,'practice_course_prepare',req,dict(intent_ref=ref.to_dict()))
            return ref,p

    def _finalize(self,token,intent_ref,result):
        with self.store._connection(True) as c:
            actor,learner=self.evidence._student(c,token);p=self.store._load(c,intent_ref)
            if p['learner_id']!=actor.id or p['source_learner_id']!=learner or p['practice_instance_id']!=self.practice.instance_id:
                raise AccessError('practice_course_context_not_found',404)
            member=self.evidence._binding(c,p['class_id'],actor.id,p['teacher_id']);catalog_ref,course,core=self._catalog(c,member)
            if (member['membership_version']!=p['membership_version'] or member['joined_at']!=p['joined_at']
                    or p['catalog_ref']!=catalog_ref.to_dict() or p['source_manifest_digest']!=_hash(core.manifest)):
                raise AccessError('practice_course_context_changed',409)
            oid='practice-course-context-'+intent_ref.id
            old,context=self.evidence._maybe(c,oid)
            if old is None and p['operation']=='create_round':
                row=c.execute('''SELECT r.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r ON
                    r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version WHERE o.kind='run'
                    AND json_extract(r.payload_json,'$.type')='practice_course_context_v1'
                    AND json_extract(r.payload_json,'$.source_kind')='learning_round' AND json_extract(r.payload_json,'$.source_id')=?
                    AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
                    AND json_extract(r.payload_json,'$.membership_version')=?''',
                    (result.get('id'),actor.id,p['class_id'],p['membership_version'])).fetchone()
                if row is not None:
                    old=ArtifactRef('run',*row);context=self.store._load(c,old)
                    if context['catalog_ref']!=catalog_ref.to_dict() or context['source_manifest_digest']!=p['source_manifest_digest']:
                        raise AccessError('practice_course_context_changed',409)
                    # Resume the original verified creation, not the newly
                    # prepared nonce. Unqualified old groups still fail below.
                    original=self.store._load(c,ArtifactRef.from_dict(context['intent_ref']))
                    source_proof(self,learner,original,result)
            if old is None:
                proof=source_proof(self,learner,p,result)
                for item in proof['source_items']:
                    qref=item['question_ref'];config=proof['source_config_snapshot']
                    snapshot=self._insert_once(c,'question_source','practice-core-source-'+_hash(dict(ref=qref,config=config)),
                        dict(type='practice_core_snapshot_v1',question_ref=qref,snapshot=core.get(qref),config_snapshot=config,
                            source_scope_claim=p['scope_id'],release_id=p['source_release_id']))
                    item['question_snapshot']=snapshot.to_dict()
                context={k:deepcopy(p[k]) for k in ('learner_id','source_learner_id','practice_instance_id','class_id','teacher_id','scope_id',
                    'membership_version','joined_at','catalog_ref','course_catalog_digest','source_catalog_sha256','source_manifest_digest',
                    'source_release_id','source_content_mode','prepared_at')}
                context.update(type='practice_course_context_v1',intent_ref=intent_ref.to_dict(),**proof,
                    independent=False,assessment_state='teacher_review_pending',creation_provenance='prepared_before_exact_source_nonce')
                old=self.store._insert(c,'run',oid,context,tuple(_embedded_refs(context)))
                audit(c,actor.id,'practice_class_context_created',self._now(),class_id=p['class_id'],target_id=proof['source_id'])
            elif context['source_id']!=result.get('id'):raise AccessError('practice_course_source_changed',409)
            reconcile_context(self.evidence,c,old)
            return dict(schema_version=1,status='class_linked',context_ref=old.to_dict(),source=deepcopy(result),
                class_id=p['class_id'],course_mapping_state='verified_creation_course_pending_item_review',independent=False)

    def _start(self,token,class_id,operation,request,command_id):
        intent,p=self._prepare(token,class_id,operation,request,command_id)
        args=dict(request,request_id=p['source_request_id'])
        result=self.learning.invoke(token,operation,args)
        return self._finalize(token,intent,result)

    def start_session(self,token,class_id,*,core_ref,command_id):
        return self._start(token,class_id,'create_session',dict(core_ref=core_ref),command_id)

    def link_library(self,token,class_id,*,source_ref,command_id):
        from .practice_library_contexts import create_context
        return create_context(self,token,class_id,source_ref,command_id)

    def revoke_library_context(self,token,class_context_ref,*,command_id,reason):
        from .practice_library_contexts import revoke_context
        return revoke_context(self,token,class_context_ref,command_id,reason)

    def source_context(self,token,*,source_kind,source_id):
        from .practice_context_status import source_context
        return source_context(self,token,source_kind,source_id)

    def library_contexts(self,token,*,source_ref):
        from .practice_context_status import library_contexts
        return library_contexts(self,token,source_ref)

    def library_context_status(self,token,*,class_context_ref):
        from .practice_context_status import library_context_status
        return library_context_status(self,token,class_context_ref)

    def start_round(self,token,class_id,*,stage,command_id,parent_id=None):
        self._class_id(class_id)
        if stage not in ('daily','remedial') or (stage=='daily' and parent_id is not None) or (stage=='remedial' and not isinstance(parent_id,str)):
            raise AccessError('invalid_practice_course_round')
        request=dict(stage=stage)
        if stage=='remedial':
            # Parent ownership is still enforced by the source engine. Require
            # the same current class context before deriving another group.
            with self.store._connection(True) as c:
                actor,_=self.evidence._student(c,token);member=self.evidence._binding(c,class_id,actor.id)
                parent=c.execute('''SELECT 1 FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id
                    AND r.version=o.current_version WHERE o.kind='run' AND json_extract(r.payload_json,'$.type')='practice_course_context_v1'
                    AND json_extract(r.payload_json,'$.source_kind')='learning_round' AND json_extract(r.payload_json,'$.source_id')=?
                    AND json_extract(r.payload_json,'$.learner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
                    AND json_extract(r.payload_json,'$.membership_version')=?''',(parent_id,actor.id,class_id,member['membership_version'])).fetchone()
                if parent is None:raise AccessError('practice_course_parent_unqualified',409)
            request['parent_id']=parent_id
        return self._start(token,class_id,'create_round',request,command_id)
