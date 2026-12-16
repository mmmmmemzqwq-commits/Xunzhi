"""Deterministic terminal-only review projection; no model, worker or DB creation."""
from datetime import date, timedelta
import time

from learning_config import validate_learning_config
from learning_evidence import content_available, project, repeated_round
from learning_store import _decode, _require
from learning_assessment import daily_practice, policy


def _day(value):
    try:
        parsed=date.fromisoformat(value)
        if parsed.isoformat()!=value:raise ValueError()
        return parsed
    except (ValueError,TypeError):
        _require(False,'Invalid scheduling day')


class LearningScheduler:
    def __init__(self,store):
        self.store=store
        self.storage=store.storage

    def _terminals(self,c,learner,scope,through_seq):
        return c.execute('''SELECT s.*,e.server_seq AS terminal_seq FROM l_sessions s
            JOIN l_events e ON e.event_id=s.terminal_event_id AND e.session_id=s.id
            WHERE s.learner=? AND s.scope_id=? AND s.state IN ('finished','skipped')
            AND e.outcome='accepted' AND e.server_seq<=? ORDER BY e.server_seq''',
            (learner,scope,through_seq)).fetchall()

    def _transition(self,c,session,prior,version):
        config=validate_learning_config(session['config_snapshot'])
        _require(config['policy_version']==version,'Mixed scheduling policy requires explicit migration',409)
        _require(config['scope_id']==session['scope_id'],'Invalid frozen scheduling scope',409)
        day=_day(session['finished_day'])
        if session['state']=='skipped' or repeated_round(c,session) or not content_available(c,session) or policy(c,session)['assessment_mode']=='self':return prior
        skill=session['snapshot']['primary_skill']
        _require(skill in config['skill_ids'],'Skill outside frozen configuration',409)
        if prior and session['session_seq']<=prior['last_session_seq']:return prior
        evidence=project(c,session,session['terminal_seq'])
        daily=daily_practice(c,session)
        if daily and evidence['objective_result'] is None:return prior
        streak=prior['streak'] if prior else 0
        offsets=config['review_offsets_days']
        due=(day+timedelta(days=offsets[0])).isoformat()
        stage='practising'
        if evidence['independent_pass']:
            if streak==0:
                streak=1;stage='verified'
            elif session['mode']=='check' and prior['due_day'] and session['finished_day']>=prior['due_day']:
                # A scheduled new-item probe can count only its first unaided
                # selection, even if its practice workflow allows later retries.
                streak+=1;stage='verified'
                due=(day+timedelta(days=offsets[min(streak-1,2)])).isoformat()
            else:
                # Extra early/practice success does not postpone an already promised review.
                stage=prior['stage'];due=prior['due_day']
        elif evidence['objective_result'] is False:
            streak=0
        elif evidence['objective_result'] is True and evidence['help_level'] in ('hint','answer') and not evidence['already_seen']:
            stage='assisted'
        return dict(learner=session['learner'],scope=session['scope_id'],skill_id=skill,
                    stage=stage,streak=streak,due_day=due,last_evidence_seq=session['terminal_seq'],
                    last_session_seq=session['session_seq'],config_version=version)

    @staticmethod
    def _write(c,table,state):
        c.execute('INSERT OR REPLACE INTO '+table+' VALUES(?,?,?,?,?,?,?,?,?)',tuple(state[k] for k in
            ('learner','scope','skill_id','stage','streak','due_day','last_evidence_seq','last_session_seq','config_version')))

    def _apply(self,c,learner,session_id,as_of_day,config):
        _day(as_of_day);config=validate_learning_config(config)
        self.store._owner(c,learner);target=self.store._session(c,learner,session_id)
        if target['state']=='open':return {'applied':0}
        _require(target['scope_id']==config['scope_id'],'Scheduling scope mismatch',409)
        frozen=target['config_snapshot']
        _require(all(config[k]==frozen[k] for k in ('policy_version','review_offsets_days','skill_ids','content_mode')),
                 'Scheduling configuration differs from frozen policy',409)
        _require(target['finished_day']<=as_of_day,'Terminal day is after scheduling date',409)
        terminal=c.execute('SELECT server_seq FROM l_events WHERE event_id=?',(target['terminal_event_id'],)).fetchone()
        applied=0
        for row in self._terminals(c,learner,target['scope_id'],terminal[0]):
            session=_decode(row)
            marker=c.execute('SELECT config_version FROM l_schedule_applied WHERE terminal_event_id=?',(session['terminal_event_id'],)).fetchone()
            if marker:
                _require(marker[0]==config['policy_version'],'Scheduling version mismatch',409)
                continue
            skill=session['snapshot']['primary_skill']
            prior=c.execute('SELECT * FROM l_skill_state WHERE learner=? AND scope=? AND skill_id=?',
                            (learner,target['scope_id'],skill)).fetchone()
            prior=dict(prior) if prior else None
            state=self._transition(c,session,prior,config['policy_version'])
            if state is not None:self._write(c,'l_skill_state',state)
            c.execute('INSERT INTO l_schedule_applied VALUES(?,?,?)',(session['terminal_event_id'],config['policy_version'],time.time()))
            applied+=1
        return {'applied':applied}

    def apply_terminal_evidence(self,learner,session_id,*,as_of_day,config,connection=None):
        if connection is not None:
            _require(connection.in_transaction,'Scheduling requires an active transaction',409)
            connection.execute('SAVEPOINT learning_schedule')
            try:
                result=self._apply(connection,learner,session_id,as_of_day,config)
                connection.execute('RELEASE learning_schedule')
                return result
            except Exception:
                connection.execute('ROLLBACK TO learning_schedule')
                connection.execute('RELEASE learning_schedule')
                raise
        with self.storage.db(write=True) as c:
            return self._apply(c,learner,session_id,as_of_day,config)

    def due_reviews(self,learner,scope_id,day):
        _day(day)
        with self.storage.db() as c:
            self.store._owner(c,learner)
            rows=c.execute('SELECT * FROM l_skill_state WHERE learner=? AND scope=? AND due_day<=? ORDER BY due_day,skill_id',
                           (learner,scope_id,day)).fetchall()
            return [dict(dict(row),stage='review_due') for row in rows]

    def rebuild_projection(self,learner,scope_id,through_seq,config_version):
        _require(type(through_seq) is int and through_seq>=0,'Invalid evidence watermark')
        with self.storage.db(write=True) as c:
            self.store._owner(c,learner)
            rows=self._terminals(c,learner,scope_id,through_seq)
            states={}
            for row in rows:
                session=_decode(row);skill=session['snapshot']['primary_skill']
                state=self._transition(c,session,states.get(skill),config_version)
                if state is not None:states[skill]=state
            # Stage and verify complete rows before atomically replacing this owner's scope.
            c.execute('CREATE TEMP TABLE schedule_rebuild AS SELECT * FROM l_skill_state WHERE 0')
            for state in states.values():self._write(c,'schedule_rebuild',state)
            staged=[dict(r) for r in c.execute('SELECT * FROM schedule_rebuild ORDER BY skill_id')]
            _require(staged==sorted(states.values(),key=lambda s:s['skill_id']),'Projection staging mismatch',409)
            c.execute('DELETE FROM l_skill_state WHERE learner=? AND scope=?',(learner,scope_id))
            c.execute('INSERT INTO l_skill_state SELECT * FROM schedule_rebuild')
            c.execute('''DELETE FROM l_schedule_applied WHERE terminal_event_id IN
                (SELECT terminal_event_id FROM l_sessions WHERE learner=? AND scope_id=?)''',(learner,scope_id))
            for row in rows:
                c.execute('INSERT INTO l_schedule_applied VALUES(?,?,?)',(row['terminal_event_id'],config_version,time.time()))
            c.execute('DROP TABLE schedule_rebuild')
            return staged
