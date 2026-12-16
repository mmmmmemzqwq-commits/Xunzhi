"""Verified local prompt bindings. No runtime is inferred from a role name."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from types import MappingProxyType


class RegistryError(ValueError): pass


@dataclass(frozen=True)
class RoleSpec:
    agent_id: str
    protocol: str
    prompt_sha256: str
    driver: str
    binding: str | None
    capabilities: frozenset[str]

    @property
    def cloud_ready(self):
        # This registry intentionally cannot construct a live cloud binding.
        return False


def load_fixture_registry(prompt_root):
    root = Path(prompt_root).resolve(strict=True)
    try:
        manifest = json.loads((root/'manifest.json').read_text('utf-8-sig'))
        if manifest['version'] != 'ict-agent-v1' or manifest['role_count'] != 9:
            raise RegistryError('manifest_identity')
        entries = manifest['files']
        if not isinstance(entries,list) or not 9 <= len(entries) <= 64:
            raise RegistryError('manifest_files')
        verified = {}
        for item in entries:
            name = item['file']
            if (not isinstance(name,str) or Path(name).name != name or name in verified
                    or '\\' in name or '/' in name):
                raise RegistryError('manifest_path')
            p = (root/name).resolve(strict=True)
            if not p.is_relative_to(root): raise RegistryError('manifest_path')
            if type(item['bytes']) is not int or not 0 <= item['bytes'] <= 1024*1024:
                raise RegistryError('manifest_size')
            raw = p.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            if len(raw) != item['bytes'] or sha != item['sha256']:
                raise RegistryError('prompt_changed')
            verified[name] = (raw, sha)
        common = verified['公共规则.txt'][0]
        roles = {}
        for i in range(9):
            role = f'A{i}'
            matches = [v for k,v in verified.items() if k.startswith(role+'_') and k.endswith('.txt')]
            if len(matches) != 1 or not matches[0][0].startswith(common):
                raise RegistryError('role_missing_or_ambiguous')
            roles[role] = RoleSpec(role,'ict-agent-v1',matches[0][1],'fixture',None,
                                   frozenset({'fixture_only','json_contract'}))
        return MappingProxyType(roles)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        if isinstance(exc,RegistryError): raise
        raise RegistryError('invalid_prompt_package') from None
