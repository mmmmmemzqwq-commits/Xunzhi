"""Closed task-bound reasoning routes; caller supplies normal session and CSRF."""
import re
from .identity import AccessError
from .thinking_errors import ThinkingCommandRejected

ID = r'([a-f0-9]{32})'
NUMBER = r'([1-9][0-9]{0,3})'


def fields(data, required, optional=()):
    if (not isinstance(data, dict) or not set(required) <= set(data)
            or not set(data) <= set(required) | set(optional)):
        raise AccessError('invalid_fields')


class ThinkingHTTP:
    def __init__(self, thinking, respond):
        self.thinking, self.respond = thinking, respond

    def _command(self, fn, *args, **kwargs):
        try:
            return self.respond(fn(*args, **kwargs))
        except ThinkingCommandRejected as error:
            return self.respond(dict(error=error.code, related_thinking_receipt=error.receipt), error.status)

    def handle(self, method, path, token, data=None, *, actor):
        match = re.fullmatch('/thinking/classes/'+ID+'/templates', path)
        if match:
            if method == 'GET':
                return self.respond(dict(items=self.thinking.templates(token, match[1])))
            if method != 'POST':
                raise AccessError('not_found',404)
            fields(data, {'paper_ref','thinking_focus','skill_ids','link_reason','review_reason','active','command_id'},
                   {'template_id','expected_ref'})
            return self.respond(self.thinking.save_template(token, class_id=match[1], **data))
        match = re.fullmatch('/tasks/'+ID+'/(?:students/'+ID+'/)?thinking/'+NUMBER+'(/start)?', path)
        if match is None:
            return None
        task_id, student_id, number, start = match.groups()
        if student_id is not None and actor.role != 'teacher':
            raise AccessError('permission_denied',403)
        args = dict(student_id=student_id) if student_id is not None else {}
        if start:
            if method != 'POST' or student_id is not None:
                raise AccessError('not_found',404)
            fields(data, {'delivery_ref','template_ref','expected_context_digest','command_id'})
            return self._command(self.thinking.start, token, task_id, number, **data)
        if method == 'GET':
            return self.respond(self.thinking.status(token, task_id, number, **args))
        if method != 'POST':
            raise AccessError('not_found',404)
        fields(data, {'expected_context_digest','command_id'})
        return self._command(self.thinking.open, token, task_id, number, **data, **args)
