"""Loopback-only ICT API. Independent from the legacy daily-v1 service."""
from http import cookies
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import threading
from urllib.parse import urlsplit,parse_qs
from .identity import AccessError
from .store import StoreError,_json
from .document_worker import DocumentWorker
from .teacher_ai_preview import PAGE as AI_TEACHER_PAGE, RUN as AI_TEACHER_RUN, TeacherAIPreview
from .answer_attachments import UPLOAD_BODY_LIMIT,UPLOAD_ROUTE
from .daily_bank_files import UPLOAD_BODY_LIMIT as DAILY_BANK_UPLOAD_LIMIT
from .daily_bank_http import EXTRACT_PATH as DAILY_BANK_EXTRACT_PATH

PREFIX='/api/ict'
COOKIE='ict_session'
TEACHER_LAB_COOKIE='ict_lab_session'
STATIC=Path(__file__).parent/'static'
_DOCUMENT_RUNTIME_LOCK=threading.RLock()
_ANSWER_UPLOAD_SLOTS=threading.BoundedSemaphore(2)
_DAILY_BANK_UPLOAD_SLOTS=threading.BoundedSemaphore(2)
RECOVERY_PREFIX=PREFIX+'/practice/recovery/'
AGENTARTS_PREFIX=PREFIX+'/teacher/agentarts/remedial-runs'


def _agentarts_path(path):
    return path==AGENTARTS_PREFIX or path.startswith(AGENTARTS_PREFIX+'/')


def _knowledge_styles():
    """Only exact trusted build hashes, never unsafe-inline or client values."""
    try:
        path=STATIC/'knowledge-csp.json'
        if path.stat().st_size>4096:return None
        p=json.loads(path.read_text('utf-8'))
        values=p['style_hashes']
        if (p['schema_version']!=1 or p['player_class']!='ict-knowledge-player'
                or not isinstance(values,list) or not 1<=len(values)<=4
                or any(not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9+/]{43}=',v) for v in values)):return None
        return "'self' "+' '.join("'sha256-"+v+"'" for v in values)
    except (OSError,ValueError,KeyError,TypeError):return None


def _fields(data,required,optional=()):
    if not isinstance(data,dict) or not set(required)<=set(data) or not set(data)<=set(required)|set(optional):
        raise AccessError('invalid_fields')
    return data


def make_server(store,identity,classes,records,*,port=0,workflow=None,practice=None,recovery=None,teacher_ai_preview=None,
                agentarts_dispatch=False):
    if teacher_ai_preview is not None and (workflow is None or not isinstance(teacher_ai_preview,TeacherAIPreview)):
        raise ValueError("invalid_teacher_preview_runtime")
    agentarts_worker=None
    if agentarts_dispatch is not False:
        from .agentarts_worker import AgentArtsDispatchWorker
        runs=getattr(workflow,'agentarts_runs',None)
        if agentarts_dispatch is not True or runs is None or runs.store is not store or runs.auth is not identity:
            raise ValueError('explicit_agentarts_installation_required')
        agentarts_worker=AgentArtsDispatchWorker(runs)
    cookie_name=TEACHER_LAB_COOKIE if teacher_ai_preview is not None else COOKIE
    if practice is not None and (practice.service.store is not store or practice.service.auth is not identity):
        raise ValueError('practice_runtime_identity_mismatch')
    if recovery is not None:
        from .practice_recovery import LegacyRecoveryService,MAX_EXPORT
        if not isinstance(recovery,LegacyRecoveryService) or recovery.store is not store or recovery.auth is not identity:
            raise ValueError('legacy_recovery_runtime_identity_mismatch')
        if not (STATIC/'legacy-recovery.js').is_file():raise ValueError('legacy_recovery_client_unavailable')
    if workflow is not None and hasattr(workflow,'points'):classes.bind_points(workflow.points)
    styles=_knowledge_styles() if workflow is not None and hasattr(workflow,'knowledge') else None
    knowledge_active=bool(styles and all((STATIC/name).is_file() for name in (
        'knowledge-preview/index.html','knowledge-preview/workflow.js','knowledge.js','knowledge.css','knowledge.bundle.js')))
    scan_active=bool(knowledge_active and workflow is not None and hasattr(workflow,'scan_work') and all((STATIC/name).is_file() for name in ('scan-preview/index.html','scan.js','scan.css')))
    points_active=bool(scan_active and workflow is not None and hasattr(workflow,'points') and hasattr(workflow,'points_http') and all((STATIC/name).is_file() for name in ('points-preview/index.html','points.js','points.css')))
    classroom_active=bool(points_active and workflow is not None and hasattr(workflow,'classroom') and hasattr(workflow,'classroom_http') and all((STATIC/name).is_file() for name in ('classroom-preview/index.html','classroom.js','classroom.css','classroom-intents.js')))
    if workflow is not None and hasattr(workflow,'classroom'):workflow.classroom_client_available=classroom_active
    cards_active=bool(classroom_active and hasattr(workflow,'knowledge_cards') and hasattr(workflow,'knowledge_card_http') and all((STATIC/name).is_file() for name in ('knowledge-card-preview/index.html','knowledge-cards.js','knowledge-cards.css')))
    if workflow is not None:workflow.knowledge_card_client_available=cards_active
    thinking_active=bool(cards_active and hasattr(workflow,'thinking') and hasattr(workflow,'thinking_http') and all((STATIC/name).is_file() for name in ('thinking-preview/index.html','related-thinking.js','related-thinking.css')))
    if workflow is not None:workflow.thinking_client_available=thinking_active
    document_active=bool(thinking_active and all(hasattr(workflow,name) for name in ('document_jobs','document_http','document_worker')) and all((STATIC/name).is_file() for name in ('document-preview/index.html','document-exports.js','document-exports.css')))
    if workflow is not None:workflow.document_client_available=document_active
    practice_active=bool(document_active and practice is not None and all(getattr(practice,name,None) is not None
        for name in ('library_http','evidence_http','assessment_http','course_http','selection_http')) and all((STATIC/name).is_file()
        for name in ('practice-preview/index.html','practice.js','practice.css','practice-core-store.js','practice-outbox.js','practice-knowledge.js','personal-paper.js','student-atlas.js','student-atlas.css','student-atlas-textbook.js')))
    atlas_assets=(('student-atlas.js','text/javascript; charset=utf-8'),
                  ('student-atlas-textbook.js','text/javascript; charset=utf-8'),
                  ('student-atlas.css','text/css; charset=utf-8'))
    atlas_active=knowledge_active and all((STATIC/name).is_file() for name,_ in atlas_assets)
    catalog_browsing=bool(practice_active and practice.catalog_browsing)
    student_pages=('/ict/student','/ict/student/group','/ict/student/daily-bank','/ict/student/history','/ict/student/photo',
                   '/ict/student/answer','/ict/student/classroom','/ict/student/pending',
                   '/ict/student/assignments','/ict/student/lesson','/ict/student/scans',
                   '/ict/student/points','/ict/student/knowledge') if practice_active else ()
    if practice_active and recovery is not None:student_pages+=('/ict/student/recovery',)
    if catalog_browsing:student_pages+=('/ict/student/bank',)
    style_sources=styles if knowledge_active else "'self'"
    image_sources="'self' data: blob:" if practice_active else "'self' data:"
    class Handler(BaseHTTPRequestHandler):
        server_version='ICTLocal'
        sys_version=''
        def log_message(self,*args):pass  # No cookies, invite codes or request bodies in access logs.
        def setup(self):super().setup();self.connection.settimeout(5)

        def send(self,data,status=200,*,cookie=None,content_type='application/json; charset=utf-8',extra_headers=None):
            raw=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=True,allow_nan=False).encode('utf-8')
            self.send_response(status)
            headers={'Content-Type':content_type,'Content-Length':str(len(raw)),'Cache-Control':'no-store',
                     'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','Connection':'close',
                     'Content-Security-Policy':f"default-src 'self'; script-src 'self'; style-src {style_sources}; img-src {image_sources}; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}
            if cookie is not None:headers['Set-Cookie']=cookie
            if extra_headers:headers.update(extra_headers)
            for key,value in headers.items():self.send_header(key,value)
            self.end_headers();self.wfile.write(raw);self.close_connection=True

        def host(self):
            hosts=self.headers.get_all('Host',[])
            if len(hosts)!=1 or hosts[0].lower() not in self.server.allowed_hosts:raise AccessError('origin_not_allowed',403)
            return hosts[0].lower()

        def session_token(self):
            values=self.headers.get_all('Cookie',[])
            if len(values)>1:raise AccessError('invalid_cookie')
            raw=values[0] if values else ''
            if len(re.findall(rf'(?:^|;\s*){cookie_name}\s*=',raw))>1:raise AccessError('invalid_cookie')
            try:
                parsed=cookies.SimpleCookie();parsed.load(raw)
                return parsed[cookie_name].value if cookie_name in parsed else None
            except cookies.CookieError:raise AccessError('invalid_cookie') from None

        def body(self,max_bytes=65536,*,attachment_upload=False):
            lengths=self.headers.get_all('Content-Length',[])
            if len(lengths)!=1 or not re.fullmatch('[0-9]{1,9}',lengths[0]) or self.headers.get('Transfer-Encoding'):
                raise AccessError('invalid_framing')
            size=int(lengths[0])
            if size>max_bytes:
                # Closing with a small unread body intermittently resets Windows
                # TCP before the 413 reaches the client. Drain only a bounded
                # envelope; never allocate/read an attacker-sized declared body.
                if size<=131072:self.rfile.read(size)
                raise AccessError('body_too_large',413)
            raw=self.rfile.read(size)
            if len(raw)!=size:raise AccessError('incomplete_body')
            # Even a rejected origin can send a small body after the headers.
            # Read the bounded frame first, otherwise Windows may reset TCP and
            # discard the 403/415. No parsing/auth/domain action precedes checks.
            origins=self.headers.get_all('Origin',[])
            if len(origins)!=1 or origins[0]!='http://'+self.host():raise AccessError('origin_not_allowed',403)
            if self.headers.get('Sec-Fetch-Site')=='cross-site':raise AccessError('origin_not_allowed',403)
            if self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json':
                raise AccessError('json_required',415)
            def pairs(items):
                out={}
                for key,value in items:
                    if key in out:raise AccessError('duplicate_json_key')
                    out[key]=value
                return out
            try:
                data=json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,
                    parse_constant=lambda v:(_ for _ in ()).throw(AccessError('invalid_json')))
                if attachment_upload and isinstance(data,dict) and isinstance(data.get('data_b64'),str):
                    _json(dict(data,data_b64=None)) # The encoded file has its own exact size bound.
                else:_json(data)
            except (ValueError,UnicodeError,RecursionError):raise AccessError('invalid_json') from None
            if not isinstance(data,dict):raise AccessError('invalid_fields')
            return data

        def dispatch(self,method):
            self.host();url=urlsplit(self.path)
            if url.scheme or url.netloc:raise AccessError('invalid_path')
            path=url.path;query=parse_qs(url.query,keep_blank_values=True)
            if path.startswith(RECOVERY_PREFIX):return self.recovery_response(method,path,query)
            if practice is not None and practice.accepts(path):
                return self.practice_response(method,path,query)
            if practice_active and not catalog_browsing and (
                path.rstrip('/') in ('/bank','/ict/student/bank')
                or path in ('/ict','/ict/') and 'bank' in query.get('practice',[])
                or path.rstrip('/')=='/ict/student/answer' and 'library' in query.get('source',[])
            ):raise AccessError('student_catalog_closed',404)
            practice_link=method=='GET' and path in ('/ict','/ict/') and query in ({'practice':['group']},{'practice':['bank']})
            recovery_link=method=='GET' and path in ('/ict','/ict/') and query=={'recovery':['legacy']}
            student_keys={'/ict/student/bank':{'q','grade','type','page'},'/ict/student/daily-bank':{'id'},
                          '/ict/student/answer':{'source','id','round','q','grade','type','page'},
                          '/ict/student/knowledge':{'example','galaxy'}}
            student_link=(method=='GET' and path in student_pages and set(query)<=student_keys.get(path,set())
                          and all(len(v)==1 and len(v[0])<=(150 if k=='q' else 128) for k,v in query.items())
                          and all(k not in query or re.fullmatch(r'[a-z0-9-]{1,80}',query[k][0]) for k in ('example','galaxy')))
            if query and not (practice_link or recovery_link or student_link) and (path!=PREFIX+'/records' or set(query)!={'class_id'} or len(query['class_id'])!=1):
                raise AccessError('invalid_query')
            token=self.session_token()
            if path.startswith(AI_TEACHER_PAGE):
                if teacher_ai_preview is None:
                    lengths=self.headers.get_all('Content-Length',[])
                    if method=='POST' and len(lengths)==1 and re.fullmatch('[0-9]{1,3}',lengths[0]) and not self.headers.get('Transfer-Encoding') and int(lengths[0])<=256:
                        self.rfile.read(int(lengths[0]))
                    raise AccessError('not_found',404)
                if method=='POST' and path==AI_TEACHER_RUN:
                    data=self.body(max_bytes=256)
                    teacher_ai_preview.authorize(identity,token)
                    values=self.headers.get_all('X-CSRF-Token',[])
                    identity.verify_csrf(token,values[0] if len(values)==1 else None)
                    _fields(data,set())
                    result=teacher_ai_preview.run()
                    teacher_ai_preview.authorize(identity,token)
                    return self.send(result)
                if method=='GET':
                    teacher_ai_preview.authorize(identity,token)
                    raw,mime=teacher_ai_preview.asset(path[len(AI_TEACHER_PAGE):])
                    return self.send(raw,content_type=mime)
                raise AccessError('not_found',404)
            if method=='GET':
                if path in ('/learn','/bank'):
                    link='/ict' if not practice_active else '/ict?practice='+('group' if path=='/learn' else 'bank')
                    return self.send(b'',303,extra_headers={'Location':link})
                if path==PREFIX+'/health':
                    with store._connection() as c:c.execute('SELECT 1').fetchone()
                    return self.send(dict(service='ict-local-v3' if workflow else 'ict-local-v2',mode='local',ai_connected=False))
                static={'/':('index.html','text/html; charset=utf-8'),'/ict':('index.html','text/html; charset=utf-8'),
                        '/ict/':('index.html','text/html; charset=utf-8'),
                        '/ict/app.js':('app.js','text/javascript; charset=utf-8'),'/ict/app.css':('app.css','text/css; charset=utf-8')}
                static['/ict/outbox.js']=('outbox.js','text/javascript; charset=utf-8')
                static['/ict/workflow.js']=('workflow.js','text/javascript; charset=utf-8')
                static['/ict/workflow.css']=('workflow.css','text/css; charset=utf-8')
                for name in ('ios-feature.css','ios-shell.css'):
                    static['/ict/'+name]=(name,'text/css; charset=utf-8')
                if recovery is not None:static['/ict/legacy-recovery.js']=('legacy-recovery.js','text/javascript; charset=utf-8')
                if practice is not None:
                    static['/ict/practice-outbox.js']=('practice-outbox.js','text/javascript; charset=utf-8')
                if knowledge_active:
                    for route in ('/','/ict','/ict/'):static[route]=('knowledge-preview/index.html','text/html; charset=utf-8')
                    static['/ict/workflow.js']=('knowledge-preview/workflow.js','text/javascript; charset=utf-8')
                    for name,mime in (('knowledge.js','text/javascript; charset=utf-8'),('knowledge.bundle.js','text/javascript; charset=utf-8'),('knowledge.css','text/css; charset=utf-8')):
                        static['/ict/'+name]=(name,mime)
                if scan_active:
                    for route in ('/','/ict','/ict/'):static[route]=('scan-preview/index.html','text/html; charset=utf-8')
                    for name,mime in (('scan.js','text/javascript; charset=utf-8'),('scan.css','text/css; charset=utf-8')):static['/ict/'+name]=(name,mime)
                if points_active:
                    for route in ('/','/ict','/ict/'):static[route]=('points-preview/index.html','text/html; charset=utf-8')
                    static['/ict/points.js']=('points.js','text/javascript; charset=utf-8')
                    static['/ict/points.css']=('points.css','text/css; charset=utf-8')
                if classroom_active:
                    for route in ('/','/ict','/ict/'):static[route]=('classroom-preview/index.html','text/html; charset=utf-8')
                    static['/ict/classroom.js']=('classroom.js','text/javascript; charset=utf-8')
                    static['/ict/classroom-intents.js']=('classroom-intents.js','text/javascript; charset=utf-8')
                    static['/ict/classroom.css']=('classroom.css','text/css; charset=utf-8')
                if cards_active:
                    for route in ('/','/ict','/ict/'):static[route]=('knowledge-card-preview/index.html','text/html; charset=utf-8')
                    static['/ict/knowledge-cards.js']=('knowledge-cards.js','text/javascript; charset=utf-8')
                    static['/ict/knowledge-cards.css']=('knowledge-cards.css','text/css; charset=utf-8')
                if thinking_active:
                    for route in ('/','/ict','/ict/'):static[route]=('thinking-preview/index.html','text/html; charset=utf-8')
                    static['/ict/related-thinking.js']=('related-thinking.js','text/javascript; charset=utf-8')
                    static['/ict/related-thinking.css']=('related-thinking.css','text/css; charset=utf-8')
                if document_active:
                    for route in ('/','/ict','/ict/'):static[route]=('document-preview/index.html','text/html; charset=utf-8')
                    static['/ict/document-exports.js']=('document-exports.js','text/javascript; charset=utf-8')
                    static['/ict/document-exports.css']=('document-exports.css','text/css; charset=utf-8')
                if atlas_active:
                    for name,mime in atlas_assets:static['/ict/'+name]=(name,mime)
                if practice_active:
                    for route in ('/','/ict','/ict/',*student_pages):static[route]=('practice-preview/index.html','text/html; charset=utf-8')
                    static['/ict/knowledge.js']=('practice-knowledge.js','text/javascript; charset=utf-8')
                    for name,mime in (('practice.js','text/javascript; charset=utf-8'),('practice-core-store.js','text/javascript; charset=utf-8'),('practice.css','text/css; charset=utf-8'),('personal-paper.js','text/javascript; charset=utf-8')):
                        static['/ict/'+name]=(name,mime)
                if path in static:
                    name,mime=static[path]
                    if not (STATIC/name).is_file():raise AccessError('portal_not_built',404)
                    raw=(STATIC/name).read_bytes()
                    if atlas_active and not practice_active and path in ('/','/ict','/ict/'):
                        raw=raw.replace(b'</head>',b'<link rel="stylesheet" href="/ict/student-atlas.css">'
                                        b'<script src="/ict/student-atlas-textbook.js" defer></script>'
                                        b'<script src="/ict/student-atlas.js" defer></script></head>',1)
                    if practice_active and path in ('/','/ict','/ict/',*student_pages):
                        marker=b'<script src="/ict/practice.js" defer></script>'
                        if raw.count(marker)!=1:raise AccessError('personal_paper_client_unavailable',503)
                        raw=raw.replace(marker,b'<script src="/ict/personal-paper.js" defer></script>'+marker)
                    if recovery is not None and path in ('/','/ict','/ict/',*student_pages):
                        app_marker=b'<script src="/ict/app.js" defer></script>'
                        if raw.count(app_marker)!=1:raise AccessError('legacy_recovery_client_unavailable',503)
                        raw=raw.replace(app_marker,b'<script src="/ict/legacy-recovery.js" defer></script>'+app_marker)
                    if teacher_ai_preview is not None and path in ('/','/ict','/ict/'):
                        raw,n=re.subn(rb'<html\b',b'<html data-ai-teacher-preview="true"',raw,count=1)
                        if n!=1:raise AccessError('teacher_preview_client_unavailable',503)
                    if mime.startswith('text/html'):
                        raw=raw.replace(b'width=device-width,initial-scale=1"',b'width=device-width,initial-scale=1,viewport-fit=cover"',1)
                        raw=raw.replace(b'</head>',b'<link rel="stylesheet" href="/ict/ios-feature.css">'
                                        b'<link rel="stylesheet" href="/ict/ios-shell.css"></head>',1)
                    return self.send(raw,content_type=mime)
                math_asset=re.fullmatch(r'/ict/math/(katex\.min\.(?:js|css)|contrib/auto-render\.min\.js|fonts/[A-Za-z0-9_.-]+\.woff2)',path)
                if math_asset:
                    from .printing import _asset,ASSETS,PrintError
                    name=math_asset[1]
                    try:raw=_asset(ASSETS/name,ASSETS)
                    except (OSError,PrintError):raise AccessError('math_asset_unavailable',404) from None
                    mime='text/css; charset=utf-8' if name.endswith('.css') else 'font/woff2' if name.endswith('.woff2') else 'text/javascript; charset=utf-8'
                    return self.send(raw,content_type=mime)
                if _agentarts_path(path):
                    return self.workflow_response(method,path,query,token,prefix=PREFIX)
                if path.startswith(PREFIX+'/workflow'):
                    return self.workflow_response(method,path,query,token)
                if path==PREFIX+'/session':
                    actor=identity.authenticate(token)
                    return self.send(dict(account=actor.public(),csrf=identity.csrf_for(token),expires_at=actor.expires_at,
                                          mode='local',ai_connected=False))
                if path==PREFIX+'/classes':return self.send({'items':classes.list(token)})
                match=re.fullmatch(PREFIX+r'/classes/([a-f0-9]{32})/(invite|members)',path)
                if match:
                    cid,action=match.groups()
                    return self.send(classes.get_invite(token,cid) if action=='invite' else {'items':classes.list_members(token,cid)})
                if path==PREFIX+'/records':return self.send({'items':records.list(token,class_id=query.get('class_id',[None])[0])})
                match=re.fullmatch(PREFIX+r'/records/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([1-9][0-9]{0,8})',path)
                if match:return self.send(records.lookup(token,match[1],match[2],int(match[3])))
                raise AccessError('not_found',404)
            workflow_prefix=PREFIX+'/workflow'
            if workflow is not None and path.startswith(workflow_prefix) and UPLOAD_ROUTE.fullmatch(path[len(workflow_prefix):]):
                # The ordinary JSON limit still applies everywhere else. Only
                # authenticated, same-origin student uploads get the larger frame.
                identity.verify_csrf(token,self.headers.get('X-CSRF-Token'))
                if identity.authenticate(token).role!='student':raise AccessError('permission_denied',403)
                if not _ANSWER_UPLOAD_SLOTS.acquire(blocking=False):raise AccessError('attachment_upload_busy',429)
                try:
                    data=self.body(max_bytes=UPLOAD_BODY_LIMIT,attachment_upload=True)
                    return self.workflow_response(method,path,query,token,data)
                finally:_ANSWER_UPLOAD_SLOTS.release()
            data=self.body();source=self.client_address[0]
            if path==PREFIX+'/register':
                _fields(data,{'username','password','role'},{'display_name'})
                return self.send(identity.register(**data,source=source),201)
            if path==PREFIX+'/login':
                _fields(data,{'username','password'})
                result=identity.login(**data,source=source)
                cookie=f'{cookie_name}={result.token}; HttpOnly; SameSite=Strict; Path=/api/ict; Max-Age=28800'
                return self.send(dict(account=result.account,csrf=result.csrf,expires_at=result.expires_at),cookie=cookie)
            if _agentarts_path(path):
                xs=self.headers.get_all('X-CSRF-Token',[])
                if len(xs)!=1:raise AccessError('csrf_failed',403)
                identity.verify_csrf(token,xs[0])
                return self.workflow_response(method,path,query,token,data,prefix=PREFIX)
            identity.verify_csrf(token,self.headers.get('X-CSRF-Token'))
            if path.startswith(PREFIX+'/workflow'):
                return self.workflow_response(method,path,query,token,data)
            if path==PREFIX+'/logout':
                _fields(data,set());identity.logout(token)
                return self.send({'logged_out':True},cookie=f'{cookie_name}=; HttpOnly; SameSite=Strict; Path=/api/ict; Max-Age=0')
            if path==PREFIX+'/classes':
                _fields(data,{'name','command_id'},{'scope_id'})
                return self.send(classes.create(token,**data),201)
            if path==PREFIX+'/join/preview':
                _fields(data,{'code'});return self.send(classes.preview_join(token,data['code'],source=source))
            if path==PREFIX+'/join/confirm':
                _fields(data,{'intent_token','command_id'})
                return self.send(classes.confirm_join(token,data['intent_token'],command_id=data['command_id'],source=source))
            match=re.fullmatch(PREFIX+r'/classes/([a-f0-9]{32})/(rotate|join-setting|leave|archive)',path)
            if match:
                cid,action=match.groups();_fields(data,{'command_id','enabled'} if action=='join-setting' else {'command_id'})
                if action=='rotate':return self.send(classes.rotate_invite(token,cid,**data))
                if action=='join-setting':return self.send(classes.set_join_enabled(token,cid,**data))
                if action=='leave':return self.send(classes.leave(token,cid,**data))
                return self.send(classes.archive(token,cid,**data))
            match=re.fullmatch(PREFIX+r'/classes/([a-f0-9]{32})/members/([a-f0-9]{32})/remove',path)
            if match:
                _fields(data,{'command_id'})
                return self.send(classes.remove_member(token,match[1],match[2],**data))
            raise AccessError('not_found',404)

        def recovery_response(self,method,path,query):
            action=path[len(RECOVERY_PREFIX):]
            available=recovery is not None and (method,action) in (('GET','history'),('POST','redeem'))
            if not available or query:
                # Retired paths do not parse a body. Drain only a small
                # well-framed request so Windows reliably delivers the denial.
                lengths=self.headers.get_all('Content-Length',[])
                if method=='POST' and len(lengths)==1 and re.fullmatch('[0-9]{1,6}',lengths[0]) and not self.headers.get('Transfer-Encoding'):
                    size=int(lengths[0])
                    if size<=131072:self.rfile.read(size)
                if not available:raise AccessError('not_found',404)
                raise AccessError('invalid_query')
            token=self.session_token()
            if method=='GET':return self.send(recovery.history(token))
            data=self.body(max_bytes=MAX_EXPORT+4096)
            values=self.headers.get_all('X-CSRF-Token',[])
            if len(values)!=1:raise AccessError('csrf_failed',403)
            identity.verify_csrf(token,values[0]);_fields(data,{'code','export'})
            return self.send(recovery.redeem(token,data['code'],data['export']))

        def practice_response(self,method,path,query):
            # Legacy aliases cannot mutate data; a browser follows the 307 to
            # /api/ict where its existing HttpOnly path-scoped cookie is sent.
            importing=path==DAILY_BANK_EXTRACT_PATH and getattr(practice,'daily_bank_http',None) is not None
            if method=='POST' and importing:
                if not _DAILY_BANK_UPLOAD_SLOTS.acquire(blocking=False):raise AccessError('daily_bank_agent_busy',429)
                try:data=self.body(max_bytes=DAILY_BANK_UPLOAD_LIMIT,attachment_upload=True)
                finally:_DAILY_BANK_UPLOAD_SLOTS.release()
            else:data=self.body(max_bytes=18000) if method=='POST' else None
            alias=practice.alias(method,path,query)
            if alias is not None:
                return self.send(alias.data,alias.status,content_type=alias.content_type,extra_headers=alias.headers)
            token=self.session_token()
            if method=='POST':
                values=self.headers.get_all('X-CSRF-Token',[])+self.headers.get_all('X-Study-Token',[])
                if len(values)!=1:raise AccessError('csrf_failed',403)
                identity.verify_csrf(token,values[0])
            result=practice.handle(method,path,query,token,data)
            return self.send(result.data,result.status,content_type=result.content_type,extra_headers=result.headers)

        def workflow_response(self,method,path,query,token,data=None,*,prefix=PREFIX+'/workflow'):
            if workflow is None:
                identity.authenticate(token)
                raise AccessError('workflow_upgrade_required',409)
            subpath=path[len(prefix):]
            if prefix!=PREFIX and _agentarts_path(PREFIX+subpath):raise AccessError('not_found',404)
            result=workflow.handle(method,subpath,query,token,data)
            return self.send(result.data,result.status,content_type=result.content_type,extra_headers=result.headers)

        def handle_method(self,method):
            try:self.dispatch(method)
            except AccessError as exc:self.send({'error':exc.code},exc.status)
            except StoreError:self.send({'error':'storage_unavailable'},503)
            except (TypeError,ValueError,UnicodeError):self.send({'error':'invalid_request'},400)
            except (ConnectionError,TimeoutError):self.close_connection=True
            except Exception:self.send({'error':'internal_error'},500)
        def do_GET(self):self.handle_method('GET')
        def do_POST(self):self.handle_method('POST')
        def do_OPTIONS(self):self.send({'error':'origin_not_allowed'},403)

    class LocalServer(ThreadingHTTPServer):
        # Winsock SO_REUSEADDR can bind a second live listener to the same
        # address. Exclusive ownership must be requested before bind, not
        # inferred from a successful bind or enforced by killing a listener.
        allow_reuse_address=not hasattr(socket,'SO_EXCLUSIVEADDRUSE')

        def server_bind(self):
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            super().server_bind()

        def serve_forever(self,poll_interval=.5):
            if self.agentarts_worker is not None:self.agentarts_worker.start()
            try:super().serve_forever(poll_interval)
            finally:
                if self.agentarts_worker is not None:self.agentarts_worker.close()

        def server_close(self):
            try:
                if getattr(self,'agentarts_worker',None) is not None:self.agentarts_worker.close()
                super().server_close()
            finally:
                with _DOCUMENT_RUNTIME_LOCK:
                    lease=getattr(self,'_document_lease',None)
                    if lease is not None:
                        self._document_lease=None
                        api,worker=lease
                        owners=api._document_server_owners
                        owners.discard(self)
                        if not owners:worker.close()

    with _DOCUMENT_RUNTIME_LOCK:
        worker=getattr(workflow,'document_worker',None)
        owners=None
        if worker is not None:
            owners=getattr(workflow,'_document_server_owners',None)
            if owners is None:owners=set();workflow._document_server_owners=owners
            if worker._closed:
                if owners:raise ValueError('document_runtime_ownership_mismatch')
                worker=DocumentWorker(workflow.document_jobs)
                workflow.document_worker=worker
                if getattr(workflow,'document_http',None) is not None:workflow.document_http.worker=worker
        try:server=LocalServer(('127.0.0.1',port),Handler)
        except BaseException:
            if worker is not None and not owners:worker.close()
            raise
        server.daemon_threads=True
        server.agentarts_worker=agentarts_worker
        server.practice=practice
        actual=server.server_address[1];server.allowed_hosts={f'127.0.0.1:{actual}',f'localhost:{actual}'}
        if worker is not None:
            owners.add(server);server._document_lease=(workflow,worker)
            try:worker.start()
            except BaseException:
                server.server_close()
                raise
        return server
