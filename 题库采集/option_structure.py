"""选项结构：无损解析、诊断与校验。

本模块只处理文本，不读写数据库、不渲染页面。设计原则：
- 不丢弃任何未归属到选项的文本，一律放进 `unconsumed` 并给出 issue；
- 只在证据充分时修复标签（同形字符、小写、藏在数学片段里的标签、首段即 A）；
- 无法证明的损坏记录进入待校对，而不是猜出内容。
"""
import html
import re

VERSION = 1
LABELS = 'ABCDEFGH'

# 阻断性 issue：命中即不得进入练习池。
STRUCTURE_FLAGS = (
    'option_label_gap',
    'option_duplicate_label',
    'option_out_of_order',
    'option_empty_text',
    'option_labels_missing',
    'unconsumed_option_text',
    'option_boundary_needs_review',
    'cross_field_options_needs_review',
    'option_count_needs_review',
    'answer_option_mismatch',
)

# 西里尔字母里外观与拉丁大写完全相同的几个，用于还原被错录成同形字符的标签。
_HOMOGLYPH = {'\u0410': 'A', '\u0412': 'B', '\u0421': 'C', '\u0415': 'E'}

# 受保护片段：图片、链接、HTML 标签、数学环境。标签识别必须跳过它们。
_PROTECT = re.compile(
    r'!\[[^\]\n]*\]\([^)\n]*\)'
    r'|<[A-Za-z/][^>\n]{0,200}>'
    r'|\[[^\]\n]*\]\([^)\n]*\)'
    r'|\\includegraphics(?:\[[^\]\n]*\])?\{[^}\n]*\}',
    re.I)
_MATH = re.compile(r'(?<!\\)\$\$[\s\S]*?(?<!\\)\$\$|(?<!\\)\$[^$]*?(?<!\\)\$')

_STD_LABEL = re.compile(r'(?<![A-Za-z])([A-Ha-h\u0410\u0412\u0421\u0415])[ \t]*[.．、:：][ \t]*')
_DOLLAR_CDOT = re.compile(r'(?<![A-Za-z])([A-H])\s*\$\s*\\cdot\s*')
_BARE_CDOT = re.compile(r'(?<![A-Za-z])([A-H])\s*\\cdot\s*')
_MATH_CDOT_LABEL = re.compile(r'\$[ \t]*(?:\\mathrm\{([A-H])\}|([A-H]))[ \t]*\\cdot[ \t]*\$[ \t]*')
_MATH_PUNCT_LABEL = re.compile(r'\$[ \t]*(?:\\mathrm\{([A-H])\}|([A-H]))[ \t]*\$[ \t]*[.．、:：\-－—·][ \t]*')
_BARE_LETTER_LINE = re.compile(r'(?m)^[ \t]*([A-H])[ \t]*$')
_CMATH_LABEL = re.compile(r'\\mathrm\{([A-H])\}\s*\\cdot\s*')
_TRAILING_FRAGMENT = re.compile(r'(?<![A-Za-z0-9])([A-Ha-h\u0410\u0412\u0421\u0415])[.．、:：]\s*$')
_STRAY_STEM_LINE = re.compile(r'^[ \t]*([A-H])[.．、:：]\s*\S')
_NUMBERING_ONLY = re.compile(r'^(?:[（(]\s*\d{1,2}\s*[)）]\s*)+$')
_NUMBERING_LIST = re.compile(r'^\d{1,2}(?:\s*[、,，]\s*\d{1,2})+$')
_HEAD_LETTER = re.compile(r'^([A-H])[ \t]+(.+)$', re.S)
_PROMPT_TAIL = ('的是', '中', '是', '的', '为', '：', ':', '？', '?', '）', ')', '。')
_PLACEHOLDER_ONLY = re.compile(r'^(?:\s|<ImageHere>|<image>|\[ImageHere\])+$', re.I)
_PROMPT_HEAD = re.compile(r'^(下列|以下|下述|其中)')


def _clean(raw):
    if raw is None or raw == 'null':
        return ''
    if isinstance(raw, (list, tuple)):
        raw = '\n'.join(_clean(part) for part in raw if _clean(part))
    elif isinstance(raw, dict):
        raw = ' '.join(str(value) for value in raw.values())
    elif not isinstance(raw, str):
        raw = str(raw)
    value = html.unescape(raw).replace('\r\n', '\n')
    # 少数记录把换行转义成字面量 `\n` 存进字段，导致后续标签全部被当成正文。
    value = re.sub(r'\\r\\n', '\n', value)
    value = re.sub(r'\\n(?=\\n)', '\n', value)
    value = re.sub(r'\\n(?=[A-Ha-h][.．、:：])', '\n', value)
    value = re.sub(r'\\n(?=[A-Ha-h][ \t]+\S)', '\n', value)
    return value.strip()



def _spans(pattern, value):
    return [(m.start(), m.end()) for m in pattern.finditer(value)]


def _inside(position, spans):
    return any(a <= position < b for a, b in spans)


def _at_line_start(value, position):
    i = position
    while i > 0 and value[i - 1] in ' \t':
        i -= 1
    return i == 0 or value[i - 1] in '\r\n'


def unwrap_math_labels(raw):
    """把 `$\\mathrm{D}\\cdot \\frac{1}{a^2}$` 一类的标签还原成 `D. $\\frac{1}{a^2}$`。

    只在数学片段里出现单字母 `\\mathrm{X}` 且紧跟 `\\cdot` 时动手，并记录依据。
    """
    repeats = 0
    repairs = []
    while repeats < 5:
        repeats += 1
        changed = False
        pieces = []
        last = 0
        for a, b in _spans(_MATH, raw):
            if raw.startswith('$$', a):
                continue
            inner = raw[a:b]
            found = _CMATH_LABEL.search(inner)
            if not found:
                continue
            before = inner[1:found.start()]
            after = inner[found.end():-1]
            pieces.append(raw[last:a])
            if before.strip():
                pieces.append('$' + before.rstrip() + '$ ')
            pieces.append(found.group(1) + '. ')
            if after.strip():
                pieces.append('$' + after.strip() + '$')
            last = b
            repairs.append({'kind': 'cmath_label', 'letter': found.group(1),
                            'evidence': inner[:found.end()]})
            changed = True
        pieces.append(raw[last:])
        raw = ''.join(pieces)
        if not changed:
            break
    return raw, repairs


def _find_labels(raw, profile, repairs):
    protected = _spans(_PROTECT, raw)
    math_spans = _spans(_MATH, raw)
    found = []

    def add(letter, start, end, kind, math_wrapped=False):
        inside_math = _inside(start, math_spans)
        if inside_math and not (math_wrapped and any(a == start for a, _ in math_spans)):
            return
        if _inside(start, protected):
            return
        found.append({'letter': letter, 'start': start, 'end': end, 'kind': kind})

    for m in _STD_LABEL.finditer(raw):
        letter = m.group(1)
        position = m.start()
        if letter.islower():
            if not _at_line_start(raw, position):
                continue
            add(letter.upper(), position, m.end(), 'lowercase_label')
            continue
        if letter in _HOMOGLYPH:
            add(_HOMOGLYPH[letter], position, m.end(), 'homoglyph_label')
            continue
        if (not m.group(0)[-1].isspace() and m.end() < len(raw)
                and raw[m.end()].isascii() and raw[m.end()].isalpha()):
            # `A.B` 这类紧贴字母的点号更像缩写，不当标签。
            continue
        add(letter, position, m.end(), None)

    for m in _MATH_CDOT_LABEL.finditer(raw):
        add(m.group(1) or m.group(2), m.start(), m.end(), 'cmath_label', math_wrapped=True)
    for m in _MATH_PUNCT_LABEL.finditer(raw):
        add(m.group(1) or m.group(2), m.start(), m.end(), 'cmath_label', math_wrapped=True)

    for m in _DOLLAR_CDOT.finditer(raw):
        add(m.group(1), m.start(), m.end(), 'cmath_label')
    for m in _BARE_CDOT.finditer(raw):
        add(m.group(1), m.start(), m.end(), 'cmath_label')

    for m in _BARE_LETTER_LINE.finditer(raw):
        add(m.group(1), m.start(), m.end(), 'bare_letter_label')

    found.sort(key=lambda item: (item['start'], item['end']))
    unique = []
    for item in found:
        if unique and item['start'] < unique[-1]['end']:
            continue
        unique.append(item)
    for item in unique:
        if item['kind']:
            repairs.append({'kind': item['kind'], 'letter': item['letter'],
                            'evidence': raw[max(0, item['start'] - 10):item['end'] + 10]})
    return unique


def _promotable_head(head, letters, profile):
    """判定首段正文是否可以作为 A。返回 (是否可提升, 理由)。"""
    if profile != 'cmm-options':
        return False, 'profile_rejects_head_repair'
    if not head:
        return False, 'no_head'
    if letters[:3] != ['B', 'C', 'D']:
        return False, 'labels_not_BCD'
    if len(head) > 80:
        return False, 'head_too_long'
    if _NUMBERING_ONLY.match(head) or _NUMBERING_LIST.match(head):
        return False, 'head_is_figure_numbering'
    if head.endswith(_PROMPT_TAIL):
        return False, 'head_reads_like_prompt'
    if _PROMPT_HEAD.match(head):
        return False, 'head_reads_like_prompt'
    if '（ ）' in head or '( )' in head:
        return False, 'head_is_prompt_marker'
    if re.search(r'<imagehere>|<image>|\[imagehere\]', head, re.I) and not _PLACEHOLDER_ONLY.match(head):
        return False, 'head_mixes_placeholder_and_text'
    if re.search(r'(?<![A-Za-z])([A-H])[.．、:：]', head):
        return False, 'head_has_label'
    return True, 'strict_BCD_sequence'


def parse_options(raw, *, profile='generic'):
    """返回 options / issues / unconsumed / repairs / labels，不修改输入。"""
    source = _clean(raw)
    if not source:
        return {'options': [], 'issues': [], 'unconsumed': [], 'repairs': [], 'labels': []}

    source, repairs = unwrap_math_labels(source)
    labels = _find_labels(source, profile, repairs)
    issues, unconsumed, options = [], [], []

    if not labels:
        if source.strip():
            issues.append('option_labels_missing')
            unconsumed.append(source.strip())
        return {'options': [], 'issues': issues, 'unconsumed': unconsumed,
                'repairs': repairs, 'labels': []}

    head = source[:labels[0]['start']].strip()
    letters = [item['letter'] for item in labels]
    if head:
        # `A 5` 这种漏写分隔符的 A 标签，只在首段且后续严格为 B、C、D 时认定。
        loose = _HEAD_LETTER.match(head)
        if loose and loose.group(1) == 'A' and letters[:3] == ['B', 'C', 'D'] and profile == 'cmm-options':
            options.append({'id': 'A', 'text': loose.group(2).strip()})
            repairs.append({'kind': 'head_letter_label', 'letter': 'A', 'evidence': head})
        else:
            promoted, reason = _promotable_head(head, letters, profile)
            if promoted:
                options.append({'id': 'A', 'text': head})
                repairs.append({'kind': 'head_as_A', 'letter': 'A', 'reason': reason,
                                'evidence': head})
            else:
                unconsumed.append(head)
                issues.append('unconsumed_option_text')
                issues.append('option_boundary_needs_review')

    for index, item in enumerate(labels):
        end = labels[index + 1]['start'] if index + 1 < len(labels) else len(source)
        text = source[item['end']:end].strip()
        options.append({'id': item['letter'], 'text': text})

    if len(options) >= 2 and profile == 'cmm-options':
        fragment = _TRAILING_FRAGMENT.search(options[-1]['text'])
        if fragment:
            unconsumed.append(fragment.group(0))
            options[-1]['text'] = options[-1]['text'][:fragment.start()].strip()
            repairs.append({'kind': 'trailing_label_fragment', 'letter': fragment.group(1),
                            'evidence': fragment.group(0)})
            issues.append('option_boundary_needs_review')
    if len(options) >= 2 and not options[-1]['text'] and labels[-1]['kind'] == 'lowercase_label':
        # 末尾一个没有正文的小写标签只是 OCR 残片，不是第五个选项。
        dropped = options.pop()
        unconsumed.append(dropped['id'].lower() + '.')
        repairs.append({'kind': 'trailing_label_fragment', 'letter': dropped['id'],
                        'evidence': dropped['id'].lower() + '.'})
        labels = labels[:-1]
        issues.append('option_boundary_needs_review')

    ids = [o['id'] for o in options]
    if len(set(ids)) != len(ids):
        issues.append('option_duplicate_label')
    order = [LABELS.index(i) for i in ids if i in LABELS]
    if order != sorted(order):
        issues.append('option_out_of_order')
    if ids and ids[0] != 'A':
        issues.append('option_label_gap')
    if order and order != list(range(order[0], order[0] + len(order))):
        issues.append('option_label_gap')
    if any(not o['text'] for o in options):
        issues.append('option_empty_text')
    if options and (len(options) == 1 or (order and max(order) + 1 > len(options))):
        issues.append('option_count_needs_review')

    return {'options': options, 'issues': list(dict.fromkeys(issues)),
            'unconsumed': unconsumed, 'repairs': repairs, 'labels': letters}


def validate_option_structure(stem, options, answer, *, profile='generic', question_type='choice'):
    """独立校验：不信任调用方传入的 status，只按内容判断。"""
    issues = []
    options = [o for o in (options or []) if isinstance(o, dict)]
    ids = [str(o.get('id') or '') for o in options]
    texts = [str(o.get('text') or '') for o in options]

    if len(set(ids)) != len(ids) or any(not i for i in ids):
        issues.append('option_duplicate_label')
    if any(not t.strip() for t in texts):
        issues.append('option_empty_text')

    order = [LABELS.index(i) for i in ids if i in LABELS]
    if order != sorted(order):
        issues.append('option_out_of_order')
    if ids and ids[0] != 'A':
        issues.append('option_label_gap')
    if order and order != list(range(order[0], order[0] + len(order))):
        issues.append('option_label_gap')

    if options:
        if len(options) == 1:
            issues.append('option_count_needs_review')
        elif order and max(order) + 1 > len(options):
            issues.append('option_count_needs_review')

        letters = re.sub(r'[\s,，、;；/]', '', (answer or '').strip())
        if not letters or any(letter not in ids for letter in letters):
            issues.append('answer_option_mismatch')

    if profile == 'cmm-options' and stem:
        lines = [line for line in stem.split('\n') if line.strip()]
        stray = [line for line in lines if _STRAY_STEM_LINE.match(line)]
        if len(stray) >= 2 or (stray and stray[-1] is lines[-1]):
            issues.append('cross_field_options_needs_review')

    return list(dict.fromkeys(issues))


def structure_check(issues):
    """规范题目里的结构检查字段。verified 只代表结构通过，不代表答案审核通过。"""
    blocking = [issue for issue in dict.fromkeys(issues) if issue in STRUCTURE_FLAGS]
    return {'version': VERSION,
            'status': 'needs_review' if blocking else 'verified',
            'issues': blocking}


def legacy_split(raw):
    """NORMALIZER_VERSION <= 5 的切分行为，仅供审计对比基线，不参与生产解析。"""
    value = _clean(raw)
    spans = _spans(_MATH, value)
    starts = [m for m in re.finditer(r'(?<![A-Za-z])([A-H])[.．、:：]\s*', value)
              if not _inside(m.start(), spans)]
    return [{'id': m[1], 'text': value[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(value)].strip()}
            for i, m in enumerate(starts)]


def legacy_audit(raw):
    """把旧切分结果折算成与 parse_options 相同的诊断形状。"""
    value = _clean(raw)
    options = legacy_split(value)
    ids = [o['id'] for o in options]
    spans = _spans(_MATH, value)
    starts = [m for m in re.finditer(r'(?<![A-Za-z])([A-H])[.．、:：]\s*', value)
              if not _inside(m.start(), spans)]
    issues = []
    unconsumed = []
    if value.strip() and not ids:
        issues.append('option_labels_missing')
        unconsumed.append(value.strip())
    if ids and ids != list(LABELS[:len(ids)]):
        issues.append('option_label_gap')
    if len(set(ids)) != len(ids):
        issues.append('option_duplicate_label')
    if any(not o['text'] for o in options):
        issues.append('option_empty_text')
    if starts and starts[0].group(1) != 'A':
        head = value[:starts[0].start()]
        if head.strip():
            unconsumed.append(head.strip())
            issues.append('unconsumed_option_text')
    return {'options': options, 'issues': issues, 'unconsumed': unconsumed,
            'repairs': [], 'labels': ids}


