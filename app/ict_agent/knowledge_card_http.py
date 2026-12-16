"""Only a task's actual item can provide targeted knowledge support."""
import re
from .identity import AccessError

ID=r'([a-f0-9]{32})'
NUMBER=r'([1-9][0-9]{0,3})'


class KnowledgeCardHTTP:
    def __init__(self,cards,respond):self.cards,self.respond=cards,respond

    def handle(self,method,path,token,data=None,*,actor):
        m=re.fullmatch('/tasks/'+ID+'/(?:students/'+ID+'/)?knowledge/'+NUMBER,path)
        if not m:return None
        task_id,student_id,number=m.groups()
        if student_id is not None and actor.role!='teacher':raise AccessError('permission_denied',403)
        args=dict(student_id=student_id) if student_id is not None else {}
        if method=='GET':return self.respond(self.cards.status(token,task_id,number,**args))
        if method!='POST':raise AccessError('not_found',404)
        if not isinstance(data,dict) or set(data)!={'expected_context_digest','command_id'}:raise AccessError('invalid_fields')
        return self.respond(self.cards.open(token,task_id,number,**data,**args))
