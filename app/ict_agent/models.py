"""Immutable identities; no account authentication is implemented by these types."""
from dataclasses import dataclass, asdict
import re


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,239}', value):
        raise ValueError('invalid_identifier')
    return value


def digest(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError('invalid_digest')
    return value


@dataclass(frozen=True)
class QuestionRef:
    namespace: str
    question_id: str
    content_hash: str

    def __post_init__(self):
        identifier(self.namespace); identifier(self.question_id); digest(self.content_hash)

    @property
    def token(self): return f'question:{self.namespace}:{self.question_id}:{self.content_hash}'
    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != {'namespace','question_id','content_hash'}:
            raise ValueError('invalid_question_ref')
        return cls(**value)


@dataclass(frozen=True)
class ArtifactRef:
    kind: str
    id: str
    version: int
    digest: str

    def __post_init__(self):
        identifier(self.kind); identifier(self.id); digest(self.digest)
        if type(self.version) is not int or not 1 <= self.version < 2**63:
            raise ValueError('invalid_version')

    @property
    def token(self): return f'artifact:{self.kind}:{self.id}:{self.version}:{self.digest}'
    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != {'kind','id','version','digest'}:
            raise ValueError('invalid_artifact_ref')
        return cls(**value)


@dataclass(frozen=True)
class ScopeGrant:
    """Fixture scope, NOT proof of a logged-in teacher/student."""
    actor_id: str
    learner_ids: frozenset[str]
    class_ids: frozenset[str]
    mode: str

    def __post_init__(self):
        identifier(self.actor_id)
        if self.mode != 'fixture': raise ValueError('real_authentication_not_implemented')
        for name in ('learner_ids','class_ids'):
            value = getattr(self,name)
            if not isinstance(value,(set,frozenset)): raise ValueError('invalid_scope_set')
            for item in value: identifier(item)
            object.__setattr__(self,name,frozenset(value))
