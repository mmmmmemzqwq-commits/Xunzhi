"""Private, item-bound homework files. Only submitted media can leave the owner scope."""
import base64
import binascii
import hashlib
import io
import re
import struct
import unicodedata
from urllib.parse import quote
import uuid
import zipfile
import zlib

from .identity import AccessError, audit
from .learning_evidence import learner_binding
from .models import ArtifactRef, QuestionRef
from .scan_files import ScanFiles
from .scan_images import image_header
from .store import _embedded_refs

MAX_FILE = 8 * 1024 * 1024
MAX_B64 = 4 * ((MAX_FILE + 2) // 3)
UPLOAD_BODY_LIMIT = MAX_B64 + 8192
PER_QUESTION = 5
PER_TASK = 20
TASK_BYTES = 40 * 1024 * 1024
LIFETIME_UPLOADS = 160
UPLOAD_ROUTE = re.compile(r'/tasks/([a-f0-9]{32})/answers/([1-9][0-9]{0,3})/attachments')
LIST_ROUTE = re.compile(r'/tasks/([a-f0-9]{32})/attachments')
FILE_ROUTE = re.compile(r'/tasks/([a-f0-9]{32})/attachments/([a-f0-9]{32})/(remove|download)')
WRITTEN_TYPES = {'written', 'number', 'linear_expression'}
DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp',
        '.pdf': 'application/pdf', '.doc': 'application/msword', '.docx': DOCX}
TYPE = 'task_answer_attachment_v1'
LIMITS = dict(file_size=MAX_FILE, per_question=PER_QUESTION, per_task=PER_TASK, task_size=TASK_BYTES)


def _attachment_id(value):
    return isinstance(value, str) and re.fullmatch(r'[a-f0-9]{32}', value) is not None


def attachment_ids(value):
    if (not isinstance(value, list) or len(value) > PER_TASK or not all(_attachment_id(v) for v in value)
            or len(value) != len(set(value))):
        raise AccessError('invalid_expected_attachment_ids')
    return sorted(value)


def _docx(raw):
    # Budget the central directory before ZipFile allocates its entries. No
    # extraction, external relationships, or document execution on the server.
    end = raw.rfind(b'PK\x05\x06', max(0, len(raw) - 65557))
    if not raw.startswith(b'PK\x03\x04') or end < 0 or end + 22 > len(raw):
        return False
    entries = int.from_bytes(raw[end+10:end+12], 'little')
    directory_size = int.from_bytes(raw[end+12:end+16], 'little')
    if not 3 <= entries <= 1024 or directory_size > 1024 * 1024:
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as doc:
            files = doc.infolist()
            if (len(files) != entries or sum(f.file_size for f in files) > 64 * 1024 * 1024
                    or any(f.flag_bits & 1 for f in files)):
                return False
            keys = {f.filename.lower() for f in files}
            if (len(keys) != entries or not {'[content_types].xml', '_rels/.rels', 'word/document.xml'} <= keys
                    or any('\\' in n or n.startswith('/') or '..' in n.split('/') or 'vbaproject' in n
                           or n.startswith(('word/embeddings/', 'word/activex/')) for n in keys)):
                return False
            if doc.getinfo('[Content_Types].xml').file_size > 256 * 1024:
                return False
            tags = doc.read('[Content_Types].xml').lower()
            return (b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml' in tags
                    and b'macroenabled' not in tags)
    except (KeyError, ValueError, OSError, RuntimeError, zipfile.BadZipFile, zlib.error, struct.error):
        return False


def _webp(raw):
    if (len(raw) < 26 or raw[:4] != b'RIFF' or raw[8:12] != b'WEBP'
            or int.from_bytes(raw[4:8], 'little') != len(raw) - 8):
        return False
    kind = raw[12:16]; length = int.from_bytes(raw[16:20], 'little')
    if 20 + length > len(raw):
        return False
    if kind == b'VP8X' and length == 10 and len(raw) > 38:
        w = 1 + int.from_bytes(raw[24:27], 'little'); h = 1 + int.from_bytes(raw[27:30], 'little')
    elif kind == b'VP8 ' and length >= 10 and raw[23:26] == b'\x9d\x01\x2a':
        w = int.from_bytes(raw[26:28], 'little') & 0x3fff; h = int.from_bytes(raw[28:30], 'little') & 0x3fff
    elif kind == b'VP8L' and length >= 5 and raw[20] == 0x2f:
        dimensions = int.from_bytes(raw[21:25], 'little')
        w = (dimensions & 0x3fff) + 1; h = ((dimensions >> 14) & 0x3fff) + 1
    else:
        return False
    return 0 < min(w,h) and max(w,h) <= 12000 and w*h <= 24000000


def _upload(name, mime, data_b64):
    if not isinstance(name, str):
        raise AccessError('invalid_attachment_name')
    name = unicodedata.normalize('NFC', name).strip()
    if (not 1 <= len(name) <= 120 or name.startswith('.') or name.endswith('.')
            or any(c in '/\\<>:"|?*' or unicodedata.category(c) in ('Cc','Cf','Cs') for c in name)
            or re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])', name.split('.',1)[0].rstrip())):
        raise AccessError('invalid_attachment_name')
    ext = '.' + name.rsplit('.',1)[-1].lower() if '.' in name else ''
    canonical = MIME.get(ext)
    if canonical is None or not isinstance(mime, str) or mime.strip().lower() not in (canonical, '', 'application/octet-stream'):
        raise AccessError('unsupported_attachment_type',415)
    if not isinstance(data_b64, str) or not data_b64:
        raise AccessError('invalid_attachment_content')
    if len(data_b64) > MAX_B64:
        raise AccessError('attachment_too_large',413)
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (ValueError, binascii.Error):
        raise AccessError('invalid_attachment_content') from None
    if len(raw) > MAX_FILE:
        raise AccessError('attachment_too_large',413)
    if canonical in ('image/png', 'image/jpeg'):
        try:
            image_header(raw, canonical)
            valid = True
        except (ValueError, IndexError):
            valid = False
    elif canonical == 'image/webp':
        valid = _webp(raw)
    elif canonical == DOCX:
        valid = _docx(raw)
    elif canonical == 'application/pdf':
        valid = re.match(rb'%PDF-(?:1\.[0-7]|2\.0)[\r\n]', raw) is not None and raw.rstrip().endswith(b'%%EOF')
    else:
        # Word 97–2003 uses a compound file. Its WordDocument stream is a
        # further check beyond the shared OLE signature. Legacy files are
        # download-only, never opened, converted or supplied to a model.
        valid = (len(raw) >= 512 and raw.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1')
                 and raw[28:30] == b'\xfe\xff' and 'WordDocument\0'.encode('utf-16le') in raw)
    if not valid:
        raise AccessError('invalid_attachment_content',415)
    return name, canonical, raw


def _storage_id(task_id, file_id=''):
    return 'answer-file-' + task_id + '-' + file_id


def metadata(payload, *, submitted):
    task_id, file_id = payload['task_ref']['id'], payload['id']
    return dict(id=file_id, number=payload['number'], name=payload['name'], mime=payload['mime'], size=payload['size'],
                download_path=f'/tasks/{task_id}/attachments/{file_id}/download', submitted=submitted)


class AnswerAttachments:
    def __init__(self, tasks):
        self.tasks = tasks
        self.store = tasks.store
        self.files = ScanFiles(self.store.workspace, base=self.store.workspace/'answer-files'/self.store._instance_id)

    def _student(self, c, token, task_id):
        actor = self.tasks.auth.require_in_transaction(c, token, role='student')
        task = self.tasks._task(c, task_id)
        return actor, task, self.tasks._recipient(c, actor, task)

    def _binding(self, c, task, recipient, p):
        task_ref, receipt = self.tasks._current(c, 'task', task['id'])
        classroom = c.execute('SELECT scope_id,owner_id FROM ict_classes WHERE id=?', (task['class_id'],)).fetchone()
        if (p.get('type') != TYPE or p['task_ref'] != task_ref.to_dict() or p['class_id'] != task['class_id']
                or p['teacher_id'] != task['owner_id'] or p['teacher_id'] != classroom['owner_id']
                or p['scope_id'] != classroom['scope_id'] or p['learner_id'] != recipient['student_id']
                or p['membership_version'] != recipient['membership_version']
                or p['paper_ref'] != receipt['paper_ref']):
            raise AccessError('not_found',404)

    def _rows(self, c, task, recipient, *, active=True):
        prefix = _storage_id(task['id'])
        return c.execute("""SELECT o.object_id,r.version,r.digest FROM ict_objects o JOIN ict_revisions r
            ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
            WHERE o.kind='media' AND o.object_id>=? AND o.object_id<?
            AND json_extract(r.payload_json,'$.learner_id')=?
            AND (NOT ? OR json_extract(r.payload_json,'$.state')='active')
            ORDER BY r.rowid""", (prefix, prefix[:-1]+'.', recipient['student_id'], active))

    def drafts(self, c, task, recipient):
        files = []
        for row in self._rows(c, task, recipient):
            ref = ArtifactRef('media', *tuple(row))
            p = self.store._load(c, ref)
            self._binding(c, task, recipient, p)
            files.append((ref, p))
        return files

    def has_drafts(self, c, task, recipient):
        return self._rows(c, task, recipient).fetchone() is not None

    def freeze(self, c, task, recipient, expected_ids):
        drafts = self.drafts(c, task, recipient)
        if expected_ids is not None and expected_ids != sorted(p['id'] for _, p in drafts):
            raise AccessError('answer_attachments_changed',409)
        files_by_number = {}
        for ref, p in drafts:
            self._read(p)
            files_by_number.setdefault(p['number'], []).append(ref.to_dict())
        return files_by_number

    def _latest_submitted(self, c, task, recipient):
        ref = self.tasks._submission(c, task['id'], recipient['student_id'])
        files = []
        if ref:
            for attempt_ref in self.store._load(c, ref)['attempt_refs']:
                attempt = self.store._load(c, ArtifactRef.from_dict(attempt_ref))
                for item in attempt.get('attachment_refs', []):
                    p = self.store._load(c, ArtifactRef.from_dict(item))
                    self._binding(c, task, recipient, p)
                    files.append(p)
        return ref, files

    def list(self, token, task_id):
        with self.store._connection(True) as c:
            _, task, recipient = self._student(c, token, task_id)
            submission, final = self._latest_submitted(c, task, recipient)
            if submission is not None and not self.tasks._can_answer(c, task, recipient):
                return dict(items=[metadata(p,submitted=True) for p in final], limits=LIMITS.copy())
            final_ids = {p['id'] for p in final}
            return dict(items=[metadata(p,submitted=p['id'] in final_ids) for _, p in self.drafts(c, task, recipient)], limits=LIMITS.copy())

    def _write_context(self, c, task, recipient, expected):
        configuration = self.tasks._configuration_for_write(c, task, recipient, expected)
        if not self.tasks._can_answer(c, task, recipient):
            raise AccessError('task_not_accepting_answers',409)
        task_ref, receipt = self.tasks._current(c, 'task', task['id'])
        if receipt.get('photo_only'):
            raise AccessError('photo_only_task',409)
        return task_ref, configuration

    def upload(self, token, task_id, number, *, name, mime, data_b64, command_id, expected_configuration_ref=None):
        name, mime, raw = _upload(name, mime, data_b64)
        sha = hashlib.sha256(raw).hexdigest()
        req = dict(task_id=task_id, number=number, name=name, mime=mime, sha256=sha,
                   expected_configuration_ref=expected_configuration_ref)
        new_file = None
        try:
            with self.store._connection(True) as c:
                actor, task, recipient = self._student(c, token, task_id)
                prior = self.tasks._prior(c, actor, command_id, 'upload_answer_attachment', req)
                if prior:
                    return prior
                task_ref, configuration = self._write_context(c, task, recipient, expected_configuration_ref)
                paper_ref, paper = self.tasks._paper(c, task)
                item = self.tasks._items(paper).get(number)
                if item is None:
                    raise AccessError('item_not_in_task')
                snapshot = ArtifactRef.from_dict(paper['question_snapshots'][QuestionRef.from_dict(item['question_ref']).token])
                if self.store._load(c, snapshot)['question_type'] not in WRITTEN_TYPES:
                    raise AccessError('attachment_requires_written_item',409)
                drafts = self.drafts(c, task, recipient)
                if (len(drafts) >= PER_TASK or sum(p['number'] == number for _, p in drafts) >= PER_QUESTION
                        or sum(p['size'] for _, p in drafts) + len(raw) > TASK_BYTES
                        or len(self._rows(c, task, recipient, active=False).fetchmany(LIFETIME_UPLOADS)) >= LIFETIME_UPLOADS):
                    raise AccessError('attachment_limit',429)
                file_id = uuid.uuid4().hex
                scope = c.execute('SELECT scope_id FROM ict_classes WHERE id=?', (task['class_id'],)).fetchone()[0]
                p = dict(type=TYPE, id=file_id, state='active', task_ref=task_ref.to_dict(), paper_ref=paper_ref.to_dict(),
                         question_snapshot=snapshot.to_dict(), class_id=task['class_id'], teacher_id=task['owner_id'], scope_id=scope,
                         learner_id=actor.id, membership_version=recipient['membership_version'], number=number,
                         name=name, mime=mime, size=len(raw), sha256=sha, uploaded_at=self.tasks._now())
                if configuration:
                    p['configuration_ref'] = configuration.to_dict()
                new_file = (actor.id,task_id,file_id)
                try:
                    self.files.write(*new_file,raw)
                except (OSError, ValueError):
                    raise AccessError('attachment_storage_unavailable',503) from None
                self.store._insert(c,'media',_storage_id(task_id,file_id),p,tuple(_embedded_refs(p)))
                result = metadata(p,submitted=False)
                self.tasks._remember(c,actor,command_id,'upload_answer_attachment',req,result)
                audit(c,actor.id,'answer_attachment_uploaded',self.tasks._now(),class_id=task['class_id'],target_id=file_id)
                return result
        except BaseException:
            if new_file:
                self._discard(new_file)
            raise

    def _file(self, c, task_id, file_id):
        if not _attachment_id(file_id):
            raise AccessError('not_found',404)
        ref, p = self.tasks._current(c,'media',_storage_id(task_id,file_id))
        if p.get('type') != TYPE or p['id'] != file_id:
            raise AccessError('not_found',404)
        return ref, p

    def _frozen(self, c, task_id, file_ref, p):
        # Follow the registered submission -> exact attempt -> exact media edge.
        # A newer draft or a tombstone cannot grant teacher access on its own.
        rows = c.execute("""SELECT s.submission_kind,s.submission_id,s.submission_version,s.submission_digest,
                  a.input_kind,a.input_id,a.input_version,a.input_digest
            FROM ict_task_submissions s JOIN ict_inputs a ON a.owner_kind=s.submission_kind
              AND a.owner_id=s.submission_id AND a.owner_version=s.submission_version AND a.input_kind='attempt'
            JOIN ict_inputs m ON m.owner_kind=a.input_kind AND m.owner_id=a.input_id AND m.owner_version=a.input_version
            WHERE s.task_id=? AND s.student_id=? AND a.input_id=?
              AND m.input_kind=? AND m.input_id=? AND m.input_version=? AND m.input_digest=?
            ORDER BY s.submission_version DESC LIMIT 1""",
            (task_id, p['learner_id'], task_id+'-'+p['learner_id']+'-'+p['number'],
             file_ref.kind,file_ref.id,file_ref.version,file_ref.digest)).fetchone()
        if rows is None:
            return False
        sub_ref, attempt_ref = ArtifactRef(*tuple(rows)[:4]), ArtifactRef(*tuple(rows)[4:])
        sub, attempt = self.store._load(c, sub_ref), self.store._load(c, attempt_ref)
        return (sub['task_ref'] == p['task_ref'] and sub['learner_id'] == p['learner_id']
                and attempt_ref.to_dict() in sub['attempt_refs'] and attempt['task_ref'] == p['task_ref']
                and attempt['learner_id'] == p['learner_id'] and attempt['question_snapshot'] == p['question_snapshot']
                and attempt['number'] == p['number'] and file_ref.to_dict() in attempt.get('attachment_refs', []))

    def _discard(self, keys):
        try:
            self.files.discard(*keys)
        except (ValueError,OSError):
            # Metadata is already inaccessible; an I/O error must not change
            # command semantics. The existing private-storage budget still applies.
            pass

    def remove(self, token, task_id, file_id, *, command_id, expected_configuration_ref=None):
        req = dict(task_id=task_id,id=file_id,expected_configuration_ref=expected_configuration_ref)
        discard = None
        with self.store._connection(True) as c:
            actor, task, recipient = self._student(c, token, task_id)
            ref, p = self._file(c, task_id, file_id)
            self._binding(c, task, recipient, p)
            prior = self.tasks._prior(c,actor,command_id,'remove_answer_attachment',req)
            if prior:
                return prior
            _, configuration = self._write_context(c, task, recipient, expected_configuration_ref)
            if p['state'] != 'active':
                raise AccessError('not_found',404)
            retired = dict(p,state='removed',active_media_ref=ref.to_dict(),removed_at=self.tasks._now())
            if configuration:
                retired['removed_configuration_ref'] = configuration.to_dict()
            self.store._insert(c,'media',ref.id,retired,tuple(_embedded_refs(retired)))
            if not self._frozen(c,task_id,ref,p):
                discard = (actor.id,task_id,file_id)
            result = dict(id=file_id,removed=True)
            self.tasks._remember(c,actor,command_id,'remove_answer_attachment',req,result)
            audit(c,actor.id,'answer_attachment_removed',self.tasks._now(),class_id=task['class_id'],target_id=file_id)
        if discard:
            self._discard(discard)
        return result

    def download(self, token, task_id, file_id):
        with self.store._connection(True) as c:
            actor = self.tasks.auth.require_in_transaction(c,token)
            task = self.tasks._task(c,task_id)
            if actor.role == 'teacher':
                self.tasks._teacher(c,actor,task)
            ref, p = self._file(c,task_id,file_id)
            if actor.role == 'student':
                recipient = self.tasks._recipient(c,actor,task)
            else:
                recipient = c.execute('SELECT * FROM ict_task_recipients WHERE task_id=? AND student_id=?',
                                      (task_id,p['learner_id'])).fetchone()
                if recipient is None:
                    raise AccessError('not_found',404)
                learner_binding(c,actor.id,task['class_id'],p['learner_id'],expected_version=recipient['membership_version'])
            self._binding(c,task,recipient,p)
            if p['state'] == 'removed':
                ref = ArtifactRef.from_dict(p['active_media_ref'])
                p = self.store._load(c,ref)
                self._binding(c,task,recipient,p)
                if not self._frozen(c,task_id,ref,p):
                    raise AccessError('not_found',404)
            elif actor.role == 'teacher' and not self._frozen(c,task_id,ref,p):
                raise AccessError('not_found',404)
            return self._read(p), p

    def _read(self,p):
        try:
            return self.files.read(p['learner_id'],p['task_ref']['id'],p['id'],p['size'],p['sha256'])
        except (OSError,ValueError):
            raise AccessError('attachment_unavailable',410) from None


def disposition(p):
    name, mime = p['name'], p['mime']
    mode = 'inline' if mime.startswith('image/') else 'attachment'
    return f"{mode}; filename=\"ict-answer.{name.rsplit('.',1)[-1].lower()}\"; filename*=UTF-8''{quote(name,safe='')}"
