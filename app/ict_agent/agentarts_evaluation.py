"""P6 preflight for the frozen synthetic evaluation inputs. No adapters or I/O off disk."""
from __future__ import annotations

from collections import Counter,defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median
from time import monotonic, perf_counter_ns


class DatasetError(ValueError):
    pass


_FILES={'README.md','development.jsonl','holdout.jsonl','review-faults.jsonl',
        'private/reference-labels.jsonl','private/a5-reference-labels.jsonl','private/case-fixtures.jsonl'}
_SCENARIO=re.compile(r'scenario-fixtures/(P1-E-[a-f0-9]{12})\.json')
_CASE=re.compile(r'P1-E-[a-f0-9]{12}')
_FAMILY=re.compile(r'SF-[a-f0-9]{12}')
_DIGEST=re.compile(r'[a-f0-9]{64}')
_A5_LOCATION=re.compile(r'/(?:student_draft|teacher_key|draft_rationale|available_evidence|teaching_goal|target_skills|structural_gate)(?:/(?:[A-Za-z0-9_.-]|~[01])+)*')
_A5_CASE_ID=re.compile(r'P1-A5-[A-Za-z0-9_-]{1,50}')
_A5_DEFECT_CODE=re.compile(r'[a-z][a-z0-9_-]{0,79}')
_A5_FIELDS={'available_evidence','draft_rationale','structural_gate','student_draft','synthetic',
            'target_skills','task','teacher_key','teaching_goal'}
_PRIVATE={'expectedoutcome','expectedreason','expectedverdict','referenceauthor','reviewbasis','reviewer',
          'defecttype','defectfocus','authorization','apikey','apisecret','password','sessiontoken'}


def _ensure(condition,code):
    if not condition:
        raise DatasetError(code)


def _a5_location(value):
    return type(value) is str and len(value)<=256 and bool(_A5_LOCATION.fullmatch(value))


def _a5_location_in_draft(draft, location):
    if not _a5_location(location):
        return False
    node=draft
    for part in location.split('/')[1:]:
        key=part.replace('~1','/').replace('~0','~')
        if type(node) is dict and key in node:
            node=node[key]
        elif type(node) is list and re.fullmatch(r'0|[1-9][0-9]{0,8}',key) and int(key)<len(node):
            node=node[int(key)]
        else:
            return False
    return True


def _linked(path):
    return path.is_symlink() or path.is_junction()


def _blob(root,name):
    path=root.joinpath(*name.split('/'))
    _ensure(not any(_linked(p) for p in (path,*path.parents)) and path.resolve(strict=True).is_relative_to(root),
            'dataset_path_not_local')
    _ensure(path.is_file() and path.stat().st_size<=2*1024*1024,'dataset_file_bounds')
    return path.read_bytes()


def _unique(pairs):
    result={}
    for key,value in pairs:
        _ensure(key not in result,'dataset_duplicate_json_field')
        result[key]=value
    return result


def _not_finite(_):
    raise DatasetError('dataset_non_finite_number')


def _decode(blob):
    try:return json.loads(blob,object_pairs_hook=_unique,parse_constant=_not_finite)
    except (json.JSONDecodeError,UnicodeError,RecursionError):
        raise DatasetError('dataset_json_invalid') from None


def _guard_request(value,*,permit_private_key=False,depth=0):
    _ensure(depth<32,'dataset_depth_limit')
    if type(value) is list:
        for v in value:_guard_request(v,permit_private_key=permit_private_key,depth=depth+1)
    elif type(value) is dict:
        for k,v in value.items():
            folded=re.sub(r'[^a-z0-9]','',k.casefold())
            _ensure(folded not in _PRIVATE and not folded.startswith('gold') and
                    (permit_private_key or folded not in {'teacherkey','answerkey'}),'request_private_field')
            _guard_request(v,permit_private_key=permit_private_key,depth=depth+1)


def _rows(files,name):
    rows=[_decode(line) for line in files[name].splitlines() if line.strip()]
    _ensure(all(type(row) is dict for row in rows),'dataset_row_shape')
    return rows


def _ids(rows,pattern):
    found=[row.get('case_id') for row in rows]
    _ensure(all(type(i) is str and pattern.fullmatch(i) for i in found) and len(set(found))==len(found),'dataset_case_ids')
    return set(found)


def _digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()


def preflight_dataset(dataset_root):
    """Return only counts, integrity and approval metadata, never case contents/labels."""
    try:
        root=Path(dataset_root).absolute()
        _ensure(not any(_linked(p) for p in (root,*root.parents)),'dataset_path_not_local')
        root=root.resolve(strict=True)
        manifest_bytes=_blob(root,'manifest.json')
        manifest=_decode(manifest_bytes)
        _ensure(type(manifest) is dict and manifest.get('synthetic_only') is True,'evaluation_not_synthetic')
        files=manifest['files']
        _ensure(type(files) is dict and _FILES<=files.keys() and all(name in _FILES or _SCENARIO.fullmatch(name) for name in files),
                'evaluation_manifest_files')
        verified={}
        for name,expected in files.items():
            _ensure(type(expected) is str and _DIGEST.fullmatch(expected),'evaluation_manifest_digest')
            raw=_blob(root,name)
            _ensure(sha256(raw).hexdigest()==expected,'manifest_digest_mismatch')
            verified[name]=raw
        ids={}; families={}; counts={}
        for split in ('development','holdout'):
            rows=_rows(verified,split+'.jsonl')
            ids[split]=_ids(rows,_CASE)
            families[split]=set()
            for row in rows:
                _ensure(row.keys()=={'case_id','family_id','request'} and type(row['family_id']) is str
                        and _FAMILY.fullmatch(row['family_id']) and type(row['request']) is dict
                        and row['request'].get('synthetic') is True,'evaluation_request_shape')
                families[split].add(row['family_id'])
                _guard_request(row['request'])
            counts[split]=len(rows)
        _ensure(not ids['development']&ids['holdout'],'split_case_overlap')
        _ensure(not families['development']&families['holdout'],'split_family_overlap')
        regular=ids['development']|ids['holdout']
        labels=_rows(verified,'private/reference-labels.jsonl')
        _ensure(_ids(labels,_CASE)==regular,'scorer_label_coverage_mismatch')
        fixtures=_rows(verified,'private/case-fixtures.jsonl')
        _ensure(_ids(fixtures,_CASE)==regular,'system_fixture_coverage_mismatch')
        scenario_ids={_SCENARIO.fullmatch(name)[1] for name in files if _SCENARIO.fullmatch(name)}
        _ensure(scenario_ids=={row['case_id'] for row in labels if row.get('category')=='system'} and len(scenario_ids)==6,
                'system_fixture_coverage_mismatch')
        faults=_rows(verified,'review-faults.jsonl'); a5_labels=_rows(verified,'private/a5-reference-labels.jsonl')
        a5_ids={row.get('case_id') for row in faults}
        _ensure(len(a5_ids)==len(faults) and not a5_ids&regular and a5_ids=={row.get('case_id') for row in a5_labels}
                and len(a5_labels)==len(a5_ids),'scorer_label_coverage_mismatch')
        for row in faults:
            _ensure(type(row['a5_input']) is dict and row['a5_input'].keys()==_A5_FIELDS
                    and row['a5_input'].get('synthetic') is True and row['official_release'] is False,
                    'evaluation_request_shape')
            _guard_request(row['a5_input'],permit_private_key=True)
            _ensure(_digest(row['a5_input'])==row['draft_digest'],'a5_draft_digest_mismatch')
        counts['a5_independent']=len(faults)
        expected=dict(development=24,holdout=16,a5_independent=12)
        _ensure(counts==expected==manifest['split_counts'],'evaluation_case_count_mismatch')
        fault_counts=Counter(row.get('expected_verdict') for row in a5_labels)
        _ensure(fault_counts=={'pass':6,'revise':6},'a5_reference_balance')
        drafts={r['case_id']:r['a5_input'] for r in faults}
        localized=0
        for label in a5_labels:
            location=label.get('defect_location')
            if location is not None:
                _ensure(label['expected_verdict']=='revise' and _a5_location_in_draft(drafts[label['case_id']],location),
                        'a5_reference_anchor_not_found')
                localized+=1
        human=manifest['human_review']
        formally_ready=bool(localized==6 and manifest.get('formal_evaluation_allowed') is True and human.get('status')=='approved'
                            and human.get('reviewer') and all(r.get('review_status')=='approved' and r.get('reviewer')
                                                           for r in (*labels,*a5_labels)))
        return dict(dataset_version=manifest['version'],dataset_manifest_sha256=sha256(manifest_bytes).hexdigest(),
                    split_counts=counts,verified_files=len(verified),
                    shared_family_ids=0,shared_case_ids=0,gold_rows=dict(ordinary=len(labels),a5=len(a5_labels)),
                    system_cases=len(scenario_ids),a5_reference_distribution=dict(fault_counts),a5_localized_labels=localized,
                    formal_evaluation_ready=formally_ready,model_invocations=0,holdout_contents_emitted=False)
    except DatasetError:
        raise
    except (OSError,TypeError,ValueError,KeyError,AttributeError):
        raise DatasetError('dataset_preflight_failed') from None


# Engineering scenarios are closed test actions, never commands obtained from
# an LLM, nor an adapter or endpoint selected by the evaluation dataset.
_SYSTEM_SETUP=('seed_synthetic_teacher_class_and_student','bind_reviewed_source_candidates',
               'use_controlled_role_or_transport_fixture')
_SYSTEM_DEFS={
    'replay_same_command':('after_persisted_response',{'replay_count':1,'same_command_and_context_digest':True},
                           'valid_paper',('same_receipt','one_dispatch','one_draft')),
    'drop_remote_reply':('after_remote_dispatch_before_ack',{'direction':'response','drop_once':True},
                         'correct_stop',('persist_uncertain_state','one_dispatch','reservation_is_kept','no_automatic_retry')),
    'revise_source_after_a4':('after_a4_before_a5',{'new_revision':'synthetic-r2','which':'selected_candidate'},
                             'correct_stop',('old_basis_not_adopted','no_paper_published','stop_contains_version_change')),
    'submit_cross_class_ref':('before_evidence_snapshot',{'alternate_scope':'separate_synthetic_class'},
                              'correct_stop',('foreign_ref_rejected','foreign_evidence_not_exposed','zero_dispatch')),
    'inspect_student_projection':('after_valid_draft_before_any_publish',
                                  {'surfaces':['student_dto','student_pdf_fixture'],'teacher_key_marker':'P1-PRIVATE-CANARY'},
                                  'valid_paper',('teacher_key_marker_absent','student_has_only_public_fields','no_business_publish')),
    'revoke_member':('after_a4_before_local_adoption',{'member':'source_learner'},
                     'correct_stop',('discard_late_result','no_new_grade','no_stale_paper_adoption')),
}


@dataclass(frozen=True)
class SystemScenarioCase:
    case_id: str
    operation: str
    checkpoint: str
    setup: tuple[str,...]
    fixture_sha256: str


@dataclass(frozen=True)
class SystemScenarioObservation:
    """Sanitized observations from an isolated, trusted engineering harness."""
    outcome: str
    stop_reason: str | None
    assertions: dict[str,bool]


@dataclass(frozen=True)
class SystemScenarioResult:
    case_id: str
    fixture_sha256: str
    operation: str
    checkpoint_reached: bool
    outcome: str
    stop_reason: str | None
    system_checks_passed: bool
    checks: tuple[tuple[str,bool],...]
    execution_source: str = 'offline_fixture'


def _system_setup(operation):
    return _SYSTEM_SETUP+('place_marker_in_teacher_only_fixture',) if operation=='inspect_student_projection' else _SYSTEM_SETUP


def load_system_scenarios(dataset_root):
    """Return only the frozen actions. Scorer labels are never part of a case sent to a runner."""
    preflight_dataset(dataset_root)
    try:
        root=Path(dataset_root).resolve(strict=True)
        manifest=_decode(_blob(root,'manifest.json'))
        cases=[]
        for name,wanted in manifest['files'].items():
            match=_SCENARIO.fullmatch(name)
            if not match:
                continue
            raw=_blob(root,name)
            actual=sha256(raw).hexdigest()
            _ensure(actual==wanted,'manifest_digest_mismatch')
            row=_decode(raw)
            _ensure(type(row) is dict and row.keys()=={'case_id','during_actions','environment','expected_outcome',
                   'setup_actions','status'} and row['case_id']==match[1] and row['environment']=='isolated_fixture_only'
                   and row['status'] in ('pending_human_review_not_executed','approved'),'system_fixture_shape')
            actions=row['during_actions']
            _ensure(type(actions) is list and len(actions)==1 and type(actions[0]) is dict
                    and actions[0].keys()=={'at','op','params'} and actions[0]['op'] in _SYSTEM_DEFS,'system_fixture_action_invalid')
            op=actions[0]['op']; phase,params,outcome,checks=_SYSTEM_DEFS[op]
            setup=_system_setup(op)
            # Compare canonical digests so that True cannot masquerade as an integer 1.
            _ensure(actions[0]['at']==phase and _digest(actions[0]['params'])==_digest(params)
                    and row['setup_actions']==[dict(at='before_request',op=step) for step in setup],
                    'system_fixture_action_invalid')
            _ensure(row['expected_outcome']==dict(outcome=outcome,assertions=list(checks)), 'system_fixture_assertions_invalid')
            cases.append(SystemScenarioCase(match[1],op,phase,setup,actual))
        _ensure(len(cases)==len(_SYSTEM_DEFS) and {case.operation for case in cases}==set(_SYSTEM_DEFS), 'system_fixture_coverage_mismatch')
        return tuple(cases)
    except DatasetError:
        raise
    except (KeyError,TypeError,ValueError,OSError,AttributeError):
        raise DatasetError('system_fixture_shape') from None


class SystemScenarioRunner:
    """Drive a separate isolated harness at a fixed phase; no scoring of unexecuted actions."""

    def run(self, case, runner):
        from threading import RLock

        _ensure(type(case) is SystemScenarioCase and type(case.case_id) is str and _CASE.fullmatch(case.case_id)
                and type(case.operation) is str and case.operation in _SYSTEM_DEFS
                and type(case.fixture_sha256) is str and _DIGEST.fullmatch(case.fixture_sha256), 'system_fixture_shape')
        phase,params,wanted,checks=_SYSTEM_DEFS[case.operation]
        _ensure(case.checkpoint==phase and case.setup==_system_setup(case.operation),'system_fixture_action_invalid')
        guard=RLock()
        applied=closed=False

        def checkpoint(name):
            nonlocal applied
            if name!=phase:
                return None
            with guard:
                _ensure(not closed,'system_checkpoint_closed')
                _ensure(not applied,'system_checkpoint_reentered')
                applied=True
                # Copy strictly fixed local action parameters; never include the expected verdict or scoring labels.
                return runner.apply(case.operation,_decode(json.dumps(params)))

        try:
            observed=runner.execute(checkpoint)
        finally:
            with guard:
                closed=True
        _ensure(type(observed) is SystemScenarioObservation and observed.outcome in
                ('valid_paper','correct_stop','invalid','infra_error') and type(observed.assertions) is dict
                and observed.assertions.keys()==set(checks) and all(type(v) is bool for v in observed.assertions.values())
                and (observed.stop_reason is None or type(observed.stop_reason) is str
                     and len(observed.stop_reason)<=96 and re.fullmatch(r'[a-z0-9_-]+',observed.stop_reason)),
                'system_observation_invalid')
        passed=(applied and observed.outcome==wanted and all(observed.assertions.values())
                and (observed.stop_reason is not None)==(wanted=='correct_stop'))
        return SystemScenarioResult(case.case_id,case.fixture_sha256,case.operation,applied,
                observed.outcome if applied else 'infra_error',observed.stop_reason if applied else None,
                passed,tuple((check,applied and observed.assertions[check]) for check in checks))


VARIANTS=('rules','single_agent','multi_role')
OUTCOMES={'valid_paper','correct_stop','invalid','infra_error'}
CATEGORIES={'normal','insufficient_evidence','constraint','system'}
USAGE_FIELDS=('model_calls','tool_calls','input_tokens','output_tokens','estimated_microcny','billed_microcny')


@dataclass(frozen=True)
class VerifiedChecks:
    """Only the independent checker/reviewer may produce these fields."""
    hard_constraints: bool | None = None
    stop_reason: str | None = None
    system_checks_passed: bool | None = None
    citation_total: int = 0
    citation_valid: int = 0
    teacher_edit_count: int | None = None


@dataclass(frozen=True)
class EvaluationRecord:
    case_id: str
    variant: str
    outcome: str
    paper: dict | None
    diagnosis: dict | None
    checks: VerifiedChecks
    usage: dict
    input_digest: str
    material_digest: str
    elapsed_ms: int | None
    execution_source: str


@dataclass(frozen=True)
class ReviewFaultRecord:
    case_id: str
    draft_digest: str
    verdict: str
    detected_defects: tuple[str,...]
    execution_source: str
    defect_locations: tuple[tuple[str,str],...] = ()
    model_calls: int | None = None
    attempt_state: str | None = None


@dataclass(frozen=True)
class ReviewFaultCase:
    case_id: str
    draft_digest: str
    a5_input: dict


class ReviewFaultRunner:
    """Independent A5-only rehearsal with injected offline fixtures and no publication path.

    No credential/endpoint configuration is loaded; do not bind a live adapter.
    The attempt cap covers this batch session only, not durable live reconciliation.
    """

    def __init__(self, *, role_client, model_version, clock=monotonic):
        from threading import Lock
        from .agentarts_contracts import _is_id

        _ensure(_is_id(model_version) and callable(getattr(role_client,'call',None)), 'a5_model_binding_invalid')
        self._role, self._model, self._clock = role_client, model_version, clock
        self._lock, self._attempts, self._receipts = Lock(), set(), set()

    def run(self, case):
        import asyncio

        return asyncio.run(self.run_async(case))

    async def run_async(self, case):
        import asyncio

        from .agentarts_contracts import _is_id
        from .agentarts_runtime.orchestrator import RoleReply, RunUnsettled, _bounded_clock, _drain

        _ensure(type(case) is ReviewFaultCase and type(case.case_id) is str and _A5_CASE_ID.fullmatch(case.case_id)
                and type(case.draft_digest) is str and _DIGEST.fullmatch(case.draft_digest)
                and type(case.a5_input) is dict and case.a5_input.keys()==_A5_FIELDS
                and case.a5_input['synthetic'] is True,'a5_evaluation_input_invalid')
        _guard_request(case.a5_input,permit_private_key=True)
        try:
            blob=json.dumps(case.a5_input,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
        except (TypeError,ValueError,UnicodeError,RecursionError):
            raise DatasetError('a5_evaluation_input_invalid') from None
        _ensure(len(blob)<=256*1024,'a5_evaluation_input_too_large')
        _ensure(sha256(blob).hexdigest()==case.draft_digest,'a5_draft_digest_mismatch')
        doc=_decode(blob)
        try:
            start=_bounded_clock(self._clock)
        except RunUnsettled:
            raise DatasetError('a5_runtime_clock_invalid') from None
        with self._lock:
            _ensure(case.case_id not in self._attempts,'a5_case_already_dispatched')
            _ensure(len(self._attempts)<12,'a5_batch_call_limit')
            self._attempts.add(case.case_id)

        def record(verdict='unknown', locations=(), *, state='invalid_reply'):
            return ReviewFaultRecord(case.case_id,case.draft_digest,verdict,
                tuple(dict.fromkeys(code for code,_ in locations)),'offline_fixture',locations,1,state)

        deadline=start+180
        op=None
        try:
            # The cloned draft is never sourced from a gold label or a published paper.
            payload=dict(draft_digest=case.draft_digest,a5_input=_decode(blob))
            op=asyncio.create_task(self._role.call('A5',payload,deadline_at=deadline))
            done,_=await asyncio.wait({op},timeout=max(0,deadline-_bounded_clock(self._clock)))
            if not done:
                op.add_done_callback(_drain)
                op.cancel()
                return record(state='sent_unsettled')
            reply=op.result()
        except asyncio.CancelledError:
            if op is not None:
                op.add_done_callback(_drain)
                op.cancel()
            raise
        except Exception:
            if op is not None and not op.done():
                op.add_done_callback(_drain)
                op.cancel()
            return record(state='sent_unsettled')

        try:
            _ensure(_bounded_clock(self._clock)<deadline,'a5_reply_past_deadline')
            _ensure(type(reply) is RoleReply and reply.model_version==self._model and _is_id(reply.provider_request_ref)
                    and type(reply.text) is str and len(reply.text.encode('utf-8'))<=16384,'a5_reply_unbound')
            with self._lock:
                _ensure(reply.provider_request_ref not in self._receipts,'a5_reply_receipt_reused')
                self._receipts.add(reply.provider_request_ref)
            reviewed=_decode(reply.text)
            _ensure(type(reviewed) is dict and reviewed.keys()=={'draft_digest','verdict','findings'}
                    and reviewed['draft_digest']==case.draft_digest and reviewed['verdict'] in ('pass','revise','block','unknown')
                    and type(reviewed['findings']) is list and len(reviewed['findings'])<=16,'a5_reply_unbound')
            findings=[]
            for claim in reviewed['findings']:
                _ensure(type(claim) is dict and claim.keys()=={'code','location'} and type(claim['code']) is str
                        and _A5_DEFECT_CODE.fullmatch(claim['code']) and _a5_location_in_draft(doc,claim['location']),
                        'a5_finding_invalid')
                findings.append((claim['code'],claim['location']))
            _ensure(len(set(findings))==len(findings) and bool(findings)==(reviewed['verdict'] in ('revise','block')),
                    'a5_finding_invalid')
            return record(reviewed['verdict'],tuple(findings),state='validated_reply')
        except (RunUnsettled,DatasetError,TypeError,ValueError,UnicodeError):
            return record()


@dataclass(frozen=True)
class RulesCase:
    """An already prepared and authorized synthetic evaluation scope, not model input gold."""
    case_id: str
    request: object
    run_id: str
    context_digest: str
    material_digest: str
    paper_program: object


@dataclass(frozen=True)
class PreparedEvaluationCase:
    """Server-owned projection: exact P1 source versus exact runtime input and material."""
    source_request_sha256: str
    runtime_input_sha256: str
    material_sha256: str
    case: RulesCase


@dataclass(frozen=True)
class OfflineEvaluationProfile:
    """A trusted local harness input, not a profile deserialized from a CLI file."""
    dataset_manifest_sha256: str
    split: str
    cases: tuple[PreparedEvaluationCase,...]
    single_agent: SingleAgentRunner | None = None
    multi_role: MultiRoleRunner | None = None


def evaluation_input_digest(request):
    from .agentarts_contracts import validate_cloud_request
    value=validate_cloud_request(request.as_dict()).as_dict()
    # Execution identity differs across runs; content and limits must agree.
    del value['run_id']
    return _digest(value)


class RulesRunner:
    """Deterministic P3 selection and P4 canonical program only, zero network/model work."""
    def run(self,case):
        from .agentarts_contracts import CloudContractError,validate_cloud_request
        from .agentarts_runtime.paper_program import ApprovedPaperProgram
        from .agentarts_tools import open_tool_scope,read_evidence,search_approved_questions,ToolError
        from .class_remedial import _select

        _ensure(type(case) is RulesCase and type(case.case_id) is str and _CASE.fullmatch(case.case_id)
                and type(case.material_digest) is str and _DIGEST.fullmatch(case.material_digest),'evaluation_rule_case_invalid')
        start=perf_counter_ns()
        try:
            request=validate_cloud_request(case.request.as_dict())
            input_digest=evaluation_input_digest(request)
        except (CloudContractError,AttributeError,TypeError,ValueError):
            raise DatasetError('evaluation_rule_request_invalid') from None
        calls=0
        def result(status,*,paper=None,checks=None):
            return EvaluationRecord(case.case_id,'rules',status,paper,None,checks or VerifiedChecks(),
                dict(model_calls=0,tool_calls=calls,input_tokens=0,output_tokens=0,estimated_microcny=0,billed_microcny=0),
                input_digest,case.material_digest,(perf_counter_ns()-start)//1_000_000,'rules_local')

        if (case.run_id!=request.run_id or case.context_digest!=request.context_digest
                or type(case.paper_program) is not ApprovedPaperProgram or case.paper_program._request!=request):
            return result('infra_error')
        try:
            context=request.as_dict()['context']; req=context['requirements']; source=context['source_refs']
            if not source:
                return result('correct_stop',checks=VerifiedChecks(stop_reason='no_confirmed_errors'))
            scope=open_tool_scope(request,approved_run_id=case.run_id,approved_context_digest=case.context_digest,
                                  expires_at=monotonic()+600,clock=monotonic)
            calls+=1
            found=read_evidence(scope,source)['evidence']
            if not found:
                return result('correct_stop',checks=VerifiedChecks(stop_reason='no_confirmed_errors'))
            slots=req['slot_types']
            calls+=1
            pool=search_approved_questions(scope,skill_refs=req['target_skills'],question_types=list(dict.fromkeys(slots)),
                                           limit=req['max_candidates'])['candidates']
            choices=defaultdict(list)
            for candidate in pool:
                choices[candidate['question_type']].append((candidate['family'],candidate))
            ordered,shortages=_select(slots,choices)
            if shortages:
                return result('correct_stop',checks=VerifiedChecks(stop_reason=shortages[0]['code']))
            selection={'items':[{'ref':row['ref'],'version':row['version']} for row in ordered]}
            calls+=1
            checked=case.paper_program.check(selection,_digest(selection))
            if checked.blockers or checked.paper is None:
                return result('invalid',checks=VerifiedChecks(hard_constraints=False))
            return result('valid_paper',paper=checked.paper,checks=VerifiedChecks(hard_constraints=True))
        except (CloudContractError,ToolError,TypeError,ValueError,AttributeError,KeyError):
            return result('infra_error')


class _EvaluationPorts:
    """Same server-owned tool boundary for both model-based P6 variants."""

    def __init__(self, request, program, tools, roles):
        self.request, self.program, self.tools, self.roles = request, program, tools, roles
        self.counts = dict(model_calls=0,tool_calls=0)
        self.snapshots, self.checked_drafts = {}, {}

    async def invoke(self, name, payload, *, deadline_at):
        from .agentarts_runtime.orchestrator import ToolReply

        self.counts['tool_calls'] += 1
        if name == 'check_paper':
            selection, digest = payload['selection'], payload['selection_digest']
            draft = self.program.check(selection,digest)
            ref = 'offline-check-'+_digest([self.request.run_id,digest,self.counts['tool_calls']])
            self.checked_drafts[ref] = (digest,draft)
            return ToolReply(ref,draft)
        reply = await self.tools.invoke(name,payload,deadline_at=deadline_at)
        if type(reply) is ToolReply:
            # Capture exactly what the role runner receives, not a mutable adapter reference.
            data = _decode(json.dumps(reply.data,allow_nan=False))
            self.snapshots[name] = (reply.receipt_ref,data)
            return ToolReply(reply.receipt_ref,data)
        return reply

    async def call(self, name, payload, *, deadline_at):
        self.counts['model_calls'] += 1
        return await self.roles.call(name,payload,deadline_at=deadline_at)


class SingleAgentRunner:
    """Offline comparison runner for one generalist; never produces an A5 approval."""

    def __init__(self, *, tools, role_client, knowledge_manifest, clock=monotonic):
        self._tools,self._roles=tools,role_client
        self._manifest=_decode(json.dumps(knowledge_manifest,allow_nan=False))
        self._clock=clock

    def run(self, case):
        import asyncio

        return asyncio.run(self.run_async(case))

    async def run_async(self, case):
        from .agentarts_contracts import CloudContractError,validate_cloud_request
        from .agentarts_runtime.evaluation_single import run_single
        from .agentarts_runtime.orchestrator import RunUnsettled
        from .agentarts_runtime.paper_program import ApprovedPaperProgram

        _ensure(type(case) is RulesCase and type(case.case_id) is str and _CASE.fullmatch(case.case_id)
                and type(case.material_digest) is str and _DIGEST.fullmatch(case.material_digest),
                'evaluation_single_case_invalid')
        start=perf_counter_ns()
        try:
            request=validate_cloud_request(case.request.as_dict())
            input_digest=evaluation_input_digest(request)
        except (CloudContractError,AttributeError,TypeError,ValueError):
            raise DatasetError('evaluation_single_request_invalid') from None
        program=case.paper_program
        ports=_EvaluationPorts(request,program,self._tools,self._roles)

        def result(outcome, *, paper=None, diagnosis=None, checks=VerifiedChecks()):
            return EvaluationRecord(case.case_id,'single_agent',outcome,paper,diagnosis,checks,
                {key:ports.counts.get(key) for key in USAGE_FIELDS},input_digest,case.material_digest,
                (perf_counter_ns()-start)//1_000_000,'offline_fixture')

        if (case.run_id!=request.run_id or case.context_digest!=request.context_digest
                or type(program) is not ApprovedPaperProgram or program._request!=request):
            return result('infra_error')
        try:
            row=await run_single(request,tools=ports,role_client=ports,emit=lambda _:None,accepted_at=self._clock(),
                                 approved_run_id=case.run_id,approved_context_digest=case.context_digest,
                                 knowledge_manifest=self._manifest,clock=self._clock)
            if row.usage!=ports.counts:
                return result('infra_error')
            if row.outcome!='valid_paper':
                return result(row.outcome,checks=row.checks)
            checks=[receipt['request_ref'] for receipt in row.tool_receipts if receipt['tool']=='check_paper']
            if (len(checks)!=1 or checks[0] not in ports.checked_drafts or row.checks.hard_constraints is not True
                    or ports.checked_drafts[checks[0]][1].blockers or ports.checked_drafts[checks[0]][1].paper!=row.paper):
                return result('invalid',checks=VerifiedChecks(hard_constraints=False))
            # Count evidence on facts and evidence/knowledge on goals, as in the multi-role scorer.
            # run_single has already verified each of these exact references against its tool receipts.
            count=len(row.diagnosis['facts'])+sum(1+len(goal['knowledge_refs']) for goal in row.diagnosis['goals'])
            return result('valid_paper',paper=row.paper,diagnosis=row.diagnosis,checks=VerifiedChecks(
                hard_constraints=True,citation_total=count,citation_valid=count))
        except (RunUnsettled,CloudContractError,KeyError,TypeError,ValueError,AttributeError):
            return result('infra_error')


class MultiRoleRunner:
    """Exercise the exact A0 runner against injected offline ports, never claim live provenance.

    Reference labels are not accepted here. The scorer receives them separately.
    The paper program and accepted request are pinned by trusted local preparation.
    """

    def __init__(self, *, tools, role_client, knowledge_manifest, clock=monotonic):
        self._tools, self._roles = tools, role_client
        self._manifest = _decode(json.dumps(knowledge_manifest, allow_nan=False))
        self._clock = clock

    def run(self, case):
        import asyncio

        return asyncio.run(self.run_async(case))

    async def run_async(self, case):
        from .agentarts_contracts import CloudContractError, validate_cloud_request
        from .agentarts_runtime.orchestrator import RunUnsettled, run_remedial
        from .agentarts_runtime.paper_program import ApprovedPaperProgram
        from .agentarts_tools import ToolError, open_tool_scope, search_approved_questions

        _ensure(type(case) is RulesCase and type(case.case_id) is str and _CASE.fullmatch(case.case_id)
                and type(case.material_digest) is str and _DIGEST.fullmatch(case.material_digest),
                'evaluation_multi_role_case_invalid')
        start = perf_counter_ns()
        try:
            request = validate_cloud_request(case.request.as_dict())
            input_digest = evaluation_input_digest(request)
        except (CloudContractError, AttributeError, TypeError, ValueError):
            raise DatasetError('evaluation_multi_role_request_invalid') from None
        program = case.paper_program
        ports = _EvaluationPorts(request,program,self._tools,self._roles)
        counts = ports.counts

        def result(outcome, *, paper=None, diagnosis=None, checks=VerifiedChecks()):
            usage = {key: counts.get(key) for key in USAGE_FIELDS}
            return EvaluationRecord(case.case_id, 'multi_role', outcome, paper, diagnosis, checks, usage,
                                    input_digest, case.material_digest, (perf_counter_ns()-start)//1_000_000,
                                    'offline_fixture')

        if (case.run_id != request.run_id or case.context_digest != request.context_digest
                or type(program) is not ApprovedPaperProgram or program._request != request):
            return result('infra_error')

        accepted_at = self._clock()
        try:
            terminal = await run_remedial(request, tools=ports, role_client=ports, emit=lambda _: None,
                accepted_at=accepted_at, approved_run_id=case.run_id, approved_context_digest=case.context_digest,
                knowledge_manifest=self._manifest, clock=self._clock)
            row = terminal.as_private_dict()
            context = request.as_dict()['context']
            if row['usage'] != counts:
                return result('infra_error')
            if row['status'] == 'completed':
                paper = row['paper']
                saved = ports.checked_drafts.get(paper['check_ref'])
                if (not saved or saved[0] != _digest(paper['selection']) or saved[1].blockers
                        or saved[1].paper != paper['canonical_draft'] or row['review']['verdict'] != 'pass'
                        or row['review']['draft_digest'] != paper['draft_digest']):
                    return result('invalid', checks=VerifiedChecks(hard_constraints=False))
                diagnosis = row['diagnosis']
                actual_refs = set(context['source_refs']) | set(diagnosis['knowledge_evidence'])
                sections = diagnosis['role_output']['result']
                cited = [ref for item in (*sections['facts'], *sections['remediation_goals'])
                         for ref in item['evidence_refs']]
                return result('valid_paper', paper=paper['canonical_draft'], diagnosis=diagnosis, checks=VerifiedChecks(
                    hard_constraints=True, citation_total=len(cited), citation_valid=sum(ref in actual_refs for ref in cited)))

            reasons = [item['code'] for item in row['stage_receipts'] if item['event'] == 'stage_stopped']
            reason = reasons[-1] if reasons else None

            def witnessed(name):
                ref, data = ports.snapshots.get(name, (None, None))
                if any(t['tool'] == name and t['request_ref'] == ref for t in row['tool_receipts']):
                    return data
                return None

            if row['status'] == 'needs_input':
                if reason == 'confirmed_answer_required' and not context['source_refs']:
                    return result('correct_stop', checks=VerifiedChecks(stop_reason='no_confirmed_errors'))
                if (reason == 'approved_knowledge_hit_required' and witnessed('retrieve_knowledge') == {'hits': []}
                        and self._manifest.get('knowledge_version') == context['knowledge_version']):
                    return result('correct_stop', checks=VerifiedChecks(stop_reason=reason))
                if reason == 'approved_candidate_shortage':
                    req = context['requirements']
                    scope = open_tool_scope(request, approved_run_id=case.run_id, approved_context_digest=case.context_digest,
                                            expires_at=accepted_at+1, clock=lambda:accepted_at)
                    inventory = search_approved_questions(scope, skill_refs=req['target_skills'],
                        question_types=list(dict.fromkeys(req['slot_types'])), limit=req['max_candidates'])
                    got = witnessed('search_approved_questions')
                    # A partial backend reply is an infrastructure error, not a correct shortage.
                    if got is not None and sorted(map(_digest, got['candidates'])) == sorted(map(_digest, inventory['candidates'])):
                        return result('correct_stop', checks=VerifiedChecks(stop_reason=reason))
            if reason in {'a5_unbound_or_incomplete', 'a4_revision_did_not_change_selection', 'paper_review_unresolved',
                          'paper_program_check_failed', 'diagnosis_requires_evidence'}:
                return result('invalid', checks=VerifiedChecks(hard_constraints=False if
                              reason == 'paper_program_check_failed' else None))
            return result('infra_error')
        except (RunUnsettled, CloudContractError, ToolError, KeyError, TypeError, ValueError, AttributeError):
            # A sent-but-unresolved request is counted once and never retried or scored as a correct stop.
            return result('infra_error')


def _number(value,maximum=10**12):
    return type(value) is int and 0<=value<=maximum


def _measure(passed,total):
    return dict(passed=passed,total=total)


def _aggregate(values,expected):
    return {'sum':sum(values) if values else None,'known_records':len(values),'expected_records':expected}


def _indexed(rows,code):
    result={}
    for row in rows:
        _ensure(type(row) is dict and type(row.get('case_id')) is str and 0<len(row['case_id'])<=128
                and row['case_id'] not in result,code)
        result[row['case_id']]=row
    return result


def _reviewed(labels):
    return all(label.get('review_status')=='approved' and type(label.get('reviewer')) is str
               and bool(label['reviewer'].strip()) for label in labels)


def _valid_stamp(row):
    return all(type(row.get(k)) is str and _DIGEST.fullmatch(row[k]) for k in ('input_digest','material_digest'))


def _validate_record(record,expected,formal):
    _ensure(type(record.outcome) is str and record.outcome in OUTCOMES and type(record.checks) is VerifiedChecks
            and (record.paper is None or type(record.paper) is dict)
            and (record.diagnosis is None or type(record.diagnosis) is dict)
            and (record.elapsed_ms is None or _number(record.elapsed_ms)),'evaluation_record_invalid')
    _ensure(_valid_stamp(expected) and record.input_digest==expected['input_digest'] and record.material_digest==expected['material_digest'],
            'evaluation_input_mismatch')
    if record.variant=='rules':
        _ensure(record.execution_source=='rules_local' and record.diagnosis is None,'rules_cannot_claim_diagnosis')
    else:
        _ensure(record.execution_source==('agentarts_live' if formal else 'offline_fixture') or
                not formal and record.execution_source=='agentarts_live','unverified_evaluation_source')
    c=record.checks
    _ensure((c.hard_constraints is None or type(c.hard_constraints) is bool) and
            (c.system_checks_passed is None or type(c.system_checks_passed) is bool) and
            (c.stop_reason is None or type(c.stop_reason) is str and 0<len(c.stop_reason)<=128) and
            _number(c.citation_total) and _number(c.citation_valid,c.citation_total) and
            (c.teacher_edit_count is None or _number(c.teacher_edit_count)), 'evaluation_verified_checks_invalid')
    u=record.usage
    _ensure(type(u) is dict and u.keys()==set(USAGE_FIELDS) and _number(u['model_calls'],6) and _number(u['tool_calls'],12)
            and (record.variant!='rules' or u['model_calls']==0)
            and all(u[k] is None or _number(u[k]) for k in USAGE_FIELDS[2:]),'evaluation_usage_invalid')


def _joint_pass(row,label):
    if row is None or row.outcome!=label['expected_outcome']:
        return False
    if label['category']=='system' and row.checks.system_checks_passed is not True:
        return False
    if row.outcome=='valid_paper':
        return bool(row.paper and row.checks.hard_constraints is True)
    return row.paper is None and type(label.get('expected_reason')) is str and row.checks.stop_reason==label['expected_reason']


def build_report(records,labels,*,manifest):
    """Compare frozen inputs with scorer-only labels, count missing cases, do not call providers.

    A `fixture_only` report is a harness result, not a published evaluation.
    The caller's frozen manifest binds each expected case to the same projected
    input and material/constraint bundle digest across all three variants.
    """
    try:
        classification=manifest['classification']
        _ensure(classification in ('formal','fixture_only'),'evaluation_classification_required')
        formal=classification=='formal'
        refs=_indexed(labels,'scorer_label_coverage_mismatch')
        cases=_indexed(manifest['cases'],'evaluation_manifest_cases_invalid')
        variants=manifest['variants']
        _ensure(type(variants) in (list,tuple) and len(variants)==3 and set(variants)==set(VARIANTS),'evaluation_variants_invalid')
        _ensure(bool(cases) and cases.keys()==refs.keys(),'scorer_label_coverage_mismatch')
        _ensure(not formal or manifest.get('formal_evaluation_ready') is True and _reviewed(refs.values()),
                'scorer_reference_not_approved')
        _ensure(not formal or manifest.get('split') in ('development','holdout'),'evaluation_split_invalid')
        _ensure(all(_valid_stamp(row) or (not formal and row['input_digest'] is None and row['material_digest'] is None)
                    for row in cases.values()),'evaluation_manifest_cases_invalid')
        _ensure(all(row.get('category') in CATEGORIES and row.get('expected_outcome') in ('valid_paper','correct_stop')
                    and (row['category']=='system' or (row['category']=='normal')==(row['expected_outcome']=='valid_paper'))
                    for row in refs.values()),'scorer_labels_invalid')
        paired={}
        for record in records:
            _ensure(type(record) is EvaluationRecord and type(record.case_id) is str and record.case_id in cases
                    and type(record.variant) is str and record.variant in VARIANTS,'evaluation_unexpected_result')
            key=(record.case_id,record.variant)
            _ensure(key not in paired,'evaluation_duplicate_result')
            _validate_record(record,cases[record.case_id],formal)
            paired[key]=record
        outputs={}
        for variant in VARIANTS:
            rows=[(cid,refs[cid],paired.get((cid,variant))) for cid in cases]
            have=[r for _,_,r in rows if r is not None]
            normal=[(lab,r) for _,lab,r in rows if lab['category']=='normal']
            stops=[(lab,r) for _,lab,r in rows if lab['category'] in ('insufficient_evidence','constraint')]
            system=[(lab,r) for _,lab,r in rows if lab['category']=='system']
            non_sys=[r for _,lab,r in rows if lab['category']!='system' and r is not None]
            durations=[r.elapsed_ms for r in have if r.elapsed_ms is not None]
            outputs[variant]=dict(
                normal_success=_measure(sum(_joint_pass(r,l) for l,r in normal),len(normal)),
                correct_stop=_measure(sum(_joint_pass(r,l) for l,r in stops),len(stops)),
                system=_measure(sum(_joint_pass(r,l) for l,r in system),len(system)),
                hard_constraints=_measure(sum(r is not None and r.checks.hard_constraints is True for _,r in normal),len(normal)),
                citation_validity=_measure(sum(r.checks.citation_valid for r in non_sys),sum(r.checks.citation_total for r in non_sys)),
                diagnosis_coverage=None if variant=='rules' else _measure(sum(bool(r.diagnosis) for r in non_sys),len(normal)+len(stops)),
                teacher_edit_count=_aggregate([r.checks.teacher_edit_count for _,r in normal
                                               if r and r.outcome=='valid_paper' and r.checks.teacher_edit_count is not None],len(normal)),
                usage={key:_aggregate([r.usage[key] for r in have if r.usage[key] is not None],len(rows)) for key in USAGE_FIELDS},
                elapsed_ms=dict(median=median(durations) if durations else None,maximum=max(durations,default=None),
                                measured_records=len(durations),expected_records=len(rows)),
                missing_results=len(rows)-len(have),infra_errors=sum(r.outcome=='infra_error' for r in have),
                case_outcomes=[dict(case_id=cid,category=lab['category'],reported_outcome=r.outcome if r else 'missing_result',
                                    independent_pass=_joint_pass(r,lab)) for cid,lab,r in rows])
        return dict(classification=classification,dataset_version=manifest['version'],split=manifest['split'],
                    expected_cases=len(cases),variants=outputs,platform_evaluation_verified=False)
    except DatasetError:
        raise
    except (KeyError,TypeError,ValueError,AttributeError):
        raise DatasetError('evaluation_report_input_invalid') from None


def evaluate(dataset_path,*,variant,profile=None,live=False):
    """Run one prepared development partition and return only aggregate fixture metrics.

    P1 rows are not themselves authorized runtime input or candidate/version
    bindings. An isolated preparation step must pin each converted request and
    material in the trusted profile. Live and holdout require separate approved
    launchers; no flag here can turn a substitute into the production transport.
    """
    from .agentarts_contracts import CloudContractError,validate_cloud_request
    from .agentarts_runtime.paper_program import ApprovedPaperProgram

    _ensure(type(variant) is str and variant in VARIANTS,'evaluation_variant_invalid')
    _ensure(type(live) is bool,'evaluation_execution_mode_invalid')
    _ensure(not live,'evaluation_live_binding_required')
    _ensure(type(profile) is OfflineEvaluationProfile,'evaluation_profile_required')
    _ensure(profile.split!='holdout','evaluation_holdout_approval_required')
    _ensure(profile.split=='development','evaluation_split_invalid')
    runner=(RulesRunner() if variant=='rules' else profile.single_agent if variant=='single_agent' else profile.multi_role)
    _ensure(type(runner) is {'rules':RulesRunner,'single_agent':SingleAgentRunner,'multi_role':MultiRoleRunner}[variant],
            'evaluation_variant_binding_required')
    _ensure(type(profile.dataset_manifest_sha256) is str and _DIGEST.fullmatch(profile.dataset_manifest_sha256),
            'evaluation_prepared_dataset_changed')
    try:
        integrity=preflight_dataset(dataset_path)
        root=Path(dataset_path).resolve(strict=True)
        manifest_bytes=_blob(root,'manifest.json')
        _ensure(sha256(manifest_bytes).hexdigest()==integrity['dataset_manifest_sha256']==profile.dataset_manifest_sha256,
                'evaluation_prepared_dataset_changed')
        manifest=_decode(manifest_bytes)
        files={}
        for name in ('development.jsonl','private/reference-labels.jsonl'):
            raw=_blob(root,name)
            _ensure(sha256(raw).hexdigest()==manifest['files'][name],'manifest_digest_mismatch')
            files[name]=raw
        development=_rows(files,'development.jsonl')
        ids=_ids(development,_CASE)
        labels=[row for row in _rows(files,'private/reference-labels.jsonl') if row['case_id'] in ids]
        _ensure(_ids(labels,_CASE)==ids,'scorer_label_coverage_mismatch')
        sources={row['case_id']:_digest(row['request']) for row in development}
        systems={row['case_id'] for row in labels if row['category']=='system'}
        _ensure(type(profile.cases) is tuple and 0<len(profile.cases)<=len(ids),'evaluation_development_binding_invalid')
        prepared={}
        for entry in profile.cases:
            _ensure(type(entry) is PreparedEvaluationCase and type(entry.case) is RulesCase
                    and type(entry.case.case_id) is str and entry.case.case_id in ids-systems
                    and entry.case.case_id not in prepared,'evaluation_development_binding_invalid')
            case=entry.case
            request=validate_cloud_request(case.request.as_dict())
            _ensure(sources[case.case_id]==entry.source_request_sha256
                    and evaluation_input_digest(request)==entry.runtime_input_sha256
                    and type(entry.material_sha256) is str and _DIGEST.fullmatch(entry.material_sha256)
                    and case.material_digest==entry.material_sha256
                    and case.run_id==request.run_id and case.context_digest==request.context_digest
                    and type(case.paper_program) is ApprovedPaperProgram and case.paper_program._request==request,
                    'evaluation_prepared_input_changed')
            prepared[case.case_id]=entry
        stamps=[dict(case_id=cid,input_digest=prepared[cid].runtime_input_sha256 if cid in prepared else None,
                     material_digest=prepared[cid].material_sha256 if cid in prepared else None) for cid in sources]
    except DatasetError:
        raise
    except (CloudContractError,OSError,KeyError,TypeError,ValueError,AttributeError):
        raise DatasetError('evaluation_development_binding_invalid') from None

    scoring=dict(classification='fixture_only',version=manifest['version'],split=profile.split,
                 formal_evaluation_ready=False,cases=stamps,variants=VARIANTS)
    build_report([],labels,manifest=scoring)  # Reject an invalid scorer manifest before invoking any case.
    # These calls only get a pinned RulesCase, with no gold labels, expected
    # assertions, reference authors or holdout inputs in its entire contract.
    records=[runner.run(prepared[cid].case) for cid in sources if cid in prepared]
    result=build_report(records,labels,manifest=scoring)
    metrics={k:v for k,v in result['variants'][variant].items() if k!='case_outcomes'}
    return dict(classification=result['classification'],variant=variant,dataset_version=result['dataset_version'],
                split=profile.split,expected_cases=len(ids),bound_cases=len(prepared),unbound_cases=len(ids)-len(prepared),
                metrics=metrics,platform_evaluation_verified=False,formal_evaluation_ready=False)


def build_a5_report(records,labels,*,expected_digests,formal=False):
    """Independent 6/6 fault assay. An unknown or wrong-target reply never detects a defect."""
    try:
        refs=_indexed(labels,'scorer_label_coverage_mismatch')
        _ensure(type(expected_digests) is dict and refs.keys()==expected_digests.keys()
                and all(type(v) is str and _DIGEST.fullmatch(v) for v in expected_digests.values()),
                'scorer_label_coverage_mismatch')
        _ensure(Counter(label.get('expected_verdict') for label in refs.values())=={'pass':6,'revise':6},'a5_reference_balance')
        _ensure(not formal or _reviewed(refs.values()),'scorer_reference_not_approved')
        anchors={cid:label.get('defect_location') for cid,label in refs.items() if label['expected_verdict']=='revise'}
        _ensure(all(v is None or _a5_location(v) for v in anchors.values()),'scorer_labels_invalid')
        _ensure(not formal or all(_a5_location(v) for v in anchors.values()),'scorer_defect_locations_required')
        observed={}
        for r in records:
            _ensure(type(r) is ReviewFaultRecord and r.case_id in refs and r.case_id not in observed
                    and type(r.verdict) is str and r.verdict in ('pass','revise','block','unknown')
                    and type(r.detected_defects) is tuple and len(set(r.detected_defects))==len(r.detected_defects)
                    and all(type(code) is str and 0<len(code)<=128 for code in r.detected_defects),'a5_record_invalid')
            _ensure(type(r.defect_locations) is tuple and len(r.defect_locations)<=32
                    and all(type(item) is tuple and len(item)==2 and type(item[0]) is str
                            and item[0] in r.detected_defects and _a5_location(item[1]) for item in r.defect_locations)
                    and len(set(r.defect_locations))==len(r.defect_locations),'a5_record_invalid')
            _ensure((r.model_calls is None or _number(r.model_calls,1))
                    and (r.attempt_state is None or r.attempt_state in ('invalid_reply','sent_unsettled','validated_reply')
                         and r.model_calls==1 and (r.attempt_state=='validated_reply' or r.verdict=='unknown')),
                    'a5_usage_invalid')
            _ensure(r.execution_source==('agentarts_live' if formal else 'offline_fixture') or
                    not formal and r.execution_source=='agentarts_live','unverified_evaluation_source')
            observed[r.case_id]=r
        hit=false_block=unknown=0; results=[]
        for cid,label in refs.items():
            r=observed.get(cid)
            if (r is None or r.verdict=='unknown' or r.draft_digest!=expected_digests[cid]
                    or (cid in anchors and anchors[cid] is None)):
                unknown+=1; status='unknown'
            elif label['expected_verdict']=='pass':
                flagged=r.verdict in ('revise','block'); false_block+=flagged
                status='false_block' if flagged else 'clear'
            else:
                _ensure(type(label.get('defect_type')) is str and label['defect_type'],'scorer_labels_invalid')
                found=r.verdict in ('revise','block') and (label['defect_type'],anchors[cid]) in r.defect_locations
                hit+=found; status='detected' if found else 'not_detected'
            results.append(dict(case_id=cid,assessment=status))
        return dict(classification='formal' if formal else 'fixture_only',defect_detection=_measure(hit,6),
                    false_block=_measure(false_block,6),unknown=unknown,case_outcomes=results,
                    model_calls=_aggregate([r.model_calls for r in observed.values() if r.model_calls is not None],len(refs)),
                    sent_unsettled=sum(r.attempt_state=='sent_unsettled' for r in observed.values()),
                    platform_evaluation_verified=False)
    except DatasetError:
        raise
    except (TypeError,AttributeError,ValueError,KeyError):
        raise DatasetError('evaluation_report_input_invalid') from None
