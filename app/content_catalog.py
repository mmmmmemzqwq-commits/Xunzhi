"""Immutable, read-only learning content. Validation never grants human approval."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

HASH_FIELDS = ('stem', 'options', 'answer', 'explanation', 'hints', 'grading',
               'primary_skill', 'skills', 'family_id', 'variant_kind', 'media',
               'curriculum_id', 'grade', 'unit_id', 'question_type', 'difficulty',
               'misconceptions', 'pool', 'evaluation_only')
CHECKS = {'stem', 'options', 'answer', 'explanation', 'media_owner', 'curriculum_mapping'}
PUBLIC_FIELDS = ('schema_version', 'ref', 'release_id', 'curriculum_id', 'grade',
                 'unit_id', 'primary_skill', 'skills', 'instance_id', 'exposure_key',
                 'family_id', 'variant_kind', 'difficulty', 'question_type', 'stem')


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_sources(sources):
    """Require a traceable locator or explicit author; this is not rights approval."""
    _require(isinstance(sources, list) and sources, 'Missing provenance')
    for source in sources:
        _require(isinstance(source, dict), 'Invalid provenance')
        authored = _text(source.get('author'))
        located = (_text(source.get('qid')) and _text(source.get('observation'))
                   and isinstance(source.get('content_hash'), str)
                   and re.fullmatch('[0-9a-f]{64}', source['content_hash']))
        _require(authored or located, 'Source needs author or qid/hash/observation')


def _normalize(value):
    if isinstance(value, str):
        return value.replace('\r\n', '\n')
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    return value


def _hash(value):
    return hashlib.sha256(json.dumps(_normalize(value), ensure_ascii=False,
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def content_hash(question):
    try:
        data = deepcopy({k: question[k] for k in HASH_FIELDS})
        data['skills'] = sorted(data['skills'])
        if data['question_type'] == 'multiple_choice':
            ids = [o['id'] for o in data['options']]
            for value in (data['answer'], data['grading']['value']):
                _require(isinstance(value, list) and value and all(isinstance(x, str) for x in value)
                         and len(set(value)) == len(value) and set(value) <= set(ids), 'Invalid multiple-choice answer')
            data['answer'] = sorted(data['answer'])
            data['grading']['value'] = sorted(data['grading']['value'])
        return _hash(data)
    except (KeyError, TypeError) as exc:
        raise ValueError('Missing or malformed content hash fields') from exc


def exposure_key(question):
    return _hash({'stem': question['stem'],
        'options': [{'id': o['id'], 'text': o['text']} for o in question['options']],
        'media': [{k: m[k] for k in ('owner', 'sha256', 'order')} for m in question['media']
                  if m.get('owner') == 'stem' or str(m.get('owner', '')).startswith('option:')]})


def _path(root, relative):
    _require(isinstance(relative, str) and not Path(relative).is_absolute(), 'Invalid relative path')
    path = (root / relative).resolve()
    _require(path.is_relative_to(root.resolve()), 'Path escapes content root')
    return path


def _read(path):
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError('Missing content file: ' + str(path)) from exc


def _json(raw):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            _require(key not in out, 'Duplicate JSON field')
            out[key] = value
        return out
    try:
        return json.loads(raw, object_pairs_hook=unique,
                          parse_constant=lambda s: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('Invalid content JSON') from exc


class ContentCatalog:
    def __init__(self, root, release_id, *, content_mode, blocks=None):
        self.root = Path(root).resolve()
        _require(content_mode in ('preview', 'pilot'), 'Unknown content mode')
        _require(isinstance(release_id, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', release_id), 'Invalid release id')
        self.mode, self.release_id = content_mode, release_id
        branch = 'previews' if content_mode == 'preview' else 'releases'
        base = _path(self.root, branch + '/' + release_id)
        _require(base.is_relative_to(self.root / branch), 'Release root isolation violation')
        self.manifest = _json(_read(_path(base, 'manifest.json')))
        m = self.manifest
        _require(type(m.get('schema_version')) is int and m['schema_version'] == 1
                 and m.get('release_id') == release_id and m.get('kind') == content_mode, 'Manifest identity mismatch')
        blobs = {}
        for name, key in [('catalog.json', 'catalog_sha256'), ('questions.jsonl', 'questions_sha256'), ('reviews.jsonl', 'review_log_sha256')]:
            # Every release carries its own catalog snapshot; root catalog is a draft.
            raw = _read(_path(base, name))
            _require(hashlib.sha256(raw).hexdigest() == m.get(key), 'Manifest digest mismatch: ' + name)
            blobs[name] = raw
        self.catalog = _json(blobs['catalog.json'])
        self._validate_catalog()
        reviews = [_json(line) for line in blobs['reviews.jsonl'].splitlines() if line.strip()]
        self._questions = {}
        mapping = m.get('source_mapping')
        _require(isinstance(mapping, dict), 'Missing source mapping')
        for line in blobs['questions.jsonl'].splitlines():
            if not line.strip():
                continue
            q = _json(line)
            try:
                self._validate_question(q)
            except (KeyError, TypeError, AttributeError) as exc:
                raise ValueError('Malformed question') from exc
            ref = q['ref']; qid = ref['question_id']
            _require(qid not in self._questions, 'Duplicate id or hash prefix collision')
            _require(mapping.get(qid) == q['source_refs'], 'Source mapping mismatch')
            if q['review']['status'] == 'approved':
                _require(any(r == {'ref': ref, 'review': q['review']} for r in reviews), 'Approval missing from review log')
            self._questions[qid] = deepcopy(q)
        _require(set(mapping) == set(self._questions), 'Source mapping contains unknown ids')
        self._blocks = deepcopy(list(blocks or []))

    def _validate_catalog(self):
        c = self.catalog; m = self.manifest
        curriculum = c.get('curriculum_id')
        _require('curriculum_id' in c and (curriculum is None or
                 (_text(curriculum) and len(curriculum) <= 120)), 'Invalid curriculum identifier')
        _require(type(c.get('schema_version')) is int and c['schema_version'] == 1
                 and type(c.get('grade')) is int and c['grade'] == 7 and _text(c.get('scope_id'))
                 and c.get('scope_id') == m.get('scope_id') and 'curriculum_id' in m
                 and c.get('curriculum_id') == m['curriculum_id'], 'Catalog scope mismatch')
        skills = c.get('skills'); _require(isinstance(skills, list) and skills, 'Missing skills')
        graph = {}
        for s in skills:
            sid = s.get('id')
            _require(sid in {f'S{i:02}' for i in range(1, 7)} and sid not in graph, 'Unknown/duplicate skill')
            prereqs = s.get('prerequisites')
            _require(isinstance(prereqs, list) and all(isinstance(x, str) for x in prereqs), 'Invalid prerequisites')
            graph[sid] = prereqs
        seen, active = set(), set()
        def visit(sid):
            _require(sid in graph and sid not in active, 'Unknown prerequisite or cycle')
            if sid in seen: return
            active.add(sid)
            for parent in graph[sid]: visit(parent)
            active.remove(sid); seen.add(sid)
        for sid in graph: visit(sid)
        self.skills = set(graph)

    def _validate_question(self, q):
        _require(type(q['schema_version']) is int and q['schema_version'] == 1 and q['release_id'] == self.release_id, 'Question version mismatch')
        _require(type(q['grade']) is int and q['grade'] == 7 and q['curriculum_id'] == self.catalog['curriculum_id'], 'Question curriculum mismatch')
        for field in ('stem', 'explanation', 'unit_id', 'instance_id', 'family_id'):
            _require(_text(q[field]), 'Missing ' + field)
        validate_sources(q['source_refs'])
        _require(isinstance(q['skills'], list) and all(isinstance(s, str) for s in q['skills'])
                 and len(set(q['skills'])) == len(q['skills']) and set(q['skills']) <= self.skills
                 and q['primary_skill'] in q['skills'], 'Invalid skills')
        _require(q['variant_kind'] in ('numeric', 'representation', 'question_form', 'transfer')
                 and type(q['difficulty']) is int and q['difficulty'] in (1, 2, 3), 'Invalid variant/difficulty')
        _require(q['pool'] in ('practice', 'holdout') and type(q['evaluation_only']) is bool, 'Invalid pool')
        _require(isinstance(q['hints'], list) and len(q['hints']) <= 3 and all(_text(h) for h in q['hints'])
                 and isinstance(q['misconceptions'], list), 'Invalid hints/misconceptions')
        self._validate_answer(q)
        self._validate_media(q)
        h = content_hash(q)
        _require(q['ref'] == {'namespace': 'core', 'question_id': 'C-'+h[:24], 'content_hash': h}, 'Question hash/ref mismatch')
        _require(q['exposure_key'] == exposure_key(q), 'Exposure identity mismatch')
        review = q['review']; _require(review.get('status') in ('pending', 'approved'), 'Invalid review status')
        if self.mode == 'pilot':
            _require(review['status'] == 'approved' and q['pool'] == 'practice' and not q['evaluation_only'], 'Content not approved for pilot')
        if review['status'] == 'approved':
            _require(review.get('content_hash') == h and all(_text(review.get(k)) for k in ('reviewer', 'reviewed_at', 'reason', 'usage_scope'))
                     and isinstance(review.get('checks'), dict) and all(review['checks'].get(k) is True for k in CHECKS), 'Incomplete or stale human review')

    def _validate_answer(self, q):
        kind, options, grading = q['question_type'], q['options'], q['grading']
        _require(isinstance(options, list) and isinstance(grading, dict), 'Invalid answer structure')
        ids = []
        for o in options:
            _require(isinstance(o, dict) and _text(o.get('id')) and _text(o.get('text')), 'Invalid option')
            ids.append(o['id'])
        _require(len(ids) == len(set(ids)), 'Duplicate option id')
        expected = {'judgment': 'choice', 'written': 'manual'}.get(kind, kind)
        _require(kind in ('choice', 'judgment', 'multiple_choice', 'number', 'linear_expression', 'written')
                 and grading.get('kind') == expected, 'Unsupported grading rule')
        answer, value = q['answer'], grading.get('value')
        if kind in ('choice', 'judgment', 'multiple_choice'):
            _require(len(ids) >= 2 and (kind != 'judgment' or set(ids) == {'A', 'B'}), 'Missing answer options')
            if kind == 'multiple_choice':
                content_hash(q)  # validates uniqueness before canonical sorting
                _require(sorted(answer) == sorted(value), 'Answer/rule mismatch')
            else:
                _require(isinstance(answer, str) and answer in ids and answer == value, 'Invalid choice answer')
        else:
            _require(not options and _text(answer), 'Invalid written/numeric answer')
            if kind == 'written':
                _require(value is None, 'Manual answer cannot have automatic grading')
            else:
                _require(isinstance(value, str) and value == answer and len(value) <= 256, 'Invalid numeric answer')
                bank_root = Path(__file__).resolve().parent.parent / '题库基础包'
                if str(bank_root) not in sys.path: sys.path.insert(0, str(bank_root))
                from bank import expression
                try:
                    a, _ = expression(value)
                except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as exc:
                    raise ValueError('Unsupported numeric expression') from exc
                _require(kind != 'number' or not a, 'Number cannot contain x')
        if 'require_collected' in grading:
            _require(kind == 'linear_expression' and type(grading['require_collected']) is bool, 'Invalid collection rule')

    def _validate_media(self, q):
        _require(isinstance(q['media'], list), 'Invalid media')
        owners = {'stem', 'explanation'} | {'option:'+o['id'] for o in q['options']} | {'hint:'+str(i+1) for i in range(len(q['hints']))}
        orders = set()
        for m in q['media']:
            _require(m.get('owner') in owners and type(m.get('order')) is int and m['order'] >= 0, 'Invalid media owner/order')
            slot = (m['owner'], m['order']); _require(slot not in orders, 'Duplicate media order'); orders.add(slot)
            h = m.get('sha256'); _require(isinstance(h, str) and re.fullmatch('[0-9a-f]{64}', h), 'Invalid media hash')
            _require(isinstance(m.get('path'), str) and re.fullmatch(r'assets/'+h+r'\.(png|jpe?g|webp|gif)', m['path']), 'Invalid media path')
            _require(hashlib.sha256(_read(_path(self.root, m['path']))).hexdigest() == h, 'Media digest mismatch')

    def get(self, ref):
        _require(isinstance(ref, dict), 'Full question reference required')
        q = self._questions.get(ref.get('question_id'))
        _require(q is not None and ref == q['ref'], 'Reference does not belong to this release')
        return deepcopy(q)

    def candidates(self, scope_id, skill_ids, exclude_refs=(), exclude_family_ids=(), exclude_evaluation=True):
        if scope_id != self.catalog['scope_id']: return []
        return [deepcopy(q) for q in self._questions.values() if q['pool'] == 'practice'
                and (not exclude_evaluation or not q['evaluation_only']) and set(q['skills']) & set(skill_ids)
                and q['ref'] not in exclude_refs and q['ref'] not in self._blocks
                and q['family_id'] not in exclude_family_ids]

    @staticmethod
    def public_question(question):
        result = {k: deepcopy(question[k]) for k in PUBLIC_FIELDS if k in question}
        result['options'] = [{k: o[k] for k in ('id', 'text')} for o in question['options']]
        result['media'] = [{k: m[k] for k in ('owner', 'path', 'sha256', 'order') if k in m}
                           for m in question['media'] if m.get('owner') == 'stem'
                           or str(m.get('owner', '')).startswith('option:')]
        return result
