"""Same-version student/teacher documents and freshly authorized PDF downloads."""
import base64
from copy import deepcopy
from functools import lru_cache
import hashlib
import math
from html import escape
import os
from pathlib import Path
import re
import struct
import time
import uuid

from .chromium_pdf import render_pdf,PrintError,MAX_PDF
from .identity import AccessError,audit
from .models import ArtifactRef,QuestionRef
from .paper_checks import student_paper_view
from .store import _safe_path,_refs
from .workflow import WorkflowService

ASSETS=Path(__file__).resolve().parents[2]/'vendor/katex'


def _asset(path,root):
    path=Path(path).absolute();root=Path(root).resolve()
    if not path.resolve().is_relative_to(root):raise PrintError('print_asset_outside_root')
    for p in (path,*path.parents):
        if p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()):raise PrintError('linked_print_asset')
    if not path.is_file() or path.stat().st_size>4*1024*1024:raise PrintError('print_asset_unavailable')
    return path.read_bytes()


@lru_cache(maxsize=1)
def _assets():
    try:
        css=_asset(ASSETS/'katex.min.css',ASSETS).decode('utf-8')
        def source(match):
            font=re.search(r'url\((fonts/[A-Za-z0-9_.-]+\.woff2)\)',match.group())
            if font is None:raise PrintError('print_font_unavailable')
            raw=_asset(ASSETS/font[1],ASSETS)
            return 'src:url(data:font/woff2;base64,'+base64.b64encode(raw).decode('ascii')+') format("woff2")'
        css=re.sub(r'src:[^}]+',source,css)
        js=_asset(ASSETS/'katex.min.js',ASSETS).decode('utf-8')+'\n'+_asset(ASSETS/'contrib/auto-render.min.js',ASSETS).decode('utf-8')
        return css,js.replace('</script','<\\/script')
    except (OSError,UnicodeError):raise PrintError('print_assets_unavailable') from None


def _rich(value):
    if not isinstance(value,str):raise PrintError('print_text_invalid')
    return '<div class="rich">'+escape(value)+'</div>'


def _points(n):return format(n,'g')


def build_print_html(paper,paper_ref,*,variant,explanations,media,banner='版本快照，不代表当前发卷许可'):
    if variant not in ('student','teacher') or not isinstance(paper_ref,ArtifactRef) or paper_ref.kind!='paper':raise PrintError('invalid_print_variant')
    public=student_paper_view(paper);css,js=_assets()
    types={row['section_id']:row['question_type'] for row in paper['blueprint']}
    total=math.fsum(q['points'] for s in public['sections'] for q in s['items'])
    timing='预计时长未确定' if paper.get('estimated_minutes') is None else '预计 '+_points(paper['estimated_minutes'])+' 分钟'
    def figures(rows):
        chunks=[]
        for fig in rows:
            ref=ArtifactRef.from_dict(fig['image_ref']);url=media.get(ref.token)
            if not isinstance(url,str) or not url.startswith(('data:image/png;base64,','data:image/jpeg;base64,')):
                raise PrintError('print_media_unavailable')
            chunks.append('<figure><img alt="题目图示" src="'+escape(url,quote=True)+'"></figure>')
        return ''.join(chunks)
    title=escape(public['title']);subtitle='学生卷' if variant=='student' else '教师答案与评分细则'
    body=['<header><div class="brand">循知 · 个性化作业</div><h1>'+title+'</h1><h2>'+subtitle+'</h2>',
        '<div class="paper-stats">满分 '+_points(total)+' 分 · '+timing+'</div>',
        '<div class="meta">版本 v'+str(paper_ref.version)+' · '+paper_ref.digest[:12]+'</div>',
        '<div class="notice">'+escape(banner)+'。'+('人工流程（未连接AI）' if paper.get('execution_mode')=='manual' else '以对应复核记录为准')+'</div></header>']
    if variant=='student':body.append('<div class="identity">姓名：________________　班级：________________　日期：____________</div>')
    body.extend(_rich(t) for t in public['instructions'])
    for section in public['sections']:
        body.append('<section><h3>'+escape(section['title'])+'</h3>')
        for item in section['items']:
            body.append('<article class="question"><div class="q-head">第'+escape(item['number'])+'题 <span>（'+_points(item['points'])+'分）</span></div>')
            body.append(_rich(item['stem']));body.append(figures(item['figure_refs']))
            for option in item['options']:
                label=({'true':'√','false':'×'}[option['id']] if types[section['section_id']]=='judgment' else option['id']+'.')
                body.append('<div class="option"><b>'+escape(label)+'</b>'+_rich(option['text'])+'</div>')
            if variant=='student':
                if item['answer_area']['kind']=='choice':body.append('<div class="choice-answer">作答：________________</div>')
                else:
                    body.append('<div class="answer-label">作答区</div>')
                    body.append('<div class="answer-space">'+'<div class="answer-line"></div>'*max(2,min(item['answer_area']['lines'],30))+'</div>')
            body.append('</article>')
        body.append('</section>')
    if variant=='teacher':
        body.append('<section class="teacher-key"><h2>参考答案与评分细则</h2>')
        numbers={QuestionRef.from_dict(q['question_ref']).token:q['number'] for s in public['sections'] for q in s['items']}
        question_types={QuestionRef.from_dict(q['question_ref']).token:types[s['section_id']] for s in public['sections'] for q in s['items']}
        for item in paper['teacher_key']['items']:
            answer='、'.join(item['answer']) if isinstance(item['answer'],list) else item['answer']
            if question_types[QuestionRef.from_dict(item['question_ref']).token]=='judgment':answer={'true':'正确（√）','false':'错误（×）'}[answer]
            body.append('<article class="key-item"><h3>第'+escape(numbers[QuestionRef.from_dict(item['question_ref']).token])+'题</h3><b>参考答案</b>')
            body.append(_rich(answer));body.append('<b>评分细则</b><ul>')
            for c in item['criteria']:body.append('<li>'+_rich(c['description'])+'<span class="criterion-points">'+_points(c['points'])+'分</span></li>')
            body.append('</ul>')
            for raw in item['explanation_refs']:
                ref=ArtifactRef.from_dict(raw);explanation=explanations.get(ref.token)
                if not isinstance(explanation,dict) or not isinstance(explanation.get('text'),str):raise PrintError('print_explanation_unavailable')
                body.append('<b>解析</b>'+_rich(explanation['text']))
                body.append(figures(explanation.get('figures',[])))
            body.append('</article>')
        body.append('</section>')
    styles='''@page{size:A4;margin:16mm 16mm 18mm}*{box-sizing:border-box}body{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;font-size:11pt;line-height:1.65;color:#182723;margin:0}header{text-align:center;border-bottom:1px solid #4e6e62;padding-bottom:5mm;margin-bottom:5mm}.brand{font-size:10pt;letter-spacing:2px;color:#426456}h1{font-size:20pt;margin:2mm 0}h2{font-size:14pt;margin:2mm 0}h3{font-size:12pt;margin:5mm 0 3mm}.meta,.notice{font-size:8.5pt;color:#52625b}.identity{padding:3mm 0 5mm}.rich{white-space:pre-wrap;overflow-wrap:anywhere}.question{break-inside:avoid;margin:4mm 0 7mm}.q-head{font-weight:700;margin-bottom:2mm}.q-head span{font-weight:400}.option{display:flex;gap:3mm;margin:1mm 0}.option .rich{flex:1}.answer-label{font-size:9pt;color:#586760;margin-top:3mm}.answer-line{height:8mm;border-bottom:1px solid #bdc7c1}.choice-answer{padding:4mm 0}figure{margin:3mm 0;text-align:center}figure img{max-width:100%;max-height:90mm;object-fit:contain}.teacher-key{break-before:page}.key-item{break-inside:avoid;border-bottom:1px solid #d7dfda;padding-bottom:4mm}ul{padding-left:5mm}li .rich{display:inline}.criterion-points{font-weight:700;margin-left:3mm}.katex{font-size:1.08em}'''
    styles+='h2,h3{break-after:avoid-page;page-break-after:avoid}'
    script=r'''(async()=>{let errors=0;try{document.querySelectorAll('.rich').forEach(el=>renderMathInElement(el,{delimiters:[{left:'$$',right:'$$',display:true},{left:'\\[',right:'\\]',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false}],throwOnError:true,trust:false,strict:'error',maxSize:25,maxExpand:500,errorCallback:()=>{errors++}}));}catch(e){errors++;}await document.fonts.ready;let bad=0;await Promise.all(Array.from(document.images).map(async i=>{try{await i.decode();if(!i.naturalWidth)bad++;}catch(e){bad++;}}));window.__ictPrint={ready:true,math_errors:errors,image_errors:bad,math_count:document.querySelectorAll('.katex').length};})()'''
    csp="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'"
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'+escape(csp,quote=True)+'"><title>'+title+'</title><style>'+css+styles+'</style></head><body>'+''.join(body)+'<script>'+js+'</script><script>'+script+'</script></body></html>'


def _image_size(raw,mime):
    if mime=='image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n') and len(raw)>=24:return struct.unpack('!II',raw[16:24])
    if mime=='image/jpeg' and raw.startswith(b'\xff\xd8'):
        pos=2
        while pos+4<len(raw):
            if raw[pos]!=255:break
            marker=raw[pos+1];pos+=2
            if marker in (216,217):continue
            length=int.from_bytes(raw[pos:pos+2],'big')
            if length<2 or pos+length>len(raw):break
            if marker in (192,193,194,195,197,198,199,201,202,203,205,206,207) and length>=7:
                h,w=struct.unpack('!HH',raw[pos+3:pos+7]);return w,h
            pos+=length
    raise PrintError('print_image_format_invalid')


class PrintingService(WorkflowService):
    def __init__(self,store,identity,papers,tasks,*,clock=time.time):
        super().__init__(store,identity,clock=clock);self.papers,self.tasks=papers,tasks

    def _teacher_source(self,c,actor,paper_id):
        index,ref,p=self.papers._owned(c,actor,paper_id)
        return dict(paper_ref=ref,paper=p,source='paper',source_id=paper_id,source_ref=ref,
            banner='版本快照，不代表当前发卷许可')

    def _student_source(self,c,actor,task_id):
        task=self.tasks._task(c,task_id);recipient=self.tasks._recipient(c,actor,task)
        self.tasks._require_timed_started(c,task,recipient)
        ref,p=self.tasks._paper(c,task);task_ref,_=self._current(c,'task',task_id)
        return dict(paper_ref=ref,paper=p,source='task',source_id=task_id,source_ref=task_ref,
            banner='任务发布时版本，历史快照不随之后的题库修订变化')

    def _media(self,c,ref,*,expected_sha=None):
        if ref.kind!='media':raise PrintError('print_media_kind_invalid')
        p=self.store._load(c,ref);name=p.get('storage_name');mime=p.get('mime_type')
        if (not isinstance(name,str) or not re.fullmatch(r'[a-f0-9]{32}\.(?:png|jpg|jpeg)',name)
                or mime not in ('image/png','image/jpeg')):raise PrintError('print_media_not_registered')
        _,path=_safe_path(self.store.workspace,self.store.workspace/'media'/name)
        if not path.is_file() or path.stat().st_size>4*1024*1024:raise PrintError('print_media_unavailable')
        raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        if p.get('sha256')!=sha or (expected_sha is not None and expected_sha!=sha):raise PrintError('print_media_changed')
        w,h=_image_size(raw,mime)
        if not 1<=w<=8000 or not 1<=h<=8000 or w*h>16000000:raise PrintError('print_image_dimensions_budget')
        return 'data:'+mime+';base64,'+base64.b64encode(raw).decode('ascii')

    def _html(self,c,ctx,variant):
        p=ctx['paper'];explanations={};media={}
        for section in p['student_paper']['sections']:
            for item in section['items']:
                for fig in item['figure_refs']:
                    if fig['role'] not in ('question','figure'):raise PrintError('private_media_in_student_paper')
                    ref=ArtifactRef.from_dict(fig['image_ref']);media[ref.token]=self._media(c,ref,expected_sha=fig['sha256'])
        if variant=='teacher':
            for key in p['teacher_key']['items']:
                for raw in key['explanation_refs']:
                    ref=ArtifactRef.from_dict(raw);ex=self.store._load(c,ref)
                    text=ex.get('text',ex.get('explanation'))
                    if not isinstance(text,str):raise PrintError('print_explanation_unavailable')
                    entry=dict(text=text,figures=[])
                    for mr in ex.get('media_refs',[]):
                        m=ArtifactRef.from_dict(mr);media[m.token]=self._media(c,m)
                        entry['figures'].append(dict(image_ref=m.to_dict(),role='figure'))
                    explanations[ref.token]=entry
        return build_print_html(p,ctx['paper_ref'],variant=variant,explanations=explanations,media=media,banner=ctx['banner'])

    def preview_html(self,token,paper_id,*,variant):
        if variant not in ('student','teacher'):raise AccessError('invalid_print_variant')
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher');ctx=self._teacher_source(c,actor,paper_id)
            try:return self._html(c,ctx,variant)
            except (PrintError,OSError):raise AccessError('print_preview_failed',409) from None

    def _authorized_export(self,c,actor,ref):
        if ref.kind!='export':raise AccessError('not_found',404)
        p=self.store._load(c,ref)
        if p.get('type')!='pdf_export' or p.get('created_by')!=actor.id:raise AccessError('not_found',404)
        if p['source']=='paper':
            if actor.role!='teacher':raise AccessError('not_found',404)
            index=c.execute('SELECT * FROM ict_papers WHERE id=? AND owner_id=?',(p['source_id'],actor.id)).fetchone()
            if index is None:raise AccessError('not_found',404)
            original=self.store._load(c,ArtifactRef.from_dict(p['paper_ref']));self.papers._personal_binding(c,index,original)
        elif p['source']=='task':
            if actor.role!='student' or p['variant']!='student':raise AccessError('not_found',404)
            ctx=self._student_source(c,actor,p['source_id'])
            if ctx['paper_ref'].to_dict()!=p['paper_ref']:raise AccessError('export_source_mismatch',409)
        else:raise AccessError('not_found',404)
        return p

    def _metadata(self,c,actor,ref):
        p=self._authorized_export(c,actor,ref)
        self._read_export(p)
        return dict(export_ref=ref.to_dict(),paper_ref=p['paper_ref'],variant=p['variant'],sha256=p['sha256'],
                    size=p['size'],filename=('循知-教师答案版-' if p['variant']=='teacher' else '循知-学生卷-')+p['paper_ref']['id'][:8]+'.pdf')

    def _create(self,token,source,source_id,variant,command_id):
        if variant not in ('student','teacher'):raise AccessError('invalid_print_variant')
        request=dict(source=source,source_id=source_id,variant=variant)
        role='teacher' if source=='paper' else 'student'
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role=role)
            ctx=self._teacher_source(c,actor,source_id) if source=='paper' else self._student_source(c,actor,source_id)
            request['paper_ref']=ctx['paper_ref'].to_dict()
            prior=self._prior(c,actor,command_id,'create_pdf',request)
            if prior:return self._metadata(c,actor,ArtifactRef.from_dict(prior))
            try:html=self._html(c,ctx,variant)
            except (PrintError,OSError):raise AccessError('print_document_invalid',409) from None
        try:rendered=render_pdf(html)
        except PrintError as error:
            if str(error) in ('print_math_or_media_invalid','print_content_overflow','print_document_budget'):
                raise AccessError(str(error),409) from None
            raise AccessError('pdf_render_failed',503) from None
        created_file=None
        try:
            with self.store._connection(True) as c:
                actor=self.auth.require_in_transaction(c,token,role=role)
                fresh=self._teacher_source(c,actor,source_id) if source=='paper' else self._student_source(c,actor,source_id)
                if fresh['paper_ref']!=ctx['paper_ref']:raise AccessError('print_source_changed_retry',409)
                prior=self._prior(c,actor,command_id,'create_pdf',request)
                if prior:return self._metadata(c,actor,ArtifactRef.from_dict(prior))
                export_id=uuid.uuid4().hex;name=export_id+'.pdf';folder=self.store.workspace/'exports'
                _,path=_safe_path(self.store.workspace,folder/name);folder.mkdir(exist_ok=True)
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);created_file=path
                with os.fdopen(fd,'wb') as f:f.write(rendered.data);f.flush();os.fsync(f.fileno())
                payload=dict(type='pdf_export',created_by=actor.id,source=source,source_id=source_id,variant=variant,
                    paper_ref=ctx['paper_ref'].to_dict(),source_ref=ctx['source_ref'].to_dict(),storage_name=name,
                    sha256=hashlib.sha256(rendered.data).hexdigest(),size=len(rendered.data),created=self._now(),renderer=rendered.diagnostics,
                    snapshot_not_current_publish_authorization=True)
                ref=self.store._insert(c,'export',export_id,payload,_refs((ctx['paper_ref'],ctx['source_ref'])))
                self._remember(c,actor,command_id,'create_pdf',request,ref.to_dict())
                audit(c,actor.id,'pdf_export_created',self._now(),target_id=ref.id)
                result=self._metadata(c,actor,ref)
            return result
        except BaseException:
            # Also covers a COMMIT failure after the context body has returned.
            # Only this call's O_EXCL-created UUID file can be cleaned up.
            if created_file is not None:
                _,owned=_safe_path(self.store.workspace,created_file)
                if owned.name==name and owned.parent==folder.resolve() and owned.is_file():owned.unlink()
            raise

    def create_teacher_export(self,token,paper_id,*,variant,command_id):return self._create(token,'paper',paper_id,variant,command_id)
    def create_student_export(self,token,task_id,*,command_id):return self._create(token,'task',task_id,'student',command_id)

    def download(self,token,export_ref):
        try:ref=ArtifactRef.from_dict(export_ref)
        except ValueError:raise AccessError('invalid_export_reference') from None
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token);p=self._authorized_export(c,actor,ref)
            return self._read_export(p)

    def _read_export(self,p):
        name=p.get('storage_name');size=p.get('size')
        if (not isinstance(name,str) or not re.fullmatch(r'[a-f0-9]{32}\.pdf',name)
                or type(size) is not int or not 1000<=size<=MAX_PDF):raise AccessError('export_unavailable',410)
        _,path=_safe_path(self.store.workspace,self.store.workspace/'exports'/name)
        try:
            if not path.is_file() or path.stat().st_size!=size:raise AccessError('export_unavailable',410)
            raw=path.read_bytes()
        except OSError:raise AccessError('export_unavailable',410) from None
        if (hashlib.sha256(raw).hexdigest()!=p['sha256'] or not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-2048:]):
            raise AccessError('export_changed',410)
        return raw
