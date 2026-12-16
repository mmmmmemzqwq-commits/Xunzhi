"""Closed local document routes; normal web session/CSRF checks still apply."""
import re
from .identity import AccessError
from .models import ArtifactRef


class DocumentHTTP:
    def __init__(self,jobs,worker,respond):
        if worker.jobs is not jobs:raise ValueError('document_http_context_mismatch')
        self.jobs,self.worker,self.respond=jobs,worker,respond

    def handle(self,method,path,token,data=None,*,actor):
        if path=='/document-jobs':
            if method!='POST':raise AccessError('not_found',404)
            if not isinstance(data,dict) or set(data)!={'source','variant','command_id'}:
                raise AccessError('invalid_fields')
            result=self.jobs.create(token,**data)
            self.worker.submit(result['job_id'])
            return self.respond(result,202)
        match=re.fullmatch('/document-jobs/([a-f0-9]{32})',path)
        if match:
            if method!='GET':raise AccessError('not_found',404)
            return self.respond(self.jobs.get(token,match[1]))
        match=re.fullmatch(r'/document-exports/([a-f0-9]{32})/([1-9][0-9]{0,8})/([a-f0-9]{64})\.pdf',path)
        if match:
            if method!='GET':raise AccessError('not_found',404)
            ref=ArtifactRef('export',match[1],int(match[2]),match[3])
            return self.respond(self.jobs.download(token,ref.to_dict()),content_type='application/pdf',
                                headers={'Content-Disposition':'attachment; filename="ict-document.pdf"'})
        return None
