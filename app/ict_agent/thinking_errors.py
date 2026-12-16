"""Durable terminal no-commit decisions, only after an absent-receipt check.

The caller owns the outer serialized transaction. A savepoint rolls back any
tentative domain writes; only the terminal command result is then committed.
The caller raises outcome.error AFTER that outer commit. Authentication and
conflicting/prior requests must remain outside this context.
"""
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from .identity import AccessError


class ThinkingCommandRejected(AccessError):
    def __init__(self, result):
        super().__init__(result['receipt']['reason'], result['status'])
        self.receipt = deepcopy(result['receipt'])


def prior_rejection(result):
    if result.get('type') == 'thinking_command_rejected_v1':
        raise ThinkingCommandRejected(result)


@contextmanager
def command_attempt(service, c, actor, operation, request, command_id):
    outcome = SimpleNamespace(error=None)
    c.execute('SAVEPOINT thinking_command_attempt')
    try:
        yield outcome
    except AccessError as error:
        c.execute('ROLLBACK TO SAVEPOINT thinking_command_attempt')
        c.execute('RELEASE SAVEPOINT thinking_command_attempt')
        receipt = dict(schema=1, type='related_thinking_command_not_committed', operation=operation,
            actor_id=actor.id, student_id=request.get('student_id'), task_id=request['task_id'],
            item_id=request['item_id'], command_id=command_id,
            context_digest=request['expected_context_digest'], reason=error.code)
        result = dict(type='thinking_command_rejected_v1', receipt=receipt, status=error.status)
        service._remember(c, actor, command_id,
            {'open':'open_related_thinking', 'start':'start_related_thinking'}[operation], request, result)
        outcome.error = ThinkingCommandRejected(result)
    else:
        c.execute('RELEASE SAVEPOINT thinking_command_attempt')
