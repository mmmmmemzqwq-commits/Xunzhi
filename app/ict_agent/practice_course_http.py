"""Narrow prospective class-aware creation API; never arbitrary source adoption."""
from .identity import AccessError
from .practice_evidence_http import fields

PREFIX='/api/ict/practice/courses/'


class PracticeCourseHTTP:
    def __init__(self,service,response,*,catalog_browsing=False):self.service,self.Response,self.catalog_browsing=service,response,catalog_browsing is True

    @staticmethod
    def accepts(path):return path.startswith(PREFIX)

    def handle(self,method,path,query,token,data):
        if query:raise AccessError('invalid_query')
        if method!='POST':raise AccessError('not_found',404)
        action=path[len(PREFIX):]
        if not self.catalog_browsing and action in {'sessions','library-contexts','library-contexts/lookup'}:
            raise AccessError('student_catalog_closed',404)
        if action=='sessions':
            fields(data,{'class_id','core_ref','command_id'});result=self.service.start_session(token,**data)
        elif action=='rounds':
            fields(data,{'class_id','stage','command_id'},{'parent_id'});result=self.service.start_round(token,**data)
        elif action=='library-contexts':
            fields(data,{'class_id','source_ref','command_id'});result=self.service.link_library(token,**data)
        elif action=='library-contexts/revoke':
            fields(data,{'class_context_ref','command_id','reason'});result=self.service.revoke_library_context(token,**data)
        elif action=='library-contexts/lookup':
            fields(data,{'source_ref'});result=self.service.library_contexts(token,**data)
        elif action=='library-contexts/status':
            fields(data,{'class_context_ref'});result=self.service.library_context_status(token,**data)
        elif action=='source-context':
            fields(data,{'source_kind','source_id'});result=self.service.source_context(token,**data)
        else:raise AccessError('not_found',404)
        self.service.auth.authenticate(token)
        return self.Response(result)
