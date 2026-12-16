"""Bounded, deterministic selection from human-approved content only."""
from contextlib import nullcontext
from datetime import timedelta
import json

from learning_config import validate_learning_config
from learning_evidence import previous_exposure,project,repeated_round
from learning_scheduler import _day
from learning_store import _decode,_json,_require


class LearningPlanner:
    def __init__(self,store,catalog):
        self.store=store;self.catalog=catalog

    def _inputs(self,c,learner,day,scope,config):
        config=validate_learning_config(config);_day(day);self.store._owner(c,learner)
        _require(config['scope_id']==scope,'Planning scope mismatch',409)
        self.store._trusted_catalog(config,config['release_id'],scope)
        assigned=[json.loads(r[0]) for r in c.execute('''SELECT i.snapshot_json FROM l_items i JOIN l_rounds r ON r.id=i.round_id
            WHERE r.learner=?''',(learner,))]
        assigned.extend(json.loads(r[0]) for r in c.execute('SELECT snapshot_json FROM l_sessions WHERE learner=?',(learner,)))
        recent=set()
        cutoff=(_day(day)-timedelta(days=7)).isoformat()
        for r in c.execute('SELECT snapshot_json FROM l_sessions WHERE learner=? AND assigned_day>=?',(learner,cutoff)):
            recent.add(json.loads(r[0])['family_id'])
        blocked={r[0] for r in c.execute('SELECT question_ref_json FROM l_content_blocks')}
        available=[]
        for q in self.catalog.candidates(scope,config['skill_ids']):
            if q['review']['status']!='approved' or q['primary_skill'] not in config['skill_ids'] or _json(q['ref']) in blocked:continue
            if any(q['ref']==a['ref'] or q['instance_id']==a['instance_id'] or q['exposure_key']==a['exposure_key'] for a in assigned):continue
            probe=dict(id='',question_ref=q['ref'],instance_id=q['instance_id'],exposure_key=q['exposure_key'],snapshot=q)
            if previous_exposure(c,learner,probe):continue
            available.append(q)
        states=[dict(r) for r in c.execute('SELECT * FROM l_skill_state WHERE learner=? AND scope=? ORDER BY due_day,skill_id',(learner,scope))]
        return config,available,recent,states

    @staticmethod
    def _evidence(c,learner,state):
        if not state:return []
        row=c.execute('SELECT event_id FROM l_events WHERE learner=? AND server_seq=?',(learner,state['last_evidence_seq'])).fetchone()
        return [row[0]] if row else []

    def _select(self,c,learner,day,scope,config,*,remedial=False,parent=None):
        config,pool,recent,states=self._inputs(c,learner,day,scope,config)
        limit=config['max_optional_items' if remedial else 'max_daily_items']
        result=dict(items=[],shortage=[],policy_version=config['policy_version'])
        if limit==0:
            result.update(state='content_unavailable',shortage=[dict(code='optional_disabled',missing=0,reason='configured_budget_zero')])
            return result
        used=set();instances=set();exposures=set();families=set();state_by={s['skill_id']:s for s in states}
        def take(count,code,text,mode='practice',skills=None,transfer=False,new_family=False,evidence=None):
            wanted=min(count,limit-len(result['items']))
            candidates=[q for q in pool if _json(q['ref']) not in used and (not skills or q['primary_skill'] in skills)
                        and (not transfer or q['variant_kind']=='transfer')
                        and (mode!='check' or q['question_type'] in ('choice','judgment','multiple_choice'))
                        and (not new_family or q['family_id'] not in recent)]
            got=0
            while candidates and got<wanted:
                candidates.sort(key=lambda q:(q['family_id'] in families,q['family_id'] in recent,q['variant_kind']=='transfer',q['difficulty'],q['ref']['question_id']))
                q=candidates.pop(0)
                if q['instance_id'] in instances or q['exposure_key'] in exposures:continue
                if new_family and q['family_id'] in families:continue
                ids=evidence if evidence is not None else self._evidence(c,learner,state_by.get(q['primary_skill']))
                explanation='当前技能暂无可靠学习证据，补充基础练习。' if code=='practice' and not ids else text
                reason=dict(code=code,text=explanation,evidence_event_ids=ids,policy_version=config['policy_version'])
                result['items'].append(dict(ref=q['ref'],mode=mode,reason=reason,evidence_event_ids=ids))
                used.add(_json(q['ref']));instances.add(q['instance_id']);exposures.add(q['exposure_key'])
                families.add(q['family_id']);got+=1
            if got<wanted:result['shortage'].append(dict(code=code,missing=wanted-got,reason='approved_candidates_unavailable'))
        if remedial:
            skills=[];ids=[]
            for row in c.execute('SELECT s.* FROM l_sessions s JOIN l_items i ON i.id=s.item_id WHERE i.round_id=? AND s.learner=?',(parent['id'],learner)):
                session=_decode(row);e=project(c,session)
                if e['objective_result'] is False:
                    skills.append(session['snapshot']['primary_skill']);ids+=e['evidence_event_ids']
            take(limit,'remedial','按本轮记录补充少量练习；不代表错因已确诊。',skills=skills or config['skill_ids'],evidence=ids)
        elif not states:
            take(3,'baseline','尚无可靠学习证据，先用基础题了解当前情况。','check',evidence=[])
            take(2,'baseline','尚无可靠学习证据，补充基础练习。',evidence=[])
        else:
            due=[s for s in states if s['due_day'] and s['due_day']<=day]
            for state in due[:2]:
                take(1,'due_review','已有记录已到复测日期，换一道新题独立检验。','check',[state['skill_id']],new_family=True)
            # A defined prerequisite is a probe, never a diagnosis. Only two recent reliable errors qualify.
            probe_skills=[];probe_ids=[]
            for skill in self.catalog.catalog['skills']:
                if not skill['prerequisites']:continue
                rows=c.execute("SELECT * FROM l_sessions WHERE learner=? AND scope_id=? AND state='finished' ORDER BY session_seq DESC",(learner,scope)).fetchall()
                evidence=[project(c,_decode(r)) for r in rows if json.loads(r['snapshot_json'])['primary_skill']==skill['id'] and not repeated_round(c,_decode(r))][:2]
                if len(evidence)==2 and all(e['objective_result'] is False for e in evidence):
                    probe_skills.extend(skill['prerequisites']);probe_ids.extend(i for e in evidence for i in e['evidence_event_ids'])
            if probe_skills:take(1,'prerequisite_probe','最近两次首答提示需要核对已定义的先修技能，尚不能确定错因。',skills=probe_skills,evidence=probe_ids)
            take(1 if probe_skills else 2,'practice','依据当前学习记录，安排少量巩固练习。')
            take(1,'transfer','使用已审核并标注的迁移题，检查不同情境下的应用。',transfer=True,new_family=True)
        if not remedial and len(result['items'])<limit:
            take(limit-len(result['items']),'practice','按每日题量补充基础练习，不代表已确认薄弱知识点。')
        if not result['items']:result['state']='content_unavailable'
        return result

    def plan_daily(self,learner,day,scope,config,*,connection=None):
        with (nullcontext(connection) if connection is not None else self.store.storage.db()) as c:
            return self._select(c,learner,day,scope,config)

    def plan_remedial(self,learner,parent_round,config,*,connection=None):
        with (nullcontext(connection) if connection is not None else self.store.storage.db()) as c:
            parent=self.store._round(c,learner,parent_round)
            _require(parent['stage']=='daily' and parent['state']=='finished','补练需要已完成的每日组。',409)
            return self._select(c,learner,parent['day'],parent['scope_id'],config,remedial=True,parent=parent)
