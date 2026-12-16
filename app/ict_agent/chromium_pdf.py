"""Bounded headless printing in an owned ephemeral profile; never a user browser."""
import base64
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

MAX_HTML=12*1024*1024
MAX_PDF=32*1024*1024
_SLOTS=threading.BoundedSemaphore(2)


class PrintError(ValueError):pass


@dataclass(frozen=True)
class RenderedPdf:
    data:bytes
    diagnostics:dict


def _browser_exe():
    candidates=[os.environ.get('ICT_CHROMIUM_PATH'),r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',shutil.which('chromium'),shutil.which('google-chrome')]
    for p in candidates:
        if p and Path(p).is_file():return str(Path(p).resolve())
    raise PrintError('chromium_not_available')


class _WebSocket:
    def __init__(self,port,path,deadline):
        self.deadline=deadline;self.buffer=b'';self.sock=socket.create_connection(('127.0.0.1',port),timeout=3)
        key=base64.b64encode(os.urandom(16)).decode()
        request=f'GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'
        self.sock.sendall(request.encode('ascii'));head=b''
        try:
            while b'\r\n\r\n' not in head:
                if len(head)>16384:raise PrintError('cdp_handshake_invalid')
                self._timeout();part=self.sock.recv(4096)
                if not part:raise PrintError('cdp_closed')
                head+=part
            header,self.buffer=head.split(b'\r\n\r\n',1)
            accept=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode('ascii')).digest()).decode()
            lines=header.decode('ascii').split('\r\n');fields={k.strip().lower():v.strip() for k,v in (line.split(':',1) for line in lines[1:] if ':' in line)}
            if ' 101 ' not in lines[0] or fields.get('sec-websocket-accept')!=accept:raise PrintError('cdp_handshake_invalid')
        except BaseException:self.sock.close();raise

    def _timeout(self):
        remaining=self.deadline-time.monotonic()
        if remaining<=0:raise PrintError('pdf_render_timeout')
        self.sock.settimeout(min(remaining,15))

    def _read(self,n):
        while len(self.buffer)<n:
            self._timeout();part=self.sock.recv(min(65536,n-len(self.buffer)))
            if not part:raise PrintError('cdp_closed')
            self.buffer+=part
        raw,self.buffer=self.buffer[:n],self.buffer[n:];return raw

    def send(self,raw,opcode=1):
        self._timeout();mask=os.urandom(4);n=len(raw)
        size=bytes([0x80|n]) if n<126 else bytes([0x80|126])+struct.pack('!H',n) if n<65536 else bytes([0x80|127])+struct.pack('!Q',n)
        self.sock.sendall(bytes([0x80|opcode])+size+mask+bytes(v^mask[i%4] for i,v in enumerate(raw)))

    def recv(self):
        pieces=[];total=0
        while True:
            a,b=self._read(2);n=b&127
            if n==126:n=struct.unpack('!H',self._read(2))[0]
            elif n==127:n=struct.unpack('!Q',self._read(8))[0]
            total+=n
            if total>64*1024*1024:raise PrintError('cdp_response_budget')
            mask=self._read(4) if b&128 else None;raw=self._read(n)
            if mask:raw=bytes(v^mask[i%4] for i,v in enumerate(raw))
            opcode=a&15
            if opcode==8:raise PrintError('cdp_closed')
            if opcode==9:self.send(raw,10);continue
            if opcode==10:continue
            if opcode not in (0,1):raise PrintError('cdp_message_invalid')
            pieces.append(raw)
            if a&128:return b''.join(pieces).decode('utf-8')

    def close(self):self.sock.close()


class _OwnedBrowser:
    def __init__(self):
        self.process=None;self.ws=None;self.next_id=0;self.unexpected=0
        self.temp=tempfile.TemporaryDirectory(prefix='ict-pdf-');self.profile=Path(self.temp.name).resolve()
        self.deadline=time.monotonic()+60
        try:
            self.process=subprocess.Popen([_browser_exe(),'--headless=new','--disable-gpu','--no-first-run',
                '--no-default-browser-check','--disable-extensions','--disable-background-networking','--disable-component-update',
                '--disable-sync','--disable-crash-reporter','--metrics-recording-only','--remote-debugging-address=127.0.0.1',
                '--remote-debugging-port=0','--user-data-dir='+str(self.profile),'about:blank'],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            active=self.profile/'DevToolsActivePort';target=None
            while time.monotonic()<self.deadline-20:
                if self.process.poll() is not None:raise PrintError('chromium_exited')
                try:
                    lines=active.read_text('ascii').splitlines();port=int(lines[0])
                    if not 1<=port<=65535 or not lines[1].startswith('/devtools/browser/'):raise PrintError('owned_cdp_invalid')
                    connection=http.client.HTTPConnection('127.0.0.1',port,timeout=2)
                    try:
                        connection.request('GET','/json/list');response=connection.getresponse()
                        if response.status!=200:raise PrintError('owned_cdp_invalid')
                        pages=json.loads(response.read(65536))
                    finally:connection.close()
                    page=next(p for p in pages if p.get('type')=='page' and p.get('url')=='about:blank')
                    url=urlsplit(page['webSocketDebuggerUrl'])
                    if url.scheme!='ws' or url.hostname not in ('127.0.0.1','localhost') or url.port!=port or not url.path.startswith('/devtools/page/'):
                        raise PrintError('owned_cdp_invalid')
                    target=(port,url.path);break
                except (OSError,ValueError,IndexError,StopIteration):time.sleep(.1)
            if target is None:raise PrintError('chromium_start_timeout')
            self.ws=_WebSocket(*target,self.deadline)
            self.call('Page.enable');self.call('Runtime.enable');self.call('Network.enable')
            self.call('Network.setBlockedURLs',{'urls':['http://*','https://*','file://*','ftp://*','ws://*','wss://*']})
            self.call('Network.setCacheDisabled',{'cacheDisabled':True});self.call('Network.setBypassServiceWorker',{'bypass':True})
        except BaseException:self.close();raise

    def call(self,method,params=None):
        self.next_id+=1;mid=self.next_id
        self.ws.send(json.dumps(dict(id=mid,method=method,params=params or {}),ensure_ascii=False).encode('utf-8'))
        while True:
            msg=json.loads(self.ws.recv())
            if msg.get('method')=='Network.requestWillBeSent':
                url=msg.get('params',{}).get('request',{}).get('url','')
                if not url.startswith(('data:','about:')):self.unexpected+=1
            if msg.get('id')==mid:
                if 'error' in msg:raise PrintError('cdp_command_failed')
                return msg.get('result',{})

    def evaluate(self,expression):
        result=self.call('Runtime.evaluate',dict(expression=expression,awaitPromise=True,returnByValue=True))
        if result.get('exceptionDetails'):raise PrintError('print_document_script_failed')
        return result.get('result',{}).get('value')

    def close(self):
        if self.ws:
            try:self.ws.deadline=min(self.ws.deadline,time.monotonic()+2);self.call('Browser.close')
            except (OSError,ValueError,PrintError):pass
            finally:self.ws.close();self.ws=None
        if self.process:
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name=='nt':
                    subprocess.run(['taskkill','/PID',str(self.process.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                        timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                else:self.process.terminate()
                self.process.wait(timeout=5)
        # Only the absolute, allocator-owned profile is ever recursively cleaned.
        if (Path(self.temp.name).resolve()!=self.profile or not self.profile.is_relative_to(Path(tempfile.gettempdir()).resolve())
                or not self.profile.name.startswith('ict-pdf-')):raise PrintError('profile_cleanup_target_changed')
        for attempt in range(5):
            try:self.temp.cleanup();return
            except PermissionError:
                if attempt==4:raise PrintError('profile_cleanup_failed') from None
                time.sleep(.2)


def render_pdf(html,*,page_numbers=False):
    if type(page_numbers) is not bool:raise PrintError('invalid_print_page_numbers')
    if not isinstance(html,str) or len(html.encode('utf-8'))>MAX_HTML:raise PrintError('print_document_budget')
    if not _SLOTS.acquire(timeout=2):raise PrintError('pdf_renderer_busy')
    browser=None
    try:
        browser=_OwnedBrowser();pid=browser.process.pid
        # A4's 178mm printable width, not Chromium's wider default viewport.
        browser.call('Emulation.setDeviceMetricsOverride',dict(width=673,height=994,deviceScaleFactor=1,mobile=False))
        browser.call('Emulation.setEmulatedMedia',{'media':'print'})
        frame=browser.call('Page.getFrameTree')['frameTree']['frame']['id']
        browser.call('Page.setDocumentContent',{'frameId':frame,'html':html})
        while time.monotonic()<browser.deadline:
            state=browser.evaluate('window.__ictPrint || null')
            if state and state.get('ready'):break
            time.sleep(.05)
        else:raise PrintError('print_document_not_ready')
        if state.get('math_errors') or state.get('image_errors'):raise PrintError('print_math_or_media_invalid')
        overflow=browser.evaluate('''(()=>{const b=document.body,r=b.getBoundingClientRect();
            return b.scrollWidth>b.clientWidth+2 || Array.from(document.querySelectorAll('.katex-html')).some(el=>{
                const q=el.getBoundingClientRect();return q.left<r.left-2 || q.right>r.right+2;});})()''')
        if overflow:raise PrintError('print_content_overflow')
        options={'printBackground':True,'displayHeaderFooter':page_numbers,'preferCSSPageSize':True,
            'paperWidth':8.2677,'paperHeight':11.6929,'marginTop':0,'marginBottom':0,'marginLeft':0,'marginRight':0}
        if page_numbers:
            options.update(headerTemplate='<div></div>',
                footerTemplate='<div style="font-size:9px;font-family:Arial;width:100%;text-align:center;color:#52625b"><span class="pageNumber"></span> / <span class="totalPages"></span></div>',
                marginBottom=.45)
        result=browser.call('Page.printToPDF',options)
        data=base64.b64decode(result['data'],validate=True)
        if not data.startswith(b'%PDF-') or b'%%EOF' not in data[-2048:] or not 1000<=len(data)<=MAX_PDF:raise PrintError('invalid_pdf_result')
        if browser.unexpected:raise PrintError('unexpected_print_resource_request')
        diagnostics=dict(renderer='owned_chromium',browser_pid=pid,math_count=state.get('math_count',0),
                         math_errors=0,image_errors=0,unexpected_document_requests=browser.unexpected)
        browser.close();browser=None;diagnostics['profile_cleaned']=True
        return RenderedPdf(data,diagnostics)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        if isinstance(error,PrintError):raise
        raise PrintError('pdf_render_failed') from None
    finally:
        try:
            if browser is not None:browser.close()
        finally:_SLOTS.release()
