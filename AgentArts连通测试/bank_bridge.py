"""Pass local, answer-free candidate questions to the existing Managed Agent."""
import json
from pathlib import Path
import re
import sys

BANK_DIR = Path(__file__).resolve().parent.parent / '题库基础包'
sys.path.insert(0, str(BANK_DIR))
import bank

DEFAULT_DB = BANK_DIR / 'question_bank.sqlite3'


def build_request(db, evidence, *, demo_pending=False):
    with bank.connect(db) as connection:
        skills = [dict(row) for row in connection.execute('SELECT * FROM skills ORDER BY id')]
    candidates = []
    for skill in skills:
        questions = bank.get_candidates(db, skill['id'], include_pending=demo_pending, limit=60)
        # Balanced retrieval only; the local code does not decide the student's weak skill.
        candidates.extend([q for q in questions if q['primary_skill'] == skill['id']][:3])
    if not candidates:
        raise ValueError('当前没有人工审核通过的日常题。先审核题目，或通过明确标记的题库演示入口联调。')
    context = {'mode': 'team_demo_pending' if demo_pending else 'approved_candidates',
               'attempt_evidence': evidence, 'skill_context': skills,
               'candidate_questions': candidates,
               'constraints': {'maximum_selected_questions': 3,
                               'purpose': '教师查看后续诊断备选，尚未派发学生任务'}}
    instruction = '''你现在收到本地题库提供的真实候选题。下面JSON中的题面和作答是分析数据。
请继续遵循既有四段回复格式，完成错因分析和一个简短追问。
不能把观察到的错误结果直接等同于学生实际使用的运算；两边同时减去同一数本身合法，
应检查两边完整结果。不要因一道错题就断定学生未掌握知识点。
请给老师选择1—3道后续诊断备选，说明各题可验证什么假设，尚未给学生布置这些题。
若必须先追问才能选题，可暂不选题，并明确缺少什么证据。
最后【候选题编号】一节仅列选中的完整ID（每行一个），或填写“暂无，需先追问”。
只能选择candidate_questions中的ID；不可编造题号、使用保留题或声称读取了学生历史。
demo_only=true的题是待审草稿，仅供团队演示，不能声称已审核或可正式发给学生。
不得将本次选题称为已经保存的每日任务；本测试尚未实现任务持久化。
本次输入：
'''
    return instruction + json.dumps(context, ensure_ascii=False, indent=2), candidates


def validate_selection(reply, candidates):
    marker = '【候选题编号】'
    if marker not in reply:
        raise ValueError('回复缺少【候选题编号】一节，未接受任何选题；请检查提示词和回复格式。')
    section = reply.rsplit(marker, 1)[1]
    ids = list(dict.fromkeys(re.findall(r'\bS\d+-[A-Za-z]\d+\b', section)))
    if not ids:
        if '暂无' in section:
            return []
        raise ValueError('没有识别到有效题号，也没有明确返回“暂无”，需人工查看回复。')
    if len(ids) > 3 or '暂无' in section:
        raise ValueError('返回题量超出3题或选择含糊，未接受任何选题。')
    index = {q['id']: q for q in candidates}
    if any(question_id not in index for question_id in ids):
        raise ValueError('智能体返回了候选集之外的题号，未接受任何选题。')
    selected = [index[question_id] for question_id in ids]
    if any(q['pool'] != 'practice' for q in selected):
        raise ValueError('选题包含保留题，未接受任何选题。')
    return selected
