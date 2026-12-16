"""题目可用性判定：明确不能正常作答的题不进题库，只留在剔除清单里。

判定只看"能不能用"，不看"够不够好"：缺解析、公式排版待校对、题图位置待核对
这类仍然可以正常作答的问题留在题库里，继续由校对标记提示。
"""
from option_structure import STRUCTURE_FLAGS

# 命中即无法正常作答：没有答案、题图缺失、答案冲突、选项结构损坏。
UNUSABLE_FLAGS = frozenset(STRUCTURE_FLAGS) | frozenset({
    'missing_answer',
    'missing_image',
    'unresolved_image_placeholder',
    'conflicting_answers',
    'invalid_options',
})

CHOICE_LIKE = ('choice', 'multiple_choice', 'judgment')

REASON_LABELS = {
    'empty_stem': '题干为空',
    'missing_answer': '没有答案',
    'structure_needs_review': '选项结构待校对',
    'options_less_than_two': '选项不足两个',
    'missing_image': '题图缺失',
    'unresolved_image_placeholder': '题图引用缺失',
    'conflicting_answers': '同题答案冲突',
    'invalid_options': '选项结构异常',
}


def unusable_reasons(q):
    """返回该题不能正常使用的原因；空列表表示可以留在题库。"""
    reasons = []
    if not (q.get('stem') or '').strip():
        reasons.append('empty_stem')
    if not (q.get('answer') or '').strip():
        reasons.append('missing_answer')
    check = q.get('structure_check') or {}
    if check.get('status') != 'verified':
        reasons.append('structure_needs_review')
    reasons.extend(sorted(set(q.get('quality_flags') or []) & UNUSABLE_FLAGS))
    if q.get('question_type') in CHOICE_LIKE and len(q.get('options') or []) < 2:
        reasons.append('options_less_than_two')
    return sorted(set(reasons))


def usable(q):
    return not unusable_reasons(q)
