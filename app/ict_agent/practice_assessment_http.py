"""Strict opt-in practice review API. Generic artifact writes are not exposed."""
from .identity import AccessError
from .practice_evidence_http import fields
from .practice_command_recovery import assessment_status

PREFIX='/api/ict/practice/assessments/'
TARGET={'class_id','learner_id','observation_ref'}


class PracticeAssessmentHTTP:
    def __init__(self,service,response):self.service,self.Response=service,response

    @staticmethod
    def accepts(path):return path.startswith(PREFIX)

    def handle(self,method,path,query,token,data):
        if query:raise AccessError('invalid_query')
        if method!='POST':raise AccessError('not_found',404)
        action=path[len(PREFIX):]
        if action=='review':
            fields(data,TARGET);result=self.service.review(token,**data)
        elif action=='review-authority':
            fields(data,TARGET|{'expected_grant_ref'});result=self.service.review_authority(token,**data)
        elif action=='command-status':
            fields(data,{'operation','command_id','instance_id','request'});result=assessment_status(self.service,token,**data)
        elif action=='draft':
            fields(data,TARGET|{'expected_grant_ref','expected_draft_ref','expected_release_ref','mapping','rubric','criteria_scores',
                'teacher_comment','review_reason','command_id'})
            result=self.service.draft(token,**data)
        elif action=='release':
            fields(data,TARGET|{'expected_grant_ref','expected_draft_ref','expected_release_ref','confirmed','command_id'})
            result=self.service.release(token,**data)
        elif action=='feedback':
            fields(data,{'class_id','observation_ref'});result=self.service.feedback(token,**data)
        elif action=='media':
            fields(data,TARGET|{'path'});raw,mime=self.service.media(token,**data)
            return self.Response(raw,content_type=mime)
        else:raise AccessError('not_found',404)
        self.service.auth.authenticate(token)
        return self.Response(result)
