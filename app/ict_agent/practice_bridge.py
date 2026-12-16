"""Authenticate every existing learning operation before resolving its learner.

This is the service boundary, not yet an HTTP/UI release. No anonymous UUID
restore, admin capability, user-supplied learner or historical auto-claim exists.
"""
from learning_service import LearningService
from .identity import AccessError
from .store import StoreError


class AuthenticatedLearningService:
    _NO_ARGS = {'home':'home','history':'history'}
    _REQUEST = {'create_session':'create_session','create_round':'create_round',
                'restart_round':'restart_round','event':'submit_event',
                'settings':'settings','submit_report':'submit_report'}
    _FIELDS = {'session':({'id'},set()),'round':({'id'},set()),
               'summary':({'round_id'},{'revision'}),'skills':(set(),{'scope_id','skill_id'}),
               'evidence':({'event_id'},set()),'media':({'session_id','path'},set())}

    def __init__(self,store,identity,practice_store,config,*,catalog=None,daily_assessment_model=None):
        if (identity.store is not store or practice_store.parent_store is not store or
                practice_store.parent_instance_id!=store._instance_id):
            raise StoreError('practice_parent_mismatch')
        self.store,self.auth,self.practice=store,identity,practice_store
        self.engine=LearningService(practice_store,config,catalog=catalog,enable_daily_practice=True)
        from .practice_daily_assessment import DailyAssessment
        self.daily_assessment=DailyAssessment(self,daily_assessment_model)

    def invoke(self,token,operation,request=None):
        if operation=='daily_assessment':return self.daily_assessment.suggest(token,request)
        if not isinstance(operation,str) or operation not in self._NO_ARGS.keys()|self._REQUEST.keys()|self._FIELDS.keys():
            raise AccessError('unsupported_practice_operation',404)
        if operation in self._NO_ARGS and request not in (None,{}):
            raise AccessError('invalid_practice_fields')
        if operation in self._FIELDS:
            required,optional=self._FIELDS[operation]
            if (not isinstance(request,dict) or not required<=set(request) or
                    not set(request)<=required|optional):raise AccessError('invalid_practice_fields')
            if any(not isinstance(v,str) or not v for k,v in request.items() if k!='revision'):
                raise AccessError('invalid_practice_fields')
            if 'revision' in request and (type(request['revision']) is not int or request['revision']<1):
                raise AccessError('invalid_practice_revision')
        # Serializes account revocation against the whole dispatched operation.
        # Cross-database facts remain committed/replayable at the legacy command
        # boundary; a later projection failure cannot overwrite or regrade them.
        with self.store._connection(True) as c:
            actor=self.auth.require_in_transaction(c,token,role='student')
            learner=self.practice._bind_authenticated_account(actor.id,self.auth._now())
            if operation in self._NO_ARGS:
                result=getattr(self.engine,self._NO_ARGS[operation])(learner)
                if operation=='home':
                    result['authenticated_identity']=dict(version='ict-practice-identity-v1',
                        account_id=actor.id,learner_id=learner,practice_instance_id=self.practice.instance_id,
                        history_policy='prospective_only')
                return result
            if operation in self._REQUEST:
                if not isinstance(request,dict):raise AccessError('invalid_practice_fields')
                return getattr(self.engine,self._REQUEST[operation])(learner,request)
            if operation=='session':return self.engine.public_session(learner,request['id'])
            if operation=='round':return self.engine.public_round(learner,request['id'])
            if operation=='summary':return self.engine.summary(learner,request['round_id'],request.get('revision'))
            if operation=='skills':return self.engine.skills(learner,request.get('scope_id'),request.get('skill_id'))
            if operation=='evidence':return self.engine.evidence(learner,request['event_id'])
            if operation=='media':return self.engine.media(learner,request['session_id'],request['path'])
            raise AccessError('unsupported_practice_operation',404)
