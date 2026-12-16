"""Opt-in one-shot synthetic teacher lab. No domain store or publication API."""
from pathlib import Path
import threading
from .identity import AccessError

PAGE='/api/ict/teacher/ai-draft-preview/'
RUN=PAGE+'run'
FILES={'':('index.html','text/html; charset=utf-8'),
       'mark.svg':('mark.svg','image/svg+xml'),
       'preview.js':('preview.js','application/javascript; charset=utf-8'),
       'preview.css':('preview.css','text/css; charset=utf-8')}
ROOT=Path(__file__).resolve().parents[2]/'AgentArts连通测试/teacher_preview'


class TeacherAIPreview:
    def __init__(self, teacher_id, runner, *, mode):
        if mode not in ('replay','live'):raise ValueError('invalid_teacher_preview_mode')
        self._teacher_id=teacher_id
        self._runner=runner
        self.mode=mode
        self._lock=threading.Lock()
        self._used=False

    def authorize(self, identity, token):
        actor=identity.authenticate(token)
        if actor.role!='teacher' or actor.id!=self._teacher_id:
            raise AccessError('permission_denied',403)

    def asset(self, name):
        if name not in FILES:raise AccessError('not_found',404)
        file,mime=FILES[name]
        try:
            path=(ROOT/file).resolve(strict=True)
            if path.parent!=ROOT.resolve():raise OSError
            raw=path.read_bytes()
        except OSError:raise AccessError('not_found',404) from None
        if name=='':
            marker=b'<html lang="zh-CN">'
            if raw.count(marker)!=1:raise AccessError('teacher_preview_asset_invalid',503)
            raw=raw.replace(marker,b'<html lang="zh-CN" data-lab-mode="'+self.mode.encode('ascii')+b'">')
        return raw,mime

    def run(self):
        # Consume in memory before any external call. No retries or queued duplicates.
        with self._lock:
            if self._used:raise AccessError('teacher_preview_run_used',409)
            self._used=True
        try:
            sample=self._runner()
            if (not isinstance(sample,dict) or sample.get('mode')!='synthetic'
                or sample.get('published') is not False or sample.get('teacherApproved') is not False
                or sample['draft']['digest']!=sample['review']['digest']
                or sample['draft']['version']!=sample['review']['version']
                or [c['outcome'] for c in sample['review']['checks']]!=['pass']*6):
                raise ValueError('bad_preview_result')
        except Exception:
            raise AccessError('teacher_preview_chain_stopped',502) from None
        return dict(mode=self.mode,sample=sample)

