"""Frozen rule summaries and owner-checked evidence links; no model calls."""
from contextlib import nullcontext
import json
import time

from learning_evidence import project,content_available
from learning_store import _decode,_json,_id,_require
from storage import today
from learning_clock import current_day


STATUS={'incomplete':'本组尚未结束；请完成或明确跳过后查看小结。',
        'pending':'小结暂未准备好，原作答已保留。','offline':'当前离线，请恢复连接并同步后查看小结。',
        'failed':'暂时无法读取小结，请稍后重试；不要重复作答。','ready':'本轮小结已保存。'}
SELF_REPORTS={'all_correct':'全部会','method_correct':'方法会，计算仍需核对','partial':'部分会','cannot':'还不会'}


def status_payload(state):
    _require(state in STATUS,'Invalid summary state')
    return dict(schema_version=1,state=state,status_text=STATUS[state],observations=[],uncertainties=[],
                next_actions=[],self_reports={},basis_seq=None,policy_version=None)


class LearningSummary:
    def __init__(self,store,catalog=None):
        self.store=store;self.storage=store.storage;self.catalog=catalog

    def actions(self,c,learner,r):
        actions=[]
        for row in c.execute('SELECT skill_id,due_day FROM l_skill_state WHERE learner=? AND scope=? AND due_day IS NOT NULL ORDER BY due_day,skill_id',(learner,r['scope_id'])):
            actions.append(dict(kind='review',label='按计划再做新题复测',due_day=row['due_day'],skill_id=row['skill_id'],
                                scope_id=r['scope_id'],reason='已有规则复测计划；不是永久掌握结论。',evidence_event_ids=[]))
        config=self.store.config or r['config_snapshot']
        if (config['enabled'] and self.catalog is not None and not r.get('restarted_from') and r['stage']=='daily' and r['state']=='finished'
                and r['day']==current_day(c,learner,today()) and config['scope_id']==r['scope_id'] and config['max_optional_items']>0
                and not c.execute('SELECT 1 FROM l_rounds WHERE parent_id=?',(r['id'],)).fetchone()):
            from learning_planner import LearningPlanner
            decision=LearningPlanner(self.store,self.catalog).plan_remedial(learner,r['id'],config,connection=c)
            if decision['items']:
                actions.append(dict(kind='remedial',label='再练1–2题',reason='当前仍有已批准且未曝光的补练题。',
                                    evidence_event_ids=[],endpoint='/api/learning/rounds',stage='remedial',parent_id=r['id']))
        actions.append(dict(kind='stop',label='本轮到这里',reason='可以休息，按计划再复测。',evidence_event_ids=[]))
        return actions

    def build_summary(self,learner,round_id,through_seq,*,connection=None,corrections=()):
        _require(type(through_seq) is int and through_seq>=0,'Invalid summary watermark')
        with (nullcontext(connection) if connection is not None else self.storage.db()) as c:
            self.store._owner(c,learner);r=self.store._round(c,learner,round_id)
            rows=c.execute('''SELECT s.*,i.position FROM l_sessions s JOIN l_items i ON i.id=s.item_id
                WHERE i.round_id=? AND s.learner=? ORDER BY i.position''',(round_id,learner)).fetchall()
            if len(rows)!=len(r['items']) or any(row['state']=='open' or not c.execute(
                'SELECT 1 FROM l_events WHERE event_id=? AND server_seq<=?',(row['terminal_event_id'],through_seq)).fetchone() for row in rows):
                return status_payload('incomplete')
            result=status_payload('ready');result.update(basis_seq=through_seq,policy_version=r['config_snapshot']['policy_version'],
                self_reports=dict.fromkeys(SELF_REPORTS,0),counts=dict(total=len(rows),completed=0,skipped=0))
            overrides={x['event_id']:x['correct'] for x in corrections if x['kind']=='grading'}
            for row in rows:
                s=_decode(row);e=project(c,s,through_seq);q=s['question_ref'];number=s['position']+1
                events=c.execute("SELECT * FROM l_events WHERE session_id=? AND server_seq<=? AND outcome='accepted' ORDER BY client_seq",(s['id'],through_seq)).fetchall()
                events=[x for x in events if x['event_id'] in e['evidence_event_ids']]
                def fact(code,text,ids):
                    result['observations'].append(dict(code=code,text=f'第{number}题：'+text,evidence_event_ids=ids,question_refs=[q]))
                for x in events:
                    if x['kind']=='self_report':
                        level=json.loads(x['payload_json'])['input']['level']
                        result['self_reports'][level]+=1
                        fact('self_report','你的自评：'+SELF_REPORTS[level]+'；自评与客观核验分开记录。',[x['event_id']])
                if s['state']=='skipped':
                    result['counts']['skipped']+=1;fact('skipped','已跳过，不计为答对。',[s['terminal_event_id']]);continue
                result['counts']['completed']+=1
                first=e['first_attempt'];latest=e['latest_attempt'];valid=content_available(c,s)
                if not valid:
                    result['uncertainties'].append(dict(reason='content_unavailable',text=f'第{number}题内容已暂停，暂不解释其客观结果。'))
                elif first and first['event_id'] in overrides:
                    fact('manual_review','人工复核将本次首答评分更正为'+('正确' if overrides[first['event_id']] else '错误')+'；这不是新增的独立验证。',[first['event_id']])
                elif e['independent_pass']:
                    fact('independent_pass','本次首答独立通过；仍需之后用新题复测。',[first['event_id'],s['terminal_event_id']])
                elif e['objective_result'] is False:
                    raw=next(x for x in events if x['event_id']==first['event_id'])
                    unfamiliar=json.loads(raw['payload_json'])['facts'].get('daily_retry',{}).get('familiarity')=='unfamiliar'
                    fact('first_incorrect','首次独立作答未通过规则核验，本题暂标记为“不熟悉”。' if unfamiliar
                         else '首次作答未通过规则核验。',[first['event_id']])
                elif e['objective_result'] is True:
                    fact('first_correct_supported','首次作答通过规则核验，但不足以记为新题独立通过。',[first['event_id']])
                elif e['verification_source']=='assisted_rule_check':
                    fact('assisted_first','作答前已获得提示或查看答案，不计为本题的独立得分或掌握。',[first['event_id']])
                else:
                    result['uncertainties'].append(dict(reason='subjective_only',text=f'第{number}题缺少可规则核验的首答，不能由自评推断独立通过。'))
                helps=[x['event_id'] for x in events if x['kind'] in ('hint_request','reveal_request')]
                if helps:fact('help_requested','本次记录包含提示或答案辅助。',helps)
                if valid and latest and latest['event_id'] not in overrides and latest['grading']['correct'] is True and helps and not e['independent_pass'] and latest['event_id'] not in [first['event_id'] if first else None]:
                    # Attribute assistance only if an accepted help event preceded this answer.
                    order=[x['event_id'] for x in events]
                    preceding=[h for h in helps if order.index(h)<order.index(latest['event_id'])]
                    if preceding:fact('assisted_correct','得到辅助后的一次作答通过规则核验；不覆盖首次作答。',preceding+[latest['event_id']])
                if first and not first['steps']:result['uncertainties'].append(dict(reason='steps_unobserved',text=f'第{number}题未记录解题步骤，不能据此确定错因。'))
                for x in events:
                    if x['kind']=='attempt' and x['event_id'] in overrides and (not first or x['event_id']!=first['event_id']):
                        fact('manual_review','人工复核将本次后续作答评分更正为'+('正确' if overrides[x['event_id']] else '错误')+'；首次作答记录仍保留。',[x['event_id']])
            result['uncertainties'].append(dict(reason='limited_sample',text='本轮题量有限，不能据此判断永久掌握或确诊错因。'))
            result['next_actions']=self.actions(c,learner,r)
            return result

    def get_summary(self,learner,round_id,*,revision=None):
        if revision is not None:_require(type(revision) is int and revision>0,'Invalid revision')
        with self.storage.db() as c:
            self.store._owner(c,learner);r=self.store._round(c,learner,round_id)
            if r['state']!='finished':return status_payload('incomplete')
            row=c.execute('SELECT * FROM l_summary_snapshots WHERE round_id=? AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1',(round_id,revision,revision)).fetchone()
            if row is None:
                _require(revision is None,'Unknown summary revision',404)
                return status_payload('pending')
            result=json.loads(row['payload_json'])
            result.update(revision=row['revision'],correction_reason=row['correction_reason'])
            result.setdefault('status_text',STATUS.get(result['state'],STATUS['pending']))
            return result

    def skill_history(self,learner,scope_id,skill_id=None):
        _require(_id(scope_id) and (skill_id is None or skill_id in ('S01','S02','S03','S04','S05','S06')),'Invalid skill scope')
        with self.storage.db() as c:
            self.store._owner(c,learner)
            states=[dict(r) for r in c.execute('SELECT * FROM l_skill_state WHERE learner=? AND scope=? AND (? IS NULL OR skill_id=?) ORDER BY skill_id',(learner,scope_id,skill_id,skill_id))]
            history=[]
            for row in c.execute("SELECT * FROM l_sessions WHERE learner=? AND scope_id=? AND state<>'open' ORDER BY session_seq DESC",(learner,scope_id)):
                s=_decode(row);skill=s['snapshot']['primary_skill']
                if skill_id and skill!=skill_id:continue
                terminal=c.execute('SELECT server_seq FROM l_events WHERE event_id=?',(s['terminal_event_id'],)).fetchone()
                e=project(c,s,terminal[0]);history.append(dict(skill_id=skill,session_id=s['id'],finished_day=s['finished_day'],
                    independent_pass=e['independent_pass'],objective_result=e['objective_result'],help_level=e['help_level'],
                    verification_source=e['verification_source'],evidence_event_ids=e['evidence_event_ids']))
            for state in states:
                state.pop('learner',None)
                if state['due_day'] and state['due_day']<=current_day(c,learner,today()):state['stage']='review_due'
            return dict(schema_version=1,scope_id=scope_id,states=states,history=history,
                        notice='技能状态是可更新的规则证据，不是掌握百分比；历史小结保持原版本。')

    def evidence(self,learner,event_id):
        _require(_id(event_id),'Invalid evidence id')
        with self.storage.db() as c:
            self.store._owner(c,learner)
            row=c.execute('SELECT * FROM l_events WHERE event_id=? AND learner=?',(event_id,learner)).fetchone()
            _require(row is not None,'Evidence not owned by learner',403)
            s=self.store._session(c,learner,row['session_id'])
            _require(s['state']!='open','Evidence is available after the session ends',409)
            item=c.execute('SELECT round_id FROM l_items WHERE id=?',(s['item_id'],)).fetchone()
            return dict(schema_version=1,event_id=event_id,kind=row['kind'],session_id=s['id'],item_id=s['item_id'],
                        round_id=item[0] if item else None,question_ref=s['question_ref'],outcome=row['outcome'],
                        occurred_at=row['occurred_at'],received_at=row['received_at'],post_finish=json.loads(row['payload_json'])['facts'].get('post_finish',False))

    def append_revision(self,learner,round_id,*,request_id,reason,reviewer,corrections):
        """Trusted administrative operation only. No student/public HTTP write route."""
        _require(isinstance(reason,str) and 0<len(reason.strip())<=1000 and _id(reviewer),'Correction needs reason and reviewer')
        _require(isinstance(corrections,list) and 0<len(corrections)<=20,'Explicit corrections required')
        payload=dict(round_id=round_id,reason=reason,reviewer=reviewer,corrections=corrections)
        def create(c):
            r=self.store._round(c,learner,round_id);_require(r['state']=='finished','Round incomplete',409)
            old=c.execute('SELECT * FROM l_summary_snapshots WHERE round_id=? ORDER BY revision DESC LIMIT 1',(round_id,)).fetchone()
            _require(old is not None,'Original summary missing',409)
            for correction in corrections:
                _require(isinstance(correction,dict),'Invalid correction')
                if correction.get('kind')=='grading':
                    _require(set(correction)=={'kind','event_id','correct'} and _id(correction['event_id']) and type(correction['correct']) is bool,'Invalid manual grading')
                    row=c.execute('''SELECT e.* FROM l_events e JOIN l_sessions s ON s.id=e.session_id JOIN l_items i ON i.id=s.item_id
                        WHERE e.event_id=? AND e.learner=? AND i.round_id=? AND e.server_seq<=? AND e.kind='attempt' AND e.outcome='accepted' ''',
                        (correction['event_id'],learner,round_id,old['evidence_watermark'])).fetchone()
                    _require(row is not None and not json.loads(row['payload_json'])['facts'].get('post_finish'),'Correction outside frozen round',403)
                else:
                    _require(set(correction)=={'kind','ref'} and correction['kind']=='withdrawal','Invalid correction kind')
                    _require(any(i['question_ref']==correction['ref'] for i in r['items']) and c.execute('SELECT 1 FROM l_content_blocks WHERE question_ref_json=?',(_json(correction['ref']),)).fetchone(),'Withdrawal requires a recorded content block',409)
            cumulative=json.loads(old['payload_json']).get('corrections',[])+corrections
            result=self.build_summary(learner,round_id,old['evidence_watermark'],connection=c,corrections=cumulative)
            result.update(corrections=cumulative,reviewer=reviewer)
            revision=old['revision']+1
            c.execute('INSERT INTO l_summary_snapshots VALUES(?,?,?,?,?,?,?,?)',(round_id,revision,old['evidence_watermark'],old['config_version'],old['config_snapshot_json'],_json(result),reason,time.time()))
            return dict(result,revision=revision,correction_reason=reason)
        return self.store._command(learner,'summary_revision',request_id,payload,create)
