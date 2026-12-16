"""Persistent P2 cloud queue over existing local-v3 immutable object revisions.

This module has no network client. The worker may be wired only with a vetted
server-side policy and the one approved transport; student input cannot create
either. A write transaction never encloses any transport I/O.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import uuid

from .agentarts_contracts import (
    CloudContractError, DeploymentBinding, ROUTES, STATUSES, TASK,
    make_cloud_request, validate_cloud_request, validate_cloud_result,
)
from .identity import AccessError
from .models import ArtifactRef, identifier
from .store import StoreError, _json
from .workflow import WorkflowService


PURPOSE = "agentarts-remedial-run-v1"
SNAPSHOT = "agentarts-remedial-context-v1"
PREFIX = "agentarts-run-"
SLOT = "agentarts-global-dispatch-v1"
INVOCATION_SECONDS = 600
LEASE_SECONDS = 630
GRACE_SECONDS = 60
MAX_BUDGET_MICROCNY = 10**12


@dataclass(frozen=True)
class RunPolicy:
    budget_id: str
    binding: DeploymentBinding
    reconciliation_mode: str
    per_run_microcny: int
    cumulative_microcny: int
    deployment_cutoff_verified: bool
    execution_source: str = 'fixture'

    def __post_init__(self):
        identifier(self.budget_id)
        if (len(self.budget_id) > 96 or type(self.binding) is not DeploymentBinding
                or type(self.binding.route) is not str or self.binding.route not in ROUTES
                or self.binding.region != "cn-southwest-2"
                or self.reconciliation_mode not in ("query", "unavailable")
                or type(self.deployment_cutoff_verified) is not bool
                or self.execution_source not in ('fixture','replay','agentarts_live')
                or type(self.per_run_microcny) is not int or type(self.cumulative_microcny) is not int
                or not 0 < self.per_run_microcny <= self.cumulative_microcny <= MAX_BUDGET_MICROCNY):
            raise ValueError("invalid server-side cloud policy")
        identifier(self.binding.target_id)
        identifier(self.binding.version)


@dataclass(frozen=True)
class VerifiedCutoff:
    """Transport-authenticated acceptance and absolute stop proof for one run.

    Epoch values must be normalized by a verified transport. No user/browser
    timestamp or estimate of network latency can serve as this receipt.
    """
    binding: DeploymentBinding
    remote_run_id: str
    run_id: str
    context_digest: str
    accepted_at: float
    cutoff_at: float


@dataclass(frozen=True)
class Lookup:
    status: str
    result: dict | None = None
    receipt: object | None = None
    cutoff: VerifiedCutoff | None = None


class AgentArtsRunService(WorkflowService):
    def __init__(self, store, identity, *, policy=None, transport=None, snapshot_current,
                 clock=None):
        super().__init__(store, identity, **({"clock": clock} if clock is not None else {}))
        if policy is not None and type(policy) is not RunPolicy:
            raise TypeError("expected a server-selected RunPolicy")
        if not callable(snapshot_current):
            raise TypeError("server-side snapshot check required")
        self.policy, self.transport, self.snapshot_current = policy, transport, snapshot_current

    def _policy_document(self):
        if self.policy is None or not callable(getattr(self.transport, "invoke", None)):
            raise AccessError("cloud_binding_required", 503)
        return asdict(self.policy)

    def _class_allowed(self, c, actor_id, class_id, *, active):
        row = c.execute("SELECT owner_id,status FROM ict_classes WHERE id=?", (class_id,)).fetchone()
        if row is None or row["owner_id"] != actor_id:
            return False
        return not active or row["status"] == "active"

    @staticmethod
    def _public(ref, row):
        source=row['policy'].get('execution_source','fixture')
        out={"run_id":ref.id,"run_ref":ref.to_dict(),"status":row['status'],"execution_source":source}
        if row['status']=='response_ready' and row.get('result_outcome') in STATUSES:
            out['outcome']=row['result_outcome']
        return out

    def _run(self, c, run_id):
        if type(run_id) is not str or not run_id.startswith(PREFIX):
            raise AccessError("not_found", 404)
        ref, row = self._current(c, "run", run_id)
        if row.get("purpose") != PURPOSE:
            raise AccessError("not_found", 404)
        return ref, row

    def _owned_run(self, c, actor, run_id):
        ref, row = self._run(c, run_id)
        if row["owner_id"] != actor.id or not self._class_allowed(c, actor.id, row["class_id"], active=False):
            raise AccessError("not_found", 404)
        return ref, row

    @staticmethod
    def _as_ref(value, *, kind=None):
        try:
            ref = ArtifactRef.from_dict(value)
        except (ValueError, TypeError):
            raise AccessError("invalid_context_revision") from None
        if kind is not None and ref.kind != kind:
            raise AccessError("invalid_context_revision")
        return ref

    def _snapshot(self, c, ref, actor_id, class_id):
        try:
            current, payload = self._current(c, "scope", ref.id)
        except (AccessError, StoreError):
            raise AccessError("invalid_context_revision", 409) from None
        if (current != ref or payload.get("purpose") != SNAPSHOT
                or payload.get("class_id") != class_id or payload.get("owner_id") != actor_id
                or self.snapshot_current(c, ref, payload) is not True):
            raise AccessError("stale_input", 409)
        return payload["context"]

    def _authority_current(self, c, row):
        if not self._class_allowed(c, row["owner_id"], row["class_id"], active=True):
            return False
        session = c.execute("""SELECT a.role,a.disabled,s.revoked,s.expires,s.last_seen
            FROM ict_sessions s JOIN ict_accounts a ON a.id=s.account_id
            WHERE s.token_hash=? AND a.id=?""", (row["session_hash"], row["owner_id"])).fetchone()
        now = self._now()
        if (session is None or session["role"] != "teacher" or session["disabled"] or session["revoked"]
                or now >= session["expires"] or now >= session["last_seen"] + 1800):
            return False
        try:
            self._snapshot(c, ArtifactRef.from_dict(row["context_ref"]), row["owner_id"], row["class_id"])
        except AccessError:
            return False
        return True

    def _append(self, c, previous, row):
        refs = tuple(ArtifactRef.from_dict(row[k]) for k in ("context_ref", "request_ref", "response_ref")
                     if row.get(k) is not None)
        inserted = self.store._insert(c, "run", previous.id, row, (*refs, previous))
        return self._public(inserted, row)

    def start(self, token, *, class_id, context_ref, command_id):
        approved = self._policy_document()
        if type(class_id) is not str:
            raise AccessError("not_found", 404)
        snapshot = self._as_ref(context_ref, kind="scope")
        target = {"class_id": class_id, "context_ref": snapshot.to_dict()}
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role="teacher")
            if not self._class_allowed(c, actor.id, class_id, active=True):
                raise AccessError("not_found", 404)
            prior = self._prior(c, actor, command_id, "agentarts_start", target)
            if prior is not None:
                return prior
            context = self._snapshot(c, snapshot, actor.id, class_id)
            run_id = PREFIX + uuid.uuid4().hex
            try:
                request = make_cloud_request(run_id, TASK, context)
            except CloudContractError as exc:
                raise AccessError(exc.code, 409) from None
            start = self.store._insert(c, "step", run_id + "-request",
                                       {"purpose": "agentarts-cloud-request", "request": request.as_dict()}, (snapshot,))
            row = {"purpose": PURPOSE, "status": "queued", "owner_id": actor.id,
                   "session_hash": actor.session_hash, **target, "policy": approved,
                   "request_ref": start.to_dict(), "created_at": self._now(), "cancel_requested": False}
            ref = self.store._insert(c, "run", run_id, row, (snapshot, start))
            public = self._public(ref, row)
            self._remember(c, actor, command_id, "agentarts_start", target, public)
            return public

    def get(self, token, run_id):
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role="teacher")
            return self._public(*self._owned_run(c, actor, run_id))

    def latest(self,token,class_id):
        """Read-only run selection for teacher refresh; never dispatches or reconciles."""
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='teacher')
            if not self._class_allowed(c,actor.id,class_id,active=False):
                raise AccessError('not_found',404)
            row=c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND o.object_id GLOB 'agentarts-run-*'
                AND json_extract(r.payload_json,'$.purpose')=?
                AND json_extract(r.payload_json,'$.owner_id')=? AND json_extract(r.payload_json,'$.class_id')=?
                ORDER BY json_extract(r.payload_json,'$.created_at') DESC,o.rowid DESC LIMIT 1""",(PURPOSE,actor.id,class_id)).fetchone()
            return self._public(*self._owned_run(c,actor,row['object_id'])) if row else None

    def cancel(self, token, run_id, *, command_id):
        cmd = {"run_id": run_id}
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role="teacher")
            ref, row = self._owned_run(c, actor, run_id)
            prior = self._prior(c, actor, command_id, "agentarts_cancel", cmd)
            if prior is not None:
                return prior
            if row["status"] == "queued":
                next_row = dict(row, cancel_requested=True, status="cancelled")
            elif row["status"] in ("running", "needs_reconciliation"):
                next_row = dict(row, cancel_requested=True, status="needs_reconciliation")
            elif row["status"] == "response_ready":
                next_row = dict(row, cancel_requested=True, status="cancelled")
            else:
                next_row = row
            result = self._append(c, ref, next_row) if next_row != row else self._public(ref, row)
            self._remember(c, actor, command_id, "agentarts_cancel", cmd, result)
            return result

    def _policy_object(self, c, name, default):
        exists = c.execute("SELECT 1 FROM ict_objects WHERE kind='policy' AND object_id=?", (name,)).fetchone()
        return self._current(c, "policy", name)[1] if exists else default

    def _slot_active(self, c):
        return self._policy_object(c, SLOT, {}).get("active_run_id")

    def _set_slot(self, c, run_id):
        self.store._insert(c, "policy", SLOT, {"active_run_id": run_id}, ())

    def _budget_key(self, row):
        return "agentarts-budget-" + row["policy"]["budget_id"]

    def _claim(self):
        approved = self._policy_document()
        with self.store._connection(True) as c:
            now = self._now()
            active = self._slot_active(c)
            if active is not None:
                ref, row = self._run(c, active)
                if row["status"] == "running" and now >= row["lease_until"]:
                    self._append(c, ref, dict(row, status="needs_reconciliation"))
                return None
            # Search only the latest run revision. Other workflow run shapes
            # share the object store but are never touched by this worker.
            rows = c.execute("""SELECT o.object_id FROM ict_objects o JOIN ict_revisions r
                ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND o.object_id GLOB 'agentarts-run-*'
                  AND json_extract(r.payload_json,'$.status')='queued'
                ORDER BY r.created, o.object_id""").fetchall()
            for candidate in rows:
                ref, row = self._run(c, candidate["object_id"])
                if row["policy"] != approved:
                    continue
                if not self._authority_current(c, row):
                    self._append(c, ref, dict(row, status="stale_input"))
                    continue
                key = self._budget_key(row)
                spent = self._policy_object(c, key, {"reserved_microcny": 0})["reserved_microcny"]
                reserve = row["policy"]["per_run_microcny"]
                if spent + reserve > row["policy"]["cumulative_microcny"]:
                    continue
                request = self._request(c, row)
                self.store._insert(c, "policy", key, {"reserved_microcny": spent + reserve}, ())
                self._set_slot(c, ref.id)
                self._append(c, ref, dict(row, status="running", dispatch_intent_at=now,
                                         lease_until=now + LEASE_SECONDS, reserved_microcny=reserve))
                return ref.id, request
        return None

    def _request(self, c, row):
        ref = ArtifactRef.from_dict(row["request_ref"])
        return validate_cloud_request(self.store._load(c, ref)["request"])

    def dispatch_next(self):
        if self.policy is None or not callable(getattr(self.transport, "invoke", None)):
            return None
        claimed = self._claim()
        if claimed is None:
            return None
        run_id, request = claimed
        try:
            data, receipt = self.transport.invoke(request, binding=self.policy.binding,
                                                   deadline_s=INVOCATION_SECONDS)
        except Exception:
            # The marker was already committed, so ambiguity holds the slot
            # even if failure came before the provider accepted the request.
            return self._finish(run_id, Lookup("unavailable"))
        return self._finish(run_id, Lookup("completed", result=data, receipt=receipt))

    def _cutoff(self, state, request, result):
        cap = result.cutoff
        if (not state["policy"]["deployment_cutoff_verified"] or type(cap) is not VerifiedCutoff
                or type(cap.binding) is not DeploymentBinding
                or asdict(cap.binding) != state["policy"]["binding"] or cap.run_id != request.run_id
                or cap.context_digest != request.context_digest or not isinstance(cap.remote_run_id, str)):
            return None
        try:
            identifier(cap.remote_run_id)
        except ValueError:
            return None
        if (not all(type(x) in (int, float) and math.isfinite(x) for x in (cap.accepted_at, cap.cutoff_at))
                or not state["dispatch_intent_at"] <= cap.accepted_at <= self._now()
                or cap.cutoff_at != cap.accepted_at + INVOCATION_SECONDS):
            return None
        saved = state.get("verified_cutoff")
        candidate = {"remote_run_id": cap.remote_run_id, "accepted_at": cap.accepted_at,
                     "cutoff_at": cap.cutoff_at}
        if saved is not None and candidate != saved:
            return None
        return candidate

    def _finish(self, run_id, outcome):
        with self.store._connection(True) as c:
            ref, row = self._run(c, run_id)
            if row["status"] not in ("running", "needs_reconciliation") or self._slot_active(c) != run_id:
                return self._public(ref, row)
            if type(outcome) is not Lookup or outcome.status not in ("running", "completed", "unavailable", "not_found"):
                outcome = Lookup("unavailable")
            request = self._request(c, row)
            binding = DeploymentBinding(**row["policy"]["binding"])
            if outcome.status == "completed":
                try:
                    result = validate_cloud_result(outcome.result, request=request, binding=binding,
                                                   receipt=outcome.receipt)
                    if outcome.receipt.execution_source != row['policy'].get('execution_source','fixture'):
                        raise CloudContractError('unverified_execution_source')
                    prior_cutoff = row.get("verified_cutoff")
                    if prior_cutoff is not None and outcome.receipt.remote_run_id != prior_cutoff["remote_run_id"]:
                        raise CloudContractError("unverified_terminal")
                    receipt = self.store._insert(c, "step", run_id + "-response", {
                        "purpose": "agentarts-private-provider-response", "receipt": asdict(outcome.receipt),
                        # The external envelope contains typed reference-shaped
                        # records. Store it as opaque data, not local DAG edges.
                        "result_json": _json(result.as_private_dict()),
                    }, (ArtifactRef.from_dict(row["request_ref"]),))
                except (CloudContractError, StoreError):
                    return self._append(c, ref, dict(row, status="needs_reconciliation"))
                if row.get("cancel_requested"):
                    status = "cancelled"
                elif not self._authority_current(c, row):
                    status = "stale_input"
                else:
                    status = "response_ready"
                updated = self._append(c, ref, dict(row,status=status,response_ref=receipt.to_dict(),
                                                    result_outcome=result.public_status()['status']))
                self._set_slot(c, None)
                return updated
            new_row = dict(row, status="needs_reconciliation")
            proven = self._cutoff(row, request, outcome)
            if proven is not None:
                new_row["verified_cutoff"] = proven
            saved = new_row.get("verified_cutoff")
            if (outcome.status in ("not_found", "unavailable") and saved is not None
                    and self._now() >= saved["cutoff_at"] + GRACE_SECONDS):
                new_row["status"] = "unresolved_final"
                self._set_slot(c, None)
            return self._append(c, ref, new_row) if new_row != row else self._public(ref, row)

    def reconcile(self, token, run_id, *, expected_run_ref, command_id):
        selected = self._policy_document()
        cmd = {"run_id": run_id, "expected_run_ref": expected_run_ref}
        with self.store._connection(True) as c:
            actor = self.auth.require_in_transaction(c, token, role="teacher")
            ref, row = self._owned_run(c, actor, run_id)
            prior = self._prior(c, actor, command_id, "agentarts_reconcile", cmd)
            if prior is not None:
                return prior
            self._expected(expected_run_ref, ref)
            if row["policy"] != selected:
                raise AccessError("cloud_binding_changed", 409)
            view = self._public(ref, row)
            self._remember(c, actor, command_id, "agentarts_reconcile", cmd, view)
            if row["status"] != "needs_reconciliation":
                return view
            req = self._request(c, row)
        result = Lookup("unavailable")
        if self.policy.reconciliation_mode == "query" and callable(getattr(self.transport, "lookup", None)):
            try:
                result = self.transport.lookup(req, binding=self.policy.binding)
            except Exception:
                result = Lookup("unavailable")
        updated = self._finish(run_id, result)
        with self.store._connection(True) as c:
            c.execute("UPDATE ict_workflow_commands SET result_json=? WHERE actor_id=? AND command_id=?",
                      (_json(updated), actor.id, command_id))
        return updated
