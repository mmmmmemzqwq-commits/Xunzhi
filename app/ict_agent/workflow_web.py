"""Explicit HTTP adapter over the authoritative local-v3 services, not agents.

No generic artifact writes, client-owned approval state or filesystem paths.
The caller enforces same-origin/CSRF; every service independently authorizes.
"""
from dataclasses import dataclass,field
from pathlib import Path
import re
import time
from .identity import AccessError,audit
from .models import ArtifactRef
from .source_catalog import SourceCatalog,SourceError
from .personal_papers import PersonalPaperService
from .questions import QuestionService,REVIEW_CHECKS,TYPES
from .papers import PaperService,QUALITY_CHECKS
from .tasks import TaskService
from .grading import GradingService
from .grading_assist import GradingAssistService
from .remedial import RemedialService
from .class_remedial import ClassRemedialService
from .printing import PrintingService
from .knowledge import KnowledgeService
from .scans import ScanService
from .scan_http import ScanHTTP
from .scan_work import PaperScanService
from .points import PointsService
from .points_http import PointsHTTP
from .classroom import ClassroomService
from .classroom_http import ClassroomHTTP
from .knowledge_cards import KnowledgeCardService
from .knowledge_card_http import KnowledgeCardHTTP
from .thinking import RelatedThinkingService,THINKING_FOCUS
from .thinking_http import ThinkingHTTP
from .documents import DocumentService
from .document_jobs import DocumentJobService
from .document_worker import DocumentWorker
from .document_http import DocumentHTTP
from .answer_attachments import LIST_ROUTE,UPLOAD_ROUTE,FILE_ROUTE,disposition


@dataclass(frozen=True)
class Response:
    data:object
    status:int=200
    content_type:str='application/json; charset=utf-8'
    headers:dict=field(default_factory=dict)


def fields(data,required,optional=()):
    if not isinstance(data,dict) or not set(required)<=set(data) or not set(data)<=set(required)|set(optional):
        raise AccessError('invalid_fields')
    return data


class WorkflowAPI:
    def __init__(self,store,identity,*,catalog=None,clock=time.time,manual_points=False,agentarts=None):
        if store.schema_version!=3:raise ValueError('workflow_requires_local_v3')
        self.store,self.auth=store,identity
        self.catalog=catalog or SourceCatalog(Path(__file__).resolve().parents[1])
        self.manual_points=manual_points
        self.points=PointsService(store,identity,clock=clock,manual_only=manual_points)
        self.questions=QuestionService(store,identity,self.catalog,clock=clock)
        self.papers=PaperService(store,identity,self.questions,clock=clock)
        self.tasks=TaskService(store,identity,self.papers,clock=clock,points=self.points)
        self.grading=GradingService(store,identity,self.tasks,clock=clock)
        self.grading_assist=GradingAssistService(self.grading)
        self.remedial=RemedialService(store,identity,self.papers,clock=clock)
        from .agentarts_http import AgentArtsHTTP,AgentArtsInstallation
        if agentarts is not None and type(agentarts) is not AgentArtsInstallation:
            raise TypeError('server_agentarts_installation_required')
        self.class_remedial=ClassRemedialService(store,identity,self.papers,clock=clock,
                                               cloud_permit=agentarts.permit if agentarts else None)
        self.agentarts_runs=None
        adoption=None
        if agentarts is not None:
            from .agentarts_adoption import AgentArtsAdoption
            from .agentarts_runs import AgentArtsRunService
            self.agentarts_runs=AgentArtsRunService(store,identity,clock=clock,policy=agentarts.policy,transport=agentarts.transport,
                                                  snapshot_current=self.class_remedial.snapshot_current)
            adoption=AgentArtsAdoption(self.papers,self.agentarts_runs)
        self.agentarts_http=AgentArtsHTTP(self.class_remedial,Response,runs=self.agentarts_runs,adoption=adoption)
        self.printing=PrintingService(store,identity,self.papers,self.tasks,clock=clock)
        self.knowledge=KnowledgeService(store,identity,self.tasks,self.catalog,clock=clock)
        self.scans=ScanService(store,identity,self.tasks,clock=clock)
        self.personal_papers=PersonalPaperService(self.scans)
        self.scan_work=PaperScanService(self.scans,self.papers,self.tasks,self.grading)
        self.classroom=ClassroomService(store,identity,self.tasks,clock=clock)
        self.classroom.bind_grading(self.grading);self.classroom.bind_scan_work(self.scan_work)
        self.knowledge_cards=KnowledgeCardService(store,identity,self.tasks,self.knowledge,clock=clock)
        self.printing.knowledge_cards=self.knowledge_cards
        self.knowledge_card_http=KnowledgeCardHTTP(self.knowledge_cards,Response)
        self.thinking=RelatedThinkingService(store,identity,self.knowledge_cards,clock=clock)
        self.thinking_http=ThinkingHTTP(self.thinking,Response)
        self.documents=DocumentService(store,identity,self.printing,clock=clock)
        self.document_jobs=DocumentJobService(self.documents)
        self.document_worker=DocumentWorker(self.document_jobs)
        self.document_http=DocumentHTTP(self.document_jobs,self.document_worker,Response)
        self.classroom_http=ClassroomHTTP(self.classroom,Response,after_learning=self._after_learning)
        self.scan_http=ScanHTTP(self.scans,Response,work=self.scan_work,after_learning=self._after_learning)
        self.points_http=PointsHTTP(self.points,Response)

    def handle(self,method,path,query,token,data=None):
        if query:raise AccessError('invalid_query')
        actor=self.auth.authenticate(token)
        try:return self._handle(method,path,token,data,actor)
        except SourceError:raise AccessError('source_unavailable_or_changed',409) from None

    def _after_learning(self,token,actor,task_id,learner_id,result):
        # Original domain command has committed already. Projection can be
        # recomputed from its durable facts; never turn a successful idempotent
        # submission/grade into a failed acknowledgement or leak exception text.
        headers={}
        for name,project in [('Knowledge',lambda:self.knowledge.observe_task(token,task_id,learner_id)),('Points',lambda:self.points.project_task(token,task_id,learner_id))]:
            try:
                projected=project();headers['X-ICT-'+name+'-Sync']='pending' if isinstance(projected,dict) and projected.get('pending') else 'updated'
            except Exception:
                headers['X-ICT-'+name+'-Sync']='pending'
                try:
                    with self.store._connection(True) as c:audit(c,actor.id,name.lower()+'_projection_pending',self.knowledge._now(),target_id=task_id)
                except Exception:pass  # The primary mutation is already committed.
        return Response(result,headers=headers)

    def _personal_response(self,method,path,token,data):
        p=self.personal_papers
        if path=='/personal-papers/scans':
            if method=='GET':return Response(p.intakes(token))
            if method=='POST':
                fields(data,{'title','command_id'})
                return Response(self.scans.create(token,class_id=None,personal=True,**data),201)
        m=re.fullmatch(r'/personal-papers/scans/([a-f0-9]{32})/analyze',path)
        if method=='POST' and m:
            fields(data,{'expected_ref','command_id'});return Response(p.analyze(token,m[1],**data))
        m=re.fullmatch(r'/personal-papers/analyses/([a-f0-9]{32})',path)
        if method=='GET' and m:return Response(p.analysis(token,m[1]))
        if method=='GET' and path=='/personal-papers':return Response(dict(items=p.recent(token)))
        if method=='POST' and path=='/personal-papers':
            fields(data,{'analysis_ref','command_id'},{'confirmed'});return Response(p.generate(token,**data),201)
        m=re.fullmatch(r'/personal-papers/([a-f0-9]{32})(/check|/pdf)?',path)
        if method=='GET' and m and not m[2]:return Response(p.paper(token,m[1]))
        if method=='GET' and m and m[2]=='/pdf':
            return Response(p.pdf(token,m[1]),content_type='application/pdf',
                headers={'Content-Disposition':disposition({'name':'个人巩固卷.pdf','mime':'application/pdf'}),
                         'Cross-Origin-Resource-Policy':'same-origin'})
        if method=='POST' and m and m[2]=='/check':
            fields(data,{'number','answer'});return Response(p.check(token,m[1],**data))
        raise AccessError('not_found',404)

    def _handle(self,method,path,token,data,actor):
        teacher=actor.role=='teacher'
        cloud=self.agentarts_http.handle(method,path,token,data,actor=actor)
        if cloud is not None:return cloud
        attachments=self.tasks.attachments
        if method=='GET' and (m:=LIST_ROUTE.fullmatch(path)):
            return Response(attachments.list(token,m[1]))
        if method=='POST' and (m:=UPLOAD_ROUTE.fullmatch(path)):
            fields(data,{'name','mime','data_b64','command_id'},{'expected_configuration_ref'})
            return Response(attachments.upload(token,m[1],m[2],**data),201)
        if (m:=FILE_ROUTE.fullmatch(path)):
            if method=='POST' and m[3]=='remove':
                fields(data,{'command_id'},{'expected_configuration_ref'})
                return Response(attachments.remove(token,m[1],m[2],**data))
            if method=='GET' and m[3]=='download':
                raw,info=attachments.download(token,m[1],m[2])
                return Response(raw,content_type=info['mime'],headers={'Content-Disposition':disposition(info),
                    'Content-Security-Policy':"sandbox; default-src 'none'; frame-ancestors 'none'",
                    'Cross-Origin-Resource-Policy':'same-origin'})
        if path=='/personal-papers' or path.startswith('/personal-papers/'):
            return self._personal_response(method,path,token,data)
        document_http=getattr(self,'document_http',None)
        document_response=document_http.handle(method,path,token,data,actor=actor) if document_http is not None else None
        if document_response is not None:return document_response
        card_response=self.knowledge_card_http.handle(method,path,token,data,actor=actor)
        if card_response is not None:return card_response
        thinking_response=self.thinking_http.handle(method,path,token,data,actor=actor)
        if thinking_response is not None:return thinking_response
        classroom_response=self.classroom_http.handle(method,path,token,data,actor=actor)
        if classroom_response is not None:return classroom_response
        point_response=self.points_http.handle(method,path,token,data,actor=actor) if hasattr(self,'points_http') else None
        if point_response is not None:return point_response
        scan_response=self.scan_http.handle(method,path,token,data,actor=actor)
        if scan_response is not None:return scan_response
        if method=='GET':
            m=re.fullmatch(r'/class-remedial/([a-f0-9]{32})',path)
            if m:return Response(self.class_remedial.dashboard(token,m[1]))
            m=re.fullmatch(r'/knowledge/classes/([a-f0-9]{32})/students/([a-f0-9]{32})(?:/history(?:/([1-9][0-9]{0,8}))?)?',path)
            if m:
                if '/history' in path:return Response(self.knowledge.history(token,m[1],m[2],before_version=int(m[3]) if m[3] else None))
                return Response(self.knowledge.graph(token,m[1],m[2]))
            m=re.fullmatch(r'/knowledge/classes/([a-f0-9]{32})/(overview|policy|types)',path)
            if m:return Response(getattr(self.knowledge,m[2])(token,m[1]))
            if path=='/meta':
                cat=self.catalog.catalog()
                return Response(dict(protocol='ict-agent-v1',mode='local',ai_connected=False,grading_mode='teacher_manual_and_validated_rules',photo_intake='manual_only',
                    **({'agentarts_remedial':self.agentarts_http.meta(actor)} if teacher else {}),
                    **({'question_editor':'adopt_v1','question_classification':'local_ai_configured' if self.questions.classifier else 'offline_source_only','paper_publication':'direct_confirm_v1','class_homework':'teacher_roster_v1','grading_assist':'local_model_v1' if self.grading_assist.model else 'unconfigured'} if teacher else {}),
                    **({'paper_rename':'versioned_title_v1'} if teacher else {}),
                    personal_photo_intake='local_vision_configured' if self.personal_papers.provider is not None else 'not_configured',
                    answer_decisions='typed_unknown_v1',answer_attachments='private_files_v1',
                    **({'knowledge_cards':'task_support_local_v1'} if getattr(self,'knowledge_card_client_available',False) and hasattr(self,'knowledge_cards') and hasattr(self,'knowledge_card_http') else {}),
                    **({'related_thinking':'reviewed_source_bound_v1','thinking_focus':THINKING_FOCUS} if getattr(self,'thinking_client_available',False) and hasattr(self,'thinking') and hasattr(self,'thinking_http') else {}),
                    **({'document_exports':'scoped_background_local_v1'} if getattr(self,'document_client_available',False) and all(hasattr(self,name) for name in ('document_jobs','document_http','document_worker')) else {}),
                    **({'points':'teacher_controlled_local_v1'} if hasattr(self,'points') and hasattr(self,'points_http') else {}),
                    **({'points_mode':'manual_only_v1'} if self.manual_points else {}),
                    **({'points_extensions':'lifecycle_history_billing_v1'} if hasattr(self,'points') and hasattr(self,'points_http') and self.points_http.extensions_available() else {}),
                    **({'classroom':'canonical_local_v1'} if getattr(self,'classroom_client_available',False) and hasattr(self,'classroom') and hasattr(self,'classroom_http') else {}),
                    catalog=cat['catalog'],question_types=sorted(TYPES),
                    question_review_checks=sorted(REVIEW_CHECKS) if teacher else [],paper_quality_checks=sorted(QUALITY_CHECKS) if teacher else []))
            if path=='/sources':
                if not teacher:raise AccessError('permission_denied',403)
                return Response(dict(overview=self.catalog.overview(),items=self.catalog.drafts()))
            if path=='/questions':return Response(dict(items=self.questions.list(token)))
            if path=='/papers':return Response(dict(items=self.papers.list(token)))
            if path=='/tasks':return Response(dict(items=self.tasks.teacher_tasks(token) if teacher else self.tasks.student_tasks(token)))
            m=re.fullmatch(r'/classes/([a-f0-9]{32})/homework',path)
            if m:return Response(self.tasks.class_homework(token,m[1]))
            m=re.fullmatch(r'/(questions|papers|tasks)/([a-f0-9]{32})',path)
            if m:
                domain,oid=m.groups()
                fn=self.questions.get if domain=='questions' else self.papers.get if domain=='papers' else self.tasks.teacher_task if teacher else self.tasks.student_task
                return Response(fn(token,oid))
            m=re.fullmatch(r'/tasks/([a-f0-9]{32})/submissions',path)
            if m:return Response(dict(items=self.tasks.teacher_submissions(token,m[1])))
            m=re.fullmatch(r'/tasks/([a-f0-9]{32})/students/([a-f0-9]{32})/grading',path)
            if m:return Response(self.grading.get(token,m[1],m[2]))
            m=re.fullmatch(r'/classes/([a-f0-9]{32})/students/([a-f0-9]{32})/errors',path)
            if m:return Response(dict(items=self.grading.effective_errors(token,m[1],m[2])))
            m=re.fullmatch(r'/exports/([a-f0-9]{32})/([1-9][0-9]{0,8})/([a-f0-9]{64})\.pdf',path)
            if m:
                ref=ArtifactRef('export',m[1],int(m[2]),m[3])
                return Response(self.printing.download(token,ref.to_dict()),content_type='application/pdf',
                    headers={'Content-Disposition':'attachment; filename="ict-paper.pdf"'})
            raise AccessError('not_found',404)
        if method!='POST':raise AccessError('not_found',404)
        m=re.fullmatch(r'/knowledge/classes/([a-f0-9]{32})/(policy|types)',path)
        if m:
            value='settings' if m[2]=='policy' else 'types';fields(data,{'expected_ref',value,'reason','command_id'})
            fn=self.knowledge.configure_policy if m[2]=='policy' else self.knowledge.configure_types
            return Response(fn(token,m[1],**data))
        if path=='/questions/import':
            fields(data,{'draft_id','expected_hash','command_id'})
            return Response(self.questions.import_draft(token,**data),201)
        if path=='/questions/adopt':
            fields(data,{'draft_id','expected_hash','command_id'})
            return Response(self.questions.adopt_source(token,**data),201)
        if path=='/questions/save-for-use':
            fields(data,{'content','teacher_note','command_id'},{'question_id','expected_ref'})
            return Response(self.questions.save_for_use(token,**data),201)
        if path=='/questions':
            fields(data,{'content','command_id'},{'question_id','expected_ref'})
            return Response(self.questions.save_manual(token,**data),201)
        m=re.fullmatch(r'/questions/([a-f0-9]{32})/confirm',path)
        if m:
            fields(data,{'expected_ref','checks','review_reason','command_id'})
            return Response(self.questions.confirm(token,m[1],**data))
        if path=='/papers':
            fields(data,{'class_id','question_refs','title','teaching_goal','requirements','command_id'},{'learner_id','source_error_refs','answer_duration_minutes'})
            return Response(self.papers.create(token,**data),201)
        m=re.fullmatch(r'/papers/([a-f0-9]{32})/rename',path)
        if m:
            fields(data,{'expected_ref','title','command_id'})
            return Response(self.papers.rename(token,m[1],**data))
        m=re.fullmatch(r'/papers/([a-f0-9]{32})/(review|approve|export)',path)
        if m:
            oid,action=m.groups()
            required={'review':{'expected_ref','checks','verdict','review_reason','command_id'},
                'approve':{'expected_ref','review_ref','confirmed','command_id'},'export':{'variant','command_id'}}[action]
            fields(data,required)
            fn=self.papers.review if action=='review' else self.papers.approve if action=='approve' else self.printing.create_teacher_export
            return Response(fn(token,oid,**data))
        if path=='/tasks':
            fields(data,{'paper_ref','recipient_ids','deadline','command_id'},{'knowledge_visibility','student_display','confirmed'})
            return Response(self.tasks.publish(token,**data),201)
        m=re.fullmatch(r'/tasks/([a-f0-9]{32})/start',path)
        if m:
            fields(data,set())
            return Response(self.tasks.start(token,m[1]))
        m=re.fullmatch(r'/tasks/([a-f0-9]{32})/answers/([1-9][0-9]{0,3})',path)
        if m:
            fields(data,{'answer','client_event_id'},{'response_kind','expected_configuration_ref'})
            return Response(self.tasks.save_answer(token,m[1],m[2],**data))
        m=re.fullmatch(r'/tasks/([a-f0-9]{32})/(submit|close|export)',path)
        if m:
            oid,action=m.groups()
            fields(data,{'submit':{'last_event_id','command_id'},'close':{'reason','command_id'},'export':{'command_id'}}[action],
                {'expected_configuration_ref','expected_attachment_ids'} if action=='submit' else ())
            fn=self.tasks.submit if action=='submit' else self.tasks.close if action=='close' else self.printing.create_student_export
            result=fn(token,oid,**data)
            return self._after_learning(token,actor,oid,actor.id,result) if action=='submit' else Response(result)
        m=re.fullmatch(r'/tasks/([a-f0-9]{32})/students/([a-f0-9]{32})/(rules|grade|correct|release)',path)
        if m:
            tid,sid,action=m.groups()
            required={'rules':{'expected_submission_ref','command_id'},'release':{'expected_grading_ref','include_answers','command_id'},
                'grade':{'expected_submission_ref','expected_grading_ref','items','command_id'},
                'correct':{'expected_submission_ref','expected_grading_ref','items','command_id'}}[action]
            fields(data,required,{'review_reason','expected_photo_review_ref','expected_photo_review_refs'} if action in ('grade','correct') else ())
            fn={'rules':self.grading.suggest_rules,'grade':self.grading.grade,'correct':self.grading.correct_feedback,'release':self.grading.release_feedback}[action]
            result=fn(token,tid,sid,**data)
            return self._after_learning(token,actor,tid,sid,result) if action!='rules' else Response(result)
        m=re.fullmatch(r'/tasks/([a-f0-9]{32})/students/([a-f0-9]{32})/ai-assist',path)
        if m:
            fields(data,{'expected_submission_ref','command_id'})
            return Response(self.grading_assist.assist(token,m[1],m[2],**data))
        if path=='/remedial':
            fields(data,{'class_id','learner_id','source_error_refs','title','settings','command_id'})
            return Response(self.remedial.assemble(token,**data))
        m=re.fullmatch(r'/class-remedial/([a-f0-9]{32})/(template|generate)',path)
        if m:
            if m[2]=='template':
                fields(data,{'sections','expected_ref','command_id'})
                return Response(self.class_remedial.save_template(token,m[1],**data))
            fields(data,{'expected_ref','command_id'},{'expected_evidence'})
            return Response(self.class_remedial.generate(token,m[1],**data))
        raise AccessError('not_found',404)
