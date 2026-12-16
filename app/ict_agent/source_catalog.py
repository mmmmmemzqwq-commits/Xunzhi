"""Read-only source discovery. Index approval is not an ICT paper release.

No Library construction, index synchronization, source review mutation, remote
downloads, or hidden curriculum/identity mapping happens here.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from .models import identifier, digest
from .store import _hash,_json as canonical_json


class SourceError(ValueError):pass


def _unique_pairs(pairs):
    out={}
    for k,v in pairs:
        if k in out:raise SourceError('duplicate_source_key')
        out[k]=v
    return out


class SourceCatalog:
    def __init__(self,app_root):
        self.root=Path(app_root).absolute()

    def _path(self,path):
        path=Path(path).absolute()
        if not path.is_relative_to(self.root):raise SourceError('source_outside_root')
        for p in (path,*path.parents):
            if p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()):
                raise SourceError('linked_source_forbidden')
        return path

    def _json(self,path):
        try:
            path=self._path(path)
            if path.stat().st_size>4*1024*1024:raise SourceError('source_too_large')
            raw=path.read_bytes()
            obj=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique_pairs,
                           parse_constant=lambda _:(_ for _ in ()).throw(SourceError('nonfinite_source')))
            canonical_json(obj)  # Also rejects deep values, escaped surrogates and 1e999.
            return obj,hashlib.sha256(raw).hexdigest()
        except (OSError,UnicodeError,ValueError,RecursionError) as e:
            if isinstance(e,SourceError):raise
            raise SourceError('source_unavailable_or_invalid') from None

    def catalog(self):
        data,sha=self._json(self.root/'core/catalog.json')
        try:
            if (type(data['schema_version']) is not int or data['schema_version']!=1
                    or type(data['grade']) is not int or data['grade']!=7 or data['scope_id']!='g7-equations-demo-v1'
                    or data['curriculum_id'] is not None or not isinstance(data['skills'],list) or not data['skills']):
                raise SourceError('unsupported_catalog_scope')
            ids=set()
            for s in data['skills']:
                identifier(s['id'])
                if s['id'] in ids or not isinstance(s['title'],str) or not s['title'].strip():raise SourceError('invalid_catalog_skill')
                ids.add(s['id'])
            for s in data['skills']:
                p=s['prerequisites']
                if (not isinstance(p,list) or not all(isinstance(x,str) for x in p) or len(p)!=len(set(p))
                        or not set(p)<=ids):raise SourceError('unknown_catalog_prerequisite')
            graph={s['id']:s['prerequisites'] for s in data['skills']};active=set();done=set()
            def visit(node):
                if node in active:raise SourceError('catalog_prerequisite_cycle')
                if node in done:return
                active.add(node)
                for parent in graph[node]:visit(parent)
                active.remove(node);done.add(node)
            for node in graph:visit(node)
        except (KeyError,TypeError,ValueError,RecursionError) as e:
            if isinstance(e,SourceError):raise
            raise SourceError('invalid_catalog') from None
        return {'catalog':data,'catalog_sha256':sha}

    def _drafts(self):
        cat=self.catalog(); catalog=cat['catalog']; rows=[];seen=set()
        folder=self._path(self.root/'core/drafts')
        files=sorted(folder.glob('*/draft.json'))
        if len(files)>1000:raise SourceError('too_many_source_releases')
        for file in files:
            data,file_sha=self._json(file)
            if not isinstance(data,dict) or data.get('schema_version')!=1 or data.get('catalog')!=catalog:
                raise SourceError('draft_catalog_mismatch')
            if not isinstance(data.get('questions'),list):raise SourceError('invalid_source_questions')
            for q in data['questions']:
                if not isinstance(q,dict):raise SourceError('invalid_source_question')
                if (q.get('pool')!='practice' or q.get('evaluation_only') is not False
                        or type(q.get('grade')) is not int or q['grade']!=catalog['grade']):continue
                try:qid=identifier(q['draft_id'])
                except (KeyError,ValueError):raise SourceError('invalid_source_id') from None
                if qid in seen:raise SourceError('ambiguous_source_id')
                seen.add(qid)
                issues=['teacher_review_required','reviewed_rubric_required']
                if q.get('media'):issues.append('media_requires_verified_adapter')
                known={s['id'] for s in catalog['skills']}
                skills=q.get('skills',[])
                if not isinstance(skills,list) or not all(isinstance(x,str) for x in skills):raise SourceError('invalid_source_skill_mapping')
                if not skills or len(skills)!=len(set(skills)) or not set(skills)<=known:issues.append('knowledge_mapping_requires_correction')
                source_hash=_hash({'catalog_sha256':cat['catalog_sha256'],'draft_file_sha256':file_sha,'question':q})
                rows.append({'draft_id':qid,'source_hash':source_hash,'draft_file_sha256':file_sha,
                             'catalog_sha256':cat['catalog_sha256'],'source_path':str(file.relative_to(self.root)),
                             'question':deepcopy(q),'catalog':deepcopy(catalog),'issues':issues,
                             'review_status':'pending','usable_for_paper':False})
        return rows

    def drafts(self):return self._drafts()

    def reviewed_questions(self):
        """Repository-reviewed local release, bound to exact source versions."""
        pack,release_sha=self._json(self.root/'core/reviewed_questions.json')
        sources={r['draft_id']:r for r in self._drafts()}
        if (not isinstance(pack,dict) or set(pack)!={'schema_version','scope_id','questions'}
                or pack['schema_version']!=1 or pack['scope_id']!='g7-equations-demo-v1'
                or not isinstance(pack['questions'],list)):
            raise SourceError('invalid_reviewed_release')
        result=[];seen=set()
        for item in pack['questions']:
            if not isinstance(item,dict) or set(item)!={'draft_id','source_hash','content','reason'}:
                raise SourceError('invalid_reviewed_release_item')
            qid=item['draft_id']
            if not isinstance(qid,str) or qid not in sources or qid in seen:
                raise SourceError('invalid_reviewed_release_item')
            row=sources[qid]
            if row['source_hash']!=item['source_hash']:raise SourceError('reviewed_source_version_changed')
            if not isinstance(item['reason'],str) or not 5<=len(item['reason'].strip())<=2000:
                raise SourceError('missing_reviewed_source_reason')
            seen.add(qid)
            result.append(dict(snapshot=row,content=deepcopy(item['content']),reason=item['reason'],release_sha256=release_sha))
        return result

    def get_draft(self,draft_id,*,expected_hash):
        try:identifier(draft_id);digest(expected_hash)
        except ValueError:raise SourceError('invalid_source_reference') from None
        row=next((r for r in self._drafts() if r['draft_id']==draft_id),None)
        if row is None:raise SourceError('source_not_found')
        if row['source_hash']!=expected_hash:raise SourceError('source_version_changed')
        return row

    def overview(self):
        cat=self.catalog()['catalog'];rows=self.drafts()
        out={k:cat[k] for k in ('scope_id','grade','curriculum_id')}
        out.update(draft_count=len(rows),collected_status='unavailable',collected_approved_in_scope=0,
                   collected_approved_other_grades=0,approval_is_publish_authorization=False)
        try:
            path=self._path(self.root/'collected_catalog.sqlite3')
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
                c.execute('PRAGMA query_only=ON')
                counts=c.execute("SELECT grade,count(*) FROM questions WHERE pool='practice' AND status='approved' AND eligible=1 GROUP BY grade").fetchall()
                out['collected_approved_in_scope']=sum(n for g,n in counts if g==cat['grade'])
                out['collected_approved_other_grades']=sum(n for g,n in counts if g is not None and g!=cat['grade'])
                out['collected_status']='readonly_index'
        except (OSError,sqlite3.Error):pass
        return out
