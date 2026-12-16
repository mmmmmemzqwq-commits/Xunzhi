'use strict';
window.ICTKnowledge=(()=>{
  let current=null;
  const stateLabels={unexplored:'尚未探索',practicing:'正在练习',independent:'初步独立完成',stable_retest:'复测表现稳定',needs_practice:'需要巩固'};
  const reasons={no_evidence:'尚无有效学习证据，不表示你不会。',insufficient_independent_evidence:'正在积累不同题族的有效首答证据。',
    independent_threshold_met:'已达到本班规则要求的不同题族首答证据。',spaced_retest_met:'已达到不同题族数量，并有间隔后的真实复测证据。',
    confirmed_error_needs_followup:'最近确认的错误需要后续巩固；此前仍有效的进步不会被清空。'};
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function alive(m){return current===m&&!m.stopped&&m.ctx.valid()&&m.ctx.actor()?.id===m.viewer&&m.host.isConnected;}
  function unmount(){const m=current;if(!m)return;m.stopped=true;clearInterval(m.timer);m.controller?.unmount();m.host.replaceChildren();current=null;}
  function button(m,parent,label,fn,id,cls='secondary'){const b=el('button',cls,label);b.type='button';if(id)b.id=id;
    b.addEventListener('click',()=>m.ctx.busy(b,fn));parent.append(b);return b;}
  function input(parent,label,id,{value='',type='text',options,required=false}={}){
    const wrap=el('label','km-field');wrap.append(el('span','',label));const n=el(options?'select':type==='textarea'?'textarea':'input');n.id=id;
    if(options)for(const [id,title] of options){const o=el('option','',title);o.value=id;n.append(o);}else if(type==='textarea')n.rows=3;else n.type=type;
    n.value=value;n.required=required;wrap.append(n);parent.append(wrap);return n;
  }
  function checkbox(parent,label,checked=false){const l=el('label','km-check'),n=el('input');n.type='checkbox';n.checked=checked;l.append(n,document.createTextNode(label));parent.append(l);return n;}
  function base(m){return '/knowledge/classes/'+m.classId;}
  function clearGraph(m){m.controller?.unmount();m.controller=null;m.map.replaceChildren();m.detail.replaceChildren();m.graph=null;}
  function showError(m,e){if(!alive(m))return;clearGraph(m);m.overview.replaceChildren();m.aux.replaceChildren();delete m.app.dataset.learnerId;m.app.dataset.state='error';m.status.textContent=e.code==='knowledge_capacity_exceeded'?
    '记录超过当前聚合预算，未将旧快照冒充最新状态。原作答与历史保留，请稍后重试。':e.message;m.status.className='wf-banner';}
  async function mount(host,ctx){
    unmount();const initial=ctx.initialSelection||null,m={host,ctx,viewer:ctx.actor().id,teacher:ctx.actor().role==='teacher',seq:0,stopped:false,selected:initial?.nodeId||null,initial,requireSelection:!!(initial&&!initial.learnerId&&ctx.actor().role==='teacher')};current=m;
    m.app=el('section','km-app');m.app.id='knowledge-app';m.app.dataset.state='loading';host.append(m.app);
    const head=el('div','km-header');head.append(el('h3','',m.teacher?'班级学情与知识导图':'我的知识导图'));
    button(m,head,'刷新学习证据',()=>loadClass(m),'knowledge-refresh');button(m,head,'变化历史',()=>history(m),'knowledge-history');m.app.append(head);
    if(initial?.onReturn)button(m,head,'返回原题与草稿',initial.onReturn,'knowledge-return-task');
    m.app.append(el('p','km-intro','依据教师已发布反馈和本地规则。暗淡是尚未探索，不等于不会；不展示掌握概率。'));
    const selectors=el('div','km-selectors');m.classSelect=input(selectors,'班级','knowledge-class',{options:[]});
    if(m.teacher)m.studentSelect=input(selectors,'学生','knowledge-student',{options:[]});m.app.append(selectors);
    m.overview=el('section','km-overview');m.app.append(m.overview);m.status=el('p','km-source','正在读取真实学习记录…');m.app.append(m.status);
    const grid=el('div','km-grid');m.map=el('section','km-map');m.map.setAttribute('aria-label','知识分支画布');m.detail=el('aside','km-detail');m.detail.id='knowledge-detail';m.detail.setAttribute('aria-live','polite');
    grid.append(m.map,m.detail);m.app.append(grid);m.aux=el('section','km-aux');m.app.append(m.aux);
    if(m.teacher){const controls=el('div','km-teacher-controls');button(m,controls,'评估规则',()=>settings(m),'knowledge-settings');button(m,controls,'维护细分题型',()=>types(m),'knowledge-types');m.app.append(controls);}
    const classes=await ctx.listClasses();if(!alive(m))return;
    for(const c of classes){const o=el('option','',c.name);o.value=c.id;m.classSelect.append(o);}
    if(!classes.length){m.app.dataset.state='empty';m.status.textContent='请先建立或加入班级，再查看该班级范围内的学习证据。';return;}
    if(initial?.classId&&!classes.some(c=>c.id===initial.classId)){m.app.dataset.state='error';m.status.textContent='原题所属班级的当前权限已变化，未切换到其他班级。';return;}
    m.classId=initial?.classId||classes[0].id;m.learnerId=initial?.learnerId||null;m.classSelect.value=m.classId;
    m.classSelect.addEventListener('change',()=>ctx.busy(m.classSelect,async()=>{m.classId=m.classSelect.value;m.learnerId=null;m.selected=null;m.aux.replaceChildren();await loadClass(m);}));
    m.studentSelect?.addEventListener('change',()=>ctx.busy(m.studentSelect,async()=>{m.requireSelection=false;m.learnerId=m.studentSelect.value;m.selected=m.initial?.nodeId||null;m.aux.replaceChildren();await loadGraph(m);}));
    await loadClass(m);if(!alive(m))return;
    m.timer=setInterval(()=>{if(alive(m)&&!document.hidden&&m.learnerId)poll(m);},20000);
  }
  async function loadClass(m){
    if(!alive(m))return;const seq=++m.seq;clearGraph(m);m.overview.replaceChildren();m.aux.replaceChildren();m.app.dataset.state='loading';m.status.textContent='核对当前班级与学习记录…';
    try{
      if(m.teacher){const o=await m.ctx.api(base(m)+'/overview');if(!alive(m)||m.seq!==seq)return;m.overviewData=o;renderOverview(m,o);
        m.studentSelect.replaceChildren();for(const s of o.students){const option=el('option','',s.display_name);option.value=s.student_id;m.studentSelect.append(option);}
        if(m.initial?.learnerId&&!o.students.some(s=>s.student_id===m.learnerId)){m.learnerId=null;m.app.dataset.state='error';m.status.textContent='原先选择的学生已不在当前授权名单中，未自动换人。';return;}
        if(m.requireSelection){const placeholder=el('option','','请选择学生');placeholder.value='';m.studentSelect.prepend(placeholder);m.studentSelect.value='';m.app.dataset.state='ready';m.status.textContent='先明确选择学生，再查看这个知识点的学习证据。';return;}
        if(!o.students.some(s=>s.student_id===m.learnerId))m.learnerId=o.students[0]?.student_id||null;
        if(!m.learnerId){m.app.dataset.state='empty';m.status.textContent='班级尚无当前有效学生，未生成虚构学情。';return;}m.studentSelect.value=m.learnerId;
      }else m.learnerId=m.viewer;
      await loadGraph(m);
    }catch(e){if(!alive(m)||seq!==m.seq)return;showError(m,e);if(!e.stale)throw e;}
  }
  function sameRef(a,b){return !!a&&!!b&&a.id===b.id&&a.version===b.version&&a.digest===b.digest;}
  async function poll(m){
    const g=await loadGraph(m,false);if(!g||!m.teacher||!alive(m))return;
    const seq=m.seq,cid=m.classId,sid=m.learnerId;
    try{
      const o=await m.ctx.api('/knowledge/classes/'+cid+'/overview');
      if(!alive(m)||seq!==m.seq||cid!==m.classId||sid!==m.learnerId)return;
      const selected=o.students.find(s=>s.student_id===sid);
      if(!selected||!sameRef(selected.snapshot_ref,g.snapshot_ref)){
        m.overview.replaceChildren(el('p','wf-banner','班级学情已变化，本次统计未与当前导图对齐，请刷新学习证据。'));return;
      }
      m.overviewData=o;renderOverview(m,o);m.studentSelect.replaceChildren();
      for(const s of o.students){const option=el('option','',s.display_name);option.value=s.student_id;m.studentSelect.append(option);}m.studentSelect.value=sid;
    }catch(e){if(alive(m)&&seq===m.seq&&cid===m.classId&&sid===m.learnerId)m.overview.replaceChildren(el('p','wf-banner','本次班级学情刷新失败，未继续显示旧统计，请刷新重试。'));}
  }
  function renderOverview(m,o){
    m.overview.replaceChildren(el('h4','','本班任务概览'),el('p','',`已提交 ${o.summary.submitted} 份 / 已分配 ${o.summary.assigned} 份；未交 ${o.summary.not_submitted} 份；待有效反馈 ${o.summary.awaiting_feedback} 份。`),el('p','muted',o.note));
    const list=el('div','km-students');for(const s of o.students){const row=el('div','km-student-row');
      row.append(el('strong','',s.display_name),el('span','',`已交 ${s.summary.submitted}/${s.summary.assigned} · 待反馈 ${s.summary.awaiting_feedback}`));
      button(m,row,'查看导图',async()=>{m.learnerId=s.student_id;m.studentSelect.value=s.student_id;await loadGraph(m);});list.append(row);}m.overview.append(list);
    if(o.knowledge_distribution?.length){const wrap=el('div','km-summary-wrap'),table=el('table','km-knowledge-summary');
      table.append(el('caption','','各知识点当前状态（人数；不是掌握率）'));const head=el('tr');head.append(el('th','','知识点'));
      const order=['needs_practice','practicing','independent','stable_retest','unexplored'];for(const state of order)head.append(el('th','',stateLabels[state]));
      const thead=el('thead');thead.append(head);table.append(thead);const tbody=el('tbody');
      for(const skill of o.knowledge_distribution){const row=el('tr');row.append(el('th','',skill.title));for(const state of order)row.append(el('td','',skill.states[state]));tbody.append(row);}
      table.append(tbody);wrap.append(table);m.overview.append(wrap);}
  }
  async function loadGraph(m,clear=true){
    if(!alive(m)||!m.learnerId)return;const seq=++m.seq,cid=m.classId,sid=m.learnerId;
    if(clear){clearGraph(m);m.aux.replaceChildren();}m.app.dataset.state='loading';
    try{
      const g=await m.ctx.api('/knowledge/classes/'+cid+'/students/'+sid);if(!alive(m)||seq!==m.seq||cid!==m.classId||sid!==m.learnerId)return;
      if(m.graph&&!sameRef(m.graph.snapshot_ref,g.snapshot_ref)&&m.aux.dataset.panel==='history'){
        m.aux.replaceChildren(el('p','muted','学习证据或成员关系已变化，旧历史面板已关闭；请重新打开变化历史。'));delete m.aux.dataset.panel;
      }
      m.graph=g;m.app.dataset.learnerId=g.learner_id;m.app.dataset.snapshotVersion=String(g.snapshot_ref.version);m.app.dataset.state='ready';
      m.status.textContent=`仅当前班级教师任务 · ${g.summary.unique_attempts} 个真实提交题目 · 已探索 ${g.summary.explored_skills}/${g.summary.skill_count} 个知识点（不是掌握率）。${g.source_coverage?.included_answer_origins?.includes('reviewed_paper_scan')?'已复核纸卷以教师任务计入；未整理拍卷及旧学习小组、自由库记录未接入。':'学习小组、自由库和拍卷记录尚未接入。'}`;
      const props={graph:g,viewerId:m.viewer,focusNodeId:m.initial?.nodeId,focusRequest:m.initial?.requestId,onSelect:id=>{if(alive(m)){m.selected=id;renderDetail(m);}}};
      if(window.ICTKnowledgeGraph){if(m.controller)m.controller.update(props);else m.controller=ICTKnowledgeGraph.mount(m.map,props);}
      else{m.map.replaceChildren(el('p','wf-banner','图形模块暂不可用。以下文字节点仍可查看真实证据。'));for(const n of g.nodes.filter(n=>n.kind==='skill'))button(m,m.map,n.title+' · '+n.state_label,()=>{m.selected=n.id;renderDetail(m);});}
      if(!g.nodes.some(n=>n.id===m.selected))m.selected=g.nodes.find(n=>n.kind==='skill')?.id||g.focus_root_id;renderDetail(m);return g;
    }catch(e){if(alive(m)&&seq===m.seq)showError(m,e);return null;}
  }
  function renderDetail(m){
    const n=m.graph?.nodes.find(n=>n.id===m.selected);m.detail.replaceChildren();if(!n)return;
    const title=el('h3','',n.title);title.id='knowledge-node-title';m.detail.append(title,el('p','muted',n.description||'课程范围；教材与章节尚待确认。'));
    if(!n.skill_id){m.detail.append(el('p','','父节点只组织知识分支，不以部分子节点点亮宣称整个章节掌握。'));return;}
    m.detail.append(el('span','km-state km-'+n.state,n.state_label));
    if(n.milestone!==n.state&&['independent','stable_retest'].includes(n.milestone))m.detail.append(el('p','km-milestone','此前仍有效的进步：'+n.milestone_label+'。本次提醒不会删除这些记录。'));
    for(const code of n.reason_codes)m.detail.append(el('p','',reasons[code]||'依据本次有效学习记录更新。'));
    const settings=m.graph.policy.settings;m.detail.append(el('p','km-rule',`规则 v${m.graph.policy.policy_ref.version}：初步独立需 ${settings.independent_families} 个不同题族；稳定复测需 ${settings.stable_families} 个及至少 ${settings.retest_gap_seconds/3600} 小时间隔。独立仅指系统记录范围。`));
    m.detail.append(el('p','',`当前有效独立题族：${n.independent_families}；确认的错误记录：${n.confirmed_errors}。`));
    if(n.kind==='skill'&&!m.graph.nodes.some(t=>t.kind==='problem_type'&&t.parent_id===n.id))m.detail.append(el('p','muted','细分数学题型待教师确认，不用“填空/选择”等作答格式代替。'));
    if(m.teacher)button(m,m.detail,'按这个知识点组卷',()=>m.ctx.createPaper({skillId:n.skill_id,classId:m.classId}),'knowledge-create-paper','primary');
    m.detail.append(el('h4','','本次依据'));
    if(!n.evidence.length)m.detail.append(el('p','muted','尚无此节点的有效作答证据。可以先完成老师布置的相关任务。'));
    for(const e of n.evidence){const item=el('article','km-evidence');
      const label=e.state==='correct'?(e.independent?'教师确认正确 · 符合系统首答条件':'教师确认正确 · 不计独立首答'):e.state==='incorrect'||e.state==='partial'?'教师确认需巩固':e.feedback_state==='photo_review_pending'?'照片复核已修订 · 等待重新批改':e.feedback_state==='correction_pending'?'批改修正待发布 · 不计正确或错误':'待有效反馈 · 不计正确或错误';
      item.append(el('strong','',label),el('p','muted',(e.paper_type==='retest'?'复测任务 · ':'')+new Date(e.occurred_at*1000).toLocaleString()));
      const qualification={knowledge_help_provided:'本次提交前已提供针对性知识帮助，不计为完全无帮助的独立首答；不表示已经阅读或掌握。',photo_original_timing_unknown:'纸卷的原答题时间及提示使用未知，不据此认定独立首答。',known_same_question_photo:'首个线上作答前已有同题纸卷记录；独立性证据不足，不代表使用过帮助。',first_event_context_unknown:'旧版首答未保存当时的接触背景，保留练习但不计独立首答。'};
      qualification.related_thinking_practice='本题是与原错题关联的推理练习，保留有效练习证据，不当作未见独立复测。';qualification.thinking_question_previously_provided='首答前已提供过本题的相关推理候选，不能视作未见独立首答；不表示已经阅读或理解。';
      if(qualification[e.independence_reason])item.append(el('p','muted',qualification[e.independence_reason]));
      if(e.source==='reviewed_practice'){
        item.append(el('p','muted','教师复核的自主练习；不据此认定独立首答。'));
        const b=button(m,item,'查看这次自主练习依据',()=>m.ctx.openPracticeEvidence(e,m.classId,m.learnerId));b.dataset.evidencePractice=e.source_observation_ref.id;
      }else{const b=button(m,item,`查看第${e.number}题 · ${e.task_title}`,()=>m.ctx.openTask(e.task_id));b.dataset.evidenceTask=e.task_id;}m.detail.append(item);
    }
  }
  async function history(m,before=null,append=false){
    if(!alive(m)||!m.graph)return;const key=m.classId+':'+m.learnerId+':'+m.graph.membership_version;
    const h=await m.ctx.api(base(m)+'/students/'+m.learnerId+'/history'+(before?'/'+before:''));if(!alive(m)||!m.graph||key!==m.classId+':'+m.learnerId+':'+m.graph.membership_version)return;
    if(!append)m.aux.replaceChildren(el('h3','','学习状态变化历史'),el('p','muted','这是当时的证据与规则快照。教师纠错或规则调整后，以当前导图为准。'));m.aux.dataset.panel='history';
    m.aux.querySelector('#knowledge-history-more')?.remove();
    for(const item of h.items){const n=el('article','km-history'),now=m.graph.snapshot_ref,r=item.snapshot_ref;const isCurrent=r.id===now.id&&r.version===now.version&&r.digest===now.digest;
      n.append(el('strong','',`快照 v${item.snapshot_ref.version}${isCurrent?' · 当前':''}`),el('span','muted',new Date(item.materialized_at*1000).toLocaleString()));
      if(!item.changes.length)n.append(el('p','','依据或规则版本更新，没有新的节点状态变化。'));
      for(const ch of item.changes){const name=m.graph.nodes.find(n=>n.id===ch.node_id)?.title||'历史节点';n.append(el('p','',name+'：'+stateLabels[ch.from_state]+' → '+stateLabels[ch.to_state]));}m.aux.append(n);}
    if(h.next_before_version)button(m,m.aux,'更早的记录',()=>history(m,h.next_before_version,true),'knowledge-history-more');
  }
  async function settings(m){
    if(!alive(m)||!m.teacher)return;const cid=m.classId,p=await m.ctx.api(base(m)+'/policy');if(!alive(m)||cid!==m.classId)return;
    m.aux.replaceChildren(el('h3','','本班评估规则'),el('p','muted','修改阈值会产生新版本并重算节点，不修改作答与教师分数。'));m.aux.dataset.panel='policy';
    const f=el('form','km-form');m.aux.append(f);
    const independent=input(f,'初步独立需要的不同题族（2—8）','knowledge-policy-independent',{value:p.settings.independent_families,type:'number',required:true});independent.min='2';independent.max='8';
    const stable=input(f,'稳定复测需要的不同题族（高于初步值，至多12）','knowledge-policy-stable',{value:p.settings.stable_families,type:'number',required:true});stable.min='3';stable.max='12';
    const gap=input(f,'复测最短间隔（小时，1—720）','knowledge-policy-gap',{value:p.settings.retest_gap_seconds/3600,type:'number',required:true});gap.min='1';gap.max='720';gap.step='any';
    const reason=input(f,'调整原因','knowledge-policy-reason',{type:'textarea',required:true});const save=el('button','primary','保存规则新版本');save.id='knowledge-policy-save';save.type='submit';f.append(save);
    f.addEventListener('submit',e=>{e.preventDefault();m.ctx.busy(save,async()=>{
      if(!alive(m)||cid!==m.classId)return;await m.ctx.command(base(m)+'/policy',{expected_ref:p.policy_ref,settings:{independent_families:Number(independent.value),stable_families:Number(stable.value),retest_gap_seconds:Math.round(Number(gap.value)*3600)},reason:reason.value});
      if(!alive(m)||cid!==m.classId)return;m.aux.replaceChildren();await loadClass(m);m.ctx.notice('规则已版本化保存，导图按有效证据重算。');
    });});
  }
  async function types(m,editing=null){
    if(!alive(m)||!m.teacher||!m.graph)return;const cid=m.classId,[tax,q]=await Promise.all([m.ctx.api(base(m)+'/types'),m.ctx.api('/questions')]);
    if(!alive(m)||cid!==m.classId||!m.graph)return;
    m.aux.replaceChildren(el('h3','','教师确认的细分数学题型'),el('p','muted','名称和知识点由教师确认，绑定当前已审定题目。题目修订后需重新审定映射；选择/填空只是作答形式。'));m.aux.dataset.panel='types';
    const list=el('div','km-type-list');list.id='knowledge-type-list';m.aux.append(list);
    for(const t of tax.types){const row=el('article','km-type-row');row.append(el('strong','',t.title),el('p','muted',t.description));
      button(m,row,'编辑',()=>types(m,t.id));button(m,row,'删除此题型',async()=>{const reason=prompt('填写删除这个题型映射的原因（保留历史）：');if(!reason)return;
        await m.ctx.command(base(m)+'/types',{expected_ref:tax.taxonomy_ref,types:tax.types.filter(v=>v.id!==t.id),reason});if(alive(m)&&cid===m.classId){await loadGraph(m);await types(m);}});list.append(row);}
    const edit=tax.types.find(t=>t.id===editing),skillId=m.graph.nodes.find(n=>n.id===m.selected)?.skill_id||'S01';
    const f=el('form','km-form');m.aux.append(f);
    const title=input(f,'题型名称','knowledge-type-title',{value:edit?.title||'',required:true});title.maxLength=80;
    const description=input(f,'题型说明','knowledge-type-description',{value:edit?.description||'',type:'textarea'});description.maxLength=1000;
    const skillSet=el('fieldset','km-checks');skillSet.append(el('legend','','关联知识点'));f.append(skillSet);
    const skills=m.graph.nodes.filter(n=>n.kind==='skill').map(n=>[n.skill_id,checkbox(skillSet,n.title,edit?edit.skill_ids.includes(n.skill_id):n.skill_id===skillId)]);
    const candidates=el('fieldset','km-checks');candidates.append(el('legend','','选择已审定题目作为映射依据'));f.append(candidates);
    const questions=q.items.filter(v=>v.status==='confirmed').map(v=>{const n=checkbox(candidates,v.content.stem,!!edit?.question_refs.some(r=>r.id===v.id&&r.version===v.artifact_ref.version&&r.digest===v.artifact_ref.digest));n.dataset.typeQuestionId=v.id;return [v,n];});
    const reason=input(f,'确认或修改原因','knowledge-type-reason',{type:'textarea',required:true});const save=el('button','primary',edit?'保存题型修改':'确认并添加题型');save.type='submit';save.id='knowledge-type-save';f.append(save);
    f.addEventListener('submit',e=>{e.preventDefault();m.ctx.busy(save,async()=>{
      if(!alive(m)||cid!==m.classId)return;const value={id:edit?.id||crypto.randomUUID().replaceAll('-',''),title:title.value,description:description.value,
        skill_ids:skills.filter(([,n])=>n.checked).map(([id])=>id),question_refs:questions.filter(([,n])=>n.checked).map(([q])=>q.artifact_ref)};
      const values=edit?tax.types.map(t=>t.id===edit.id?value:t):[...tax.types,value];
      await m.ctx.command(base(m)+'/types',{expected_ref:tax.taxonomy_ref,types:values,reason:reason.value});if(!alive(m)||cid!==m.classId)return;
      await loadGraph(m);await types(m);m.ctx.notice('题型及其审定题目映射已保存新版本。');
    });});
  }
  return {mount,unmount};
})();
