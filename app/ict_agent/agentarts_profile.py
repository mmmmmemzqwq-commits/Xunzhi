"""A local launcher selector is not authority to construct a cloud adapter."""

from dataclasses import dataclass
from hmac import compare_digest
import json
import os
from pathlib import Path,PureWindowsPath
import re
from stat import S_ISREG
import time

from .agentarts_http import AgentArtsInstallation
from .store import _safe_path


_ID=re.compile(r'[a-z][a-z0-9_-]{0,63}')
_HEX64=re.compile(r'[a-f0-9]{64}')
_HEX32=re.compile(r'[a-f0-9]{32}')
_SEGMENT=re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,95}')
_MAX_BYTES=4096


class AgentArtsProfileError(ValueError):
    """Stable diagnostic codes, never workspace contents or credential values."""


@dataclass(frozen=True)
class VerifiedLaunch:
    """Release-owned binding selected from code, not built from editable JSON."""

    launch_id: str
    workspace: Path
    instance_id: str
    approval_sha256: str
    expires_at: int
    installation: AgentArtsInstallation

    def __post_init__(self):
        if (type(self.launch_id) is not str or not _ID.fullmatch(self.launch_id)
                or not isinstance(self.workspace,Path) or not self.workspace.is_absolute()
                or type(self.instance_id) is not str or not _HEX32.fullmatch(self.instance_id)
                or type(self.approval_sha256) is not str or not _HEX64.fullmatch(self.approval_sha256)
                or type(self.expires_at) is not int or self.expires_at<=0
                or type(self.installation) is not AgentArtsInstallation):
            raise AgentArtsProfileError('agentarts_launch_binding_invalid')

    def verify_workspace(self, workspace):
        if self.workspace!=workspace or self.expires_at<=time.time():
            raise AgentArtsProfileError('agentarts_workspace_not_verified')

    def installation_for(self, store):
        self.verify_workspace(Path(store.workspace))
        if store.schema_version!=3 or not compare_digest(self.instance_id,store._instance_id):
            raise AgentArtsProfileError('agentarts_workspace_not_verified')
        return self.installation


# No route is verified for the checked-in release. A release owner may register
# exactly the separate P5-approved deployment, adapter and synthetic store after
# P0 evidence exists. The CLI does not import a JSON-selected adapter or URL.
_TRUSTED_LAUNCHES: tuple[VerifiedLaunch,...]=()


def _selector_path(workspace, name):
    if type(name) is not str or not 0<len(name)<=240 or ':' in name or '\x00' in name:
        raise AgentArtsProfileError('invalid_agentarts_selector_path')
    relative=Path(name)
    pieces=re.split(r'[/\\]',name)
    if (relative.is_absolute() or relative.anchor or any(not _SEGMENT.fullmatch(part) or part.endswith('.')
            or PureWindowsPath(part).is_reserved() for part in pieces) or relative.suffix.lower()!='.json'):
        raise AgentArtsProfileError('invalid_agentarts_selector_path')
    try:
        return _safe_path(workspace,Path(workspace)/relative)
    except (OSError,ValueError):
        raise AgentArtsProfileError('invalid_agentarts_selector_path') from None


def _unique(pairs):
    values={}
    for key,value in pairs:
        if key in values:
            raise AgentArtsProfileError('invalid_agentarts_selector')
        values[key]=value
    return values


def _read_selector(path):
    try:
        original=path.lstat()
        if not S_ISREG(original.st_mode) or original.st_nlink!=1 or not 1<=original.st_size<=_MAX_BYTES:
            raise AgentArtsProfileError('invalid_agentarts_selector')
        # Windows path stat and CRT handle stat do not use the same ctime.
        # Compare common identity/size/write fields across APIs, and the full
        # before/after tuple within each API to detect replacement or an edit.
        def common(s):return s.st_dev,s.st_ino,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns
        def stamp(s):return common(s)+(s.st_ctime_ns,)
        with path.open('rb') as source:
            handle=os.fstat(source.fileno())
            if common(handle)!=common(original):
                raise AgentArtsProfileError('invalid_agentarts_selector')
            raw=source.read(_MAX_BYTES+1)
            if (not 1<=len(raw)<=_MAX_BYTES or stamp(path.lstat())!=stamp(original)
                    or stamp(os.fstat(source.fileno()))!=stamp(handle)):
                raise AgentArtsProfileError('invalid_agentarts_selector')
        doc=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique)
        if (type(doc) is not dict or doc.keys()!={'schema_version','launch_id','approval_sha256'}
                or type(doc['schema_version']) is not int or doc['schema_version']!=1
                or type(doc['launch_id']) is not str or not _ID.fullmatch(doc['launch_id'])
                or type(doc['approval_sha256']) is not str or not _HEX64.fullmatch(doc['approval_sha256'])):
            raise AgentArtsProfileError('invalid_agentarts_selector')
        return doc
    except (OSError,ValueError,RecursionError):
        raise AgentArtsProfileError('invalid_agentarts_selector') from None


def resolve_agentarts_profile(workspace,name,*,trust=None):
    root,path=_selector_path(workspace,name)
    doc=_read_selector(path)
    releases=_TRUSTED_LAUNCHES if trust is None else trust
    matches=[launch for launch in releases if type(launch) is VerifiedLaunch and launch.launch_id==doc['launch_id']
             and compare_digest(launch.approval_sha256,doc['approval_sha256']) and launch.workspace==root
             and launch.expires_at>time.time()]
    if len(matches)!=1:
        raise AgentArtsProfileError('agentarts_profile_not_verified')
    return matches[0]
