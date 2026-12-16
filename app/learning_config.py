"""Read-only learning-v1 configuration and explicit, isolated runtime selection."""
from copy import deepcopy
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / 'config' / 'learning-v1.json'
PREVIEW_COOKIE = 'xunzhi_preview_sid'
NORMAL_COOKIE = 'daily_sid'
PREVIEW_DATABASE = 'learning_preview_records.sqlite3'
FIELDS = frozenset(('schema_version', 'enabled', 'content_mode', 'release_id',
    'curriculum_id', 'scope_id', 'policy_version', 'grade', 'skill_ids',
    'max_daily_items', 'review_offsets_days', 'max_optional_items'))
SKILLS = frozenset(f'S{i:02}' for i in range(1, 7))


def validate_learning_config(data):
    """Reject ambiguous types/unknown fields; validation does not approve content."""
    if not isinstance(data, dict) or set(data) != FIELDS:
        raise ValueError('学习配置字段缺失或包含未知字段，请核对learning-v1.json。')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ValueError('学习配置仅支持schema_version=1。')
    if type(data['enabled']) is not bool:
        raise ValueError('enabled必须为布尔值。')
    if data['content_mode'] not in ('preview', 'pilot'):
        raise ValueError('content_mode必须为preview或pilot。')
    if type(data['grade']) is not int or data['grade'] != 7:
        raise ValueError('首期学习配置仅支持七年级。')
    for field in ('scope_id', 'policy_version', 'release_id'):
        value = data[field]
        if field == 'release_id' and value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', value):
            raise ValueError(field + '必须是1–80位字母、数字、下划线或连字符组成的标识。')
    curriculum = data['curriculum_id']
    if curriculum is not None and (not isinstance(curriculum, str)
                                  or not curriculum.strip() or len(curriculum) > 120):
        raise ValueError('curriculum_id须为非空标识；尚未确认教材时保留null。')
    skills = data['skill_ids']
    if (not isinstance(skills, list) or not skills or any(not isinstance(s, str) for s in skills)
            or len(set(skills)) != len(skills) or not set(skills) <= SKILLS):
        raise ValueError('skill_ids须为S01–S06范围内不重复的非空列表。')
    for field, lower, upper in (('max_daily_items', 1, 20), ('max_optional_items', 0, 2)):
        if type(data[field]) is not int or not lower <= data[field] <= upper:
            raise ValueError(f'{field}须为{lower}–{upper}的整数。')
    offsets = data['review_offsets_days']
    if (not isinstance(offsets, list) or len(offsets) != 3
            or any(type(n) is not int or n <= 0 for n in offsets)
            or not offsets[0] < offsets[1] < offsets[2]):
        raise ValueError('review_offsets_days须为3个递增的正整数天数。')
    if data['enabled'] and data['content_mode'] == 'pilot' and data['release_id'] is None:
        raise ValueError('启用pilot前必须指定实际审核的release_id；配置校验不代表内容已批准。')
    return deepcopy(data)


def load_learning_config(path=None):
    """Read exactly the requested file; never create, update or silently repair it."""
    path = DEFAULT_CONFIG if path is None else Path(path)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError('学习配置无法读取或JSON无效：' + str(path)) from exc
    return validate_learning_config(data)


def validate_learning_runtime(config, db_path, *, learning_preview, root=ROOT):
    """Validate before any Storage or Library constructor can write a database."""
    config = validate_learning_config(config)
    root = Path(root).resolve()
    db_path = Path(db_path)
    if not learning_preview:
        if config['enabled'] and config['content_mode'] == 'preview':
            raise ValueError('学习preview只能通过--learning-preview使用隔离数据库运行。')
        return
    if config['content_mode'] != 'preview':
        raise ValueError('--learning-preview不能装载pilot配置。')
    expected = root / PREVIEW_DATABASE
    if expected.is_symlink() or db_path.resolve() != expected:
        raise ValueError('学习预览必须使用独立的learning_preview_records.sqlite3，拒绝写入原记录。')
    if db_path.exists():
        for name in ('learning_records.sqlite3', 'preview_records.sqlite3', 'bank_practice.sqlite3'):
            protected = root / name
            if protected.exists() and db_path.samefile(protected):
                raise ValueError('学习预览数据库与已有记录指向同一文件，拒绝启动。')


def resolve_runtime(args, *, root=ROOT):
    """Select paths without opening them or contacting a model service."""
    root = Path(root).resolve()
    config = load_learning_config(root / 'config' / 'learning-v1.json')
    preview = bool(args.learning_preview)
    if preview and (args.preview or args.local or args.legacy):
        raise ValueError('--learning-preview与--preview/--local/--legacy不能组合。')
    db_path = root / (PREVIEW_DATABASE if preview else
                      'preview_records.sqlite3' if args.preview else 'learning_records.sqlite3')
    validate_learning_runtime(config, db_path, learning_preview=preview, root=root)
    return {
        'db_path': db_path,
        'cookie_name': PREVIEW_COOKIE if preview else NORMAL_COOKIE,
        'connect_gateway': not (preview or args.preview or args.local),
        'learning_config': config,
        'library_index': root / 'learning_preview_catalog.sqlite3' if preview else None,
        'library_progress': root / 'learning_preview_bank_practice.sqlite3' if preview else None,
    }
