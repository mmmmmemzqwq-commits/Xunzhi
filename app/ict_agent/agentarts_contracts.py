"""Route-neutral ICT AgentArts envelope. Shape validation is not authorization.

No provider, credentials, I/O, or publishing logic belongs at this boundary.
Only the selected transport may construct a TransportReceipt after independently
checking a deployment-bound remote stop. Never construct it from model JSON.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re


SCHEMA = "ict-competition-v1"
TASK = "class-remedial-unit"
CONTEXT_FIELDS = frozenset({
    "context_ref", "scope_ref", "source_refs", "requirements", "errors", "candidates", "knowledge_version",
})
REQUEST_FIELDS = frozenset({"schema_version", "run_id", "context_digest", "task_id", "context", "policy"})
RESULT_FIELDS = frozenset({
    "run_id", "context_digest", "status", "stage_receipts", "diagnosis", "paper",
    "review", "tool_receipts", "knowledge_hits", "usage",
})
STATUSES = frozenset({"completed", "needs_input", "needs_human", "blocked", "failed", "cancelled"})
ROUTES = frozenset({"lowcode_workflow", "hosted_runtime"})
FORMAL = {
    "role_seconds": 180, "flow_seconds": 600, "max_concurrent_runs": 1,
    "max_model_calls": 6, "max_tool_calls": 12, "max_revisions": 1, "max_candidates": 40,
}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
KEY = re.compile(r"[A-Za-z0-9_.-]{1,128}")
SENSITIVE = frozenset({
    "apikey", "secretkey", "accesskey", "accesstoken", "authorization", "credential",
    "password", "sessiontoken", "securitytoken", "studentname", "phonenumber", "email",
})
MAX_WIRE = 1024 * 1024
MAX_DEPTH = 24
MAX_ITEMS = 1024
MAX_STRING = 64 * 1024


class CloudContractError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _fields(value, expected):
    if type(value) is not dict or value.keys() != expected:
        raise CloudContractError("unexpected_fields")


def _is_id(value):
    return type(value) is str and ID.fullmatch(value) is not None


def _guard(value, depth=0):
    if depth >= MAX_DEPTH:
        raise CloudContractError("max_depth")
    kind = type(value)
    if kind is dict:
        if len(value) > MAX_ITEMS:
            raise CloudContractError("collection_limit")
        for key, child in value.items():
            if type(key) is not str or not KEY.fullmatch(key):
                raise CloudContractError("invalid_wire_keys")
            folded = key.lower().replace("_", "").replace("-", "").replace(".", "")
            if folded in SENSITIVE:
                raise CloudContractError("sensitive_field")
            _guard(child, depth + 1)
    elif kind is list:
        if len(value) > MAX_ITEMS:
            raise CloudContractError("collection_limit")
        for child in value:
            _guard(child, depth + 1)
    elif kind is str:
        if len(value) > MAX_STRING:
            raise CloudContractError("string_limit")
    elif kind not in (bool, int, float, type(None)):
        raise CloudContractError("non_json_type")


def _canonical(data):
    _guard(data)
    try:
        blob = json.dumps(data, ensure_ascii=False, allow_nan=False,
                          sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise CloudContractError("invalid_json") from None
    if len(blob) > MAX_WIRE:
        raise CloudContractError("wire_limit")
    return blob


def _policy(value):
    _fields(value, FORMAL.keys())
    for name, maximum in FORMAL.items():
        minimum = 0 if name == "max_revisions" else 1
        if type(value[name]) is not int or not minimum <= value[name] <= maximum:
            raise CloudContractError("policy_limit")
    if value["role_seconds"] > value["flow_seconds"]:
        raise CloudContractError("policy_limit")


def _context(value, policy):
    _fields(value, CONTEXT_FIELDS)
    if not all(_is_id(value[k]) for k in ("context_ref", "scope_ref", "knowledge_version")):
        raise CloudContractError("context_refs")
    if type(value["requirements"]) is not dict:
        raise CloudContractError("context_requirements")
    for k in ("source_refs", "errors", "candidates"):
        if type(value[k]) is not list:
            raise CloudContractError("context_collections")
    if len(value["candidates"]) > policy["max_candidates"]:
        raise CloudContractError("candidate_limit")


@dataclass(frozen=True)
class CloudRequest:
    _wire: bytes

    def as_dict(self):
        return json.loads(self._wire)

    @property
    def run_id(self):
        return self.as_dict()["run_id"]

    @property
    def context_digest(self):
        return self.as_dict()["context_digest"]


@dataclass(frozen=True)
class DeploymentBinding:
    route: str
    region: str
    target_id: str
    version: str


@dataclass(frozen=True)
class TransportReceipt:
    route: str
    region: str
    target_id: str
    version: str
    remote_run_id: str
    run_id: str
    context_digest: str
    terminal: bool
    execution_source: str = 'fixture'


@dataclass(frozen=True)
class CloudResult:
    _wire: bytes

    def as_private_dict(self):
        """Only the service may consume this object; never return it to students."""
        return json.loads(self._wire)

    def public_status(self):
        row = self.as_private_dict()
        return {"run_id": row["run_id"], "status": row["status"]}


def make_cloud_request(run_id, task_id, context, *, policy=None):
    selected = FORMAL.copy() if policy is None else policy
    _policy(selected)
    _context(context, selected)
    return validate_cloud_request({
        "schema_version": SCHEMA, "run_id": run_id,
        "context_digest": sha256(_canonical(context)).hexdigest(),
        "task_id": task_id, "context": context, "policy": selected,
    })


def validate_cloud_request(value):
    _fields(value, REQUEST_FIELDS)
    if value["schema_version"] != SCHEMA:
        raise CloudContractError("schema_version")
    if value["task_id"] != TASK:
        raise CloudContractError("task_mismatch")
    if not _is_id(value["run_id"]):
        raise CloudContractError("run_id")
    _policy(value["policy"])
    _context(value["context"], value["policy"])
    if sha256(_canonical(value["context"])).hexdigest() != value["context_digest"]:
        raise CloudContractError("context_digest_mismatch")
    return CloudRequest(_canonical(value))


def validate_cloud_result(value, *, request, binding, receipt):
    """Validate structure and correlation, not the correctness of a paper."""
    try:
        wanted = validate_cloud_request(request.as_dict()).as_dict()
    except (AttributeError, UnicodeError, TypeError, json.JSONDecodeError):
        raise CloudContractError("invalid_request") from None
    if (type(binding) is not DeploymentBinding or type(receipt) is not TransportReceipt
            or receipt.terminal is not True or binding.route not in ROUTES
            or receipt.execution_source not in ('fixture','replay','agentarts_live')
            or binding.region != "cn-southwest-2"
            or not all(_is_id(x) for x in (binding.target_id, binding.version, receipt.remote_run_id))
            or (binding.route, binding.region, binding.target_id, binding.version) !=
               (receipt.route, receipt.region, receipt.target_id, receipt.version)
            or receipt.run_id != wanted["run_id"] or receipt.context_digest != wanted["context_digest"]):
        raise CloudContractError("unverified_terminal")
    _fields(value, RESULT_FIELDS)
    if value["run_id"] != wanted["run_id"] or value["context_digest"] != wanted["context_digest"]:
        raise CloudContractError("result_scope_mismatch")
    status = value["status"]
    if type(status) is not str or status not in STATUSES:
        raise CloudContractError("result_status")
    for field in ("stage_receipts", "tool_receipts", "knowledge_hits"):
        if type(value[field]) is not list or any(type(v) is not dict for v in value[field]):
            raise CloudContractError("result_receipts")
    for field in ("diagnosis", "paper", "review"):
        if type(value[field]) is not dict and (value[field] is not None or status == "completed"):
            raise CloudContractError("result_content")
    usage = value["usage"]
    if type(usage) is not dict:
        raise CloudContractError("usage_limit")
    for field in ("model_calls", "tool_calls"):
        used = usage.get(field)
        if type(used) is not int or not 0 <= used <= wanted["policy"]["max_" + field]:
            raise CloudContractError("usage_limit")
    return CloudResult(_canonical(value))
