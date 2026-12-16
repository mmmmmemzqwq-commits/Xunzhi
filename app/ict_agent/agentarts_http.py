"""Closed teacher routes. Web caller owns origin/CSRF; services repeat authorization."""
from dataclasses import dataclass
from hashlib import sha256
import re

from .agentarts_context import SyntheticCloudPermit
from .agentarts_runs import RunPolicy
from .identity import AccessError
from .models import identifier


ROOT='/teacher/agentarts/remedial-runs'
ITEM=re.compile(re.escape(ROOT)+r'/(agentarts-run-[a-f0-9]{32})(?:/(cancel|reconcile|adopt))?')
LATEST=re.compile(re.escape(ROOT)+r'/latest/([a-f0-9]{32})')


@dataclass(frozen=True)
class AgentArtsInstallation:
    """Server-only dependency set; no route can construct it from request data."""
    permit: SyntheticCloudPermit
    policy: RunPolicy
    transport: object

    def __post_init__(self):
        if (type(self.permit) is not SyntheticCloudPermit or type(self.policy) is not RunPolicy
                or not callable(getattr(self.transport,'invoke',None))
                or self.policy.execution_source=='agentarts_live' and not self.policy.deployment_cutoff_verified):
            raise ValueError('agentarts_installation_not_verified')


def _fields(body,*exact):
    if type(body) is not dict or body.keys()!=set(exact):
        raise AccessError('invalid_fields')


class AgentArtsHTTP:
    def __init__(self,remedial,response,*,runs=None,adoption=None):
        self.remedial,self.response,self.runs,self.adoption=remedial,response,runs,adoption

    def meta(self,actor):
        if self.runs is None:
            return dict(source='unconfigured',configured=False,last_status=None)
        with self.runs.store._connection(False) as c:
            last=c.execute("""SELECT json_extract(r.payload_json,'$.status') AS status
                FROM ict_objects o JOIN ict_revisions r ON r.kind=o.kind AND r.object_id=o.object_id AND r.version=o.current_version
                WHERE o.kind='run' AND o.object_id GLOB 'agentarts-run-*'
                AND json_extract(r.payload_json,'$.purpose')='agentarts-remedial-run-v1'
                AND json_extract(r.payload_json,'$.owner_id')=?
                ORDER BY json_extract(r.payload_json,'$.created_at') DESC,o.object_id DESC LIMIT 1""",(actor.id,)).fetchone()
        return dict(source=self.runs.policy.execution_source,configured=True,last_status=last['status'] if last else None)

    def handle(self,method,path,token,data,*,actor):
        if path!=ROOT and not path.startswith(ROOT+'/'):
            return None
        if actor.role!='teacher':
            raise AccessError('permission_denied',403)
        if self.runs is None or self.adoption is None:
            raise AccessError('cloud_binding_required',503)
        if method=='GET' and data in (None,{}) and (latest:=LATEST.fullmatch(path)):
            return self.response(dict(run=self.runs.latest(token,latest[1])))
        if path==ROOT and method=='POST':
            _fields(data,'class_id','expected_evidence','expected_template_ref','command_id')
            try:
                command=identifier(data['command_id'])
            except (TypeError,ValueError):
                raise AccessError('invalid_command_id') from None
            # Validate the server installation before touching even our local queue.
            self.runs._policy_document()
            key='agentarts-snapshot-'+sha256(command.encode('utf-8')).hexdigest()
            snap=self.remedial.snapshot(token,data['class_id'],expected_evidence=data['expected_evidence'],
                expected_template_ref=data['expected_template_ref'],command_id=key)
            if snap['status']!='ready':
                return self.response(snap)
            return self.response(self.runs.start(token,class_id=data['class_id'],context_ref=snap['context_ref'],command_id=command),202)
        item=ITEM.fullmatch(path)
        if item and item[2] is None and method=='GET' and data in (None,{}):
            return self.response(self.runs.get(token,item[1]))
        if item and method=='POST':
            run,action=item.groups()
            if action=='cancel':
                _fields(data,'command_id')
                return self.response(self.runs.cancel(token,run,command_id=data['command_id']))
            if action in ('reconcile','adopt'):
                _fields(data,'expected_run_ref','command_id')
                if action=='reconcile':
                    return self.response(self.runs.reconcile(token,run,**data))
                paper=self.adoption.adopt_cloud_paper(token,run,**data)
                return self.response(dict(status=paper['status'],paper_id=paper['id'],paper_ref=paper['artifact_ref'],run_id=run))
        raise AccessError('not_found',404)
