"""Library-specific route shapes, using the shared practice HTTP/auth boundary."""
from urllib.parse import urlencode
from .identity import AccessError
from .practice_library import PracticeSequenceError

PREFIX='/api/ict/practice/library/'
LEGACY='/api/library/'
GET={'bootstrap':(set(),set()),'questions':(set(),{'scope','stage','grade','type','source','q','page'}),
     'question':({'id'},set()),'history':(set(),{'limit','before'}),
     'media':({'question_id','content_hash','path'},set())}


class PracticeLibraryHTTP:
    def __init__(self,service,response,*,after_source=None,catalog_browsing=False):
        self.service,self.Response,self.after_source=service,response,after_source
        self.catalog_browsing=catalog_browsing is True

    def _available(self,action):
        # Refuse at the transport boundary, before resolving IDs or performing
        # any catalog lookup. Historical records are owner-scoped, not a catalog.
        if not self.catalog_browsing and action in {'questions','question','media','respond'}:
            raise AccessError('student_catalog_closed',404)

    @staticmethod
    def accepts(path):return path.startswith(PREFIX) or path.startswith(LEGACY)

    @staticmethod
    def route(method,path,query):
        prefix=LEGACY if path.startswith(LEGACY) else PREFIX
        if not path.startswith(prefix):raise AccessError('not_found',404)
        action=path[len(prefix):]
        if method=='POST' and action=='respond':
            if query:raise AccessError('invalid_query')
            return action,{}
        if method!='GET' or action not in GET:raise AccessError('not_found',404)
        required,optional=GET[action]
        if not required<=set(query) or not set(query)<=required|optional:raise AccessError('invalid_query')
        args={}
        for k,values in query.items():
            if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],str) or len(values[0])>1024:
                raise AccessError('invalid_query')
            value=values[0]
            if not value and (k in required or action!='questions'):raise AccessError('invalid_query')
            if action=='history':
                if not value.isascii() or not value.isdigit() or len(value)>19:raise AccessError('invalid_query')
                args[k]=int(value)
            else:args[k]=value
        return action,args

    def alias(self,method,path,query):
        if not path.startswith(LEGACY):return None
        action,_=self.route(method,path,query)
        self._available(action)
        suffix='?'+urlencode([(k,v[0]) for k,v in query.items()]) if query else ''
        return self.Response(b'',307,headers={'Location':PREFIX+action+suffix})

    def handle(self,method,path,query,token,data):
        action,args=self.route(method,path,query)
        self._available(action)
        if action=='bootstrap':result={**self.service.bootstrap(token,include_stats=self.catalog_browsing),'catalog_browsing':self.catalog_browsing}
        elif action=='questions':result=self.service.search(token,args)
        elif action=='question':result=self.service.question(token,args['id'])
        elif action=='respond':
            try:result=self.service.respond(token,data)
            except PracticeSequenceError as exc:
                return self.Response(dict(schema_version=1,error=exc.code,event_id=data['event_id'],acknowledged=False,
                    sequence_consumed=False,expected_client_seq=exc.expected_client_seq),409)
        elif action=='history':result=self.service.history(token,**args)
        elif action=='media':
            ref=dict(namespace='collected',question_id=args['question_id'],content_hash=args['content_hash'])
            raw,mime=self.service.media(token,ref,args['path'])
            self.service.auth.authenticate(token)
            return self.Response(raw,content_type=mime)
        else:raise AccessError('not_found',404)
        headers=self.after_source(token) if action=='respond' and self.after_source is not None else {}
        self.service.auth.authenticate(token)
        return self.Response(result,headers=headers)
