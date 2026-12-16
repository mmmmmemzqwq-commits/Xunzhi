"""Synthetic content only: these approvals are test fixtures, never teaching data."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from content_catalog import ContentCatalog, content_hash, exposure_key


def digest(data):
    return hashlib.sha256(data).hexdigest()


def question(kind='choice'):
    options = [{'id': 'A', 'text': '1'}, {'id': 'B', 'text': '2'}]
    answer = {'choice': 'A', 'judgment': 'A', 'multiple_choice': ['B', 'A'],
              'number': '1/2', 'linear_expression': '2*x+1', 'written': '参考文字'}[kind]
    return dict(schema_version=1, release_id='r1', source_refs=[{'author': 'TEST ONLY'}],
                curriculum_id=None, grade=7, unit_id='u1', primary_skill='S01',
                skills=['S01'], instance_id='fixture-'+kind, family_id='f1',
                variant_kind='numeric', difficulty=1, question_type=kind,
                stem='计算\r\n测试题', options=options if kind in ('choice', 'judgment', 'multiple_choice') else [],
                media=[], answer=answer, explanation='仅用于软件测试的解析',
                grading={'kind': 'manual' if kind == 'written' else 'choice' if kind == 'judgment' else kind,
                         'value': None if kind == 'written' else deepcopy(answer)},
                hints=['概念', '操作', '步骤'], misconceptions=[], pool='practice', evaluation_only=False,
                review={'status': 'pending'})


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.catalog = {'schema_version': 1, 'scope_id': 'scope', 'curriculum_id': None,
                        'grade': 7, 'skills': [{'id': 'S01', 'title': '测试', 'prerequisites': []}]}

    def write(self, questions=None, mode='preview', release='r1', seal=True):
        questions = deepcopy(questions if questions is not None else [question()])
        base = self.root / ('previews' if mode == 'preview' else 'releases') / release
        base.mkdir(parents=True, exist_ok=True)
        for q in questions:
            q['release_id'] = release
            if seal:
                h = content_hash(q)
                q['ref'] = {'namespace': 'core', 'question_id': 'C-'+h[:24], 'content_hash': h}
                q['exposure_key'] = exposure_key(q)
        blobs = {'catalog.json': json.dumps(self.catalog).encode(),
                 'questions.jsonl': '\n'.join(json.dumps(q) for q in questions).encode(),
                 'reviews.jsonl': '\n'.join(json.dumps({'ref': q['ref'], 'review': q['review']}) for q in questions).encode()}
        (self.root / 'catalog.json').write_bytes(blobs['catalog.json'])
        for name, data in blobs.items():
            (base / name).write_bytes(data)
        manifest = dict(schema_version=1, release_id=release, kind=mode, scope_id=self.catalog['scope_id'], curriculum_id=self.catalog['curriculum_id'],
                        questions_sha256=digest(blobs['questions.jsonl']), catalog_sha256=digest(blobs['catalog.json']),
                        review_log_sha256=digest(blobs['reviews.jsonl']), source_mapping={q['ref']['question_id']: q['source_refs'] for q in questions})
        (base / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        return questions

    def load(self, mode='preview', release='r1', **kw):
        return ContentCatalog(self.root, release, content_mode=mode, **kw)

    def test_all_answer_types_and_copy_isolation(self):
        qs = self.write([question(k) for k in ('choice', 'judgment', 'multiple_choice', 'number', 'linear_expression', 'written')])
        c = self.load()
        self.assertEqual(len(c.candidates('scope', ['S01'])), 6)
        got = c.get(qs[0]['ref']); got['stem'] = 'changed'
        self.assertNotEqual(c.get(qs[0]['ref'])['stem'], 'changed')
        bad = dict(qs[0]['ref'], namespace='collected')
        with self.assertRaises(ValueError): c.get(bad)

    def test_pending_never_pilot(self):
        self.write(mode='pilot')
        with self.assertRaises(ValueError): self.load('pilot')

    def test_pilot_requires_bound_review_and_all_checks(self):
        q = question(); h = content_hash(q)
        q['review'] = dict(status='approved', reviewer='TEST ONLY', reviewed_at='2026-01-01', reason='fixture',
                           content_hash=h, usage_scope='test only', checks=dict.fromkeys(
                           ('stem', 'options', 'answer', 'explanation', 'media_owner', 'curriculum_mapping'), True))
        self.write([q], mode='pilot'); self.assertEqual(len(self.load('pilot').candidates('scope', ['S01'])), 1)
        for field in ('content_hash', 'reviewer', 'usage_scope'):
            bad = deepcopy(q); bad['review'][field] = ''
            self.write([bad], mode='pilot')
            with self.subTest(field=field), self.assertRaises(ValueError): self.load('pilot')
        q['review']['checks']['answer'] = False; self.write([q], mode='pilot')
        with self.assertRaises(ValueError): self.load('pilot')

    def test_candidate_filters_and_blocks(self):
        qs = self.write(); c = self.load(blocks=[qs[0]['ref']])
        self.assertEqual(c.candidates('scope', ['S01']), [])
        c = self.load()
        self.assertEqual(c.candidates('other', ['S01']), [])
        self.assertEqual(c.candidates('scope', ['S01'], exclude_refs=[qs[0]['ref']]), [])
        self.assertEqual(c.candidates('scope', ['S01'], exclude_family_ids=['f1']), [])
        for field, value in [('pool', 'holdout'), ('evaluation_only', True)]:
            q = question(); q[field] = value; self.write([q])
            self.assertEqual(self.load().candidates('scope', ['S01']), [])

    def test_hash_stability_and_exposure_identity(self):
        q = question('multiple_choice'); h = content_hash(q); e = exposure_key(q)
        q['answer'].reverse(); q['grading']['value'].reverse(); q['stem'] = q['stem'].replace('\r\n', '\n')
        q['review'] = {'comment': 'ignored'}; q['release_id'] = 'later'
        self.assertEqual(content_hash(q), h)
        q['explanation'] += '改解析'
        self.assertNotEqual(content_hash(q), h); self.assertEqual(exposure_key(q), e)
        self.assertEqual(q['instance_id'], 'fixture-multiple_choice')
        q['options'].reverse(); self.assertNotEqual(exposure_key(q), e)

    def test_public_question_strips_nested_secrets_and_private_media(self):
        q = question(); q['options'][0]['math_value'] = 'SECRET'
        q['media'] = [{'owner': 'explanation', 'path': 'secret', 'answer': 'SECRET'},
                      {'owner': 'stem', 'path': 'asset', 'sha256': 'hash', 'order': 0, 'answer': 'SECRET'}]
        public = ContentCatalog.public_question(q)
        raw = json.dumps(public)
        for private in ('answer', 'explanation', 'grading', 'hints', 'misconceptions', 'math_value', 'SECRET', 'secret'):
            self.assertNotIn(private, raw)
        self.assertEqual(public['options'][0], {'id': 'A', 'text': '1'})
        self.assertEqual(len(public['media']), 1)

    def test_invalid_schema_skill_answer_and_media(self):
        cases = [('primary_skill', 'S99'), ('difficulty', True), ('grade', 8), ('answer', True),
                 ('source_refs', []), ('explanation', ''), ('instance_id', ''),
                 ('media', [{'owner': 'option:Z', 'path': 'missing', 'sha256': '0'*64, 'order': 0}])]
        for field, value in cases:
            q = question(); q[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.write([q]); self.load()
        for kind, value in [('number', 'x'), ('linear_expression', 'x*x'), ('multiple_choice', ['A', 'A'])]:
            q = question(kind); q['answer'] = q['grading']['value'] = value
            with self.subTest(kind=kind), self.assertRaises(ValueError): self.write([q]); self.load()

    def test_tamper_hash_ref_and_prefix_collision(self):
        qs = self.write(); qs[0]['stem'] += 'tamper'; self.write(qs, seal=False)
        with self.assertRaises(ValueError): self.load()
        qs = self.write(); qs[0]['ref']['question_id'] = 'C-'+'0'*24; self.write(qs, seal=False)
        with self.assertRaises(ValueError): self.load()
        qs = self.write(); self.write(qs+qs, seal=False)
        with self.assertRaises(ValueError): self.load()
        self.write(); (self.root/'previews/r1/questions.jsonl').write_text('tampered')
        with self.assertRaises(ValueError): self.load()

    def test_catalog_cycle_and_path_escape(self):
        self.catalog['skills'][0]['prerequisites'] = ['S01']; self.write()
        with self.assertRaises(ValueError): self.load()
        for release in ('../outside', 'C:\\outside', '/outside'):
            with self.subTest(release=release), self.assertRaises(ValueError): self.load(release=release)

    def test_media_integrity_and_reading_order(self):
        data = b'test-image'; h = digest(data)
        (self.root/'assets').mkdir(); (self.root/'assets'/f'{h}.png').write_bytes(data)
        q = question(); q['media'] = [dict(owner='stem', path=f'assets/{h}.png', sha256=h, order=0)]
        qs = self.write([q]); self.assertEqual(self.load().get(qs[0]['ref'])['media'], q['media'])
        (self.root/'assets'/f'{h}.png').write_bytes(b'bad')
        with self.assertRaises(ValueError): self.load()
        (self.root/'assets'/f'{h}.png').unlink()
        with self.assertRaises(ValueError): self.load()

    def test_release_snapshot_and_mode_isolation(self):
        qs = self.write(); original = self.load()
        q2 = question(); q2['explanation'] += ' correction'
        newer = self.write([q2], release='r2')
        self.assertNotEqual(qs[0]['ref'], newer[0]['ref'])
        self.assertEqual(qs[0]['exposure_key'], newer[0]['exposure_key'])
        self.assertEqual(qs[0]['instance_id'], newer[0]['instance_id'])
        self.catalog['skills'][0]['title'] = 'draft edit'
        (self.root/'catalog.json').write_text(json.dumps(self.catalog))
        self.assertEqual(self.load().get(qs[0]['ref']), original.get(qs[0]['ref']))
        with self.assertRaises(ValueError): self.load('pilot')
        with self.assertRaises(ValueError): self.load(release='r2').get(qs[0]['ref'])

    def test_curriculum_cannot_smuggle_nested_private_fields(self):
        for value in ({'answer': 'SECRET'}, [], '', 'x'*121, True):
            self.catalog['curriculum_id'] = value
            q = question(); q['curriculum_id'] = value
            self.write([q])
            with self.subTest(value=value), self.assertRaises(ValueError): self.load()

    def test_catalog_strict_numbers_and_traceable_sources(self):
        for field, value in [('schema_version', True), ('grade', 7.0)]:
            old = self.catalog[field]; self.catalog[field] = value; self.write()
            with self.subTest(field=field), self.assertRaises(ValueError): self.load()
            self.catalog[field] = old
        for source in ({'unknown': True}, {'author': ''}, {'qid': 'q1', 'content_hash': 'bad', 'observation': 'row1'}):
            q = question(); q['source_refs'] = [source]; self.write([q])
            with self.subTest(source=source), self.assertRaises(ValueError): self.load()


if __name__ == '__main__':
    unittest.main()
