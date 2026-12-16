'use strict';
window.ICTClassroom=(()=>{
  let ctx=null,root=null,page=null,message=null,filter=null,launcher=null,classes=[],cid=null,room=null,selected=null,epoch=0,route=0,clockTimer=null,intents=null,pendingPanel=null;
  const timers=new Set();
  const listeners=[];
  const states={draft:'准备稿',open:'进行中',paused:'已暂停',closed:'已收卷'};
  const policies={before_answer:'作答前可见',on_demand:'按需查看',after_submission:'提交后可见',after_feedback:'反馈发布后可见'};
  const kinds={oral_reasoning:'口头解释',reasoning_chain:'推理链',discussion:'课堂讨论',independent_work:'独立作答',prompted_work:'在提示下完成',strategy:'解题策略',not_observed:'尚未观察到'};
  const previewBlockers={paper_revision_or_class_changed:'试卷版本已变化。请返回活动列表后重新选择试卷。',teacher_approval_missing_or_stale:'试卷尚未获得有效批准。请到「组卷与发布」核对。',quality_review_missing_or_stale:'试卷尚未完成复核。请到「组卷与发布」核对。',input_revision_changed:'试卷所用题目的版本已变化。请到「组卷与发布」重新核对。'};
  const defaultDraftSettings={duration_seconds:300,allow_changes:false,knowledge_visibility:'after_feedback',feedback_policy:'after_close'};
  const rosterChanged='接收名单已变化。请核对当前勾选的学生，再点击「保存与预览」。后来加入的学生不会自动勾选。';
  const draftChanged='这份准备稿已被更新，请从活动列表重新打开后核对。';
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function stamp(){const a=ctx?.actor();return {epoch,route,id:a?.id,accountEpoch:a?.epoch};}
  function alive(t){const a=ctx?.actor();return !!(ctx&&ctx.valid()&&t.epoch===epoch&&t.route===route&&a?.id===t.id&&a?.epoch===t.accountEpoch);}
  function stale(){return Object.assign(new Error('页面已切换，原操作可在原记录中核对。'),{stale:true});}
  function stable(v){if(Array.isArray(v))return v.map(stable);if(v&&typeof v==='object')return Object.fromEntries(Object.keys(v).sort().map(k=>[k,stable(v[k])]));return v;}
  function sameRef(x,y){return !!(x&&y&&['kind','id','version','digest'].every(k=>x[k]===y[k]));}
  function displayEditor(parent,initial,id){return window.ICTDocumentExports?.capabilities?.display_options===true?ICTDocumentExports.displayFields(parent,{id,initial}):null;}
  function practiceNotice(parent,context){if(!context?.associated_practice&&!context?.origin_session_ref)return;const n=el('p','wf-banner','关联复练：沿用原活动题目与已接触记录，不作为未见新题复测。原作答和成绩保留。');n.dataset.classroomPractice='true';parent.append(n);}
  function lock(b,value){b.dataset.policyDisabled=String(!!value);b.disabled=!!value;}
  async function request(t,path,data,command=false){if(!alive(t))throw stale();const bridge=ctx,client=intents,classId=cid;try{if(command&&!client)throw new Error('原操作恢复模块未加载，未发送新操作。');const r=await (command?client.call(classId,path,data):bridge.api(path,data));if(!alive(t))throw stale();return r;}catch(e){if(!alive(t))e.stale=true;throw e;}}
  function tell(text,error=false){if(!message)return;message.textContent=text;message.classList.toggle('error',error);}
  function routeFailure(t,error,retry){if(!alive(t)||error.stale)return;root.dataset.state='error';tell(error.message,true);button(page,'重新加载此页面',retry,{id:'classroom-retry-load'});}
  async function act(button,fn){if(button.disabled)return;const t=stamp();button.disabled=true;try{await fn(t);}catch(e){if(alive(t)&&!e.stale)tell(e.message,true);}finally{if(alive(t)&&button.isConnected)button.disabled=button.dataset.policyDisabled==='true';}}
  function button(parent,label,fn,{id,cls='secondary',data}={}){const b=el('button',cls,label);b.type='button';if(id)b.id=id;if(data)Object.assign(b.dataset,data);b.addEventListener('click',()=>act(b,fn));parent.append(b);return b;}
  function field(parent,label,{id,type='text',value='',options,required=false}={}){const wrap=el('label','wf-field');wrap.append(el('span','',label));const n=el(options?'select':type==='textarea'?'textarea':'input');if(id)n.id=id;if(options)for(const [v,text] of Object.entries(options)){const o=el('option','',text);o.value=v;n.append(o);}else if(type==='textarea')n.rows=3;else n.type=type;n.value=value??'';n.required=required;wrap.append(n);parent.append(wrap);return n;}
  function check(parent,label,{id,data,checked=false}={}){const l=el('label','wf-check'),n=el('input');n.type='checkbox';n.checked=checked;if(id)n.id=id;if(data)Object.assign(n.dataset,data);l.append(n,document.createTextNode(label));parent.append(l);return n;}
  function clearTimers(){for(const id of timers)clearTimeout(id);timers.clear();clockTimer=null;}
  function later(t,fn,ms=5000){const id=setTimeout(async()=>{timers.delete(id);if(!alive(t))return;try{if(!document.hidden)await fn();}catch(e){if(alive(t)&&!e.stale)tell('暂未同步成功；显示上次有效记录。'+e.message,true);}if(alive(t))later(t,fn,ms);},ms);timers.add(id);}
  function begin(){clearTimers();route++;selected=null;room=null;page.replaceChildren();launcher?.replaceChildren();delete root.dataset.sessionId;delete root.dataset.sessionState;delete root.dataset.configurationVersion;tell('');paintPending();return stamp();}
  function unmount(){clearTimers();for(const remove of listeners.splice(0))remove();epoch++;route++;ctx=null;root=null;page=null;message=null;filter=null;launcher=null;room=null;selected=null;classes=[];cid=null;intents=null;pendingPanel=null;}
  function paintPending(){if(!pendingPanel||!ctx||ctx.actor()?.role!=='teacher'||!cid)return;pendingPanel.replaceChildren();let p;try{p=intents?.pending(cid);}catch(e){pendingPanel.hidden=false;pendingPanel.append(el('p','error',e.message));return;}pendingPanel.hidden=!p;root.dataset.pendingIntent=String(!!p);if(!p)return;
    pendingPanel.append(el('p','',p.acknowledged?'服务端已确认；本机原恢复记录尚待清理，仍沿用原编号核实。':'原操作结果尚未核实。后续改动未发送，请先核实原操作，避免重复积分或提交。'));
    button(pendingPanel,'重试并核实原操作',async t=>{const result=await request(t,p.path,p.data,true);if(!alive(t))return;tell('原操作已核实；其结果保留在原活动记录中。');if(result.id&&result.configuration_ref)button(pendingPanel,'查看已核实的原活动',()=>detail(result.id));},{id:'classroom-retry-original'});
  }
  function time(v){return v===null||v===undefined?'未设置':new Date(v*1000).toLocaleString();}
  function synced(n){n.textContent='上次同步：'+new Date().toLocaleTimeString()+'；倒计时以服务端窗口为准。';}
  function deadline(n,r,serverTime){if(clockTimer!==null){clearTimeout(clockTimer);timers.delete(clockTimer);clockTimer=null;}const until=r.deadline;if(!until){n.textContent='尚未开始计时';return;}const received=performance.now(),t=stamp();const tick=()=>{if(!alive(t))return;const now=serverTime+(performance.now()-received)/1000,left=Math.max(0,Math.ceil(until-now));n.textContent='窗口剩余 '+Math.floor(left/60)+'分'+String(left%60).padStart(2,'0')+'秒 · 截止 '+time(until)+'（服务端校验）';const id=setTimeout(()=>{timers.delete(id);tick();},1000);clockTimer=id;timers.add(id);};tick();}
  function watch(t,refresh){const run=()=>{if(alive(t)&&!document.hidden)refresh().catch(e=>{if(alive(t)&&!e.stale)tell('暂未取得最新状态；原输入保留。'+e.message,true);});};window.addEventListener('online',run);document.addEventListener('visibilitychange',run);listeners.push(()=>window.removeEventListener('online',run),()=>document.removeEventListener('visibilitychange',run));later(t,refresh);}
  async function mount(host,context){unmount();ctx=context;const teacher=context.actor()?.role==='teacher';root=el('section','classroom-app');root.classList.toggle('classroom-teacher',teacher);root.id='classroom-app';root.dataset.state='loading';host.append(root);const t=stamp();
    const top=el('div','classroom-top');top.append(el('h3','','随堂课堂'));root.append(top);message=el('p','wf-banner');message.id='classroom-message';message.setAttribute('role','status');root.append(message);
    pendingPanel=el('section','wf-feedback');pendingPanel.id='classroom-pending-intent';pendingPanel.hidden=true;root.append(pendingPanel);
    if(teacher){if(!window.ICTClassroomIntents?.create)throw new Error('原操作恢复模块未加载，课堂写操作尚未启用。');const currentEpoch=epoch;intents=ICTClassroomIntents.create({actor:context.actor,send:context.api,onChange:classId=>{if(ctx===context&&epoch===currentEpoch&&cid===classId)paintPending();}});}
    page=el('div','classroom-page');root.append(page);classes=await context.listClasses();if(!alive(t))return;
    if(!classes.length){page.append(el('p','empty','先创建或加入一个班级，再使用真实随堂任务。'));root.dataset.state='ready';return;}
    cid=classes[0].id;filter=field(teacher?top:context.classPickerHost??top,'班级',{id:'classroom-class',options:Object.fromEntries(classes.map(c=>[c.id,c.name])),value:cid});filter.addEventListener('change',()=>{cid=filter.value;list();});
    if(teacher){launcher=el('div','classroom-launch');top.append(launcher);}
    await list();
  }
  async function list(){const t=begin();try{root.dataset.state='loading';
    const teacher=ctx.actor().role==='teacher';
    if(teacher)button(launcher,'发布随堂课题',()=>prepare(),{id:'classroom-new',cls:'primary'});
    const last=el('p','muted');if(!teacher)page.append(last);
    const cards=el('div','classroom-list');page.append(cards);let fingerprint='';
    const refresh=async()=>{const result=await request(t,'/classrooms/classes/'+cid);const key=JSON.stringify(result.items.map(r=>[r.id,r.title,r.configuration_ref||r.classroom?.configuration_ref,r.state,r.submission_ref,r.feedback?.grading_ref]));
      if(key!==fingerprint){
        fingerprint=key;const historyOpen=cards.querySelector('.classroom-history')?.open;cards.replaceChildren();
        if(!result.items.length&&!teacher)cards.append(el('p','empty','尚未收到随堂题。此页会自动检查本班新任务。'));
        if(teacher&&result.items.length)cards.append(el('h4','classroom-list-title','活动记录'));
        const history=el('details','classroom-history');history.open=!!historyOpen;
        for(const r of teacher?[...result.items].reverse():result.items){
          const id=r.classroom?.id||r.id,n=el('article','classroom-row'),state=r.classroom?.state||r.state;
          n.append(el('strong','',r.title||'随堂活动'),el('span','pill',states[state]||state),el('span','muted',time(r.opened_at||r.published_at||r.created_at)));
          button(n,teacher&&state==='draft'?'查看准备稿':'查看活动',()=>detail(id,r.title),{data:{classroomOpen:id}});
          (teacher&&state==='closed'?history:cards).append(n);
        }
        if(history.childElementCount){history.prepend(el('summary','','已收卷（'+history.childElementCount+'）'));cards.append(history);}
      }
      if(!teacher)synced(last);root.dataset.state='ready';};
    await refresh();later(t,refresh);
    }catch(e){routeFailure(t,e,()=>list());}
  }
  function recipientChecks(parent,members,selectedIds=[],{fold=false,open=false}={}){
    if(fold&&!members.length){
      const empty=el('p','wf-banner','本班还没有学生。请从「班级设置」获取邀请码，等学生加入后重新打开本页。');
      empty.id='classroom-empty-roster';parent.append(empty);return [];
    }
    const selected=selectedIds===null?null:new Set(selectedIds);
    const fs=el('fieldset','wf-checks');fs.append(el('legend','',fold?'接收学生':'明确接收学生（不会自动发送给后来加入者）'));
    const rows=members.map(m=>[m.student_id,check(fs,m.display_name,{data:{classroomRecipient:m.student_id},checked:!selected||selected.has(m.student_id)})]);
    if(!fold){parent.append(fs);return rows;}
    const scope=el('section','classroom-roster'),status=el('p','classroom-roster-status');
    status.id='classroom-recipient-count';status.setAttribute('role','status');
    const details=el('details','classroom-roster-details');details.id='classroom-recipient-details';details.open=open;
    details.append(el('summary','','调整接收学生'),fs);
    function update(){
      const count=rows.filter(([,n])=>n.checked).length;
      status.textContent=count===rows.length?'全班接收 · '+count+' 人':'已选 '+count+' / '+rows.length+' 人';
    }
    fs.addEventListener('change',update);update();
    scope.append(status,details,el('p','muted','仅发给投放名单中的学生，之后加入班级的学生不会自动收到。'));parent.append(scope);
    return rows;
  }
  function studentPaperPreview(parent,paper){
    const sheet=el('article','wf-sheet classroom-paper-preview');sheet.append(el('h4','classroom-paper-title',paper.title));
    for(const instruction of paper.instructions)sheet.append(el('p','classroom-paper-instruction',instruction));
    for(const section of paper.sections){
      const group=el('section','classroom-paper-section');group.append(el('h5','',section.title+' · '+section.items.length+' 题'));
      for(const q of section.items){
        const item=el('article','wf-question');item.dataset.questionNumber=q.number;
        item.append(el('p','classroom-paper-item-number','第 '+q.number+' 题 · '+q.points+' 分'),el('div','wf-rich',q.stem));
        if(q.options.length){const options=el('ul','classroom-paper-options');for(const o of q.options)options.append(el('li','wf-rich',(o.id==='true'?'√':o.id==='false'?'×':o.id)+'. '+o.text));item.append(options);}
        if(q.answer_area.lines){const answer=el('div','classroom-paper-blank','作答区');answer.setAttribute('aria-label','学生作答区（仅预览）');item.append(answer);}
        group.append(item);
      }
      sheet.append(group);
    }
    parent.append(sheet);
    window.renderMathInElement?.(sheet,{delimiters:[{left:'$$',right:'$$',display:true},{left:'\\[',right:'\\]',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false}],trust:false,throwOnError:false,strict:'warn',maxExpand:500});
  }
  function draftPayload(draft){return {paper_ref:draft.paper_ref,recipient_ids:draft.recipients.map(r=>r.student_id).sort(),settings:draft.settings};}
  function encodePayload(payload){return JSON.stringify(stable(payload));}
  function windowLabel(value){const mins=Math.floor(value/60),seconds=value%60;return [mins&&mins+' 分钟',seconds&&seconds+' 秒'].filter(Boolean).join(' ');}
  async function prepare(existingId=null,reviewRoster=false){const t=begin();try{root.dataset.state='loading';const [papers,members,saved]=await Promise.all([request(t,'/papers'),ctx.listMembers(cid),existingId?request(t,'/classrooms/'+existingId):Promise.resolve(null)]);if(!alive(t))return;
    if(saved&&(saved.class_id!==cid||saved.state!=='draft'))throw new Error('这份记录不再是当前班级准备稿，请返回活动重新核对。');
    const available=papers.items.filter(p=>p.class_id===cid&&p.paper.work_origin!=='paper_scan_only').map(p=>({id:p.id,ref:p.artifact_ref,label:p.paper.student_paper.title+(p.status==='ready'||ctx.directPaperPublication?'':'（尚未就绪）')}));let draft=saved,lastRequest=saved?encodePayload(draftPayload(saved)):null,saving=false;
    const memberVersions=new Map(members.items.map(m=>[m.student_id,m.version]));
    const rosterDiffers=rows=>rows.some(r=>memberVersions.get(r.student_id)!==r.membership_version);
    let needsRosterReview=reviewRoster||(!!saved&&rosterDiffers(saved.recipients));
    const settings=saved?.settings??defaultDraftSettings;
    let selectedPaper=saved?available.find(p=>sameRef(p.ref,saved.paper_ref))?.id:'';
    if(saved&&!selectedPaper){selectedPaper='saved:'+saved.id;available.unshift({id:selectedPaper,ref:saved.paper_ref,label:'原保存试卷版本 v'+saved.paper_ref.version+'（须预览核对，不自动替换最新版）'});}
    button(page,'返回活动列表',()=>list(),{cls:'quiet'});
    const setup=el('section','classroom-setup'),heading=el('h4','classroom-step-title',saved?'编辑随堂准备稿':'发布随堂课题');heading.tabIndex=-1;setup.append(heading);page.append(setup);
    const form=el('form','wf-form classroom-release-form');setup.append(form);
    const paper=field(form,'选择试卷',{id:'classroom-paper',options:Object.fromEntries([['','从「组卷与发布」选择本班试卷'],...available.map(p=>[p.id,p.label])]),value:selectedPaper,required:true});
    if(!available.length){
      paper.disabled=true;form.append(el('p','wf-banner','本班还没有可用试卷。请先到「组卷与发布」组卷，无需先发成课后作业。'));
      if(ctx.openPapers)button(form,'前往组卷与发布',()=>ctx.openPapers());
    }
    const rosterNotice=needsRosterReview?el('p','wf-banner',rosterChanged):null;
    if(rosterNotice){rosterNotice.id='classroom-roster-review';rosterNotice.setAttribute('role','status');form.append(rosterNotice);}
    const recipients=recipientChecks(form,members.items,saved?saved.recipients.map(r=>r.student_id):null,{fold:true,open:needsRosterReview});const duration=field(form,'答题时长（秒）',{id:'classroom-duration',type:'number',value:settings.duration_seconds,required:true});duration.min='1';duration.step='1';
    const preview=el('button','primary','保存与预览');preview.id='classroom-preview';preview.type='submit';form.append(preview);
    const output=el('section','classroom-preview');output.id='classroom-preview-result';output.hidden=true;page.append(output);
    const payload=()=>{const p=available.find(p=>p.id===paper.value);if(!p)throw new Error('请选择实际存在的本班试卷。');const ids=recipients.filter(([,n])=>n.checked).map(([id])=>id).sort();if(!ids.length)throw new Error('至少明确选择一名接收学生。');return {paper_ref:p.ref,recipient_ids:ids,settings:{...settings,duration_seconds:Number(duration.value)}};};
    function backToSetup(){output.replaceChildren();delete output.dataset.ready;output.hidden=true;setup.hidden=false;tell('');paper.focus();}
    async function showPreview(t,expected){
      const confirm=ctx.directPaperPublication?{confirm_paper:true}:{},result=await request(t,'/classrooms/'+draft.id+'/preview',confirm);
      if(!sameRef(result.configuration_ref,draft.configuration_ref)||encodePayload(draftPayload(result))!==expected)throw new Error(draftChanged);
      if(encodePayload(payload())!==expected)throw new Error('当前设置已变化，请重新核对并保存与预览。');
      if(result.release_blockers.includes('recipient_binding_changed')){await prepare(draft.id,true);return;}
      const hasPaper=Array.isArray(result.paper?.sections)&&result.paper.sections.some(s=>s.items.length),ready=result.ready_to_open===true&&hasPaper;
      output.replaceChildren();
      const title=el('h4','classroom-step-title','学生卷预览');title.tabIndex=-1;output.append(title);
      const status=ready?'已保存准备稿，尚未投放。':result.release_blockers.map(code=>previewBlockers[code]||code).join('；')||'未能读取学生卷，尚不能投放。';
      output.append(el('p',ready?'muted':'wf-banner',status));
      const names=new Map(members.items.map(m=>[m.student_id,m.display_name]));
      const snapshot=el('section','classroom-preview-roster');snapshot.append(el('h5','','接收名单 · '+result.recipients.length+' 人'),el('p','',result.recipients.map(r=>names.get(r.student_id)||'不在当前班级名单中的学生').join('、')),el('p','muted','答题时长：'+windowLabel(result.settings.duration_seconds)+'。之后加入班级的学生不会自动收到。'));
      output.append(snapshot);
      if(hasPaper)studentPaperPreview(output,result.paper);
      const actions=el('div','wf-toolbar classroom-preview-actions');output.append(actions);
      const back=button(actions,'返回设置',backToSetup,{id:'classroom-preview-back'});
      if(ready){
        const start=button(actions,'开始投放',async t=>{
          lock(back,true);
          try{const r=await request(t,'/classrooms/'+result.id+'/start',{expected_ref:result.configuration_ref,...confirm},true);await detail(r.id,result.paper.title);}
          catch(error){if(alive(t)&&error.status===409){
            if(error.code==='recipient_binding_changed'){await prepare(result.id,true);return;}
            start.remove();output.dataset.ready='false';throw new Error(error.code==='revision_changed'||error.code==='classroom_not_draft'?draftChanged:previewBlockers[error.code]||'试卷或接收名单已变化，请重新核对并保存与预览。');
          }throw error;}
          finally{if(alive(t))lock(back,false);}
        },{id:'classroom-start',cls:'primary'});
      }
      setup.hidden=true;output.hidden=false;output.dataset.ready=String(ready);title.focus();
    }
    async function save(t){
      if(saving||!form.reportValidity())return;
      const data=payload(),encoded=encodePayload(data);saving=true;form.inert=true;form.setAttribute('aria-busy','true');tell('');
      try{
        if(!draft)draft=await request(t,'/classrooms',data,true);
        else if(needsRosterReview||encoded!==lastRequest)draft=await request(t,'/classrooms/'+draft.id+'/draft',{...data,expected_ref:draft.configuration_ref,reason:needsRosterReview?'教师通过「保存与预览」核对已变化的接收名单。':'教师通过「保存与预览」修订随堂准备稿。'},true);
        lastRequest=encodePayload(draftPayload(draft));
        if(lastRequest!==encoded)throw new Error(draftChanged);
        // A write may have taken a fresh membership snapshot after the form was loaded.
        if(rosterDiffers(draft.recipients)){await prepare(draft.id,true);return;}
        needsRosterReview=false;rosterNotice?.remove();
        await showPreview(t,encoded);
      }catch(error){
        if(alive(t)&&error.status===409&&error.code==='recipient_not_current_member'){
          if(draft){await prepare(draft.id,true);return;}
          throw new Error('接收名单已变化。请从活动列表重新打开发布页，核对名单后再保存。');
        }
        throw error;
      }finally{if(alive(t)){saving=false;form.inert=false;form.removeAttribute('aria-busy');refreshControls();}}
    }
    form.addEventListener('submit',e=>{e.preventDefault();void act(preview,save);});
    function refreshControls(){lock(preview,!paper.value||!recipients.some(([,n])=>n.checked));}
    form.addEventListener('input',refreshControls);form.addEventListener('change',refreshControls);refreshControls();root.dataset.state='ready';heading.focus();
    }catch(e){routeFailure(t,e,()=>prepare(existingId,reviewRoster));}
  }
  async function detail(id,title){const t=begin();root.dataset.state='loading';try{const r=await request(t,'/classrooms/'+id);room=r;root.dataset.sessionId=id;
    button(page,'返回活动列表',()=>list(),{cls:'quiet'});const heading=el('h3','',title||'随堂活动');page.append(heading);practiceNotice(page,r.classroom||r);const state=el('p','pill');state.id='classroom-state';page.append(state);const clock=el('p','muted'),last=el('p','muted');page.append(clock,last);
    if(ctx.actor().role!=='teacher'){
      heading.textContent=r.title;const copy=el('p','wf-banner');page.append(copy);button(page,r.submission_ref?'查看作答与反馈':'进入作答',()=>ctx.openTask(r.id),{id:'classroom-student-answer',cls:'primary'});
      page.append(el('p','muted','未交、明确不会、照片不清与待复核分开处理，不自动记错。'+(ctx.knowledgeAvailable?'本题知识点按教师设置开放。':'知识卡尚未启用。')));
      const refresh=async()=>{const own=await request(t,'/classrooms/'+id);room=own;const c=own.classroom;state.textContent=states[c.state]||c.state;root.dataset.sessionState=c.state;copy.textContent=own.feedback?'已有教师发布的反馈，可进入作答记录查看。':own.submission_ref?'已提交，批改与反馈以教师发布为准。':own.can_answer?'本轮正在接收作答。':'本轮暂不接收新作答；原记录保留。';deadline(clock,c,c.server_time);synced(last);root.dataset.state='ready';};
      await refresh();later(t,refresh);return;
    }
    if(r.state==='draft'){state.textContent=states.draft;root.dataset.sessionState='draft';root.dataset.configurationVersion=String(r.configuration_ref.version);page.append(el('p','wf-banner','这份准备稿尚未投放，不产生作答或成绩。'));button(page,'编辑此准备稿',()=>prepare(id),{id:'classroom-edit-draft',cls:'primary'});root.dataset.state='ready';return;}
    const layout=el('div','classroom-layout'),main=el('section','classroom-main'),rail=el('aside','classroom-controls');layout.append(main,rail);page.append(layout);
    const statistics=el('section','classroom-statistics');statistics.id='classroom-statistics';main.append(statistics);const gradePanel=el('section','wf-feedback');main.append(gradePanel);
    const closeReason=field(rail,'窗口调整／收卷说明',{id:'classroom-close-reason',type:'textarea',required:true});const controls=el('div','wf-toolbar');rail.append(controls);
    const lifecycle={};for(const [action,label] of [['pause','暂停'],['resume','继续'],['close','结束并收卷']])lifecycle[action]=button(controls,label,async t=>{await request(t,'/classrooms/'+id+'/'+action,{expected_ref:room.configuration_ref,reason:closeReason.value},true);await refresh();},{id:'classroom-'+action});
    button(rail,'查看原始作答／人工逐项评分',()=>ctx.openTask(room.task_id),{id:'classroom-manual-grade'});
    const extra=el('details','classroom-extra');extra.append(el('summary','','重开、设置与补发'));rail.append(extra);const nextDuration=field(extra,'新窗口时长（秒）',{type:'number',value:300}),resubmit=check(extra,'明确允许已经提交的学生重交'),newReason=field(extra,'调整理由',{type:'textarea'});
    button(extra,'重开收卷／关联复练',async t=>{const next=await request(t,'/classrooms/'+id+'/reopen',{expected_ref:room.configuration_ref,duration_seconds:Number(nextDuration.value),allow_resubmit:resubmit.checked,reason:newReason.value},true);await detail(next.id);},{id:'classroom-reopen'});
    extra.append(el('h4','','后续作答策略'),el('p','muted','更改策略不延长现有截止时间；表单绑定其加载时的配置版本。'));
    let policyRef=JSON.parse(JSON.stringify(r.configuration_ref));const policyDuration=field(extra,'后续默认时长（秒；不延长当前窗口）',{id:'classroom-settings-duration',type:'number',value:r.settings.duration_seconds}),policyChanges=check(extra,'允许本窗口内追加修改提交',{id:'classroom-settings-allow-changes',checked:r.settings.allow_changes}),policyKnowledge=field(extra,'后续知识点可见策略',{id:'classroom-settings-knowledge',options:policies,value:r.settings.knowledge_visibility}),policyFeedback=field(extra,'后续反馈发布条件',{id:'classroom-settings-feedback',options:{after_close:'教师收卷后发布',after_submission:'提交后允许教师发布'},value:r.settings.feedback_policy}),policyReason=field(extra,'保存策略的具体说明',{id:'classroom-settings-reason',type:'textarea'});
    const policyDisplay=displayEditor(extra,r.settings.student_display,'classroom-settings-display');let savedDisplay=r.settings.student_display;
    button(extra,'明确保存后续策略',async t=>{const chosen=policyDisplay?policyDisplay.read():savedDisplay;const result=await request(t,'/classrooms/'+id+'/settings',{expected_ref:policyRef,settings:{duration_seconds:Number(policyDuration.value),allow_changes:policyChanges.checked,knowledge_visibility:policyKnowledge.value,feedback_policy:policyFeedback.value,...(chosen?{student_display:chosen}:{})},reason:policyReason.value},true);policyRef=result.configuration_ref;await refresh();tell('策略已保存；原截止时间与历史作答保持。');},{id:'classroom-settings-save'});
    button(extra,'用服务端最新策略替换此表单',async t=>{const latest=await request(t,'/classrooms/'+id);policyRef=latest.configuration_ref;policyDuration.value=latest.settings.duration_seconds;policyChanges.checked=latest.settings.allow_changes;policyKnowledge.value=latest.settings.knowledge_visibility;policyFeedback.value=latest.settings.feedback_policy;savedDisplay=latest.settings.student_display;policyDisplay?.set(savedDisplay);tell('已载入最新策略；只有明确保存才会修改后端。');},{id:'classroom-settings-reload',cls:'quiet'});
    const members=await ctx.listMembers(cid);if(!alive(t))return;const recipientRows=recipientChecks(extra,members.items);
    button(extra,'向明确名单补发',async t=>{await request(t,'/classrooms/'+id+'/recipients',{expected_ref:room.configuration_ref,recipient_ids:recipientRows.filter(([,n])=>n.checked).map(([sid])=>sid),reason:newReason.value},true);await refresh();},{id:'classroom-supplement'});
    const note=el('details','classroom-extra');note.append(el('summary','','记录过程观察（教师私有）'));rail.append(note);const student=field(note,'学生（未分配者也可观察，但不自动发题）',{id:'classroom-observation-student',options:Object.fromEntries(members.items.map(m=>[m.student_id,m.display_name]))}),kind=field(note,'观察类型',{options:kinds,value:'oral_reasoning'}),skills=el('fieldset','wf-checks');skills.append(el('legend','','目标知识点'));note.append(skills);
    const skillRows=(ctx.catalog?.skills||[]).map(s=>[s.id,check(skills,s.title)]),statement=field(note,'具体观察，不以一次表现推断掌握',{type:'textarea'});
    button(note,'保存私有观察',async t=>{await request(t,'/classrooms/'+id+'/observations',{student_id:student.value,target_skills:skillRows.filter(([,n])=>n.checked).map(([sid])=>sid),observation_kind:kind.value,statement:statement.value},true);tell('已保存教师过程观察；未改作答、成绩或知识状态。');},{id:'classroom-observe'});
    const latePanel=el('section','classroom-late');main.append(latePanel);let latestStats=null,lateKey='';const lateDrafts=new Map(),lateCutoffs=new Map();
    function renderLate(records,force=false){
      // Keep the teacher's displayed cutoff frozen until an explicit reread.
      // A silent poll must not rebase acceptance onto newer student work.
      const key=JSON.stringify(stable(records.map(r=>[r.late_ref,r.status,r.submission_ref])));if(!force&&key===lateKey)return;lateKey=key;
      const active=document.activeElement,focused=latePanel.contains(active)?active?.dataset?.lateReason:null,selection=focused?[active.selectionStart,active.selectionEnd]:null;
      for(const n of latePanel.querySelectorAll('[data-late-reason]'))lateDrafts.set(n.dataset.lateReason,n.value);
      latePanel.replaceChildren(el('h4','','晚到记录（未接纳不计作答）'));
      button(latePanel,'重新核对晚到与有效作答切点',async t=>{const result=await request(t,'/classrooms/'+id+'/late');renderLate(result.items,true);tell('已重新读取切点；如存在更新作答，仍由后端拒绝覆盖。');},{id:'classroom-late-refresh',cls:'quiet'});
      for(const arrival of records){const key=arrival.late_ref.id,n=el('article','classroom-row');n.dataset.classroomLateId=key;
        // List insertions/resolutions may rebuild cards, but do not constitute
        // a reread of this record's effective-answer baseline.
        if(force||!lateCutoffs.has(key))lateCutoffs.set(key,arrival.current_last_event_id);
        const reviewedCutoff=lateCutoffs.get(key);
        const name=members.items.find(m=>m.student_id===arrival.student_id)?.display_name||'当前绑定学生';n.append(el('strong','',name),el('span','',arrival.kind==='photo'?'原照片晚到':'文字晚到'),el('span','',({pending:'待教师明确接纳',accepted:'已接纳',submitted_in_new_window:'已在新窗口提交'})[arrival.status]||arrival.status),el('span','muted',time(arrival.received_at)));
        if(arrival.kind==='text')n.append(el('p','',arrival.response_kind==='declared_unknown'?'原记录：学生声明暂不会（不是已确认错误）。':'原回答：'+(Array.isArray(arrival.answer)?arrival.answer.join('、'):arrival.answer??'')));
        button(n,'核对原题与有效作答',()=>ctx.openTask(arrival.task_id),{cls:'quiet'});
        if(arrival.kind==='photo'&&arrival.scan_id&&ctx.openScans)button(n,'核对已分享原图',()=>ctx.openScans(arrival.task_id,arrival.scan_id),{cls:'quiet'});
        if(arrival.status==='pending'){const reason=field(n,'接纳理由',{type:'textarea',value:lateDrafts.get(key)||''});reason.dataset.lateReason=key;
          button(n,'明确接纳此份原记录',async t=>{await request(t,'/classrooms/'+id+'/late/'+key+'/accept',{late_ref:arrival.late_ref,expected_ref:room.configuration_ref,expected_last_event_id:reviewedCutoff,reason:reason.value},true);await refresh();},{data:{classroomAcceptLate:key}});
        }latePanel.append(n);
      }
      if(focused){const n=Array.from(latePanel.querySelectorAll('[data-late-reason]')).find(n=>n.dataset.lateReason===focused);if(n){n.focus();if(selection)n.setSelectionRange(...selection);}}
    }
    async function selectedRequest(t,chosen,path,data){try{const result=await request(t,path,data,true);if(selected!==chosen)throw stale();return result;}catch(e){if(selected!==chosen)e.stale=true;throw e;}}
    async function rules(t,row){selected={studentId:row.student_id,taskId:row.task_id,submissionRef:row.submission_ref};const chosen=selected;
      const suggestion=await selectedRequest(t,chosen,'/classrooms/'+id+'/students/'+row.student_id+'/rules',{expected_submission_ref:row.submission_ref});if(selected!==chosen)return;
      gradePanel.replaceChildren(el('h4','',row.display_name+' · 规则核对（尚未确认）'));
      for(const item of suggestion.items)gradePanel.append(el('p','',`第${item.number}题：${item.status==='graded'?String(item.score)+'分建议':'待教师人工评价'}`));
      const reason=field(gradePanel,'明确确认评分的依据',{id:'classroom-rule-reason',type:'textarea'});
      button(gradePanel,'确认支持的规则评分',async t=>{const g=await selectedRequest(t,chosen,'/classrooms/'+id+'/students/'+row.student_id+'/confirm-rule-scores',{expected_submission_ref:row.submission_ref,expected_suggestion_ref:suggestion.grading_ref,reason:reason.value});if(selected!==chosen)return;showGrade(row,g);await refresh();},{id:'classroom-rule-confirm',cls:'primary'});
    }
    function showGrade(row,g){const chosen=selected;gradePanel.replaceChildren(el('h4','',row.display_name+' · 教师确认评分'),el('p','',g.score===null?'仍有题目待人工评分。':'本次评分：'+g.score+' / '+g.max_score));const answers=check(gradePanel,'同时发布参考答案和解析（明确选择）');
      const publish=button(gradePanel,'发布当前反馈',async t=>{await selectedRequest(t,chosen,'/tasks/'+row.task_id+'/students/'+row.student_id+'/release',{expected_grading_ref:g.grading_ref,include_answers:answers.checked});if(selected!==chosen)return;lock(publish,true);publish.textContent='反馈已发布';await refresh();},{id:'classroom-release',cls:'primary'});lock(publish,g.feedback_released);
    }
    let refreshSerial=0;
    async function refresh(){const serial=++refreshSerial;try{const [fresh,stats,late]=await Promise.all([request(t,'/classrooms/'+id),request(t,'/classrooms/'+id+'/statistics'),request(t,'/classrooms/'+id+'/late')]);
      if(serial!==refreshSerial)throw stale();
      if(!sameRef(fresh.configuration_ref,stats.configuration_ref))throw new Error('课堂配置正在变化，请刷新核对。');room=fresh;latestStats=stats;state.textContent=states[fresh.state]||fresh.state;root.dataset.sessionState=fresh.state;root.dataset.configurationVersion=String(fresh.configuration_ref.version);
      lock(lifecycle.pause,fresh.state!=='open');lock(lifecycle.resume,fresh.state!=='paused');lock(lifecycle.close,!['open','paused'].includes(fresh.state));
      statistics.replaceChildren(el('h4','','本轮真实记录'),el('p','',`已分配：${stats.summary.assigned}　已提交：${stats.summary.submitted}　未交：${stats.summary.not_submitted}`),el('p','',`待批改：${stats.summary.pending_grading}　教师私有已评：${stats.summary.confirmed_private}　已发布反馈：${stats.summary.feedback_released}　待接纳晚到：${stats.summary.pending_late_students}`));
      for(const item of stats.items){statistics.append(el('p','',`第${item.number}题：有效客观评分 ${item.objective.denominator} 份，正确 ${item.objective.correct}；明确不会 ${item.declared_unknown}，空白 ${item.empty}，照片待确认 ${item.photo_pending}。`));
        const options=Object.entries(item.option_distribution);if(options.length){const distribution=el('section','classroom-option-distribution');distribution.dataset.classroomDistribution=item.number;
          distribution.append(el('h5','',`第${item.number}题 · 选项分布`),el('p','muted',`有效选项作答人数：${item.option_response_denominator}（仅计当前已提交的有效选项作答，不是正确率；多选各选项可重复计人）。`));
          const list=el('ul');for(const [id,count] of options){const choice=el('li','',`${id}：${count} 人`);choice.dataset.optionId=id;choice.dataset.optionCount=String(count);list.append(choice);}distribution.append(list);statistics.append(distribution);
        }
      }
      for(const error of stats.knowledge_errors)statistics.append(el('p','muted',`${error.skill_id}：${error.affected_students} 名学生有当前已确认错误（不是掌握率）。`));
      for(const row of stats.students){const n=el('div','classroom-row');n.append(el('span','',row.display_name),el('span','muted',row.submission_ref?'已提交':'尚未有效提交'));if(row.submission_ref)button(n,'核对规则',t=>rules(t,row),{data:{classroomRules:row.student_id}});statistics.append(n);}
      renderLate(late.items);
      deadline(clock,fresh,stats.server_time);synced(last);root.dataset.state='ready';
    }catch(e){if(serial!==refreshSerial)e.stale=true;throw e;}
    }
    await refresh();later(t,refresh);
    }catch(e){if(alive(t)&&!e.stale){root.dataset.state='error';tell(e.message,true);}throw e;}
  }
  async function mountTask(host,context){unmount();ctx=context;root=el('section','classroom-task');host.append(root);const t=stamp(),initial=context.task,sessionId=initial.classroom.id;
    practiceNotice(root,initial.classroom);
    const status=el('p','pill');status.id='classroom-task-status';root.append(status);const clock=el('p','muted'),last=el('p','muted');last.id='classroom-task-last-sync';root.append(clock,last);
    message=el('p','wf-banner');message.id='classroom-task-message';message.setAttribute('role','status');root.append(message);
    const reload=button(root,'核对当前窗口与最新记录',()=>context.reloadTask(initial.id),{id:'classroom-task-refresh',cls:'quiet'});
    root.append(el('p','muted',(context.knowledgeAvailable?'本题知识点按教师设置开放。':'知识卡尚未启用。')+'课堂配置来自后端；计时归零不会自行生成提交或零分。'));
    const local=el('section','classroom-local-late'),receipts=el('section','classroom-own-late');root.append(local,receipts);let serial=0,localKey='',receiptKey='';
    const sameRef=(x,y)=>!!(x&&y&&['kind','id','version','digest'].every(k=>x[k]===y[k]));
    function authority(fresh){const c=fresh.classroom,changed=!sameRef(c.configuration_ref,initial.classroom.configuration_ref);status.textContent='随堂状态：'+(states[c.state]||c.state);reload.hidden=!changed&&fresh.submission_ref?.digest===initial.submission_ref?.digest;
      context.onAuthority(fresh,changed);deadline(clock,c,c.server_time);if(changed)tell('课堂窗口或设置已更新。原输入与待同步记录保留在原版本；请先核对当前窗口，或明确作为晚到发送。');
    }
    authority(initial);
    async function refresh(){const requestNumber=++serial;try{
      const [fresh,rows,late]=await Promise.all([request(t,'/tasks/'+initial.id),context.box.list(initial.id),request(t,'/classrooms/'+sessionId+'/late')]);
      if(!alive(t)||requestNumber!==serial)throw stale();authority(fresh);synced(last);
      const unresolved=late.items.filter(r=>r.status==='pending');context.onLateStatus(unresolved.length);
      const key=JSON.stringify(rows.map(r=>[r.sequence,r.state,r.error,r.configuration_ref]));
      if(key!==localKey){localKey=key;local.replaceChildren();for(const row of rows){if(!row.configuration_ref||row.configuration_ref.id!==sessionId)continue;const n=el('article','wf-feedback');n.append(el('h4','',`第${row.item_id}题 · 本机原记录`),el('p','',row.response_kind==='declared_unknown'?'原声明：暂不会':Array.isArray(row.answer)?row.answer.join('、'):row.answer),el('p','muted','原配置版本 '+row.configuration_ref.version+'；尚未获得有效作答回执。'));
          if(row.state==='attention'||!fresh.can_answer)button(n,'明确作为晚到原记录发送',async t=>{await context.box.submitLate(initial.id,row.sequence);if(!alive(t))return;await context.onLateResolved();await refresh();},{data:{classroomSendLate:String(row.sequence)}});
          local.append(n);}}
      const fingerprint=JSON.stringify(late.items.map(r=>[r.late_ref,r.status,r.submission_ref]));
      if(fingerprint!==receiptKey){receiptKey=fingerprint;receipts.replaceChildren();for(const r of late.items){const n=el('p','wf-banner');n.dataset.classroomLateStatus=r.status;n.textContent=r.status==='pending'?'晚到原记录已接收，等待教师明确接纳；尚未形成有效提交。':r.status==='accepted'?'教师已接纳此份原记录，实际提交版本可核对。':'原照片已在新窗口形成真实提交。';receipts.append(n);}}
    }catch(e){if(requestNumber!==serial)e.stale=true;throw e;}}
    try{await refresh();}catch(e){if(alive(t)&&!e.stale)tell('暂未同步最新课堂状态；原输入保留。'+e.message,true);}
    if(alive(t))watch(t,refresh);
  }
  return {mount,mountTask,unmount,capabilities:{canonical_local:true}};
})();
