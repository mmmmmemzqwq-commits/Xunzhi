"""Opt-in learning-v1 HTTP adapter under the existing ICT cookie path.

Legacy URLs are same-origin, method-preserving aliases, not anonymous sessions.
The main HTTP handler enforces framing/origin/CSRF before calling this adapter.
"""
from dataclasses import dataclass, field
from urllib.parse import urlencode

from learning_store import StoreError as LearningError
from .identity import AccessError
from .practice_library_http import PracticeLibraryHTTP
from .practice_evidence_http import PracticeEvidenceHTTP
from .practice_assessment_http import PracticeAssessmentHTTP
from .practice_course_http import PracticeCourseHTTP
from .practice_selection_http import PracticeSelectionHTTP
from .practice_selections import PracticeSelectionService
from .daily_bank_http import DailyBankHTTP

PREFIX='/api/ict/practice/learning/'
LEGACY='/api/learning/'
GET={
    'home':('home',set(),set()),'session':('session',{'id'},set()),
    'round':('round',{'id'},set()),'history':('history',set(),set()),
    'summary':('summary',{'round_id'},{'revision'}),
    'skills':('skills',set(),{'scope_id','skill_id'}),
    'evidence':('evidence',{'event_id'},set()),
    'media':('media',{'session_id','path'},set()),
}
POST={'sessions':'create_session','rounds':'create_round','events':'event',
      'settings':'settings','restart':'restart_round','reports':'submit_report',
      'daily-assessment':'daily_assessment'}


@dataclass(frozen=True)
class PracticeResponse:
    data:object
    status:int=200
    content_type:str='application/json; charset=utf-8'
    headers:dict=field(default_factory=dict)


class PracticeHTTP:
    def __init__(self,service,*,library=None,evidence=None,assessments=None,courses=None,catalog_browsing=False,daily_bank=None):
        if library is not None and (library.store is not service.store or library.auth is not service.auth
                or library.practice.instance_id!=service.practice.instance_id):
            raise AccessError('practice_library_identity_mismatch',503)
        if evidence is not None and (evidence.learning is not service or evidence.library is not library
                or evidence.auth is not service.auth or evidence.store is not service.store):
            raise AccessError('practice_evidence_identity_mismatch',503)
        if assessments is not None and (assessments.evidence is not evidence or assessments.store is not service.store
                or assessments.auth is not service.auth):raise AccessError('practice_assessment_identity_mismatch',503)
        if courses is not None and (courses.evidence is not evidence or courses.learning is not service
                or courses.store is not service.store or courses.auth is not service.auth):raise AccessError('practice_course_identity_mismatch',503)
        if daily_bank is not None and (daily_bank.store is not service.store or daily_bank.auth is not service.auth
                or daily_bank.practice.instance_id!=service.practice.instance_id):raise AccessError('daily_bank_identity_mismatch',503)
        self.service,self.library=service,library
        self.daily_bank_http=DailyBankHTTP(daily_bank,PracticeResponse) if daily_bank is not None else None
        self.catalog_browsing=catalog_browsing is True
        self.evidence_http=PracticeEvidenceHTTP(evidence,PracticeResponse) if evidence is not None else None
        self.assessment_http=PracticeAssessmentHTTP(assessments,PracticeResponse) if assessments is not None else None
        self.course_http=PracticeCourseHTTP(courses,PracticeResponse,catalog_browsing=self.catalog_browsing) if courses is not None else None
        self.selection_http=PracticeSelectionHTTP(PracticeSelectionService(evidence,clock=evidence.clock),PracticeResponse) if evidence is not None else None
        self.library_http=PracticeLibraryHTTP(library,PracticeResponse,after_source=self._after_source,catalog_browsing=self.catalog_browsing) if library is not None else None

    def _after_source(self,token):
        return self.evidence_http.after_source(token) if self.evidence_http is not None else {}

    @staticmethod
    def accepts(path):return path.startswith(PREFIX) or path.startswith(LEGACY) or PracticeLibraryHTTP.accepts(path) or PracticeEvidenceHTTP.accepts(path) or PracticeAssessmentHTTP.accepts(path) or PracticeCourseHTTP.accepts(path) or PracticeSelectionHTTP.accepts(path) or DailyBankHTTP.accepts(path)

    @staticmethod
    def _route(method,path,query):
        prefix=LEGACY if path.startswith(LEGACY) else PREFIX
        if not path.startswith(prefix):raise AccessError('not_found',404)
        action=path[len(prefix):]
        if method=='GET' and action in GET:
            operation,required,optional=GET[action]
            if not required<=set(query) or not set(query)<=required|optional:
                raise AccessError('invalid_query')
            result={}
            for key,values in query.items():
                if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],str) or not values[0]:
                    raise AccessError('invalid_query')
                value=values[0]
                if len(value)>1024:raise AccessError('invalid_query')
                if key=='revision':
                    if not value.isascii() or not value.isdigit() or len(value)>9:raise AccessError('invalid_query')
                    result[key]=int(value)
                else:result[key]=value
            return action,operation,result
        if method=='POST' and action in POST:
            if query:raise AccessError('invalid_query')
            return action,POST[action],None
        raise AccessError('not_found',404)

    def alias(self,method,path,query):
        if PracticeLibraryHTTP.accepts(path):
            if self.library_http is None:raise AccessError('practice_library_unavailable',503)
            return self.library_http.alias(method,path,query)
        if not path.startswith(LEGACY):return None
        action,_,_=self._route(method,path,query)
        # Location is a fixed same-origin relative route, never a supplied URL.
        suffix='?'+urlencode([(k,v[0]) for k,v in query.items()]) if query else ''
        return PracticeResponse(b'',307,headers={'Location':PREFIX+action+suffix})

    def handle(self,method,path,query,token,data=None):
        if DailyBankHTTP.accepts(path):
            if self.daily_bank_http is None:raise AccessError('not_found',404)
            return self.daily_bank_http.handle(method,path,query,token,data)
        if PracticeSelectionHTTP.accepts(path):
            if self.selection_http is None:raise AccessError('practice_selection_unavailable',503)
            return self.selection_http.handle(method,path,query,token,data)
        if PracticeCourseHTTP.accepts(path):
            if self.course_http is None:raise AccessError('practice_course_unavailable',503)
            return self.course_http.handle(method,path,query,token,data)
        if PracticeAssessmentHTTP.accepts(path):
            if self.assessment_http is None:raise AccessError('practice_assessment_unavailable',503)
            return self.assessment_http.handle(method,path,query,token,data)
        if PracticeEvidenceHTTP.accepts(path):
            if self.evidence_http is None:raise AccessError('practice_evidence_unavailable',503)
            return self.evidence_http.handle(method,path,query,token,data)
        if PracticeLibraryHTTP.accepts(path):
            if self.library_http is None:raise AccessError('practice_library_unavailable',503)
            return self.library_http.handle(method,path,query,token,data)
        _,operation,args=self._route(method,path,query)
        if not self.catalog_browsing and operation=='create_session':
            if not isinstance(data,dict) or set(data)!={'request_id','item_id'}:
                raise AccessError('allocated_practice_item_required',403)
        try:
            result=self.service.invoke(token,operation,data if method=='POST' else args)
            headers=self._after_source(token) if operation=='event' else {}
            # Recheck before handing current content to HTTP, not only when
            # resolving the sidecar learner before reading it.
            self.service.auth.authenticate(token)
            if operation=='home':result={**result,'csrf':self.service.auth.csrf_for(token)}
            if operation=='media':
                raw,mime=result
                return PracticeResponse(raw,content_type=mime)
            return PracticeResponse(result,result.get('status',200) if operation=='event' else 200,headers=headers)
        except LearningError as exc:
            payload=getattr(exc,'receipt',None) or {'error':str(exc)}
            return PracticeResponse({'schema_version':1,**payload},exc.status)
