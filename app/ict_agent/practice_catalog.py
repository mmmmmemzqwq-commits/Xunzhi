"""Read-only existing collected catalog, never anonymous progress or index sync."""
from contextlib import closing
import hashlib
from pathlib import Path
import re
import sqlite3

from library import Library
from .identity import AccessError
from .models import QuestionRef,identifier


def local_path(path):
    path=Path(path).absolute()
    for p in (path,*path.parents):
        if p.is_symlink() or p.is_junction():raise AccessError('linked_practice_source_forbidden',503)
    return path


class ReadOnlyPracticeCatalog(Library):
    def __init__(self,*,output,index):
        # Library.__init__ synchronizes its index and initializes old progress.
        # Neither is permitted in this adapter.
        self.output=local_path(output);self.index=local_path(index);self.demo_pending=False
        if not self.output.is_dir() or not self.index.is_file():raise AccessError('practice_catalog_unavailable',503)
        try:
            with closing(self.connect()) as c:
                c.execute('SELECT id,payload,status,pool,eligible FROM questions LIMIT 1').fetchall()
        except sqlite3.Error:raise AccessError('practice_catalog_unavailable',503) from None

    def connect(self):
        try:
            c=sqlite3.connect(local_path(self.index).as_uri()+'?mode=ro',uri=True,timeout=15)
            c.row_factory=sqlite3.Row;c.execute('PRAGMA query_only=ON');return c
        except sqlite3.Error:raise AccessError('practice_catalog_unavailable',503) from None

    @staticmethod
    def sync(*args,**kwargs):raise AccessError('practice_catalog_is_read_only',403)
    @staticmethod
    def _no_progress(*args,**kwargs):raise AccessError('authenticated_practice_ledger_required',403)
    respond=question=source_exposed=_no_progress
    @staticmethod
    def resource(*args,**kwargs):return None

    def asset(self,path):
        match=re.fullmatch(r'assets/([a-f0-9]{64})\.(png|jpe?g|webp|gif)',path or '')
        if not match:raise AccessError('practice_media_not_found',404)
        try:
            p=local_path(self.output/path)
            if not p.is_relative_to(self.output) or not 0<p.stat().st_size<=8*1024*1024:
                raise AccessError('practice_media_unavailable',409)
            raw=p.read_bytes()
        except OSError:raise AccessError('practice_media_unavailable',409) from None
        if hashlib.sha256(raw).hexdigest()!=match[1]:raise AccessError('practice_media_changed',409)
        ext=match[2];mime={'png':'image/png','jpg':'image/jpeg','jpeg':'image/jpeg','webp':'image/webp','gif':'image/gif'}[ext]
        return raw,mime

    def assets_ok(self,q):
        try:
            for m in q.get('media',[]):self.asset(m.get('path'))
            return True
        except (AccessError,TypeError):return False

    def allowed(self,q):
        try:
            if (not isinstance(q.get('answer'),str) or not isinstance(q.get('options'),list)
                    or not all(isinstance(o,dict) for o in q['options'])
                    or not isinstance(q.get('media'),list) or not all(isinstance(m,dict) for m in q['media'])
                    or not isinstance(q.get('quality_flags'),list)):
                return False
            return super().allowed(q)
        except (KeyError,TypeError,ValueError,AttributeError):return False

    def raw(self,qid):
        try:identifier(qid)
        except ValueError:raise AccessError('invalid_practice_question') from None
        try:
            resolved=self.resolve_id(qid)
            with closing(self.connect()) as c:
                row=c.execute('SELECT id,payload,status,pool,eligible FROM questions WHERE id=?',(resolved,)).fetchone()
            if row is None:raise AccessError('practice_question_not_found',404)
            import json
            q=json.loads(row['payload']);QuestionRef('collected',q['id'],q['content_hash'])
            if q['id']!=row['id'] or q['review_status']!=row['status'] or q['pool']!=row['pool']:
                raise AccessError('practice_source_identity_changed',409)
            return q
        except (sqlite3.Error,ValueError,TypeError,KeyError):raise AccessError('practice_source_invalid',409) from None

    def public(self,q,brief=False):
        result=super().public(q,brief=brief)
        result['media']=[m for m in result['media'] if m.get('role')=='question']
        result['mapping_state']='unconfirmed'
        return result

    def search(self,params):
        if not isinstance(params,dict) or params.get('scope') not in (None,'','practice'):
            raise AccessError('practice_only_scope_required')
        allowed={'scope','stage','grade','type','source','q','page'}
        if not set(params)<=allowed or any(not isinstance(v,str) or len(v)>200 for v in params.values()):
            raise AccessError('invalid_practice_search')
        # An old/stale eligible bit alone must not expose holdout/pending rows.
        where=["pool='practice'","status='approved'",'eligible=1'];args=[]
        for key in ('stage','grade','type'):
            if params.get(key):where.append(key+'=?');args.append(params[key])
        for key,column in (('source','sources'),('q','search')):
            if params.get(key):
                value=params[key][:150].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
                where.append(column+" LIKE ? ESCAPE '\\'");args.append('%'+value+'%')
        try:page=max(1,min(100000,int(params.get('page',1))))
        except (ValueError,TypeError):raise AccessError('invalid_practice_search') from None
        clause=' WHERE '+' AND '.join(where)
        with closing(self.connect()) as c:
            total=c.execute('SELECT count(*) FROM questions'+clause,args).fetchone()[0]
            rows=c.execute('SELECT id FROM questions'+clause+' ORDER BY id LIMIT 12 OFFSET ?',args+[(page-1)*12]).fetchall()
        return dict(total=total,page=page,page_size=12,items=[self.public(self.raw(r['id']),brief=True) for r in rows])

    def stats(self):
        with closing(self.connect()) as c:
            total=c.execute("SELECT count(*) FROM questions WHERE pool='practice' AND status='approved' AND eligible=1").fetchone()[0]
        return dict(total=total,practice=total,demo_pending=False,source_mode='readonly_approved_practice')
