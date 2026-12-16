"""Offline question-bank tools. No cloud calls and no recommendation agent."""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import sqlite3

ROOT = Path(__file__).resolve().parent
DEFAULT_JSON = ROOT / 'data' / 'bank.json'
DEFAULT_DB = ROOT / 'question_bank.sqlite3'
APPLICATION_ID = 0x51424B31


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _normalize_expression(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 256:
        raise ValueError('表达式为空或过长')
    text = text.translate(str.maketrans({'−': '-', '－': '-', '＋': '+', '×': '*', '＊': '*', '÷': '/', '／': '/', '（': '(', '）': ')'}))
    if re.search(r'[0-9.]\s+[0-9.]', text):
        raise ValueError('数字中间不能插入空格；混合数请改写成普通分数')
    text = re.sub(r'\s+', '', text)
    return re.sub(r'(?<=[0-9])x', '*x', text)


def expression(text: str) -> tuple[Fraction, Fraction]:
    """Parse a bounded arithmetic / linear expression as a*x+b, without eval."""
    text = _normalize_expression(text)
    tree = ast.parse(text, mode='eval')
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError('表达式过于复杂')

    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            raw = ast.get_source_segment(text, node)
            if len(raw) > 32 or re.search(r'[eE_]', raw):
                raise ValueError('数值超出支持格式')
            return Fraction(0), Fraction(raw)
        if isinstance(node, ast.Name) and node.id == 'x':
            return Fraction(1), Fraction(0)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            a, b = walk(node.operand)
            return (a, b) if isinstance(node.op, ast.UAdd) else (-a, -b)
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left)
            c, d = walk(node.right)
            if isinstance(node.op, ast.Add):
                return a+c, b+d
            if isinstance(node.op, ast.Sub):
                return a-c, b-d
            if isinstance(node.op, ast.Mult):
                if a*c:
                    raise ValueError('首版不支持非一次式')
                return a*d+b*c, b*d
            if isinstance(node.op, ast.Div):
                if c or not d:
                    raise ValueError('除数必须为非零常数')
                return a/d, b/d
        raise ValueError('只支持数值、x 和加减乘除及括号')

    result = walk(tree.body)
    if any(v.numerator.bit_length() > 4096 or v.denominator.bit_length() > 4096 for v in result):
        raise ValueError('数值过大')
    return result


def _is_collected_linear(text):
    """Require expanded terms, at most one x-term and one constant term."""
    tree = ast.parse(_normalize_expression(text), mode='eval').body

    def numeric_atom(node):
        if isinstance(node, ast.Constant):
            return type(node.value) in (int, float)
        if isinstance(node, ast.UnaryOp):
            return numeric_atom(node.operand)
        return isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and numeric_atom(node.left) and numeric_atom(node.right)

    def variable_atom(node):
        if isinstance(node, ast.Name):
            return node.id == 'x'
        return isinstance(node, ast.UnaryOp) and variable_atom(node.operand)

    def variable_term(node):
        if variable_atom(node):
            return True
        if isinstance(node, ast.UnaryOp):
            return variable_term(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
            return (numeric_atom(node.left) and variable_atom(node.right)) or (variable_atom(node.left) and numeric_atom(node.right))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return variable_term(node.left) and numeric_atom(node.right)
        return False

    terms = []

    def collect(node):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            collect(node.left)
            collect(node.right)
        else:
            terms.append(node)

    collect(tree)
    variables = sum(variable_term(node) for node in terms)
    constants = sum(numeric_atom(node) for node in terms)
    return variables <= 1 and constants <= 1 and variables+constants == len(terms)


def _number(text):
    a, b = expression(str(text))
    if a:
        raise ValueError('这里需要一个数值')
    return b


def _root(left, right):
    a, b = expression(left)
    c, d = expression(right)
    if a == c:
        return 'all' if b == d else 'none'
    return (d-b)/(a-c)


def expected_value(check):
    kind = check['kind']
    if kind in ('evaluate', 'simplify'):
        result = expression(check['expression'])
        if kind == 'evaluate':
            if result[0]:
                raise ValueError('算术校验式不能含未知数')
            return result[1]
        return result
    if kind == 'solve':
        value = _root(check['left'], check['right'])
        if isinstance(value, str):
            raise ValueError('本题应有唯一解')
        return value
    if kind == 'substitute':
        a, b = expression(check['left'])
        c, d = expression(check['right'])
        x = _number(check['x'])
        return a*x+b == c*x+d
    if kind == 'equivalent_expressions':
        return expression(check['left']) == expression(check['right'])
    if kind == 'equivalent_equations':
        return _root(check['left'], check['right']) == _root(check['other_left'], check['other_right'])
    if kind == 'first_invalid_step':
        equations = check['equations']
        for index in range(1, len(equations)):
            if _root(*equations[index-1]) != _root(*equations[index]):
                return Fraction(index)
        raise ValueError('首次错误题必须至少有一步不等价')
    raise ValueError(f'未知数学校验类型：{kind}')


def _option_matches(option, expected):
    raw = option['math_value']
    if type(expected) is bool:
        return type(raw) is bool and raw == expected
    if isinstance(expected, tuple):
        return expression(raw) == expected
    return _number(raw) == expected


def validate_bank(content) -> list[str]:
    errors = []
    if not isinstance(content, dict) or content.get('schema_version') != 1:
        return ['schema_version 必须为 1']
    skills = content.get('skills', [])
    questions = content.get('questions', [])
    if not isinstance(skills, list) or not isinstance(questions, list) or not skills or not questions:
        return ['必须提供非空 skills 和 questions 数组']
    skill_ids = [s.get('id') for s in skills if isinstance(s, dict)]
    if len(skill_ids) != len(skills) or len(set(skill_ids)) != len(skills) or not all(skill_ids):
        return ['知识点编号缺失或重复']
    for s in skills:
        if not s.get('title') or not s.get('description'):
            errors.append(f"{s['id']}：知识点名称或说明缺失")
        if any(p not in skill_ids for p in s.get('prerequisites', [])):
            errors.append(f"{s['id']}：前置知识点不存在")
    ids = [q.get('id') for q in questions if isinstance(q, dict)]
    if len(ids) != len(questions) or len(set(ids)) != len(questions) or not all(ids):
        return errors + ['题目编号缺失或重复']
    lookup = {q['id']: q for q in questions}
    families = {'practice': set(), 'holdout': set()}
    for q in questions:
        qid = q['id']
        try:
            for key in ('stem', 'family_id', 'family_description', 'explanation', 'hint', 'source', 'answer', 'check', 'purpose', 'error_hypotheses'):
                if not q.get(key):
                    raise ValueError(f'缺少 {key}')
            if q['pool'] not in families:
                raise ValueError('pool 必须是 practice 或 holdout')
            families[q['pool']].add(q['family_id'])
            if q.get('review_status') != 'pending':
                raise ValueError('导入内容必须为 pending；人工审核通过数据库单独登记')
            if q.get('difficulty') not in (1, 2, 3) or type(q.get('difficulty')) is not int:
                raise ValueError('difficulty 必须为 1、2 或 3')
            if type(q.get('pilot')) is not bool or (q['pool'] == 'holdout' and q['pilot']):
                raise ValueError('pilot 必须为布尔值，保留题不能为首批练习')
            if q.get('primary_skill') not in skill_ids or any(s not in skill_ids for s in q.get('skills', [])):
                raise ValueError('关联知识点不存在')
            if q['primary_skill'] not in q.get('skills', []) or len(q['skills']) != len(set(q['skills'])):
                raise ValueError('skills 必须包含主知识点，且不得重复')
            expected = expected_value(q['check'])
            answer = q['answer']
            if answer['kind'] == 'choice':
                options = q['options']
                keys = [o['id'] for o in options]
                if len(options) < 2 or len(keys) != len(set(keys)) or any(not o.get('text') for o in options):
                    raise ValueError('选项缺失、重复或为空')
                matches = [o['id'] for o in options if _option_matches(o, expected)]
                if matches != [answer['value']]:
                    raise ValueError(f'答案校验失败或正确选项不唯一：{matches}')
            elif answer['kind'] == 'number':
                if type(expected) is bool or isinstance(expected, tuple) or _number(answer['value']) != expected:
                    raise ValueError('数值答案校验失败')
            elif answer['kind'] == 'linear_expression':
                if not isinstance(expected, tuple) or expression(answer['value']) != expected:
                    raise ValueError('一次式答案校验失败')
            else:
                raise ValueError('未知答案类型')
            for hypothesis in q['error_hypotheses']:
                if not hypothesis.get('code') or not hypothesis.get('observation') or not hypothesis.get('caution'):
                    raise ValueError('错因假设缺少编号、观察依据或不确定性说明')
                probe = hypothesis.get('probe_question_id')
                if probe not in lookup or lookup[probe]['pool'] != 'practice' or probe == qid:
                    raise ValueError(f'诊断参考题不存在、指向自身或指向保留题：{probe}')
        except (KeyError, TypeError, ValueError, SyntaxError, ZeroDivisionError, OverflowError) as exc:
            errors.append(f'{qid}：{exc}')
    overlap = families['practice'] & families['holdout']
    if overlap:
        errors.append(f'练习与保留测验题族重叠：{sorted(overlap)}')
    return errors


@contextmanager
def connect(path):
    connection = sqlite3.connect(Path(path), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init_db(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as connection:
        version = connection.execute('PRAGMA user_version').fetchone()[0]
        app_id = connection.execute('PRAGMA application_id').fetchone()[0]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if version == 0 and not tables and app_id in (0, APPLICATION_ID):
            connection.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
            return
        if version != 1 or app_id != APPLICATION_ID or not {'metadata', 'skills', 'questions', 'question_skills', 'reviews'} <= tables:
            raise ValueError('目标文件是其他数据库，拒绝修改')


def import_bank(content, path):
    errors = validate_bank(content)
    if errors:
        raise ValueError('\n'.join(errors))
    init_db(path)
    added = 0
    with connect(path) as connection:
        connection.execute('BEGIN IMMEDIATE')
        for q in content['questions']:
            conflict = connection.execute('SELECT id FROM questions WHERE family_id=? AND pool<>? LIMIT 1', (q['family_id'], q['pool'])).fetchone()
            if conflict:
                raise ValueError(f"题族 {q['family_id']} 与现有题 {conflict['id']} 跨越练习／保留池，拒绝导入")
        for skill in content['skills']:
            values = (skill['id'], skill['title'], skill['description'], _json(skill.get('prerequisites', [])))
            old = connection.execute('SELECT * FROM skills WHERE id=?', (skill['id'],)).fetchone()
            if old and tuple(old) != values:
                raise ValueError(f"知识点 {skill['id']} 的现有定义不同，拒绝覆盖")
            connection.execute('INSERT OR IGNORE INTO skills VALUES (?,?,?,?)', values)
        for q in content['questions']:
            payload = _json(q)
            digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
            old = connection.execute('SELECT content_hash FROM questions WHERE id=?', (q['id'],)).fetchone()
            if old:
                if old['content_hash'] != digest:
                    raise ValueError(f"题目 {q['id']} 已存在且内容不同；请使用新编号，原题可撤回")
                continue
            connection.execute('INSERT INTO questions VALUES (?,?,?,?,?,?,?,?,?,?)', (
                q['id'], q['primary_skill'], q['pool'], q['family_id'], q['difficulty'],
                int(q['pilot']), 'pending', payload, digest, _now()))
            connection.executemany('INSERT INTO question_skills VALUES (?,?,?)',
                [(q['id'], s, int(s == q['primary_skill'])) for s in q['skills']])
            added += 1
        connection.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)', ('bank_id', content.get('bank_id', 'custom')))
    return {'added': added, 'total': summary(path)['total']}


def _existing(path):
    if not Path(path).is_file():
        raise ValueError('数据库尚不存在，请先导入题库')


def summary(path):
    _existing(path)
    with connect(path) as connection:
        counts = {row['review_status']: row['n'] for row in connection.execute('SELECT review_status,count(*) AS n FROM questions GROUP BY review_status')}
        pools = {row['pool']: row['n'] for row in connection.execute('SELECT pool,count(*) AS n FROM questions GROUP BY pool')}
        return {'total': sum(counts.values()), 'pending': counts.get('pending', 0),
                'approved': counts.get('approved', 0), 'rejected': counts.get('rejected', 0),
                'practice': pools.get('practice', 0), 'holdout': pools.get('holdout', 0),
                'pilot': connection.execute('SELECT count(*) FROM questions WHERE pilot=1').fetchone()[0]}


def review_question(path, question_id, status, reviewer, reason):
    _existing(path)
    if status not in ('pending', 'approved', 'rejected') or not reviewer.strip() or not reason.strip():
        raise ValueError('需要有效审核状态、真实复核人标识和非空审核说明')
    with connect(path) as connection:
        row = connection.execute('SELECT review_status FROM questions WHERE id=?', (question_id,)).fetchone()
        if not row:
            raise ValueError(f'题目不存在：{question_id}')
        connection.execute('INSERT INTO reviews(question_id,previous_status,new_status,reviewer,reason,reviewed_at) VALUES (?,?,?,?,?,?)',
                           (question_id, row['review_status'], status, reviewer.strip(), reason.strip(), _now()))
        connection.execute('UPDATE questions SET review_status=? WHERE id=?', (status, question_id))


def get_candidates(path, skill_id, *, include_pending=False, limit=10, exclude_family_ids=()):
    _existing(path)
    if type(limit) is not int or not 1 <= limit <= 60:
        raise ValueError('limit 必须在 1—60 之间')
    with connect(path) as connection:
        if not connection.execute('SELECT 1 FROM skills WHERE id=?', (skill_id,)).fetchone():
            raise ValueError(f'知识点不存在：{skill_id}')
        rows = connection.execute('''SELECT DISTINCT q.* FROM questions q
            JOIN question_skills s ON s.question_id=q.id
            WHERE q.pool='practice' AND s.skill_id=? AND
            (q.review_status='approved' OR (?=1 AND q.review_status='pending'))
            ORDER BY q.difficulty,q.id''', (skill_id, int(include_pending))).fetchall()
        output = []
        for row in rows:
            if row['family_id'] in exclude_family_ids:
                continue
            q = json.loads(row['payload_json'])
            output.append({'id': q['id'], 'stem': q['stem'], 'skills': q['skills'],
                'primary_skill': q['primary_skill'], 'family_id': q['family_id'],
                'difficulty': q['difficulty'], 'purpose': q['purpose'], 'pool': q['pool'],
                'answer_kind': q['answer']['kind'],
                'options': [{'id': o['id'], 'text': o['text']} for o in q.get('options', [])],
                'review_status': row['review_status'], 'demo_only': row['review_status'] != 'approved'})
            if len(output) >= limit:
                break
        return output


def grade_answer(path, question_id, answer):
    """Administrative / test grading. Caller must enforce student publication policy."""
    _existing(path)
    with connect(path) as connection:
        row = connection.execute('SELECT payload_json FROM questions WHERE id=?', (question_id,)).fetchone()
    if not row:
        raise ValueError(f'题目不存在：{question_id}')
    q = json.loads(row['payload_json'])
    try:
        kind = q['answer']['kind']
        if kind == 'choice':
            normalized = str(answer).strip().upper()
            if normalized not in [o['id'] for o in q['options']]:
                raise ValueError('请选择题目给定的选项编号')
            correct = normalized == q['answer']['value']
        elif kind == 'number':
            correct = _number(answer) == _number(q['answer']['value'])
        else:
            correct = expression(answer) == expression(q['answer']['value'])
            if correct and not _is_collected_linear(answer):
                return {'question_id': question_id, 'valid_input': True, 'correct': False,
                        'reason_code': 'needs_simplification', 'message': '表达式等价，但还需要完成去括号／合并同类项。'}
        return {'question_id': question_id, 'valid_input': True, 'correct': correct}
    except (ValueError, SyntaxError, TypeError, ZeroDivisionError, OverflowError) as exc:
        return {'question_id': question_id, 'valid_input': False, 'correct': False, 'message': str(exc)}


def main():
    parser = argparse.ArgumentParser(description='本地题库：校验、导入、人工审核及候选题导出；不调用云端')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('validate', 'import'):
        child = commands.add_parser(command)
        child.add_argument('--json', type=Path, default=DEFAULT_JSON)
    commands.add_parser('summary')
    child = commands.add_parser('candidates')
    child.add_argument('--skill', required=True)
    child.add_argument('--limit', type=int, default=10)
    child.add_argument('--demo-pending', action='store_true', help='仅用于开发演示，返回待审练习题；不包含答案')
    child.add_argument('--exclude-family', action='append', default=[])
    child = commands.add_parser('review')
    child.add_argument('--id', required=True)
    child.add_argument('--status', choices=['pending', 'approved', 'rejected'], required=True)
    child.add_argument('--reviewer', required=True)
    child.add_argument('--reason', required=True)
    child = commands.add_parser('grade')
    child.add_argument('--id', required=True)
    child.add_argument('--answer', required=True)
    args = parser.parse_args()
    try:
        if args.command in ('validate', 'import'):
            content = json.loads(args.json.read_text(encoding='utf-8'))
            if args.command == 'validate':
                errors = validate_bank(content)
                print(json.dumps({'ok': not errors, 'questions': len(content.get('questions', [])), 'errors': errors}, ensure_ascii=False, indent=2))
                return 1 if errors else 0
            result = import_bank(content, args.db)
        elif args.command == 'summary':
            result = summary(args.db)
        elif args.command == 'candidates':
            result = get_candidates(args.db, args.skill, include_pending=args.demo_pending, limit=args.limit, exclude_family_ids=args.exclude_family)
        elif args.command == 'review':
            review_question(args.db, args.id, args.status, args.reviewer, args.reason)
            result = {'question_id': args.id, 'review_status': args.status}
        else:
            result = grade_answer(args.db, args.id, args.answer)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, OSError, sqlite3.Error, KeyError) as exc:
        parser.exit(2, f'错误：{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
