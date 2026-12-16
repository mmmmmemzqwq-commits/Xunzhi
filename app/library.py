"""Read-only collected content, indexed for search; learner practice is stored separately."""
from contextlib import closing
import hashlib
import json
import mimetypes
from pathlib import Path
import re
import sqlite3
import struct
import sys
import threading
import time

ROOT=Path(__file__).resolve().parent
OUTPUT=ROOT.parent/'题库采集'/'output'
LEVELS={'all_correct','method_correct','partial','cannot'}
# 选项结构校验只有一份实现，放在采集侧；应用侧只做准入判断。
COLLECTOR=ROOT.parent/'题库采集'
if COLLECTOR.is_dir() and str(COLLECTOR) not in sys.path:
    sys.path.insert(0,str(COLLECTOR))
from option_structure import validate_option_structure, STRUCTURE_FLAGS, LABELS
from usability import unusable_reasons

INDEX_KEY='manifest-v3-local-imports'


class Library:
    def __init__(self, output=OUTPUT, index=None, progress=None, *, demo_pending=False):
        self.output=Path(output).resolve()
        self.index=Path(index or ROOT/'collected_catalog.sqlite3')
        self.progress=Path(progress or ROOT/'bank_practice.sqlite3')
        self.demo_pending=demo_pending
        self.lock=threading.Lock()
        self.sync()
        with closing(sqlite3.connect(self.progress)) as c, c:
            c.execute('''CREATE TABLE IF NOT EXISTS progress(
                learner TEXT NOT NULL, question_id TEXT NOT NULL, content_hash TEXT NOT NULL,
                first_answer TEXT, answer TEXT, correct INTEGER, revealed INTEGER NOT NULL DEFAULT 0,
                rating TEXT, updated REAL NOT NULL, PRIMARY KEY(learner,question_id))''')

    def connect(self):
        c=sqlite3.connect(self.index.as_uri()+'?mode=ro',uri=True,timeout=20)
        c.row_factory=sqlite3.Row
        return c

    def sync(self):
        manifest=self.output/'questions.jsonl'
        manifests=[manifest,self.output/'local_questions.jsonl']
        stamp=str([(p.name,p.stat().st_mtime_ns,p.stat().st_size) if p.is_file() else (p.name,'missing') for p in manifests])
        if self.index.is_file():
            with closing(sqlite3.connect(self.index)) as c:
                try:
                    if c.execute("SELECT value FROM metadata WHERE key=?",(INDEX_KEY,)).fetchone()==(stamp,):return
                except sqlite3.Error:pass
        tmp=self.index.with_suffix('.building')
        with closing(sqlite3.connect(tmp)) as c, c:
            c.executescript('''DROP TABLE IF EXISTS questions; DROP TABLE IF EXISTS metadata;
                CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
                CREATE TABLE questions(id TEXT PRIMARY KEY,stage TEXT,grade INTEGER,type TEXT,
                  sources TEXT,search TEXT,pool TEXT,status TEXT,eligible INTEGER,payload TEXT);
                CREATE INDEX question_filters ON questions(eligible,stage,grade,type);
            ''')
            for manifest in manifests:
                if manifest.is_file():
                    with manifest.open(encoding='utf-8') as source:
                      for line in source:
                        if not line.strip():continue
                        q=json.loads(line)
                        # 不能正常作答的题不进索引：清单已剔除，这里再兜一层，防止旧清单回流。
                        if unusable_reasons(q):continue
                        eligible=q['pool']=='practice' and not q['quality_flags'] and bool(q['answer'].strip()) and self.assets_ok(q) and q['review_status'] in ('pending','approved') and self.structure_allowed(q)
                        sources='|'.join(sorted({s['source'] for s in q['sources']}))
                        search=' '.join([q['id'],q['stem'],q.get('search_text',''),q.get('source_level',''),*q.get('knowledge',[])])
                        c.execute('INSERT INTO questions VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (q['id'],q['stage'],q['grade'],q['question_type'],sources,search,q['pool'],q['review_status'],int(eligible),json.dumps(q,ensure_ascii=False)))
            c.execute('INSERT INTO metadata VALUES(?,?)',(INDEX_KEY,stamp))
        tmp.replace(self.index)

    def assets_ok(self,q):
        return all(m.get('path') and re.fullmatch(r'assets/[a-f0-9]{64}\.(?:png|jpe?g|webp|gif)',m['path']) and (self.output/m['path']).is_file() for m in q.get('media',[]))

    def structure_allowed(self,q):
        """独立判断选项结构，不信任一个状态字符串。"""
        check=q.get('structure_check') or {}
        if check.get('version')!=1 or check.get('status')!='verified':return False
        if set(q.get('quality_flags') or [])&set(STRUCTURE_FLAGS):return False
        options=[o for o in (q.get('options') or []) if isinstance(o,dict)]
        kind=q.get('question_type') or ''
        if kind in ('choice','multiple_choice','judgment'):
            if len(options)<2:return False
            if any(str(o.get('id') or '') not in LABELS or not str(o.get('text') or '').strip() for o in options):return False
        return not validate_option_structure(q.get('stem') or '',options,q.get('answer') or '',
                                             profile='stored',question_type=kind)

    def allowed(self,q):
        return (q['pool']=='practice' and not q['quality_flags'] and bool(q['answer'].strip())
                and q['review_status'] in (('approved','pending') if self.demo_pending else ('approved',))
                and self.assets_ok(q) and self.structure_allowed(q))

    def mapping(self):
        path=self.output/'question_id_map.json'
        try:stamp=path.stat().st_mtime_ns
        except OSError:return {}
        cached=getattr(self,'_map_cache',None)
        if cached and cached[0]==stamp:return cached[1]
        try:data=json.loads(path.read_text('utf-8'))
        except (OSError,ValueError):return {}
        mapping={m['old_id']:m for m in data.get('mappings',[])
                 if m.get('one_to_one') is True and isinstance(m.get('new_ids'),list) and len(m['new_ids'])==1}
        self._map_cache=(stamp,mapping)
        return mapping

    def known(self,qid):
        with closing(self.connect()) as c:
            return c.execute('SELECT 1 FROM questions WHERE id=?',(qid,)).fetchone() is not None

    def resolve_id(self,qid):
        """旧题号只在无歧义一对一映射时解析；当前真实题号优先，且有环保护。"""
        original=str(qid or '')
        if not original:return original
        if self.known(original):return original
        mapping=self.mapping()
        seen={original};current=original
        for _ in range(3):
            entry=mapping.get(current)
            if not entry:break
            target=str(entry['new_ids'][0])
            if not target or target in seen:break
            seen.add(target)
            if self.known(target):return target
            current=target
        return original


    def stats(self):
        with closing(self.connect()) as c:
            total=c.execute('SELECT count(*) FROM questions').fetchone()[0]
            practice=c.execute('SELECT count(*) FROM questions WHERE eligible=1'+('' if self.demo_pending else " AND status='approved'")).fetchone()[0]
            holdout=c.execute("SELECT count(*) FROM questions WHERE pool='holdout'").fetchone()[0]
            sources=[r[0] for r in c.execute('SELECT DISTINCT sources FROM questions')]
        return dict(total=total,practice=practice,holdout=holdout,sources=sorted(set('|'.join(sources).split('|'))- {''}),demo_pending=self.demo_pending)

    def search(self,params):
        where=[];args=[]
        if params.get('scope')!='all':
            where.append('eligible=1')
            if not self.demo_pending:where.append("status='approved'")
        for field,column in [('stage','stage'),('grade','grade'),('type','type')]:
            if params.get(field):where.append(column+'=?');args.append(params[field])
        for field,column in [('source','sources'),('q','search')]:
            if params.get(field):
                value=str(params[field])[:150].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
                where.append(column+" LIKE ? ESCAPE '\\'");args.append('%'+value+'%')
        clause=' WHERE '+' AND '.join(where) if where else ''
        try:page=max(1,min(100000,int(params.get('page',1))))
        except (ValueError,TypeError):raise ValueError('页码无效')
        with closing(self.connect()) as c:
            total=c.execute('SELECT count(*) FROM questions'+clause,args).fetchone()[0]
            rows=c.execute('SELECT payload FROM questions'+clause+' ORDER BY id LIMIT 12 OFFSET ?',args+[(page-1)*12]).fetchall()
        return dict(total=total,page=page,page_size=12,items=[self.public(json.loads(r[0]),brief=True) for r in rows])

    def raw(self,qid):
        qid=self.resolve_id(qid)
        with closing(self.connect()) as c:row=c.execute('SELECT payload FROM questions WHERE id=?',(qid,)).fetchone()
        if not row:raise ValueError('没有找到这道题目')
        return json.loads(row[0])

    def content_notice(self,q):
        """Sanitized audit notices bind an exact practice version, never approval or ID aliases."""
        if q.get('pool')!='practice':return None
        path=self.output/'content_notices.json'
        try:
            stat=path.stat();stamp=(stat.st_mtime_ns,stat.st_size)
            cached=getattr(self,'_notice_cache',None)
            if not cached or cached[0]!=stamp:
                data=json.loads(path.read_text('utf-8'))
                if not isinstance(data,dict) or data.get('schema_version')!=1 or not isinstance(data.get('notices'),list):return None
                notices={}
                for item in data['notices']:
                    if not isinstance(item,dict):continue
                    qid,version,reason=(item.get(key) for key in ('id','content_hash','reason'))
                    if not all(isinstance(value,str) and value.strip() for value in (qid,version,reason)):continue
                    if len(reason)>300 or any(ord(c)<32 for c in reason):continue
                    key=(qid,version)
                    # Conflicting duplicate notices cannot arbitrarily win by file order.
                    notices[key]=reason.strip() if key not in notices else None
                cached=(stamp,notices);self._notice_cache=cached
            reason=cached[1].get((q.get('id'),q.get('content_hash')))
        except (OSError,ValueError):return None
        if reason:
            return dict(status='needs_confirmation',label='内容待确认',reason=reason,
                        answer_note='答案未核实，请勿据此判断对错。')

    def public(self,q,brief=False):
        fields=['id','content_hash','stage','grade','question_type','stem','search_text','options','media','quality_flags','pool','sources','review_status','knowledge']
        out={k:q.get(k) for k in fields}
        # Reserve the scanned page fragment's aspect ratio before lazy image load.
        out['media']=[dict(m) for m in q.get('media',[])]
        for media in out['media']:
            if media.get('source_pdf_sha256') and media.get('role') in ('question','solution') and re.fullmatch(r'assets/[a-f0-9]{64}\.png',media.get('path') or ''):
                try:
                    with (self.output/media['path']).open('rb') as stream:header=stream.read(24)
                    if header[:8]==b'\x89PNG\r\n\x1a\n' and header[12:16]==b'IHDR':
                        media['width'],media['height']=struct.unpack('>II',header[16:24])
                except OSError:pass
        if q.get('revision_of'):out['revision_of']=q['revision_of']
        out['can_practice']=self.allowed(q)
        out['needs_option_review']=not self.structure_allowed(q)
        notice=self.content_notice(q)
        if notice:out['content_notice']=notice
        if brief:out.pop('options',None)
        return out

    def question(self,qid,learner):
        q=self.raw(qid);out=self.public(q)
        with closing(sqlite3.connect(self.progress)) as c:
            c.row_factory=sqlite3.Row
            row=c.execute('SELECT first_answer,answer,correct,revealed,rating,updated FROM progress WHERE learner=? AND question_id=? AND content_hash=?',(learner,q['id'],q['content_hash'])).fetchone()
        out['progress']=dict(row) if row else None
        if row and row['revealed'] and self.allowed(q):out.update(answer=q['answer'],explanation=q['explanation'])
        return out

    def core_mapping(self,source_ref,catalog,blocked=()):
        """Exact current source version + unique provenance-bound approved core; never fuzzy."""
        if not isinstance(source_ref,dict) or set(source_ref)!={'namespace','question_id','content_hash'} or source_ref['namespace']!='collected':return None
        try:source=self.raw(source_ref['question_id'])
        except (ValueError,TypeError):return None
        if source['id']!=source_ref['question_id'] or source['content_hash']!=source_ref['content_hash'] or source['pool']!='practice':return None
        matches=[]
        for qid,refs in catalog.manifest['source_mapping'].items():
            if any(r.get('qid')==source_ref['question_id'] and r.get('content_hash')==source_ref['content_hash'] for r in refs):matches.append(qid)
        if len(matches)!=1:return None
        # All references, including pending/evaluation entries, count toward ambiguity.
        qid=matches[0];valid=catalog.candidates(catalog.catalog['scope_id'],list(catalog.skills))
        q=next((q for q in valid if q['ref']['question_id']==qid),None)
        if not q or q['review']['status']!='approved' or q['ref'] in blocked:return None
        provenance=hashlib.sha256(json.dumps(q['source_refs'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if q['review'].get('source_hash')!=provenance:return None
        return q['ref']

    def source_exposed(self,learner,source_ref):
        """Read only an exposure fact, never import an old answer or grade."""
        with closing(sqlite3.connect(self.progress.as_uri()+'?mode=ro',uri=True)) as c:
            return c.execute('''SELECT 1 FROM progress WHERE learner=? AND question_id=? AND content_hash=?
                AND (first_answer IS NOT NULL OR answer IS NOT NULL OR revealed=1 OR rating IS NOT NULL)''',
                (learner,source_ref['question_id'],source_ref['content_hash'])).fetchone() is not None

    def respond(self,learner,data):
        q=self.raw(data.get('id',''))
        if q.get('revision_of') and data.get('id')!=q['id']:
            raise ValueError('本题内容已修订，请重新打开后作答；旧版记录保留。')
        if not self.allowed(q):raise ValueError('这道题仅供校对，不能用于练习')
        action=data.get('action')
        if action not in ('check','reveal','rate','draft'):raise ValueError('练习操作无效')
        answer=data.get('answer')
        if answer is not None and (not isinstance(answer,str) or len(answer)>30):raise ValueError('所选答案无效')
        correct=None
        if action in ('check','draft'):
            options={o['id'] for o in q['options']}
            if not options or answer is None or (action=='check' and not answer) or any(a not in options for a in answer) or len(set(answer))!=len(answer):raise ValueError('请选择有效选项')
            if q['question_type']!='multiple_choice' and len(answer)!=1:raise ValueError('本题只能选择一个选项')
            correct=set(answer)==set(q['answer'].strip())
        rating=data.get('rating')
        if action=='rate' and rating not in LEVELS:raise ValueError('自评选项无效')
        with self.lock, closing(sqlite3.connect(self.progress,timeout=15)) as c, c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM progress WHERE learner=? AND question_id=? AND content_hash<>?',(learner,q['id'],q['content_hash']))
            c.execute('INSERT OR IGNORE INTO progress(learner,question_id,content_hash,updated) VALUES(?,?,?,?)',(learner,q['id'],q['content_hash'],time.time()))
            if action=='check':
                c.execute('UPDATE progress SET first_answer=COALESCE(first_answer,?),answer=?,correct=?,updated=? WHERE learner=? AND question_id=?',(answer,answer,int(correct),time.time(),learner,q['id']))
            elif action=='draft':
                c.execute('UPDATE progress SET answer=?,correct=NULL,updated=? WHERE learner=? AND question_id=?',(answer,time.time(),learner,q['id']))
            elif action=='reveal':
                c.execute('UPDATE progress SET revealed=1,updated=? WHERE learner=? AND question_id=?',(time.time(),learner,q['id']))
            else:
                if not c.execute('SELECT revealed FROM progress WHERE learner=? AND question_id=?',(learner,q['id'])).fetchone()[0]:raise ValueError('请先显示答案，再进行自评')
                c.execute('UPDATE progress SET rating=?,updated=? WHERE learner=? AND question_id=?',(rating,time.time(),learner,q['id']))
        if action in ('check','reveal'):
            result=dict(correct=correct) if action=='check' else dict(answer=q['answer'],explanation=q['explanation'])
            notice=self.content_notice(q)
            if notice:result['content_notice']=notice
            return result
        return dict(saved=True,rating=rating)

    def resource(self,path):
        """Only generated public pages, reviewed images and original paper files are exposed."""
        if path in ('papers/index.html','wanwei/index.html','papers/page.js','wanwei/page.js','papers/page.css','wanwei/page.css'):
            section=path.split('/')[0];file=self.output/section/'index.html'
            if not file.is_file():return None
            text=file.read_text('utf-8')
            scripts=re.findall(r'<script>(.*?)</script>',text,flags=re.S)
            styles=re.findall(r'<style>(.*?)</style>',text,flags=re.S)
            if path.endswith('.js'):return '\n'.join(scripts).encode(),'text/javascript; charset=utf-8'
            if path.endswith('.css'):return '\n'.join(styles).encode(),'text/css; charset=utf-8'
            text=re.sub(r'<script>.*?</script>',f'<script defer src="/resources/{section}/page.js"></script>',text,flags=re.S)
            text=re.sub(r'<style>.*?</style>',f'<link rel="stylesheet" href="/resources/{section}/page.css">',text,flags=re.S)
            text=text.replace('../preview/index.html','/bank').replace('查看结构化题目校对页','返回题库练习').replace('结构化题目校对','题库练习').replace('返回题目校对','返回题库练习')
            text=text.replace('<main>','<main><p><a href="/bank">← 返回循知题库</a></p>',1)
            return text.encode(),'text/html; charset=utf-8'
        if re.fullmatch(r'(?:assets|wanwei/assets)/[a-f0-9]{64}\.(?:png|jpe?g|webp|gif)',path) or re.fullmatch(r'papers/files/[a-f0-9]{64}\.(?:pdf|docx|doc)',path) or re.fullmatch(r'wanwei/markdown/WW-[a-f0-9]{16}\.md',path) or re.fullmatch(r'preview/vendor/katex/(?:katex\.min\.(?:js|css)|contrib/auto-render\.min\.js|fonts/[\w.-]+\.(?:woff2?|ttf)|LICENSE)',path):
            file=(self.output/path).resolve()
            if file.is_relative_to(self.output) and file.is_file():return file.read_bytes(),mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
        return None
