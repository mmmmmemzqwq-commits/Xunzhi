"""Closed, bounded ict-agent-v1 wire contracts; no cloud or publishing side effects."""
import json
import math
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from .models import QuestionRef, ArtifactRef

MAX_BYTES = 1024 * 1024
MAX_DEPTH = 32


class IctContractError(ValueError):
    def __init__(self, code, field=''):
        self.code, self.field = code, field
        super().__init__(f'{code}: {field}')


def _unique_pairs(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise IctContractError('duplicate_json_key')
        data[key] = value
    return data


def _constant(_):
    raise IctContractError('nonfinite_number')


def _bounded(value, depth=0):
    if depth > MAX_DEPTH:
        raise IctContractError('max_depth')
    if isinstance(value, float) and not math.isfinite(value):
        raise IctContractError('nonfinite_number')
    if isinstance(value, dict):
        for child in value.values(): _bounded(child, depth + 1)
    elif isinstance(value, list):
        for child in value: _bounded(child, depth + 1)


def reference_token(value):
    """Convert an input reference to its server allowlist token, not a new identity."""
    if isinstance(value, str): return value
    if isinstance(value, dict) and set(value) == {'namespace','question_id','content_hash'}:
        try: return QuestionRef.from_dict(value).token
        except ValueError: raise IctContractError('invalid_reference') from None
    if isinstance(value, dict) and set(value) == {'kind','id','version','digest'}:
        try: return ArtifactRef.from_dict(value).token
        except ValueError: raise IctContractError('invalid_reference') from None
    raise IctContractError('invalid_reference')


@lru_cache(maxsize=9)
def _validator(role):
    if role not in {f'A{i}' for i in range(9)}:
        raise IctContractError('unknown_role')
    schema = json.loads((Path(__file__).parent/'schemas'/(role+'.schema.json')).read_text('utf-8'))
    def check_local(v):
        if isinstance(v, dict):
            if '$ref' in v and not v['$ref'].startswith('#/'):
                raise IctContractError('external_schema_reference')
            for c in v.values(): check_local(c)
        elif isinstance(v, list):
            for c in v: check_local(c)
    check_local(schema)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _references(value, allowed, *, role, schema, path=()):
    """Reference locations are marked in the schema, never guessed from field names."""
    if schema.get('x-ict-reference'):
        token=reference_token(value)
        planned_input=(role=='A0' and len(path)==5 and path[:2]==('result','plan')
                       and path[-2]=='input_refs' and token.startswith('planned:'))
        if not planned_input and (token.startswith('planned:') or token not in allowed):
            raise IctContractError('unauthorized_reference','.'.join(map(str,path)))
        return
    for keyword in ('anyOf','oneOf'):
        if keyword in schema:
            for branch in schema[keyword]:
                if Draft202012Validator(branch).is_valid(value):
                    _references(value,allowed,role=role,schema=branch,path=path)
                    return
    if isinstance(value,dict):
        for key,child in value.items():
            if key in schema.get('properties',{}):
                _references(child,allowed,role=role,schema=schema['properties'][key],path=path+(key,))
    elif isinstance(value,list) and 'items' in schema:
        for i,child in enumerate(value):
            _references(child,allowed,role=role,schema=schema['items'],path=path+(i,))


def _role_checks(data):
    """Cross-field invariants which JSON Schema cannot express on its own."""
    role=data['agent_id']; result=data['result']
    if role=='A1':
        sources={reference_token(r) for r in result['source_refs']}
        pages={(p['page_number'],reference_token(p['source_ref'])) for p in result['pages']
               if p['source_ref'] is not None and p['readable_state'] in {'readable','partially_readable'}
               and reference_token(p['source_ref']) in sources}
        usable=set()
        for item in result['items']:
            if item['answer_state']!='not_provided' and not sources:
                raise IctContractError('recognition_without_source')
            if (item['question_ref'] is not None and item['answer_state'] in {'readable','blank'}
                    and item['stem_transcription'] and not item['ambiguities'] and item['source_regions']
                    and all((r['page'],reference_token(r['image_ref'])) in pages for r in item['source_regions'])):
                usable.add(reference_token(item['question_ref']))
        if any(reference_token(r) not in usable for r in result['usable_item_refs']):
            raise IctContractError('usable_recognition_not_supported')
    elif role=='A2':
        seen=set(); reliable_errors=set(); scored=[]; incomplete=False
        for item in result['items']:
            token=reference_token(item['question_ref'])
            if token in seen: raise IctContractError('duplicate_graded_question')
            seen.add(token)
            score,maximum,state=item['score_proposal'],item['max_score'],item['grading_state']
            if score is not None and (maximum is None or score>maximum or state in {'ungraded','disputed'}):
                raise IctContractError('score_not_supported')
            if score is not None and (result['rubric_ref'] is None or not item['basis_refs']):
                raise IctContractError('score_without_grading_basis')
            if state=='partial' and (not item['criterion_results'] or result['rubric_ref'] is None):
                raise IctContractError('partial_without_criteria')
            if state in {'incorrect','partial'} and item['basis_refs']: reliable_errors.add(token)
            if score is None or state in {'ungraded','disputed'}: incomplete=True
            else: scored.append(score)
        subtotal=math.fsum(scored)
        for name in ('graded_subtotal_proposal','total_score_proposal'):
            value=result[name]
            if value is not None and not math.isclose(value,subtotal,rel_tol=1e-12,abs_tol=1e-9):
                raise IctContractError('score_total_mismatch',name)
        if result['total_score_proposal'] is not None and (incomplete or not result['items'] or result['ungraded_item_refs']):
            raise IctContractError('total_with_ungraded_items')
        if any(reference_token(q) not in reliable_errors for q in result['confirmed_error_candidates']):
            raise IctContractError('unconfirmed_error_candidate')
    elif role=='A5' and result['verdict']=='pass':
        if (data['status']!='proposed' or result['reviewed_object_ref'] is None
                or result['reviewed_version'] is None or not result['checks']
                or any(c['outcome']!='pass' or not c['basis_refs'] for c in result['checks']) or result['release_blockers']):
            raise IctContractError('review_pass_without_complete_checks')
        ref=result['reviewed_object_ref']
        if (not isinstance(ref,dict) or set(ref)!={'kind','id','version','digest'}
                or ref['version']!=result['reviewed_version'] or ref['kind']!=result['object_type']):
            raise IctContractError('review_target_version_or_kind_mismatch')
    elif role=='A7':
        states={}
        for node in result['node_recommendations']:
            skill=reference_token(node['skill_ref'])
            if skill in states: raise IctContractError('duplicate_progress_node')
            states[skill]=node['suggested_state']
            if node['suggested_state'] is not None and (result['policy_ref'] is None or node['transition_rule_ref'] is None):
                raise IctContractError('progress_without_policy')
        if result['graph_data'] is not None:
            graph_skills=set()
            for node in result['graph_data']['nodes']:
                skill=reference_token(node['skill_ref']); state=node['suggested_state']
                if skill in graph_skills: raise IctContractError('duplicate_graph_node')
                graph_skills.add(skill)
                if state is not None and (skill not in states or states[skill]!=state):
                    raise IctContractError('graph_state_without_matching_recommendation')


def validate_output(raw, *, expected_agent, expected_task_id, allowed_evidence_refs):
    if not isinstance(raw, str): raise IctContractError('invalid_raw_type')
    try:
        if len(raw.encode('utf-8')) > MAX_BYTES: raise IctContractError('max_bytes')
        data = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_constant)
    except (ValueError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, IctContractError): raise
        raise IctContractError('invalid_json') from None
    _bounded(data)
    validator = _validator(expected_agent)
    error = next(validator.iter_errors(data), None)
    if error is not None:
        # Never include jsonschema's message/instance: they may contain private data.
        raise IctContractError('schema', '.'.join(map(str,error.absolute_path)))
    if data['task_id'] != expected_task_id: raise IctContractError('task_mismatch','task_id')
    _references(data, allowed_evidence_refs, role=expected_agent, schema=validator.schema)
    _role_checks(data)
    return data
