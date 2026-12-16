"""Pure P3 tools for a pre-authorized, versioned run snapshot.

The server opens one scope using the separately approved run/digest pair.
None of the tools opens a database, resolves an arbitrary URL, or accepts a
live permission/manifest asserted by a model.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import math
import re

from .agentarts_contracts import CloudRequest, validate_cloud_request


IDENT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}")
MAX_CANDIDATES = 40
MAX_KB_HITS = 12
MAX_EVIDENCE = 40
MAX_SECONDS = 600
APPROVED_CANDIDATE = "cloud_remedial_approved"
APPROVED_WITNESS = "teacher_confirmed_released"


class ToolError(ValueError):
    pass


@dataclass(frozen=True)
class _ToolScope:
    request: CloudRequest
    expires_at: float
    clock: object


def _id(value):
    return type(value) is str and IDENT.fullmatch(value) is not None


def _bounded_time(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def open_tool_scope(request, *, approved_run_id, approved_context_digest, expires_at, clock):
    """This factory is called by the bound server, never by a tool request."""
    if type(request) is not CloudRequest or not callable(clock):
        raise ToolError("scope_binding_mismatch")
    request = validate_cloud_request(request.as_dict())
    if request.run_id != approved_run_id or request.context_digest != approved_context_digest:
        raise ToolError("scope_binding_mismatch")
    now = clock()
    if not (_bounded_time(now) and _bounded_time(expires_at) and 0 < expires_at - now <= MAX_SECONDS):
        raise ToolError("expired_scope")
    return _ToolScope(request, expires_at, clock)


def _read(scope):
    if type(scope) is not _ToolScope:
        raise ToolError("scope_binding_mismatch")
    now = scope.clock()
    if not _bounded_time(now) or now >= scope.expires_at:
        raise ToolError("expired_scope")
    return scope.request.as_dict()["context"]


def _ids(values, *, limit=MAX_CANDIDATES, error="invalid_scope_filter"):
    if (type(values) is not list or not 0 < len(values) <= limit
            or any(not _id(value) for value in values) or len(values) != len(set(values))):
        raise ToolError(error)
    return values


def _index(rows, *, index="ref"):
    out = {}
    if type(rows) is not list:
        raise ToolError("invalid_snapshot")
    for row in rows:
        if type(row) is not dict or not _id(row.get(index)) or row[index] in out:
            raise ToolError("invalid_snapshot")
        out[row[index]] = row
    return out


def read_evidence(scope, evidence_refs: list[str]) -> dict:
    snapshot = _read(scope)
    evidence_refs = _ids(evidence_refs, limit=MAX_EVIDENCE, error="invalid_evidence_filter")
    allowed = set(_ids(snapshot["source_refs"], limit=512, error="invalid_snapshot"))
    actual = _index(snapshot["errors"])
    result = []
    for ref in evidence_refs:
        row = actual.get(ref)
        if ref not in allowed or row is None or row.get("authority") != APPROVED_WITNESS:
            raise ToolError("unlisted_evidence")
        observation = row.get("observation")
        if type(observation) is not str or not 0 < len(observation) <= 4096:
            raise ToolError("invalid_evidence")
        result.append({"ref": ref, "skill_refs": _ids(row.get("skill_refs")), "observation": observation})
    return {"evidence": result}


def _admitted(snapshot):
    rows = _index(snapshot["candidates"])
    if len(rows) > MAX_CANDIDATES:
        raise ToolError("candidate_limit")
    return {k: v for k,v in rows.items() if v.get("admission") == APPROVED_CANDIDATE}


def _candidate(row):
    fields = ("ref", "version", "family", "question_type")
    if not all(_id(row.get(key)) for key in fields):
        raise ToolError("invalid_snapshot")
    options = row.get("options")
    stem = row.get("stem")
    if (type(stem) is not str or not 0 < len(stem) <= 8192 or type(options) is not list
            or len(options) > 10 or any(type(o) is not dict or not _id(o.get("id"))
                or type(o.get("text")) is not str or len(o["text"]) > 4096 for o in options)):
        raise ToolError("invalid_snapshot")
    return {**{k: row[k] for k in fields}, "stem": stem, "skills": _ids(row.get("skills")),
            "options": [{"id": option["id"], "text": option["text"]} for option in options]}


def search_approved_questions(scope, *, skill_refs, question_types, limit: int) -> dict:
    snapshot = _read(scope)
    max_candidates = snapshot["requirements"].get("max_candidates", MAX_CANDIDATES)
    if (type(max_candidates) is not int or type(limit) is not int or not 1 <= limit <= max_candidates <= MAX_CANDIDATES):
        raise ToolError("candidate_limit")
    asked = set(_ids(skill_refs))
    types = set(_ids(question_types))
    allowed = set(_ids(snapshot["requirements"].get("target_skills"), error="invalid_snapshot"))
    if not asked <= allowed:
        raise ToolError("unlisted_skill")
    slots = snapshot["requirements"].get("slot_types")
    if (type(slots) is not list or not slots or len(slots) > MAX_CANDIDATES
            or any(not _id(t) for t in slots)):
        raise ToolError("invalid_snapshot")
    if not types <= set(slots):
        raise ToolError("unlisted_question_type")
    result = []
    for row in _admitted(snapshot).values():
        candidate = _candidate(row)
        if candidate["question_type"] in types and asked.intersection(candidate["skills"]):
            result.append(candidate)
            if len(result) == limit:
                break
    return {"candidates": result}


def validate_paper_constraints(scope, paper: dict) -> dict:
    snapshot = _read(scope)
    slots = snapshot["requirements"].get("slot_types")
    if (type(slots) is not list or not slots or len(slots) > MAX_CANDIDATES
            or any(not _id(t) for t in slots)):
        raise ToolError("invalid_snapshot")
    if type(paper) is not dict or paper.keys() != {"items"} or type(paper["items"]) is not list:
        return {"status": "invalid", "issues": ["paper_shape"]}
    if len(paper["items"]) != len(slots):
        return {"status": "invalid", "issues": ["slot_count"]}
    allowed = _admitted(snapshot)
    used = set()
    for item, slot_type in zip(paper["items"], slots):
        if (type(item) is not dict or item.keys() != {"ref", "version"}
                or not _id(item.get("ref")) or not _id(item.get("version")) or item["ref"] not in allowed):
            return {"status": "invalid", "issues": ["question_not_admitted"]}
        canonical = _candidate(allowed[item["ref"]])
        if item["version"] != canonical["version"]:
            return {"status": "invalid", "issues": ["question_version"]}
        if slot_type != canonical["question_type"]:
            return {"status": "invalid", "issues": ["question_slot"]}
        if canonical["family"] in used:
            return {"status": "invalid", "issues": ["repeat_family"]}
        used.add(canonical["family"])
    return {"status": "valid", "issues": []}


def validate_knowledge_hits(hits, manifest) -> list[dict]:
    """Verify hits from a *trusted retriever* against the deployed manifest.

    Neither a model's printed citation nor a known document title is a hit.
    Chunk digests here are the versioned UTF-8 retriever excerpts, not whole
    knowledge-card file digests.
    """
    if (type(manifest) is not dict or not _id(manifest.get("kb_id"))
            or not _id(manifest.get("knowledge_version"))):
        raise ToolError("invalid_knowledge_manifest")
    docs = _index(manifest.get("documents"), index="doc_id")
    if type(hits) is not list or len(hits) > MAX_KB_HITS:
        raise ToolError("unverified_knowledge_hit")
    valid, seen = [], set()
    keys = {"kb_id", "knowledge_version", "doc_id", "document_version", "chunk_id", "provider_request_ref", "excerpt"}
    for hit in hits:
        if (type(hit) is not dict or hit.keys() != keys
                or not all(_id(hit[k]) for k in keys - {"excerpt"})
                or any(hit[k] != manifest[k] for k in ("kb_id", "knowledge_version"))
                or type(hit["excerpt"]) is not str or not 0 < len(hit["excerpt"]) <= 8192):
            raise ToolError("unverified_knowledge_hit")
        doc = docs.get(hit["doc_id"])
        if doc is None or doc.get("document_version") != hit["document_version"] or doc.get("approved_for_upload") is not True:
            raise ToolError("unverified_knowledge_hit")
        chunks = _index(doc.get("chunks"), index="chunk_id")
        chunk = chunks.get(hit["chunk_id"])
        try:
            content = sha256(hit["excerpt"].encode("utf-8")).hexdigest()
        except UnicodeError:
            raise ToolError("unverified_knowledge_hit") from None
        if chunk is None or chunk.get("content_sha256") != content:
            raise ToolError("unverified_knowledge_hit")
        key = (hit["doc_id"], hit["chunk_id"])
        if key in seen:
            raise ToolError("duplicate_knowledge_hit")
        seen.add(key)
        valid.append({**hit, "content_sha256": content,
                      "skill_refs": _ids(doc.get("skill_refs"), error="invalid_knowledge_manifest")})
    return valid
