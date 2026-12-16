"""Narrow same-origin core selection audit routes, never generic artifact writes."""
from .identity import AccessError
from .practice_evidence_http import fields
from .practice_selections import SelectionSequenceError

PREFIX='/api/ict/practice/selections/'


class PracticeSelectionHTTP:
    def __init__(self,service,response):self.service,self.Response=service,response

    @staticmethod
    def accepts(path):return path.startswith(PREFIX)

    @staticmethod
    def _query(query,required):
        if set(query)!=set(required):raise AccessError('invalid_query')
        result={}
        for name,values in query.items():
            if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],str) or not 1<=len(values[0])<=240:
                raise AccessError('invalid_query')
            result[name]=values[0]
        return result

    def handle(self,method,path,query,token,data):
        action=path[len(PREFIX):]
        try:
            if method=='POST' and action=='respond':
                if query:raise AccessError('invalid_query')
                fields(data,{'event_id','session_id','question_ref','client_seq','answer','occurred_at'})
                result=self.service.respond(token,data)
            elif method=='GET' and action=='history':
                result=self.service.history(token,**self._query(query,{'session_id'}))
            elif method=='GET' and action=='teacher-history':
                result=self.service.teacher_history(token,**self._query(query,{'class_id','learner_id','session_id'}))
            else:raise AccessError('not_found',404)
        except SelectionSequenceError as e:
            return self.Response(dict(schema_version=1,error=str(e),expected_client_seq=e.expected_client_seq),e.status)
        self.service.auth.authenticate(token)
        return self.Response(result)
