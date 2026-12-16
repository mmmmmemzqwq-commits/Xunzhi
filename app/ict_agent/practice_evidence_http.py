"""Authenticated record receipt/consent API; no generic grade or artifact writes."""
from .identity import AccessError,audit

PREFIX='/api/ict/practice/evidence/'


def fields(data,required,optional=()):
    if not isinstance(data,dict) or not set(required)<=set(data) or not set(data)<=set(required)|set(optional):
        raise AccessError('invalid_fields')
    return data


class PracticeEvidenceHTTP:
    def __init__(self,service,response):self.service,self.Response=service,response

    @staticmethod
    def accepts(path):return path.startswith(PREFIX)

    @staticmethod
    def query(action,query):
        required={'class_id','learner_id'} if action=='teacher-records' else set()
        if not required<=set(query) or not set(query)<=required|{'limit','before'}:raise AccessError('invalid_query')
        args={}
        for k,v in query.items():
            if not isinstance(v,list) or len(v)!=1 or not isinstance(v[0],str) or not v[0]:raise AccessError('invalid_query')
            value=v[0]
            if k in ('limit','before'):
                if not value.isascii() or not value.isdigit() or len(value)>19:raise AccessError('invalid_query')
                args[k]=int(value)
            elif len(value)==32 and all(c in '0123456789abcdef' for c in value):args[k]=value
            else:raise AccessError('invalid_query')
        return args

    def handle(self,method,path,query,token,data):
        action=path[len(PREFIX):]
        if method=='GET' and action in ('records','teacher-records'):
            args=self.query(action,query)
            result=self.service.records(token,**args) if action=='records' else self.service.teacher_records(token,**args)
        elif method=='POST':
            if query:raise AccessError('invalid_query')
            if action=='sync':
                fields(data,set(),{'limit'});result=self.service.sync(token,**data)
            elif action=='share':
                fields(data,{'class_id','observation_ref','command_id','include_history','reason'})
                result=self.service.share(token,**data)
            elif action=='revoke':
                fields(data,{'grant_ref','command_id'});result=self.service.revoke(token,**data)
            else:raise AccessError('not_found',404)
        else:raise AccessError('not_found',404)
        self.service.auth.authenticate(token)
        return self.Response(result)

    def after_source(self,token):
        try:
            result=self.service.sync(token)
            return {'X-ICT-Practice-Sync':'pending' if result['pending'] else 'updated'}
        except Exception:
            # Primary source has already committed. Durable source/cursor gap is
            # replayable; never turn its accepted nonce into a failed mutation.
            try:
                with self.service.store._connection(True) as c:
                    actor=self.service.auth.require_in_transaction(c,token,role='student')
                    audit(c,actor.id,'practice_projection_pending',self.service._now())
            except Exception:pass
            return {'X-ICT-Practice-Sync':'pending'}
