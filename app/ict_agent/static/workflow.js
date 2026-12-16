'use strict';
window.ICTWorkflow=(()=>{
  let ctx=null,root=null,body=null,meta=null,generation=0,view=0,current=null,queue=Promise.resolve(),box=null;
  const urls=new Set(),dirty=new Map(),saves=new Map();
  const types={number:'数值填空',linear_expression:'代数式',choice:'单选',multiple_choice:'多选',judgment:'判断',written:'解答题'};
  const states={assigned:'待完成',in_progress:'进行中',submitted:'已提交',pending_review:'待复核',completed:'已完成',open:'进行中',closed:'已结束'};
  const purposes={foundation:'基础巩固',same_type_variant:'同类变式',transfer:'适度迁移'};
  const checkNames={content:'题面与选项完整',answer:'答案正确且适用',knowledge:'知识点关联有依据',rubric:'分值与评分点完整',source_usage:'来源与使用范围已核对',completeness:'完整卷与题量完整',answers:'答案与每题对应',layout:'版面与作答区域可用',selection:'选题与目标／错题依据一致'};
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function actor(){return ctx?.actor();}
  function valid(g,v){return ctx&&generation===g&&(v===undefined||view===v);}
  function error(text){throw new Error(text);}
  function api(path,data){return ctx.api('/workflow'+path,data);}
  function command(path,data){return ctx.command('/workflow'+path,data);}
  function math(n){if(window.renderMathInElement)renderMathInElement(n,{delimiters:[{left:'$$',right:'$$',display:true},{left:'\\[',right:'\\]',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false}],trust:false,throwOnError:false,strict:'warn',maxExpand:500});}
  function text(n,value,cls='wf-rich'){n.append(el('div',cls,Array.isArray(value)?value.join('、'):value??'未作答'));}
  function button(parent,label,fn,{id,cls='secondary',data}={}){
    const b=el('button',cls,label);b.type='button';if(id)b.id=id;if(data)Object.assign(b.dataset,data);
    b.addEventListener('click',()=>ctx?.busy(b,fn));parent.append(b);return b;
  }
  function field(parent,label,{id,type='text',value='',required=false,options=null,rows=3}={}){
    const wrap=el('label','wf-field');wrap.append(el('span','',label));
    const n=el(options?'select':type==='textarea'?'textarea':'input');if(id)n.id=id;
    if(options)for(const [v,t] of Object.entries(options)){const o=el('option','',t);o.value=v;n.append(o);}
    else if(type==='textarea')n.rows=rows;else n.type=type;
    n.value=value??'';if(options&&!Object.hasOwn(options,String(value??''))&&n.options.length)n.selectedIndex=0;
    n.required=required;if(type==='number')n.step='any';wrap.append(n);parent.append(wrap);return n;
  }
  function check(parent,label,{id,checked=false,value}={}){
    const l=el('label','wf-check'),n=el('input');n.type='checkbox';n.checked=checked;if(id)n.id=id;if(value)n.value=value;l.append(n,document.createTextNode(label));parent.append(l);return n;
  }
  function form(parent,submit,label,id){
    const f=el('form','wf-form');parent.append(f);f.addEventListener('submit',e=>{e.preventDefault();ctx.busy(e.submitter,submit);});
    const end=()=>{const b=el('button','primary',label);b.type='submit';if(id)b.id=id;f.append(b);return b;};return [f,end];
  }
  function heading(title,copy){body.replaceChildren(el('h2','',title));if(copy)body.append(el('p','muted',copy));}
  function chips(parent,skills){for(const id of skills||[])parent.append(el('span','pill',meta?.catalog.skills.find(s=>s.id===id)?.title||id));}
  function checks(parent,names){const wrap=el('fieldset','wf-checks');wrap.append(el('legend','','逐项核对后勾选（不是AI复核）'));parent.append(wrap);return names.map(id=>[id,check(wrap,checkNames[id]||id)]);}
  function skillChecks(parent,selected=[]){const wrap=el('fieldset','wf-checks');wrap.append(el('legend','','相关知识点'));parent.append(wrap);return meta.catalog.skills.map(s=>[s.id,check(wrap,s.title,{checked:selected.includes(s.id)})]);}
  function selected(rows){return rows.filter(([,n])=>n.checked).map(([id])=>id);}
  function nullable(n){return n.value.trim()===''?null:Number(n.value);}
  function date(value){return value?new Date(value*1000).toLocaleString():'未设截止时间';}
  function selectTeacherSection(section){
    if(!section||actor()?.role!=='teacher')return;
    ctx.setTeacherSettings?.(section===settings);
    for(const n of root.querySelectorAll('.wf-nav [data-workspace-section]')){
      if(n.dataset.workspaceSection===section.name)n.setAttribute('aria-current','page');
      else n.removeAttribute('aria-current');
    }
  }
  async function settings(){
    const [g,v]=await begin(settings);if(valid(g,v))await ctx.refreshClasses?.();
  }
  async function begin(section=null){await persistDirty();current=null;dirty.clear();selectTeacherSection(section);return [generation,++view];}
  function reset(){generation++;view++;current=null;dirty.clear();saves.clear();queue=Promise.resolve();for(const u of urls)URL.revokeObjectURL(u);urls.clear();root?.replaceChildren();if(root)root.hidden=true;ctx=null;box=null;}
  async function mount(context){
    reset();ctx=context;root=document.getElementById('workflow-root');if(!root)return;const g=generation;
    try{meta=await api('/meta');}catch(e){if(valid(g)){root.hidden=false;root.append(el('p','wf-banner',e.code==='workflow_upgrade_required'?'当前仍是班级管理版本；整卷工作流需显式备份升级后启用。':e.message));}return;}
    if(!valid(g))return;
    box=ICTOutbox.create({actor,send:e=>api('/tasks/'+e.task_id+'/answers/'+e.item_id,{answer:e.answer,client_event_id:e.event_id})});
    root.hidden=false;const header=el('div','wf-heading');header.append(el('h2','',actor().role==='teacher'?'教学工作台':'我的作业'));
    button(header,'刷新任务',()=>tasks());root.append(header,el('p','wf-banner',document.documentElement.dataset.aiTeacherPreview==='true'?'原有手工组卷照常使用；AI 仅限合成联调。':'人工复核与已验证规则 · 当前未连接AI。规则建议不自动发布为成绩。'));
    const nav=el('nav','wf-nav');nav.setAttribute('aria-label','作业工作台');
    if(actor().role==='teacher')for(const [name,fn] of [['作业与批改',tasks],['题库审阅',questions],['组卷与发布',papers],['错题巩固',remedial]])button(nav,name,fn,{cls:'quiet',data:{workspaceSection:fn.name}});
    if(actor().role==='teacher')button(nav,'班级设置',settings,{id:'teacher-class-settings',cls:'quiet',data:{workspaceSection:settings.name}});
    root.append(nav);body=el('div','wf-body');root.append(body);await tasks();
  }
  async function tasks(){
    const [g,v]=await begin(tasks);const data=await api('/tasks');if(!valid(g,v))return;heading(actor().role==='teacher'?'已发布作业':'待办与作答记录','只显示后端实际任务；新入班学生不会自动收到以前的试卷。');
    if(!data.items.length)body.append(el('p','empty',actor().role==='teacher'?'还没有发布作业。先审定题目，再进入组卷与发布。':'尚未收到作业。加入班级后，等待老师向你发布任务。'));
    for(const task of data.items){const row=el('div','wf-task-row');const n=el('div');n.append(el('h3','',task.title),el('p','muted',date(task.deadline)));row.append(n,el('span','pill',states[task.status==='closed'?'closed':task.state||task.status]||task.state));button(row,actor().role==='teacher'?'查看与批改':'进入作业',()=>taskDetail(task.id),{data:{taskId:task.id}});body.append(row);}
  }
  function paperSheet(parent,paper,{key=false}={}){
    const sheet=el('div','wf-sheet');sheet.append(el('h2','',paper.title));for(const s of paper.sections){sheet.append(el('h3','',s.title));for(const q of s.items){const row=el('article','wf-question');row.append(el('h4','',`第${q.number}题（${q.points}分）`));text(row,q.stem);for(const o of q.options)text(row,(o.id==='true'?'√':o.id==='false'?'×':o.id)+'. '+o.text);sheet.append(row);}}
    parent.append(sheet);math(sheet);return sheet;
  }
  async function download(path,data){
    const g=generation,m=await command(path,data);if(!valid(g))return;const r=m.export_ref;
    const response=await fetch('/api/ict/workflow/exports/'+r.id+'/'+r.version+'/'+r.digest+'.pdf',{credentials:'same-origin',cache:'no-store'});
    if(!valid(g))return;if(!response.ok){if(response.status===401)await ctx.api('/session');error('下载未完成，请重新核验登录和任务权限。');}
    const blob=await response.blob();if(!valid(g))return;if(blob.type!=='application/pdf')error('未收到PDF文件。');
    const url=URL.createObjectURL(blob);urls.add(url);const a=el('a');a.href=url;a.download=m.filename;a.hidden=true;document.body.append(a);a.click();a.remove();setTimeout(()=>{URL.revokeObjectURL(url);urls.delete(url);},30000);
    ctx.notice('PDF已生成，已交给浏览器下载。');
  }
  async function taskDetail(id){
    const [g,v]=await begin(tasks),task=await api('/tasks/'+id);if(!valid(g,v))return;
    if(actor().role==='teacher')return teacherTask(task,g,v);
    current={task,fields:new Map(),g,v};heading(task.title,'离开输入框后先保存在本机，联网后补传。最终提交前会核对所有待同步记录。');
    const line=el('div','wf-toolbar');line.append(el('span','pill',states[task.status==='closed'?'closed':task.state]||task.state));line.firstChild.id='task-state';line.append(el('span','muted',date(task.deadline)));
    button(line,'下载学生卷',()=>download('/tasks/'+id+'/export',{}));button(line,'返回任务列表',tasks);body.append(line);
    const sync=el('p','wf-banner','正在检查本机待同步记录…');sync.id='sync-status';sync.setAttribute('role','status');body.append(sync);
    const pending=await box.list(id);if(!valid(g,v))return;const answers={...task.answers};if(task.can_answer)for(const p of pending)answers[p.item_id]=p.answer;
    const sheet=el('div','wf-sheet');body.append(sheet);
    for(const section of task.paper.sections){sheet.append(el('h3','',section.title));for(const q of section.items){
      const item=el('article','wf-question');item.append(el('h4','',`第${q.number}题（${q.points}分）`));text(item,q.stem);
      let n,read;
      if(q.options.length){const options={'':'请选择'};for(const o of q.options)options[o.id]=(o.id==='true'?'√':o.id==='false'?'×':o.id)+'. '+o.text;
        // Multiple-choice answer_area is explicitly distinguished by the frozen DTO.
        if(section.question_type==='multiple_choice'){
          const entries=q.options.map(o=>[o.id,check(item,o.id+'. '+o.text,{checked:(answers[q.number]||[]).includes(o.id)})]);
          n=entries[0][1];read=()=>selected(entries);for(const [,c] of entries){c.disabled=!task.can_answer;c.addEventListener('change',()=>changed(q.number));}
        }else{n=field(item,'你的选择',{id:'answer-'+q.number,options,value:answers[q.number]||''});read=()=>n.value;}
      }else{n=field(item,'你的作答（可写过程；纸笔照片上传尚未开放）',{id:'answer-'+q.number,type:'textarea',value:answers[q.number]||'',rows:Math.min(q.answer_area.lines||3,10)});read=()=>n.value;}
      n.dataset.answerNumber=q.number;n.disabled=!task.can_answer;current.fields.set(q.number,{read,n});
      n.addEventListener('input',()=>{dirty.set(q.number,read());sync.dataset.pending='1';sync.textContent='输入已改变，离开输入框后保存；尚未提交。';});
      n.addEventListener('change',()=>changed(q.number));sheet.append(item);
    }}math(sheet);
    current.localDrafts=el('section','wf-feedback');body.append(current.localDrafts);localDrafts(current,pending);
    if(task.can_answer){const actions=el('div','wf-submit');const confirmed=check(actions,'我已检查作答，确认提交后不能修改。',{id:'submit-confirm'});
      button(actions,'最终提交',async()=>{
        if(!confirmed.checked)error('请先确认已检查作答。');await persistDirty();const result=await syncCurrent();
        if(result?.pending||dirty.size)error('仍有本机记录未同步，尚未最终提交。');
        const fresh=await api('/tasks/'+id);if(!valid(g,v))return;
        for(const [number,f] of current.fields)if(JSON.stringify(f.read())!==JSON.stringify(fresh.answers[number]??(Array.isArray(f.read())?[]:'')))error('检测到其他窗口或设备的作答变化。请刷新核对后再提交。');
        await command('/tasks/'+id+'/submit',{last_event_id:fresh.last_event_id});await taskDetail(id);ctx.notice('作答已最终提交，等待教师批改。');
      },{id:'task-submit',cls:'primary'});body.append(actions);
    }else if(task.status==='closed'||!task.submission_ref)body.append(el('p','wf-banner','当前任务已结束或师生绑定已变化；历史和本机待同步记录保留，不自动计零分。'));
    if(task.feedback)feedback(task.feedback);
    await syncCurrent();
  }
  function localDrafts(c,rows){
    const panel=c.localDrafts;if(!panel)return;panel.replaceChildren();panel.hidden=c.task.can_answer||!rows.length;
    if(panel.hidden)return;
    panel.append(el('h3','','本机待核对草稿（不是已提交作答）'),el('p','muted','上方只读作答来自服务器最终记录。以下记录尚无同步回执，可能被拒绝或回执丢失；保留核对，不覆盖已提交答案或评分。'));
    for(const row of rows){const n=el('article','wf-question');n.dataset.localDraft=row.item_id;n.append(el('h4','',`第${row.item_id}题 · ${row.state==='attention'?'同步被拒绝':'尚待核对'}`));text(n,row.answer);panel.append(n);}
  }
  function changed(number){if(!current)return;const f=current.fields.get(number);dirty.set(number,f.read());saveOne(number,f.read()).catch(e=>{if(ctx)ctx.notice(e.message,true);});}
  function saveOne(number,value){
    const c=current,b=box;if(!c)return Promise.resolve();const copy=JSON.parse(JSON.stringify(value));
    const encoded=JSON.stringify(copy),prior=saves.get(number);
    if(prior?.encoded===encoded)return prior.promise;
    const entry={encoded};saves.set(number,entry);
    queue=queue.catch(()=>{}).then(async()=>{
      if(!valid(c.g,c.v))error('页面已切换，未保存的输入仍需核对。');
      await b.enqueue({task_id:c.task.id,item_id:number,answer:copy});
      if(valid(c.g,c.v)&&JSON.stringify(dirty.get(number))===JSON.stringify(copy))dirty.delete(number);
      if(valid(c.g,c.v))syncCurrent().catch(e=>ctx?.notice(e.message,true));
    });entry.promise=queue;
    const remove=()=>{if(saves.get(number)===entry)saves.delete(number);};queue.then(remove,remove);return queue;
  }
  async function persistDirty(){if(!current)return;for(const [number,value] of Array.from(dirty))await saveOne(number,value);await queue;if(dirty.size)error('本机保存尚未完成，请保留输入后重试。');}
  async function syncCurrent(){
    const c=current,b=box;if(!c||!valid(c.g,c.v))return;
    const result=await b.flush(c.task.id);if(!valid(c.g,c.v))return result;
    const retained=await b.list(c.task.id);if(!valid(c.g,c.v))return result;localDrafts(c,retained);
    const n=document.getElementById('sync-status');if(n){const total=result.pending+dirty.size;n.dataset.pending=String(total);
      n.textContent=result.error==='csrf_failed'?'其他标签页可能已更新登录。请刷新页面重新核验当前账号后重试；原账号草稿保留，不会跨账号补传。':result.attention?'部分本机记录被后端拒绝，已保留待处理；不会反复提交或自动计零分。':total?'有 '+total+' 条本机记录待同步。请保持当前账号，联网后点击重试。':c.task.submission_ref?'作答已最终提交；批改和反馈以教师发布为准。':'所有已保存作答已同步 · 尚未最终提交不等于完成作业。';
      if(total&&!document.getElementById('retry-sync'))button(n,'重试同步',syncCurrent,{id:'retry-sync',cls:'quiet'});
    }return result;
  }
  function feedback(f){
    const panel=el('section','wf-feedback');panel.append(el('h3','','教师反馈'),el('p','',f.score===null?'尚有题目待复核 · 已评分小计 '+f.graded_subtotal+' 分':`得分 ${f.score} / ${f.max_score}`));
    if(f.correction_pending)panel.append(el('p','wf-banner','教师正在更正，当前显示此前发布的反馈；旧误判已退出拟卷依据。'));
    for(const row of f.items){const n=el('article','wf-question');n.append(el('h4','',`第${row.number}题 · ${row.score===null?'待复核':row.score+'分'}`));chips(n,row.skills);text(n,row.teacher_comment);if(Object.hasOwn(row,'answer')){const a=el('div');a.dataset.referenceAnswer='true';text(a,'参考答案：'+(Array.isArray(row.answer)?row.answer.join('、'):row.answer));text(a,row.explanation||'');n.append(a);}panel.append(n);}body.append(panel);math(panel);
  }
  async function teacherTask(task,g,v){
    const rows=await api('/tasks/'+task.id+'/submissions');if(!valid(g,v))return;heading(task.title,'只显示当前有效绑定学生；未提交不自动打零分。原卷、首答与修改记录保留。');
    body.append(el('p','muted',date(task.deadline)+' · '+(states[task.status]||task.status)));const toolbar=el('div','wf-toolbar');body.append(toolbar);button(toolbar,'返回任务列表',tasks);
    if(task.status==='open')button(toolbar,'结束此任务',async()=>{const reason=prompt('请输入结束原因（至少5个字），不删除已交作答：');if(!reason)return;await command('/tasks/'+task.id+'/close',{reason});await taskDetail(task.id);});
    if(!rows.items.length)body.append(el('p','empty','当前没有可查看的有效绑定接收人。'));
    for(const row of rows.items){const n=el('div','wf-task-row');n.append(el('strong','',row.display_name),el('span','pill',row.submission_ref?'已提交':'未提交'));if(row.submission_ref)button(n,'批改与复核',()=>mark(task,row),{data:{gradeStudent:row.student_id}});body.append(n);}
  }
  async function mark(task,student){
    const [g,v]=await begin(),base='/tasks/'+task.id+'/students/'+student.student_id;const data=await api(base+'/grading');if(!valid(g,v))return;
    heading(task.title+' · '+student.display_name,'按冻结评分点填写；空白本题保持待复核。规则核对只提供建议，不替代教师确认。');
    const tools=el('div','wf-toolbar');body.append(tools);button(tools,'返回接收名单',()=>taskDetail(task.id));
    button(tools,'运行规则核对（不发布）',async()=>{await command(base+'/rules',{expected_submission_ref:data.submission_ref});await mark(task,student);},{id:'load-rules'});
    const items=task.paper.teacher_key.items,typesBySection=new Map(task.paper.blueprint.map(s=>[s.section_id,s.question_type]));
    const questions=new Map(task.paper.student_paper.sections.flatMap(s=>s.items.map(q=>[JSON.stringify(q.question_ref),{...q,question_type:typesBySection.get(s.section_id)}])));
    const inputs=[];let reason;
    const [f,end]=form(body,async()=>{
      const rows=inputs.map(x=>{const values=x.scores.map(([id,n])=>({criterion_id:id,score:nullable(n)}));const row={number:x.number,criteria_scores:values.some(v=>v.score===null)?null:values,teacher_comment:x.comment.value};if(x.skills.value.trim())row.knowledge_skills=x.skills.value.split(',').map(x=>x.trim()).filter(Boolean);if(x.corrected.value.trim())row.corrected_answer=x.question_type==='multiple_choice'?x.corrected.value.split(',').map(v=>v.trim()).filter(Boolean):x.corrected.value;return row;});
      await command(base+(data.last_released_feedback?'/correct':'/grade'),{expected_submission_ref:data.submission_ref,expected_grading_ref:data.grading?.grading_ref||null,items:rows,review_reason:reason.value});await mark(task,student);ctx.notice('批改已保存，尚须单独发布反馈。');
    },data.last_released_feedback?'保存更正版本':'保存教师批改','save-grade');
    for(const key of items){const q=questions.get(JSON.stringify(key.question_ref)),attempt=student.attempts.find(a=>a.number===q.number),old=data.marked_items.find(x=>x.number===q.number);const panel=el('fieldset','wf-mark-item');panel.append(el('legend','',`第${q.number}题 · ${q.points}分`));text(panel,q.stem);text(panel,'首答：'+(attempt.first_answer??'未作答'));text(panel,'最终作答：'+(Array.isArray(attempt.final_answer)?attempt.final_answer.join('、'):attempt.final_answer??'未作答'));text(panel,'原卷参考答案：'+(Array.isArray(key.answer)?key.answer.join('、'):key.answer));
      if(old?.rule_conflict)panel.append(el('p','wf-banner','教师评分与规则建议不同，请再次复核依据。'));
      if(old)text(panel,'当前生效参考答案：'+(Array.isArray(old.effective_answer)?old.effective_answer.join('、'):old.effective_answer));
      const suggestion=data.rule_suggestions?.items.find(x=>x.number===q.number);if(suggestion)panel.append(el('p','muted','规则建议：'+(suggestion.score===null?'待人工确认':suggestion.score+'分')+'（未确认）'));
      const scores=key.criteria.map(c=>{const n=field(panel,c.description+`（0～${c.points}分）`,{id:'grade-score-'+q.number+'-'+c.criterion_id,type:'number',value:old?.criteria_scores?.find(s=>s.criterion_id===c.criterion_id)?.score??''});n.min='0';n.max=String(c.points);return [c.criterion_id,n];});
      const comment=field(panel,'给学生的意见',{type:'textarea',value:old?.teacher_comment||''});
      const advanced=el('details');advanced.append(el('summary','','修正知识点或标准答案（需写明原因）'));const skills=field(advanced,'知识点ID，用英文逗号分隔；留空沿用现有映射',{value:''}),corrected=field(advanced,q.question_type==='multiple_choice'?'修正标准答案（多选使用英文逗号，如A,B）；留空沿用当前生效答案':'修正标准答案；留空沿用当前生效答案',{value:''});panel.append(advanced);f.append(panel);inputs.push({number:q.number,question_type:q.question_type,scores,comment,skills,corrected});
    }reason=field(f,'评分／更正依据（至少5个字）',{id:'grade-reason',type:'textarea',required:true});end();math(f);
    if(data.grading){const release=el('section','wf-feedback');const state=el('p','',data.grading.feedback_released?'反馈已发布':'批改已保存，尚未发布');state.id='grading-release-state';release.append(state);const include=check(release,'同时向学生发布参考答案与解析',{id:'release-answers',checked:data.grading.answers_released});
      button(release,'发布反馈',async()=>{await command(base+'/release',{expected_grading_ref:data.grading.grading_ref,include_answers:include.checked});await mark(task,student);ctx.notice('反馈已发布给该学生。');},{id:'publish-feedback',cls:'primary'});body.append(release);}
  }
  async function questions(){
    const [g,v]=await begin(questions),data=await api('/questions');if(!valid(g,v))return;heading('教师题库','来源草稿不会自动变成可发布题目。请核对答案、知识点和完整评分细则。');const tools=el('div','wf-toolbar');body.append(tools);button(tools,'录入新题',()=>editQuestion(null));button(tools,'查看待审来源',sources);
    if(!data.items.length)body.append(el('p','empty','还没有本地题目。可以录入，或从待审来源导入；不会修改全局源题库。'));
    for(const q of data.items){const n=el('div','wf-task-row');const t=el('div');text(t,q.content.stem);chips(t,q.content.skills);n.append(t,el('span','pill',q.status==='confirmed'?'本地已审定':'待审草稿'));button(n,'查看／修订',()=>editQuestion(q));body.append(n);}math(body);
  }
  async function sources(){
    const [g,v]=await begin(),data=await api('/sources');if(!valid(g,v))return;heading('待审来源','目标年级已审定采集题 '+data.overview.collected_approved_in_scope+' 道；核心草稿 '+data.overview.draft_count+' 道。导入只创建教师本地草稿，不发布。');
    for(const row of data.items){const n=el('div','wf-task-row');const t=el('div');text(t,row.question.stem||row.draft_id);text(t,row.issues.includes('media_requires_verified_adapter')?'含图，需要图片适配后才能发布':'需人工确认评分细则与知识点','muted');n.append(t);button(n,'导入草稿',async()=>{const q=await command('/questions/import',{draft_id:row.draft_id,expected_hash:row.source_hash});await editQuestion(q);});body.append(n);}math(body);
  }
  async function editQuestion(q){
    await begin();heading(q?'修订／审定题目':'录入题目','审定仅用于本教师本地试用范围。修改已审定题会形成新草稿，使旧卷审核失效，但不覆盖历史提交。');const content=q?.content||{};let fields;
    const [f,end]=form(body,async()=>{
      const c={stem:fields.stem.value,question_type:fields.typ.value,options:fields.options.value.split('\n').filter(x=>x.trim()).map(line=>{const p=line.indexOf('|');if(p<1)error('每个选项请按 A|选项内容 的格式填写。');return {id:line.slice(0,p).trim(),text:line.slice(p+1).trim()};}),answer:fields.typ.value==='multiple_choice'?fields.answer.value.split(',').map(x=>x.trim()).filter(Boolean):fields.answer.value,
        explanation:fields.explanation.value,skills:selected(fields.skills),primary_skill:fields.primary.value||null,family_id:fields.family.value||null,variant_kind:fields.purpose.value||null,difficulty:nullable(fields.difficulty),estimated_minutes:nullable(fields.minutes),
        rubric:{max_score:Number(fields.max.value),criteria:fields.criteria.map(x=>({criterion_id:x.id.value,points:Number(x.points.value),description:x.description.value}))},grading:{kind:'manual'}};
      if(fields.rule.checked){c.grading={kind:c.question_type==='judgment'?'choice':c.question_type,value:c.answer};if(c.question_type==='linear_expression')c.grading.require_collected=true;}
      const saved=await command('/questions',{content:c,...(q?{question_id:q.id,expected_ref:q.artifact_ref}:{})});await editQuestion(saved);ctx.notice('草稿已保存，尚需逐项审定。');
    },'保存草稿','save-question');
    const stem=field(f,'题面（数学公式可用 $...$）',{id:'question-stem',type:'textarea',value:content.stem||'',required:true}),typ=field(f,'题型',{id:'question-type',options:types,value:content.question_type||'number'});
    const options=field(f,'选项（选择／判断题每行一项：A|内容；判断用 true|正确 和 false|错误）',{id:'question-options',type:'textarea',value:(content.options||[]).map(o=>o.id+'|'+o.text).join('\n')});
    const answer=field(f,'参考答案（多选用英文逗号分隔；判断用 true 或 false）',{id:'question-answer',value:Array.isArray(content.answer)?content.answer.join(','):content.answer||'',required:true}),explanation=field(f,'解析与思路',{id:'question-explanation',type:'textarea',value:content.explanation||''}),skills=skillChecks(f,content.skills),primary=field(f,'主要知识点',{id:'question-primary',options:{'':'请选择',...Object.fromEntries(meta.catalog.skills.map(s=>[s.id,s.title]))},value:content.primary_skill||''});
    const grid=el('div','wf-grid');f.append(grid);const family=field(grid,'题族标识（同类题沿用，英文／数字／短横线）',{id:'question-family',value:content.family_id||'',required:true}),purpose=field(grid,'训练目的',{id:'question-purpose',options:{'':'待确认',...purposes},value:content.variant_kind||''}),difficulty=field(grid,'难度（未知留空）',{id:'question-difficulty',type:'number',value:content.difficulty}),minutes=field(grid,'预计分钟（未知留空）',{id:'question-minutes',type:'number',value:content.estimated_minutes});
    const max=field(f,'满分',{id:'question-max',type:'number',value:content.rubric?.max_score??'',required:true}),criteria=[];const scoreRows=el('fieldset','wf-checks');scoreRows.append(el('legend','','评分点（分数合计须等于满分）'));f.append(scoreRows);
    function addCriterion(c={}){const row=el('div','wf-grid');scoreRows.append(row);const id=field(row,'评分点ID',{value:c.criterion_id||'step'+(criteria.length+1),required:true}),points=field(row,'分值',{type:'number',value:c.points??'',required:true}),description=field(row,'评分依据',{type:'textarea',value:c.description||'',required:true});criteria.push({id,points,description});}
    for(const c of content.rubric?.criteria||[{criterion_id:'final',description:'',points:''}])addCriterion(c);button(scoreRows,'增加评分点',()=>addCriterion());
    const rule=check(f,'启用已验证规则核对（仅受支持客观题且单一评分点；过程题仍人工评分）',{id:'question-rule',checked:!!content.grading&&content.grading.kind!=='manual'});
    fields={stem,typ,options,answer,explanation,skills,primary,family,purpose,difficulty,minutes,max,criteria,rule};end();
    if(q?.status==='draft'){const review=el('section','wf-feedback'),items=checks(review,meta.question_review_checks),reason=field(review,'人工审定说明',{type:'textarea',required:true});const confirm=button(review,'审定当前保存版本',async()=>{await command('/questions/'+q.id+'/confirm',{expected_ref:q.artifact_ref,checks:selected(items),review_reason:reason.value});await questions();ctx.notice('题目已在本教师本地审定。');},{id:'confirm-question',cls:'primary'});
      f.addEventListener('input',()=>{confirm.disabled=true;confirm.textContent='输入已修改，请先保存草稿';});body.append(review);}
  }
  async function papers(){
    const [g,v]=await begin(papers),data=await api('/papers');if(!valid(g,v))return;heading('组卷与发布','完整学生卷、教师答案与评分细则共用同一版本；先复核，再明确确认发布。');const tools=el('div','wf-toolbar');body.append(tools);button(tools,'从审定题组卷',newPaper);
    if(!data.items.length)body.append(el('p','empty','尚未组卷。请先在题库审阅中完成题目审定。'));
    for(const p of data.items){const n=el('div','wf-task-row');n.append(el('strong','',p.paper.student_paper.title),el('span','pill',({ready:'可发布',reviewed:'待最终确认',stale:'依据已变化',draft:'待复核'})[p.status]));button(n,'查看整卷',()=>paperDetail(p.id));body.append(n);}
  }
  async function activeClasses(){const rows=await ctx.api('/classes');return rows.items.filter(c=>c.status==='active');}
  async function newPaper(){
    const [g,v]=await begin(),[questions,classes]=await Promise.all([api('/questions'),activeClasses()]);if(!valid(g,v))return;heading('选择题目形成整卷','只使用本教师已审定题；条件不满足时后端拒绝，不自动放宽。');let title,goal,cls,count,points,time,targets,choices;
    const [f,end]=form(body,async()=>{const qs=choices.filter(([,n])=>n.checked).map(([q])=>q);const p=await command('/papers',{class_id:cls.value,question_refs:qs.map(q=>q.artifact_ref),title:title.value,teaching_goal:goal.value,requirements:{paper_type:'unit',requested_items:Number(count.value),total_points:Number(points.value),max_minutes:nullable(time),question_types:Array.from(new Set(qs.map(q=>q.content.question_type))),target_skills:selected(targets),allow_family_repeat:false,avoid_recent:false}});await paperDetail(p.id);},'创建完整卷草稿','create-paper');
    cls=field(f,'发布班级范围（此步尚不发卷）',{id:'paper-class',options:Object.fromEntries(classes.map(c=>[c.id,c.name]))});title=field(f,'试卷名称',{id:'paper-title',required:true});goal=field(f,'教学目标',{id:'paper-goal',type:'textarea',required:true});choices=[];
    for(const q of questions.items.filter(q=>q.status==='confirmed'))choices.push([q,check(f,q.content.stem+'（'+q.content.rubric.max_score+'分）')]);
    if(!choices.length)f.append(el('p','wf-banner','没有可用审定题。请先进入题库审阅。'));
    const grid=el('div','wf-grid');f.append(grid);count=field(grid,'目标题量',{id:'paper-count',type:'number',required:true});points=field(grid,'目标总分',{id:'paper-points',type:'number',required:true});time=field(grid,'最长分钟（不限制留空）',{id:'paper-time',type:'number'});targets=skillChecks(f);
    button(f,'按所选题汇总题量、总分和知识点',()=>{const qs=choices.filter(([,n])=>n.checked).map(([q])=>q);count.value=qs.length;points.value=qs.reduce((sum,q)=>sum+q.content.rubric.max_score,0);const skills=new Set(qs.flatMap(q=>q.content.skills));for(const [id,n] of targets)n.checked=skills.has(id);});end();
  }
  async function paperDetail(id){
    const [g,v]=await begin(papers),p=await api('/papers/'+id);if(!valid(g,v))return;heading(p.paper.student_paper.title,'版本 v'+p.artifact_ref.version+' · '+p.artifact_ref.digest.slice(0,12)+' · 人工流程（未调用A5）');
    const toolbar=el('div','wf-toolbar');body.append(toolbar);button(toolbar,'下载学生卷',()=>download('/papers/'+id+'/export',{variant:'student'}));button(toolbar,'下载教师答案／细则',()=>download('/papers/'+id+'/export',{variant:'teacher'}));button(toolbar,'返回卷库',papers);
    if(p.release_blockers.length)text(body,'当前发布检查：'+p.release_blockers.join('、'),'wf-banner');paperSheet(body,p.paper.student_paper);
    const key=el('details','wf-feedback');key.append(el('summary','','教师参考答案与评分细则'));for(const item of p.paper.teacher_key.items){const n=el('article','wf-question');text(n,'参考答案：'+(Array.isArray(item.answer)?item.answer.join('、'):item.answer));for(const c of item.criteria)text(n,c.description+' · '+c.points+'分');key.append(n);}body.append(key);math(key);
    const review=el('section','wf-feedback');review.append(el('h3','','整卷复核'));const items=checks(review,meta.paper_quality_checks),reason=field(review,'复核依据',{type:'textarea',required:true});const approval=el('div');
    button(review,'保存人工复核',async()=>{const r=await command('/papers/'+id+'/review',{expected_ref:p.artifact_ref,checks:selected(items),verdict:'pass',review_reason:reason.value});approval.replaceChildren();const yes=check(approval,'我确认当前整卷、答案和评分细则可用于本次任务。');button(approval,'最终确认这份卷',async()=>{if(!yes.checked)error('请明确确认当前版本。');await command('/papers/'+id+'/approve',{expected_ref:p.artifact_ref,review_ref:r.review_ref,confirmed:true});await paperDetail(id);},{cls:'primary'});ctx.notice('人工复核已保存，尚未最终批准或发卷。');});review.append(approval);body.append(review);
    if(p.status==='ready'){
      const members=await ctx.api('/classes/'+p.class_id+'/members');if(!valid(g,v))return;let deadline;const recipients=[];
      const [f,end]=form(body,async()=>{await command('/tasks',{paper_ref:p.artifact_ref,recipient_ids:selected(recipients),deadline:deadline.value?new Date(deadline.value).getTime()/1000:null});await tasks();ctx.notice('任务已向所选学生发布。');},'向所选学生发布任务','publish-task');f.append(el('h3','','发布任务'));for(const s of members.items)if(!p.paper.learner_id||s.student_id===p.paper.learner_id)recipients.push([s.student_id,check(f,s.display_name)]);deadline=field(f,'截止时间（本地时区，不设留空）',{type:'datetime-local'});end();
    }
  }
  async function remedial(){
    const [g,v]=await begin(remedial),classes=await activeClasses();if(!valid(g,v))return;heading('从确认错题拟卷','使用已发布、未被纠正撤回的错题依据，检索本教师已审定题库；不是AI生成。曝光仅覆盖本班当前绑定的任务。');
    if(document.documentElement.dataset.aiTeacherPreview==='true'&&actor()?.role==='teacher'){
      const lab=el('p','wf-banner','合成演示 · 不使用下面选中的班级或学生。');
      const a=el('a','wf-ai-preview-link','AI 拟卷预览');a.href='/api/ict/teacher/ai-draft-preview/';lab.classList.add('wf-ai-preview');lab.append(a);body.append(lab);
    }
    const cls=field(body,'班级',{options:Object.fromEntries(classes.map(c=>[c.id,c.name]))}),students=field(body,'学生',{options:{'':'请选择'}}),area=el('div');body.append(area);
    async function loadMembers(){const local=++view;area.replaceChildren();const m=cls.value?await ctx.api('/classes/'+cls.value+'/members'):{items:[]};if(!valid(g,local))return;students.replaceChildren(el('option','','请选择'));students.firstChild.value='';for(const s of m.items){const o=el('option','',s.display_name);o.value=s.student_id;students.append(o);}}
    cls.addEventListener('change',()=>ctx.busy(null,loadMembers));students.addEventListener('change',()=>ctx.busy(null,async()=>{
      const local=++view,sid=students.value,cid=cls.value;area.replaceChildren();if(!sid)return;const data=await api('/classes/'+cid+'/students/'+sid+'/errors');if(!valid(g,local))return;
      if(!data.items.length){area.append(el('p','empty','该学生当前没有可作为拟卷依据的确认错题；不把待复核或规则建议当错误。'));return;}
      const refs=data.items.map(e=>[e.grading_ref,check(area,'第'+e.number+'题 · '+e.skills.join('、'),{checked:true})]);let title,count,points,max,kind,minimum,maximum,days,avoid,relax,family,familyReason;const mix={};let qtypes;
      const [f,end]=form(area,async()=>{const settings={requested_items:Number(count.value),total_points:Number(points.value),max_minutes:nullable(max),question_types:selected(qtypes),min_difficulty:nullable(minimum),max_difficulty:nullable(maximum),mix:Object.fromEntries(Object.entries(mix).map(([k,n])=>[k,Number(n.value)])),paper_type:kind.value,recent_days:Number(days.value),avoid_recent:avoid.checked,allow_family_repeat:family.checked};if(!avoid.checked)settings.exposure_relaxation_reason=relax.value;if(family.checked)settings.family_repeat_reason=familyReason.value;
        const r=await command('/remedial',{class_id:cid,learner_id:sid,source_error_refs:refs.filter(([,n])=>n.checked).map(([ref])=>ref),title:title.value,settings});if(r.paper)await paperDetail(r.paper.id);else{const result=el('div','wf-banner');result.append(el('h4','','未生成可用卷，请调整条件或补充审定题'));for(const s of r.shortages)text(result,JSON.stringify(s));f.append(result);}
      },'检索并生成完整草稿','assemble-remedial');title=field(f,'新卷名称',{value:'个性化巩固卷',required:true});kind=field(f,'训练方式',{options:{remedial:'巩固训练',retest:'复测（本范围内未曾发过的题）'}});const grid=el('div','wf-grid');f.append(grid);count=field(grid,'题量',{type:'number',value:3,required:true});points=field(grid,'总分',{type:'number',value:6,required:true});max=field(grid,'最长分钟',{type:'number',value:''});minimum=field(grid,'最低难度（未知留空）',{type:'number'});maximum=field(grid,'最高难度（未知留空）',{type:'number'});days=field(grid,'近期排重天数（1～365）',{type:'number',value:14});for(const [k,label] of Object.entries(purposes))mix[k]=field(grid,label+'题数',{type:'number',value:1});
      const tq=el('fieldset','wf-checks');tq.append(el('legend','','允许题型'));f.append(tq);qtypes=Object.entries(types).map(([id,label])=>[id,check(tq,label,{checked:id==='number'})]);avoid=check(f,'避免近期出现的题',{checked:true});relax=field(f,'取消近期排重的原因',{type:'textarea'});family=check(f,'允许同一题族多题',{checked:false});familyReason=field(f,'允许题族重复的原因',{type:'textarea'});end();
    }));await loadMembers();
  }
  window.addEventListener('online',()=>{if(ctx&&current)syncCurrent().catch(e=>ctx?.notice(e.message,true));});
  window.addEventListener('beforeunload',e=>{if(dirty.size){e.preventDefault();e.returnValue='';}});
  return {mount,reset,beforeLogout:persistDirty};
})();
