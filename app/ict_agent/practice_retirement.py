"""DB-free migration listener at the former browser origin; never serves the old app."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
from urllib.parse import urlsplit


STATIC=Path(__file__).resolve().parent/'static'/'practice-retirement'
CSP="default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def loopback_ict_origin(origin):
    m=re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):([1-9][0-9]{0,4})',origin or '') if isinstance(origin,str) else None
    if not m or int(m[1])>65535:raise ValueError('A literal HTTP loopback ICT origin with an explicit port is required')
    return origin,int(m[1])


def make_retirement_server(ict_origin,*,port=8766):
    target,target_port=loopback_ict_origin(ict_origin)
    if type(port) is not int or not 0<=port<=65535 or port==target_port:
        raise ValueError('The old-origin listener needs a distinct local port')
    target=target+'/ict'
    # The target was validated before it is used in HTML or a Location header.
    files={
        '/migration':('index.html','text/html; charset=utf-8'),
        '/migration/export.js':('export.js','text/javascript; charset=utf-8'),
        '/migration/export.css':('export.css','text/css; charset=utf-8'),
        '/sw.js':('sw.js','text/javascript; charset=utf-8'),
    }
    assets={route:((STATIC/name).read_bytes().replace(b'__ICT_HOME__',target.encode('ascii')),mime)
            for route,(name,mime) in files.items()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass

        def setup(self):
            super().setup();self.connection.settimeout(5)

        def respond(self,status,body=b'',mime='application/json; charset=utf-8',location=None):
            self.send_response(status)
            for key,value in {'Content-Type':mime,'Content-Length':str(len(body)),'Cache-Control':'no-store',
                    'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','Content-Security-Policy':CSP,
                    'Connection':'close'}.items():self.send_header(key,value)
            if location is not None:self.send_header('Location',location)
            self.end_headers();self.close_connection=True
            if self.command!='HEAD' and body:
                try:self.wfile.write(body)
                except ConnectionError:pass

        def json(self,status,**data):self.respond(status,json.dumps(data,ensure_ascii=False).encode('utf-8'))

        def local(self):
            if self.headers.get_all('Host') not in ([f'127.0.0.1:{self.server.server_port}'],[f'localhost:{self.server.server_port}']):
                self.json(403,error='loopback_host_required');return False
            return True

        def do_GET(self):
            if not self.local():return
            try:parsed=urlsplit(self.path)
            except ValueError:return self.json(400,error='invalid_route')
            if not self.path.startswith('/') or parsed.netloc or parsed.scheme:return self.json(400,error='invalid_route')
            path=parsed.path
            if path in ('/','/daily','/daily.html'):return self.respond(303,location='/migration')
            if path in ('/learn','/bank'):return self.respond(303,location=target+'?practice='+('group' if path=='/learn' else 'bank'))
            if path=='/ict':return self.respond(303,location=target)
            if path in assets:return self.respond(200,*assets[path])
            if path=='/api/health':return self.json(200,mode='legacy_retirement',ai_connected=False)
            if path.startswith('/api/') or path in ('/admin','/admin.html','/daily.js','/admin.js'):
                return self.json(410,error='legacy_practice_retired',migration='/migration')
            return self.json(404,error='not_found')

        do_HEAD=do_GET

        def retired_write(self):
            if self.local():self.json(410,error='legacy_practice_retired',migration='/migration')

        do_POST=do_PUT=do_PATCH=do_DELETE=retired_write

    class RetiredOriginServer(ThreadingHTTPServer):
        allow_reuse_address=not hasattr(socket,'SO_EXCLUSIVEADDRUSE')
        def server_bind(self):
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            super().server_bind()

    return RetiredOriginServer(('127.0.0.1',port),Handler)
