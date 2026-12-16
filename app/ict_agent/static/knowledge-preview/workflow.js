'use strict';
window.ICTWorkflow=(()=>{
  let ctx=null,root=null,body=null,meta=null,generation=0,view=0,current=null,queue=Promise.resolve(),box=null;
  const urls=new Set(),dirty=new Map(),saves=new Map();let navigation=0,relatedTimer=null,taskTimer=null,atlasSelection=null;
  const types={number:'数值填空',linear_expression:'代数式',choice:'单选',multiple_choice:'多选',judgment:'判断',written:'解答题'};
  const states={assigned:'待完成',in_progress:'进行中',submitted:'已提交',pending_review:'待复核',completed:'已完成',open:'进行中',closed:'已结束',restricted:'当前受限'};
  const purposes={foundation:'基础巩固',same_type_variant:'同类变式',transfer:'适度迁移'};
  const checkNames={content:'题面与选项完整',answer:'答案正确且适用',knowledge:'知识点关联有依据',rubric:'分值与评分点完整',source_usage:'来源与使用范围已核对',completeness:'完整卷与题量完整',answers:'答案与每题对应',layout:'版面与作答区域可用',selection:'选题与目标／错题依据一致'};
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function actor(){return ctx?.actor();}
  function valid(g,v){return ctx&&generation===g&&(v===undefined||view===v);}
  function error(text){throw new Error(text);}
  function api(path,data){return ctx.api('/workflow'+path,data);}
  function command(path,data){return ctx.command('/workflow'+path,data);}
  function sameArtifactRef(a,b){return !!(a&&b&&['kind','id','version','digest'].every(k=>a[k]===b[k]));}
  function typedDecisions(){return meta?.answer_decisions==='typed_unknown_v1'&&window.ICTOutbox?.capabilities?.typed_unknown===true;}
  function knowledgeCards(){return meta?.knowledge_cards==='task_support_local_v1'&&window.ICTKnowledgeCards?.capabilities?.task_support===true;}
  function documentExports(){return meta?.document_exports==='scoped_background_local_v1'&&window.ICTDocumentExports?.capabilities?.background_pdf===true;}
  function directPublication(){return meta?.paper_publication==='direct_confirm_v1';}
  function clearTaskTimer(){clearInterval(taskTimer);taskTimer=null;}
  function documentControl(parent,source,g,v,options={}){
    if(!documentExports())return null;
    return ICTDocumentExports.attach(parent,{source,api,actor,valid:()=>valid(g,v),reauth:()=>ctx.api('/session'),...options});
  }
  function documentPick(parent,identity,label,picked,batch){
    const wrap=el('label','doc-pick-label'),n=el('input','doc-pick');n.type='checkbox';Object.assign(n.dataset,identity);wrap.append(n,document.createTextNode(label));parent.append(wrap);
    const id=identity.docNumber||identity.docQuestion;
    n.checked=picked.has(id);
    n.addEventListener('change',()=>{if(n.checked&&picked.size>=64){n.checked=false;ctx.notice('一次最多选择64道题；未改变已有选题。',true);return;}if(n.checked)picked.add(id);else picked.delete(id);batch.refresh();});
  }
  function response(f){return {answer:f.kind==='declared_unknown'?null:f.read(),response_kind:f.kind||'answer'};}
  async function scopedCommand(g,v,path,data){try{return await command(path,data);}catch(e){if(!valid(g,v))e.stale=true;throw e;}}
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
  function selected(rows){return rows.filter(([,n])=>n.checked).map(([id])=>id);}
  function nullable(n){return n.value.trim()===''?null:Number(n.value);}
  function date(value){return value?new Date(value*1000).toLocaleString():'未设截止时间';}
  function selectTeacherSection(section){
    if(!section||actor()?.role!=='teacher')return;
    ctx.setTeacherSettings?.(section===settings);
    const refresh=root.querySelector('#workflow-refresh-tasks');
    if(refresh)refresh.hidden=[remedial,points,classrooms].includes(section);
    for(const n of root.querySelectorAll('.wf-nav [data-workspace-section]')){
      if(n.dataset.workspaceSection===section.name)n.setAttribute('aria-current','page');
      else n.removeAttribute('aria-current');
    }
  }
  async function settings(){
    const [g,v]=await begin(null,settings);if(valid(g,v))await ctx.refreshClasses?.();
  }
  async function begin(expected=null,section=null){await persistDirty();if(expected&&!valid(...expected))return null;navigation++;clearInterval(relatedTimer);relatedTimer=null;clearTaskTimer();window.ICTDocumentExports?.unmount();window.ICTRelatedThinking?.unmount();window.ICTKnowledgeCards?.unmount();window.ICTStudentAtlas?.unmount();window.ICTKnowledge?.unmount();window.ICTScan?.unmount();window.ICTPoints?.unmount();window.ICTClassroom?.unmount();current=null;dirty.clear();selectTeacherSection(section);return [generation,++view];}
  function reset(){generation++;view++;navigation++;clearInterval(relatedTimer);relatedTimer=null;clearTaskTimer();window.ICTDocumentExports?.unmount();window.ICTRelatedThinking?.unmount();window.ICTKnowledgeCards?.unmount();window.ICTStudentAtlas?.unmount();window.ICTKnowledge?.unmount();window.ICTScan?.unmount();window.ICTPoints?.unmount();window.ICTClassroom?.unmount();atlasSelection=null;current=null;dirty.clear();saves.clear();queue=Promise.resolve();for(const u of urls)URL.revokeObjectURL(u);urls.clear();root?.replaceChildren();if(root)root.hidden=true;ctx=null;box=null;}
  async function mount(context){
    reset();atlasSelection=null;ctx=context;root=document.getElementById('workflow-root');if(!root)return;const g=generation;
    try{meta=await api('/meta');}catch(e){if(valid(g)){root.hidden=false;root.append(el('p','wf-banner',e.code==='workflow_upgrade_required'?'当前仍是班级管理版本；整卷工作流需显式备份升级后启用。':e.message));}return;}
    if(!valid(g))return;
    const localTag=document.getElementById('local-tag');
    if(localTag&&actor().role==='teacher')localTag.textContent=meta.grading_assist==='local_model_v1'?'本地联调 · 本机 AI':'本地联调 · AI未连接';
    box=ICTOutbox.create({actor,sendLate:e=>api('/classrooms/'+e.configuration_ref.id+'/late',{item_id:e.item_id,answer:e.answer,response_kind:e.response_kind??'answer',configuration_ref:e.configuration_ref,client_event_id:e.event_id}),send:e=>{
      const kind=e.response_kind??'answer',data={answer:e.answer,client_event_id:e.event_id};
      if(kind!=='answer'){
        if(kind!=='declared_unknown'||!typedDecisions())throw Object.assign(new Error('当前服务不支持此声明，原记录保留待核对。'),{status:409,code:'response_kind_unsupported'});
        data.response_kind=kind;
      }
      if(e.configuration_ref)data.expected_configuration_ref=e.configuration_ref;
      return api('/tasks/'+e.task_id+'/answers/'+e.item_id,data);
    }});
    root.hidden=false;const header=el('div','wf-heading');header.append(el('h2','',actor().role==='teacher'?'教学工作台':'我的作业'));
    button(header,'刷新任务',()=>tasks(),{id:'workflow-refresh-tasks'});root.append(header,el('p','wf-banner',document.documentElement.dataset.aiTeacherPreview==='true'?'原有手工组卷照常使用；AI 仅限合成联调。':actor().role!=='teacher'?'作答与教师反馈使用本地学习记录。':meta.grading_assist==='local_model_v1'?'AI 协助在本机运行，建议不自动发布为成绩。':'人工复核与已验证规则 · 未配置本机批改模型。'));
    const nav=el('nav','wf-nav');nav.setAttribute('aria-label','作业工作台');
    const teacher=actor().role==='teacher';
    const tab=(name,fn,id)=>button(nav,name,fn,{id,cls:'quiet',data:teacher?{workspaceSection:fn.name}:null});
    if(teacher){
      for(const [name,fn] of [['作业与批改',tasks],['组卷与发布',papers],['错题巩固',remedial]])tab(name,fn);
      tab('班级成员',classMembers,'teacher-members-nav');
    }else{
      tab('知识导图',knowledge,'knowledge-nav');
      if(!window.ICTWorkflow.studentShell&&window.ICTScan&&meta.photo_intake==='manual_only')tab('拍卷与纸上作答',scans,'scan-nav');
    }
    if(meta.classroom==='canonical_local_v1'&&window.ICTClassroom?.capabilities?.canonical_local&&window.ICTOutbox?.capabilities?.classroom_configuration)tab('随堂课堂',classrooms,'classroom-nav');
    if(window.ICTPoints&&meta.points==='teacher_controlled_local_v1')tab('班级积分',points,'points-nav');
    if(teacher){tab('题库审阅',questions,'teacher-bank-nav');tab('班级设置',settings,'teacher-class-settings');}
    root.append(nav);body=el('div','wf-body');root.append(body);
    if(actor().role!=='student'||!window.ICTWorkflow.studentShell)await tasks();
  }
  async function points(){
    const [g,v]=await begin(null,points);if(!valid(g,v)||!window.ICTPoints||meta.points!=='teacher_controlled_local_v1')return;
    if(meta.points_mode==='manual_only_v1')heading('班级积分');
    else heading('让每次鼓励与约定都有记录。','积分由教师规则与真实记录驱动，不代表成绩或知识掌握。');
    const host=el('div');body.append(host);await ICTPoints.mount(host,{api,command,actor,valid:()=>valid(g,v),listClasses:activeClasses,listMembers:cid=>ctx.api('/classes/'+cid+'/members'),pointsExtensions:pointExtensions()?meta.points_extensions:null,pointsMode:meta.points_mode});
  }
  async function classrooms(){
    const [g,v]=await begin(null,classrooms);if(!valid(g,v)||meta.classroom!=='canonical_local_v1'||!window.ICTClassroom)return;
    let classPickerHost=null;
    if(actor().role==='teacher')body.replaceChildren();
    else {
      heading('把课堂中的每次思考留下依据。','真实投放、作答、教师复核和反馈共用同一条学习记录。');
      if(window.ICTWorkflow.studentShell){
        const intro=el('header','classroom-student-intro'),copy=el('div','classroom-student-intro-copy');
        classPickerHost=el('div','classroom-student-class-picker');
        copy.append(...body.children);intro.append(copy,classPickerHost);body.append(intro);
      }
    }
    const host=el('div');body.append(host);
    await ICTClassroom.mount(host,{api,command,actor,valid:()=>valid(g,v),catalog:meta.catalog,knowledgeAvailable:knowledgeCards(),directPaperPublication:directPublication(),listClasses:activeClasses,listMembers:cid=>ctx.api('/classes/'+cid+'/members'),openTask:taskDetail,openScans:scans,openPapers:papers,notice:ctx.notice,busy:ctx.busy,classPickerHost});
  }
  function pointExtensions(){return meta?.points_extensions==='lifecycle_history_billing_v1'&&window.ICTPoints?.capabilities?.lifecycle_history_billing===true;}
  async function previewExit(cid,studentId){
    if(!ctx||!pointExtensions())return null;const g=generation;
    const result=await api('/points/classes/'+cid+'/exit-preview',studentId?{student_id:studentId}:{});
    if(!valid(g))throw Object.assign(new Error('账号已切换'),{stale:true});return result;
  }
  async function knowledge(initialSelection=null,evidence=false){
    const [g,v]=await begin(null,actor()?.role==='teacher'?classMembers:knowledge);if(!valid(g,v))return;
    const teacher=actor().role==='teacher',teacherAtlas=teacher&&window.ICTStudentAtlas;
    const atlas=actor().role==='student'&&window.ICTWorkflow.studentShell&&window.ICTStudentAtlas;
    if(atlas&&!evidence&&!initialSelection){
      const host=el('div');body.replaceChildren(host);
      atlas.mount(host,{api,actor,valid:()=>valid(g,v),listClasses:activeClasses,busy:ctx.busy,openEvidence:()=>knowledge(null,true)});
      return;
    }
    if(atlas){
      heading('我的学习证据','这里只显示本人在所选班级内可核验的记录，不改变知识图鉴。');
      button(body,'返回知识图鉴',()=>knowledge(),{id:'student-atlas-return'});
    }else heading(teacher?'班级学习证据':'循着证据，看见进步。',teacher&&!teacherAtlas?'当前服务未载入教材星图，只显示本班已授权的学习证据。':'当前只汇总本人/本班已授权教师任务，不猜测教材、旧匿名记录或掌握概率。');
    if(teacher)button(body,'返回班级成员',()=>classMembers(),{id:'teacher-atlas-return'});
    if(!window.ICTKnowledge){body.append(el('p','wf-banner','知识导图模块尚未加载，请刷新；作答与原有记录保留。'));return;}
    const host=el('div');body.append(host);await ICTKnowledge.mount(host,{api,command,actor,valid:()=>valid(g,v),listClasses:activeClasses,
      initialSelection,openTask:taskDetail,createPaper:newPaper,notice:ctx.notice,busy:ctx.busy});
  }
  async function readLegacyClassHomework(classId,members,isCurrent){
    // Old backends expose authorized per-task recipient lists, but not a
    // roster projection. Keep only submission status, never student answers.
    const result=new Map(members.map(m=>[m.student_id,[]]));
    const {items}=await api('/tasks');
    if(!isCurrent())return null;
    const classTasks=items.filter(t=>t.class_id===classId&&t.status!=='withdrawn');
    for(let i=0;i<classTasks.length;i+=4){
      const batch=classTasks.slice(i,i+4);
      const rows=await Promise.all(batch.map(t=>api('/tasks/'+t.id+'/submissions').then(data=>data.items.map(m=>({
        studentId:m.student_id,state:m.submission_ref?'submitted':'not_submitted'
      })))));
      if(!isCurrent())return null;
      for(const [n,task] of batch.entries())for(const row of rows[n]){
        result.get(row.studentId)?.push({id:task.id,title:task.title,status:task.status,deadline:task.deadline,
          assignment_kind:task.assignment_kind,state:row.state});
      }
    }
    return result;
  }
  async function classMembers(){
    const [g,v]=await begin(null,classMembers);if(!valid(g,v))return;
    heading('班级成员','按学生查看作业提交情况和知识图鉴。这里只显示当前班级的有效成员。');
    const classes=await activeClasses();if(!valid(g,v))return;
    const hello=el('div','wf-toolbar');body.append(hello);
    if(window.ICTKnowledge)button(hello,'查看班级学习证据',()=>knowledge(atlasSelection?.classId?{classId:atlasSelection.classId}:null,true),{id:'teacher-knowledge-evidence',cls:'quiet'});
    const pickers=el('div','teacher-atlas-pickers'),status=el('p','muted'),roster=el('div'),detail=el('section','class-member-detail');detail.id='class-member-detail';
    body.append(pickers,status,roster,detail);
    status.setAttribute('role','status');
    const selectClass=field(pickers,'班级',{id:'teacher-atlas-class',options:{'':'请选择班级',...Object.fromEntries(classes.map(c=>[c.id,c.name]))},
      value:atlasSelection?.classId??(classes.length===1?classes[0].id:'')});
    const canReadHomework=meta.class_homework==='teacher_roster_v1';
    const labels={not_submitted:'未提交',in_progress:'作答中',submitted:'已提交',feedback_released:'反馈已发布'};
    let request=0,selectedMember=null,homeworkPanel=null,legacyFailed=false;
    function homeworkStatus(member){
      const done=member.homework.filter(a=>a.state==='submitted'||a.state==='feedback_released').length;
      return '已提交 '+done+' / '+member.homework.length+' 份';
    }
    function renderHomework(host,member){
      host.replaceChildren();
      if(!Array.isArray(member.homework)){
        const message=el('p','muted',legacyFailed?'暂时无法读取提交情况，重试前不会显示为未交。':'正在核对本班作业的提交记录…');
        message.setAttribute('role','status');host.append(message);
        if(legacyFailed)button(host,'重试读取',()=>load(atlasSelection));
        return;
      }
      if(!member.homework.length)host.append(el('p','empty','这个班级还没有分配作业给该学生。'));
      for(const assignment of member.homework){
        const row=el('div','wf-task-row');row.dataset.memberHomework=assignment.id;row.dataset.state=assignment.state;
        const copy=el('div');copy.append(el('h4','',assignment.title),el('p','muted',(assignment.assignment_kind==='in_class'?'随堂课堂 · ':'')+date(assignment.deadline)+(assignment.status==='closed'?' · 已结束':'')));
        row.append(copy,el('span','pill',labels[assignment.state]||'未确认'));
        button(row,'查看作业',()=>taskDetail(assignment.id),{data:{memberTask:assignment.id}});host.append(row);
      }
    }
    function display(member,tab='homework'){
      window.ICTStudentAtlas?.unmount();detail.replaceChildren();selectedMember=member;homeworkPanel=null;
      const classId=selectClass.value,studentId=member.student_id;
      atlasSelection={classId,studentId,tab};
      for(const n of roster.querySelectorAll('[data-member-open]'))n.setAttribute('aria-pressed',String(n.dataset.memberOpen===studentId));
      detail.append(el('h3','',member.display_name));const tools=el('div','wf-toolbar');detail.append(tools);
      for(const [id,title] of [['homework','作业情况'],['atlas','知识图鉴']]){
        const control=button(tools,title,()=>{if(selectedMember===member)display(member,id);},{cls:tab===id?'primary':'secondary',id:'member-view-'+id});
        control.setAttribute('aria-pressed',String(tab===id));
      }
      if(tab==='atlas'){
        const host=el('div');detail.append(host);
        const openEvidence=()=>knowledge({classId,learnerId:studentId},true);
        if(window.ICTStudentAtlas)ICTStudentAtlas.mount(host,{api,actor,valid:()=>valid(g,v)&&selectedMember===member&&host.isConnected,busy:ctx.busy,teacherView:atlasSelection,openEvidence});
        else if(window.ICTKnowledge)button(host,'查看该生的知识证据',openEvidence);
        else host.append(el('p','muted','当前版本未载入知识图鉴。'));
        return;
      }
      homeworkPanel=el('div');detail.append(homeworkPanel);renderHomework(homeworkPanel,member);
    }
    async function load(restore=null){
      const seq=++request,classId=selectClass.value,isCurrent=()=>seq===request&&valid(g,v);
      selectedMember=homeworkPanel=null;legacyFailed=false;window.ICTStudentAtlas?.unmount();detail.replaceChildren();roster.replaceChildren();
      if(!classId){status.textContent=classes.length?'请先选择班级。':'还没有可用班级。请先到「班级设置」创建班级并邀请学生。';return;}
      status.textContent='正在读取本班成员…';
      try{
        const path='/classes/'+encodeURIComponent(classId),data=await (canReadHomework?api(path+'/homework'):ctx.api(path+'/members'));
        if(!isCurrent())return;
        const members=data.items;status.textContent=members.length?'当前成员：'+members.length+' 人。选择学生查看详情。':'本班暂无学生。请从「班级设置」获取邀请码，等学生确认加入。';
        const totals=new Map();
        for(const member of members){
          const row=el('div','wf-task-row');row.dataset.classMember=member.student_id;const label=el('div');label.append(el('strong','',member.display_name));
          const total=el('p','muted',Array.isArray(member.homework)?homeworkStatus(member):'正在读取提交情况…');label.append(total);totals.set(member.student_id,total);
          row.append(label);button(row,'查看 '+member.display_name,()=>display(member),{data:{memberOpen:member.student_id}}).setAttribute('aria-pressed','false');roster.append(row);
        }
        const saved=members.find(m=>m.student_id===restore?.studentId);
        if(saved)display(saved,restore.tab);
        if(!canReadHomework&&members.length){
          try{
            const homework=await readLegacyClassHomework(classId,members,isCurrent);
            if(!homework||!isCurrent())return;
            for(const member of members){
              member.homework=homework.get(member.student_id);
              totals.get(member.student_id).textContent=homeworkStatus(member);
            }
          }catch(e){
            if(!isCurrent()||e.stale)return;
            legacyFailed=true;for(const total of totals.values())total.textContent='提交情况暂未读到';
          }
          if(homeworkPanel&&selectedMember)renderHomework(homeworkPanel,selectedMember);
        }
      }catch(e){if(isCurrent()&&!e.stale)status.textContent='无法读取本班成员，请重新选择班级。';}
    }
    selectClass.addEventListener('change',()=>{atlasSelection=selectClass.value?{classId:selectClass.value}:null;void load();});
    await load(atlasSelection?.classId===selectClass.value?atlasSelection:null);
  }
  async function scans(taskId=null,scanId=null){
    const teacher=actor()?.role==='teacher';
    const [g,v]=await begin(null,teacher?tasks:scans);if(!valid(g,v))return;
    heading(teacher?'作业与批改 · 纸上作答':'让纸上过程留下依据。','查看原件、整理题号与作答；不会把照片当作新的独立首答。');
    if(teacher)button(body,taskId?'返回这份作业':'返回作业与批改',taskId?()=>taskDetail(taskId):tasks,{id:'teacher-photo-return'});
    if(!window.ICTScan||meta.photo_intake!=='manual_only')return;
    const host=el('div');body.append(host);await ICTScan.mount(host,{api,command,actor,valid:()=>valid(g,v),listClasses:activeClasses,listMembers:cid=>ctx.api('/classes/'+cid+'/members'),openTask:taskDetail,openPaper:paperDetail,openQuestions:questions,busy:ctx.busy,taskId,scanId,
      teacherContext:teacher,
      beforeSubmit:async id=>{const b=box;await persistDirty();if(!valid(g,v))return null;const r=await b.flush(id);if(!valid(g,v))return null;if(r.pending||(await b.list(id)).length)error('仍有本机文字记录未同步，尚未提交纸上作答。');if(!valid(g,v))return null;return api('/tasks/'+id);}});
  }
  async function homeworkPhotos(g,v,task=null){
    if(!window.ICTScan||meta.photo_intake!=='manual_only')return;
    const host=el('section','wf-feedback');host.hidden=true;body.append(host);
    const states={submitted_for_review:'待整理',reviewing:'整理中',needs_pages:'待补拍',ready:'已整理',linked:'已关联',submitted:'已提交'};
    async function load(){
      let rows;
      try{
        if(meta.class_homework==='teacher_roster_v1')rows=(await api(task?'/scans/tasks/'+task.id:'/scans/unassigned')).items;
        else if(task){
          const members=await ctx.api('/classes/'+task.class_id+'/members');
          if(!valid(g,v))return;
          rows=(await api('/scans/classes/'+task.class_id)).items.filter(s=>s.task_id===task.id).map(s=>({...s,display_name:members.items.find(m=>m.student_id===s.student_id)?.display_name||''}));
        }else return;
      }catch(e){
        if(!valid(g,v)||e.stale)return;
        host.hidden=false;host.replaceChildren(el('p','muted','暂时无法读取纸上作答。'));
        button(host,'重试',load);return;
      }
      if(!valid(g,v))return;
      host.replaceChildren();host.hidden=!rows.length;host.dataset.gradePhotoIntake=task?.id||'unassigned';
      if(!rows.length)return;
      host.append(el('h3','',task?'纸上作答附件':'未关联到作业的已分享照片'));
      for(const s of rows){
        const row=el('div','wf-task-row');const copy=el('div');copy.append(el('strong','',s.title),el('p','muted',s.display_name));
        row.append(copy,el('span','pill',states[s.state]||'已分享'));
        button(row,'查看照片',()=>scans(task?.id||null,s.id),{data:task?{taskScan:s.id}:{unassignedScan:s.id}});
        host.append(row);
      }
    }
    await load();
  }
  async function tasks(){
    const [g,v]=await begin(null,tasks);const data=await api('/tasks');if(!valid(g,v))return;heading(actor().role==='teacher'?'已发布作业':'待办与作答记录','只显示后端实际任务；新入班学生不会自动收到以前的试卷。');
    if(!data.items.length)body.append(el('p','empty',actor().role==='teacher'?'还没有发布作业。先审定题目，再进入组卷与发布。':'尚未收到作业。加入班级后，等待老师向你发布任务。'));
    for(const task of data.items){const row=el('div','wf-task-row');const n=el('div');n.append(el('h3','',task.title),el('p','muted',date(task.deadline)));row.append(n,el('span','pill',states[task.status==='closed'?'closed':task.state||task.status]||task.state));button(row,actor().role==='teacher'?'查看与批改':'进入作业',()=>taskDetail(task.id),{data:{taskId:task.id}});body.append(row);}
    if(actor().role==='teacher')void homeworkPhotos(g,v);
  }
  function paperSheet(parent,paper,{key=false}={}){
    const sheet=el('div','wf-sheet');sheet.append(el('h2','',paper.title));for(const s of paper.sections){sheet.append(el('h3','',s.title));for(const q of s.items){const row=el('article','wf-question');row.dataset.questionNumber=q.number;row.append(el('h4','',`第${q.number}题（${q.points}分）`));text(row,q.stem);for(const o of q.options)text(row,(o.id==='true'?'√':o.id==='false'?'×':o.id)+'. '+o.text);sheet.append(row);}}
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
  async function verifyRelatedRead(task,source=null){
    if(!task.related_thinking){if(source)error('开始回执与实际关联任务不一致，原操作保留待核对。');return;}
    const r=task.related_thinking;if(!/^[a-f0-9]{32}$/.test(r.source_task_id)||!/^[1-9][0-9]{0,3}$/.test(r.source_item_id)||!/^[a-f0-9]{64}$/.test(r.source_context_digest)||!r.source_question_snapshot)error('关联任务来源回执不完整，请重新核对。');
    if(source&&(r.source_task_id!==source.id||r.source_item_id!==source.number||!sameArtifactRef(r.source_question_snapshot,source.snapshot)))error('开始回执与原题来源不一致，尚未进入任务。');
    const fresh=await api('/tasks/'+r.source_task_id+'/knowledge/'+r.source_item_id);if(!fresh.allowed||fresh.context_digest!==r.source_context_digest||!sameArtifactRef(fresh.question_snapshot,r.source_question_snapshot))error('原题可见条件或依据已变化，未展示迟到的关联题面；请重新核对。');
  }
  async function returnOrigin(task,g,v){const r=task.related_thinking;if(!r||!valid(g,v))return;const done=await taskDetail(r.source_task_id,{expected:[g,v]});if(!done||generation!==g)return;const n=current?.fields.get(r.source_item_id)?.n;if(n){n.scrollIntoView({block:'center'});if(!n.disabled)n.focus({preventScroll:true});}}
  function watchRelated(c){
    if(!c.task.related_thinking)return;let reading=false;
    relatedTimer=setInterval(async()=>{if(reading||current!==c||!valid(c.g,c.v))return;reading=true;
      try{await verifyRelatedRead(c.task);}catch(e){if(current!==c||!valid(c.g,c.v))return;let storageError=null;try{await persistDirty();}catch(saveError){storageError=saveError.message;}if(current!==c||!valid(c.g,c.v))return;
        clearInterval(relatedTimer);relatedTimer=null;window.ICTRelatedThinking?.unmount();window.ICTKnowledgeCards?.unmount();heading('关联推理练习暂不可展示','原题条件或依据已变化，或当前读取未完成。已收起旧题面与反馈；历史提交不会被删除。');
        const own=el('section','wf-feedback');own.id='thinking-source-restricted';own.append(el('h3','','本人的作答草稿保留待核对'));for(const [number,f] of c.fields){own.append(el('p','',`第${number}题：`));text(own,f.kind==='declared_unknown'?'本人曾声明暂不会':f.read());}body.append(own);if(storageError)own.append(el('p','wf-banner',storageError+' 请保留当前页面，尚未确认保存。'));
        const tools=el('div','wf-toolbar');button(tools,'重试核对关联任务',()=>taskDetail(c.task.id,{expected:[c.g,c.v]}));button(tools,'返回原题',()=>returnOrigin(c.task,c.g,c.v),{id:'thinking-return-origin'});button(tools,'返回任务列表',tasks);body.append(tools);ctx.notice(e.message,true);
      }finally{reading=false;}
    },5000);
  }
  const paperSectionNumbers=['一','二','三','四','五','六','七','八','九','十'];
  function answerDate(value){
    return new Intl.DateTimeFormat('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(value*1000).replace(/\//g,'-');
  }
  function answerPaperFrame(task){
    body.replaceChildren();const paper=el('article','answer-paper');body.append(paper);
    const header=el('header','answer-paper-header'),title=el('h2','answer-paper-title',task.title);
    title.id='answer-paper-title';paper.setAttribute('aria-labelledby',title.id);header.append(title);
    const metadata=el('div','answer-paper-meta');
    button(header,'返回任务列表',tasks,{id:'answer-paper-back',cls:'secondary answer-paper-back'});
    const items=task.paper?.sections?.flatMap(s=>s.items);
    if(items){metadata.append(el('span','','题量 '+items.length),el('span','','满分 '+items.reduce((sum,q)=>sum+Math.round(q.points*1000),0)/1000));}
    const dates=task.deadline?'作答时间 '+(task.published_at?answerDate(task.published_at)+' 至 ':'')+answerDate(task.deadline)
      :task.published_at?'发布于 '+answerDate(task.published_at)+' · 不设截止时间':'不设截止时间';
    metadata.append(el('span','',dates));
    if(task.answer_duration_minutes)metadata.append(el('span','','限时 '+task.answer_duration_minutes+' 分钟'));
    const state=el('span','answer-paper-state',states[task.status==='closed'?'closed':task.state]||task.state);
    state.id='task-state';metadata.append(state);
    header.append(metadata);paper.append(header);
    return {paper,header};
  }
  const attachmentMimes={jpg:'image/jpeg',jpeg:'image/jpeg',png:'image/png',webp:'image/webp',pdf:'application/pdf',doc:'application/msword',docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'};
  function attachmentType(name){return (name.split('.').pop()||'').toLowerCase();}
  function attachmentPath(taskId,id){return '/tasks/'+taskId+'/attachments/'+id;}
  function attachmentRow(taskId,file,onRemove=null,locked=false){
    const row=el('li','answer-file');row.dataset.attachmentId=file.id;
    const url=/^[a-f0-9]{32}$/.test(taskId)&&/^[a-f0-9]{32}$/.test(file.id)?'/api/ict/workflow'+attachmentPath(taskId,file.id)+'/download':null;
    const format=attachmentType(file.name).slice(0,5).toUpperCase(),imageFile=/^image\/(?:jpeg|png|webp)$/.test(file.mime);
    const icon=el('span','answer-file-icon'),badge=el('span','answer-file-format',format);
    badge.dataset.format=imageFile?'image':format;icon.setAttribute('aria-hidden','true');icon.append(badge);row.append(icon);
    if(imageFile&&url){
      const preview=el('img','answer-file-image');preview.alt='';preview.loading='lazy';
      preview.addEventListener('load',()=>{preview.dataset.ready='true';},{once:true});preview.src=url;icon.append(preview);
    }
    const copy=el('div','answer-file-copy'),name=el(url?'a':'span','answer-file-name',file.name);
    if(url){name.href=url;name.download=file.name;}
    copy.append(name,el('small','',file.size<1024*1024?Math.max(1,Math.round(file.size/1024))+' KB':(file.size/(1024*1024)).toFixed(1)+' MB'));row.append(copy);
    if(onRemove){
      const remove=el('button','quiet answer-file-remove','移除');remove.type='button';remove.disabled=locked;
      remove.setAttribute('aria-label','移除 '+file.name);remove.addEventListener('click',()=>void onRemove(file));row.append(remove);
    }
    return row;
  }
  function canEditAttachments(c){
    return c.task.can_answer&&!c.expired&&(!c.authority||(c.authority.can_answer&&sameArtifactRef(c.task.classroom?.configuration_ref,c.authority.classroom?.configuration_ref)));
  }
  function refreshAttachments(c){for(const render of c.attachments?.editors.values()||[])render();}
  function attachmentError(e){
    if(e.status===413)return '文件超出上传大小限制。';
    if(e.code==='invalid_attachment_name')return '文件名不符合要求，请重命名后再上传。';
    if(e.status===415||e.status===422||/attachment_(type|signature|mime|format|invalid)/.test(e.code||''))return '文件格式或内容不符合要求，请重新选择。';
    if(/attachment.*(?:quota|limit|count)/.test(e.code||''))return '已达到附件数量或总大小上限，请先移除不需要的附件。';
    return e.message||'未能完成附件操作，请重试。';
  }
  async function readAnswerAttachments(c,quiet=false){
    const st=c.attachments;if(!st||current!==c||!valid(c.g,c.v))return false;
    st.error=false;st.loading=true;if(!quiet)refreshAttachments(c);
    try{
      const result=await api('/tasks/'+c.task.id+'/attachments');
      if(current!==c||!valid(c.g,c.v))return false;
      if(!Array.isArray(result.items))error('未读到有效附件列表。');
      st.items=result.items;st.limits=result.limits||{};return true;
    }catch(e){if(current===c&&valid(c.g,c.v)&&!e.stale){st.error=true;st.items=null;}return false;}
    finally{if(current===c&&valid(c.g,c.v)){st.loading=false;refreshAttachments(c);}}
  }
  function fileBase64(file){
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(String(reader.result).slice(String(reader.result).indexOf(',')+1));
      reader.onerror=()=>reject(new Error('无法读取所选文件，请重新选择。'));
      reader.onabort=()=>reject(new Error('文件读取已取消。'));
      reader.readAsDataURL(file);
    });
  }
  function uploadIcon(kind){
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.append(path);
    path.setAttribute('d',kind==='image'?'M4 5h16v14H4z M4 16l5-5 4 4 2-2 5 5 M16 9h.01':'M8 12l5.5-5.5a3 3 0 1 1 4.2 4.2l-7 7a4 4 0 0 1-5.7-5.7l7-7');
    return svg;
  }
  function answerEditor(parent,q,value,c){
    const editor=el('div','answer-editor'),n=el('textarea','answer-editor-input');
    n.id='answer-'+q.number;n.value=value;n.rows=Math.max(8,Math.min(q.answer_area.lines||0,14));
    n.setAttribute('aria-label','第 '+q.number+' 题作答');n.placeholder=c.task.can_answer?'在这里输入解题步骤或答案':'';
    const st=c.attachments;if(!st){editor.append(n);parent.append(editor);return n;}
    const tools=el('div','answer-editor-toolbar');tools.setAttribute('role','group');tools.setAttribute('aria-label','第 '+q.number+' 题上传附件');
    const panel=el('div','answer-files'),list=el('ul','answer-file-list'),status=el('p','answer-file-status');status.setAttribute('role','status');
    const retry=el('button','quiet','重试读取附件');retry.type='button';retry.addEventListener('click',()=>void readAnswerAttachments(c));
    let notice='',rowsKey=null;const pickers=[];
    const context=c.task.classroom?{expected_configuration_ref:c.task.classroom.configuration_ref}:{};
    async function changeFiles(fn){
      if(current!==c||!valid(c.g,c.v)||!canEditAttachments(c)||st.busy||st.loading||st.items===null||c.submitting)return;
      st.busy=true;st.active=q.number;notice='';refreshAttachments(c);
      try{await fn();}
      catch(e){if(!valid(c.g,c.v)||e.stale)return;notice=attachmentError(e);await readAnswerAttachments(c,true);}
      finally{if(current===c&&valid(c.g,c.v)){st.busy=false;st.active=null;refreshAttachments(c);}}
    }
    function remove(file){return changeFiles(async()=>{
      await scopedCommand(c.g,c.v,attachmentPath(c.task.id,file.id)+'/remove',context);
      if(valid(c.g,c.v))st.items=st.items.filter(x=>x.id!==file.id);
    });}
    const specs=[['image','上传图片','.jpg,.jpeg,.png,.webp'],['document','上传文件','.pdf,.doc,.docx']];
    for(const [kind,label,accept] of specs){
      const upload=el('button','quiet answer-upload');upload.type='button';upload.append(uploadIcon(kind),document.createTextNode(label));
      const pick=el('input');pick.type='file';pick.accept=accept;pick.multiple=true;pick.hidden=true;pick.dataset.answerUpload=kind;
      upload.addEventListener('click',()=>pick.click());
      pick.addEventListener('change',()=>{
        const files=Array.from(pick.files||[]);pick.value='';if(!files.length)return;
        void changeFiles(async()=>{
          const max=st.limits.file_size||8*1024*1024,types=new Set(accept.split(',').map(s=>s.slice(1)));
          if(files.some(file=>!file.size||file.size>max||!types.has(attachmentType(file.name))))error('请选择支持的非空文件（单个不超过 '+Math.floor(max/(1024*1024))+' MB）。');
          if(files.length+st.items.filter(file=>file.number===q.number).length>(st.limits.per_question||5))error('本题附件数量已达上限。');
          for(const file of files){
            if(current!==c||!valid(c.g,c.v)||!canEditAttachments(c))return;
            const data_b64=await fileBase64(file);
            if(current!==c||!valid(c.g,c.v)||!canEditAttachments(c))return;
            const row=await scopedCommand(c.g,c.v,'/tasks/'+c.task.id+'/answers/'+q.number+'/attachments',{name:file.name,mime:attachmentMimes[attachmentType(file.name)],data_b64,...context});
            if(!valid(c.g,c.v))return;st.items=[...st.items.filter(x=>x.id!==row.id),row];
          }
        });
      });
      tools.append(upload,pick);pickers.push([upload,pick]);
    }
    st.editors.set(q.number,()=>{
      const editable=canEditAttachments(c),locked=st.busy||st.loading||st.error||st.items===null||c.submitting;
      tools.hidden=!editable;for(const [upload,pick] of pickers)upload.disabled=pick.disabled=!editable||locked;
      const files=(st.items||[]).filter(x=>x.number===q.number);
      const key=(editable?'edit:':'read:')+files.map(file=>file.id).join(',');
      if(rowsKey!==key){rowsKey=key;list.replaceChildren(...files.map(file=>attachmentRow(c.task.id,file,editable?remove:null,locked)));}
      for(const remove of list.querySelectorAll('.answer-file-remove'))remove.disabled=locked;
      status.textContent=st.active===q.number?'正在保存附件…':st.loading?'正在读取附件…':st.error?'附件暂时读不到。':notice;
      status.classList.toggle('error',Boolean(notice||st.error));retry.hidden=!st.error||st.loading||st.busy;
      panel.hidden=!files.length&&!status.textContent&&retry.hidden;
    });
    panel.append(list,status,retry);editor.append(tools,n,panel);parent.append(editor);return n;
  }
  async function taskDetail(id,options={}){
    const expected=options.expected||[generation,view],ticket=++navigation;await persistDirty();if(!valid(...expected)||ticket!==navigation)return false;
    let task,localPending;try{task=await api('/tasks/'+id);if(!valid(...expected)||ticket!==navigation)return false;
      if(actor().role==='student'){
        if(task.timing?.state!=='not_started'&&!Array.isArray(task.paper?.sections)){
          await ctx.verifySession?.();
          error('暂时读不到这份作业的题面。请返回作业列表重试；已发布的作业与原有作答不会被删除。');
        }
        await verifyRelatedRead(task,options.source);
      }
      localPending=actor().role==='student'?await box.list(id):null;
    }catch(e){if(!valid(...expected)||ticket!==navigation)e.stale=true;throw e;}if(!valid(...expected)||ticket!==navigation)return false;
    const next=await begin(expected,tasks);if(!next)return false;const [g,v]=next;if(!valid(g,v))return false;
    if(actor().role==='teacher')return teacherTask(task,g,v);
    const {paper,header}=answerPaperFrame(task);
    if(task.timing?.state==='not_started'){
      const intro=el('section','answer-paper-gate');paper.append(intro);
      intro.append(el('p','',task.timing.can_start?'点击「开始作答」后显示题目并开始计时，刷新不会重置。':'作业已关闭或超出截止时间，无法开始。'));
      if(task.timing.can_start)button(intro,'开始作答',async()=>{await api('/tasks/'+id+'/start',{});if(valid(g,v))await taskDetail(id);},{id:'task-start',cls:'primary'});
      return true;
    }
    const photoOnly=window.ICTScan&&meta.photo_intake==='manual_only'&&task.work_mode==='paper_scan_only';
    const filesEnabled=meta.answer_attachments==='private_files_v1'&&!photoOnly&&task.paper.sections.some(s=>s.question_type==='written');
    const session=current={task,fields:new Map(),g,v,attachments:filesEnabled?{items:null,limits:{},editors:new Map(),loading:true}:null};
    if(task.related_thinking){const note=el('div','rt-origin');note.append(el('p','','关联推理练习：复盘原题，不计为独立复测。'));button(note,'返回原题',()=>returnOrigin(task,g,v),{id:'thinking-return-origin'});paper.append(note);}
    if(photoOnly){
      const destination=el('div','answer-paper-gate');
      destination.append(el('p','','这份作业以原纸卷为准，请核对照片后提交。'));paper.append(destination);
      button(destination,'查看原纸卷并确认提交',async()=>{await persistDirty();await scans(id,task.source_scan_id);},{id:'task-photo-work',cls:'primary'});
    }
    const classroomHost=task.classroom?el('div'):null;if(classroomHost)paper.append(classroomHost);
    const sync=el('p','answer-paper-sync','正在核对同步状态…');sync.id='sync-status';sync.setAttribute('role','status');
    const pending=localPending;if(!valid(g,v))return;const answers={...task.answers},kinds={...task.response_kinds};if(task.can_answer)for(const p of pending){answers[p.item_id]=p.answer;kinds[p.item_id]=p.response_kind??'answer';}
    const sheet=el('div','answer-paper-sheet');paper.append(sheet);
    for(const [index,section] of task.paper.sections.entries()){
      const group=el('section','answer-section');sheet.append(group);
      group.append(el('h3','answer-section-title',(paperSectionNumbers[index]||String(index+1))+'、'+section.title+'（共'+section.items.length+'题）'));
      for(const q of section.items){
      const item=el('article','wf-question answer-question');item.dataset.questionNumber=q.number;
      const qHeading=el('h4','answer-item-title');qHeading.append(el('span','',q.number+'.'),el('span','answer-item-type','（'+(types[section.question_type]||section.title)+' · '+q.points+' 分）'));
      item.append(qHeading);text(item,q.stem,'wf-rich answer-stem');group.append(item);
      if(photoOnly){const f={kind:kinds[q.number]||'answer',read:()=>null};current.fields.set(q.number,f);savedDecision(item,q.number,f);continue;}
      let n,read;
      if(q.options.length){const options={'':'请选择'};for(const o of q.options)options[o.id]=(o.id==='true'?'√':o.id==='false'?'×':o.id)+'. '+o.text;
        // Multiple-choice answer_area is explicitly distinguished by the frozen DTO.
        if(section.question_type==='multiple_choice'){
          const optionsHost=el('div','answer-options');item.append(optionsHost);
          const entries=q.options.map(o=>[o.id,check(optionsHost,o.id+'. '+o.text,{checked:(answers[q.number]||[]).includes(o.id)})]);
          n=entries[0][1];read=()=>selected(entries);for(const [,c] of entries){c.disabled=!task.can_answer;c.addEventListener('change',()=>changed(q.number));}
        }else{n=field(item,'你的选择',{id:'answer-'+q.number,options,value:answers[q.number]||''});read=()=>n.value;}
      }else{
        if(section.question_type==='written')n=answerEditor(item,q,answers[q.number]||'',session);
        else n=field(item,'答案',{id:'answer-'+q.number,type:'textarea',value:answers[q.number]||'',rows:2});
        read=()=>n.value;
      }
      n.dataset.answerNumber=q.number;n.disabled=!task.can_answer;const f={read,n,kind:kinds[q.number]||'answer'};current.fields.set(q.number,f);savedDecision(item,q.number,f);
      n.addEventListener('input',()=>{f.kind='answer';paintDecision(f);dirty.set(q.number,response(f));sync.dataset.pending='1';sync.textContent='尚未保存本次修改';});
      n.addEventListener('change',()=>changed(q.number));
    }}math(sheet);
    current.localDrafts=el('section','wf-feedback');paper.append(current.localDrafts);localDrafts(current,pending);
    const footer=el('section','answer-paper-footer');footer.setAttribute('aria-label','作答与提交状态');footer.append(sync);paper.append(footer);
    let submitActions=null;
    if((task.can_submit??task.can_answer)&&!photoOnly){const actions=el('div','wf-submit');submitActions=actions;
      const expired=task.timing?.state==='expired',confirmed=check(actions,expired?'确认仅提交服务器已保存的答案。':task.classroom?.settings?.allow_changes?'我已检查本次作答；后续修改会保留原提交版本。':'我已检查作答，确认提交后不能修改。',{id:'submit-confirm'});
      button(actions,expired?'提交已保存作答':'最终提交',async()=>{
        if(!confirmed.checked)error('请先确认提交。');
        const st=session.attachments;if(st?.busy||st?.loading)error('附件正在同步，完成后再交卷。');
        if(st&&st.items===null)error('请先成功读取附件列表，再交卷。');
        session.submitting=true;refreshAttachments(session);
        try{
          if(!expired){await persistDirty();const result=await syncCurrent();
            if(result?.pending||dirty.size)error('仍有本机记录未同步，尚未最终提交。');}
          const fresh=await api('/tasks/'+id);if(!valid(g,v))return;
          if(!expired&&fresh.timing?.state==='expired'){await taskDetail(id);return;}
          if(task.classroom&&!sameArtifactRef(task.classroom.configuration_ref,fresh.classroom?.configuration_ref))error('课堂窗口或设置已变化，请刷新核对后再提交；原作答记录保留。');
          for(const [number,f] of current.fields){const local=response(f),answer=Object.hasOwn(fresh.answers,number)?fresh.answers[number]:(Array.isArray(f.read())?[]:'');
            if(JSON.stringify(local.answer)!==JSON.stringify(answer)||(fresh.response_kinds?.[number]??'answer')!==local.response_kind)error('检测到其他窗口或设备的作答变化。请刷新核对后再提交。');}
          try{
            await command('/tasks/'+id+'/submit',{last_event_id:fresh.last_event_id,...(st?{expected_attachment_ids:st.items.map(x=>x.id).sort()}:{}),...(task.classroom?{expected_configuration_ref:task.classroom.configuration_ref}:{})});
          }catch(e){
            if(e.code!=='answer_attachments_changed'||!valid(g,v))throw e;
            confirmed.checked=false;await readAnswerAttachments(session);
            if(valid(g,v))error('附件在其他窗口发生了变化。请核对附件列表后再确认提交。');
            return;
          }
          await taskDetail(id);ctx.notice('作答已最终提交，等待教师批改。');
        }finally{if(current===session&&valid(g,v)){session.submitting=false;refreshAttachments(session);}}
      },{id:'task-submit',cls:'primary'});footer.append(actions);
    }else if(!photoOnly&&(task.status==='closed'||!task.submission_ref))footer.append(el('p','muted','当前不可继续作答。原有作答和本机草稿保留。'));
    const feedbackHost=el('div');paper.append(feedbackHost);let feedbackFingerprint=JSON.stringify(task.feedback);if(task.feedback)feedback(task.feedback,feedbackHost);
    if(task.timing&&!task.submission_ref){
      const timer=el('p','answer-paper-timer');timer.id='task-timer';header.append(timer);
      if(task.timing.state==='expired')timer.textContent=task.can_submit?'作答限时已到。已同步的答案可以提交，未同步的记录仍留在本机。':'作答限时已到，当前任务不再接受提交。';
      else if(task.can_answer){
        const clientEnd=performance.now()+1000*(task.timing.ends_at-task.timing.server_time);
        const update=()=>{
          if(!valid(g,v)){clearTaskTimer();return;}
          const left=Math.max(0,Math.ceil((clientEnd-performance.now())/1000));
          timer.textContent='剩余 '+Math.floor(left/60)+':'+String(left%60).padStart(2,'0');
          if(!left){
            clearTaskTimer();timer.textContent='作答限时已到，正在读取已保存的答案…';
            session.expired=true;
            for(const control of sheet.querySelectorAll('textarea,select,input,button'))control.disabled=true;
            if(submitActions)for(const control of submitActions.querySelectorAll('input,button'))control.disabled=true;
            void ctx.busy(null,()=>taskDetail(id,{expected:[g,v]}));
          }
        };
        taskTimer=setInterval(update,1000);update();
      }
    }
    if(filesEnabled)void readAnswerAttachments(session);
    await syncCurrent();
    if(valid(g,v)&&current?.task===task)watchRelated(current);
    if(classroomHost&&window.ICTClassroom?.mountTask&&valid(g,v)){
      const c=current,b=box;
      await ICTClassroom.mountTask(classroomHost,{task,api,command,actor,knowledgeAvailable:knowledgeCards(),valid:()=>current===c&&valid(g,v),box:b,reloadTask:taskDetail,onLateResolved:syncCurrent,
        onAuthority:(fresh,configurationChanged)=>{if(current!==c||!valid(g,v))return;c.authority=fresh;const blocked=configurationChanged||!fresh.can_answer;
          for(const n of sheet.querySelectorAll('input,textarea,select,button'))if(!n.closest('[data-knowledge-card],[data-thinking-card],.doc-controls,.doc-pick-label'))n.disabled=blocked;
          if(submitActions)for(const n of submitActions.querySelectorAll('input,button'))n.disabled=blocked;
          refreshAttachments(c);
          const state=document.getElementById('task-state');if(state)state.textContent=fresh.submission_ref?(states[fresh.state]||fresh.state):fresh.classroom.state==='paused'?'已暂停':fresh.classroom.state==='closed'?'已结束':states[fresh.state]||fresh.state;
          const fingerprint=JSON.stringify(fresh.feedback);if(fingerprint!==feedbackFingerprint){feedbackFingerprint=fingerprint;feedbackHost.replaceChildren();if(fresh.feedback)feedback(fresh.feedback,feedbackHost);}
        },onLateStatus:count=>{if(current!==c||!valid(g,v))return;const old=c.classroomLatePending;c.classroomLatePending=count;const n=document.getElementById('sync-status');if(n&&n.dataset.pending==='0'){if(count)n.textContent='晚到原记录已持久接收，待教师接纳；尚未形成有效提交。';else if(old)n.textContent=c.authority?.submission_ref?'作答已最终提交，批改与反馈以教师发布为准。':'本机已无待同步记录；以服务端有效作答和提交为准。';}}
      });
    }
    return true;
  }
  function paintDecision(f){if(!f.status)return;f.status.dataset.responseKind=f.kind;f.status.textContent=f.kind==='declared_unknown'?'已标记暂不会，交卷前仍可继续作答。':'';}
  function savedDecision(parent,number,f){
    if(f.kind!=='declared_unknown')return;
    f.status=el('p','muted');f.status.id='decision-status-'+number;f.status.setAttribute('role','status');parent.append(f.status);paintDecision(f);
  }
  function localDrafts(c,rows){
    const panel=c.localDrafts;if(!panel)return;panel.replaceChildren();panel.hidden=c.task.can_answer||!rows.length;
    if(panel.hidden)return;
    panel.append(el('h3','','本机待核对草稿（不是已提交作答）'),el('p','muted','上方只读作答来自服务器最终记录。以下记录尚无同步回执，可能被拒绝或回执丢失；保留核对，不覆盖已提交答案或评分。'));
    for(const row of rows){const n=el('article','wf-question');n.dataset.localDraft=row.item_id;n.append(el('h4','',`第${row.item_id}题 · ${row.state==='attention'?'同步被拒绝':'尚待核对'}`));text(n,row.response_kind==='declared_unknown'?'学生声明暂不会（不是文字答案）':row.answer);panel.append(n);}
  }
  function changed(number){if(!current)return;const f=current.fields.get(number);f.kind='answer';paintDecision(f);const value=response(f);dirty.set(number,value);saveOne(number,value).catch(e=>{if(ctx)ctx.notice(e.message,true);});}
  function saveOne(number,value){
    const c=current,b=box;if(!c)return Promise.resolve();const copy=JSON.parse(JSON.stringify(value));
    const encoded=JSON.stringify(copy),prior=saves.get(number);
    if(prior?.encoded===encoded)return prior.promise;
    const entry={encoded};saves.set(number,entry);
    queue=queue.catch(()=>{}).then(async()=>{
      if(!valid(c.g,c.v))error('页面已切换，未保存的输入仍需核对。');
      await b.enqueue({task_id:c.task.id,item_id:number,...copy,...(c.task.classroom?{configuration_ref:c.task.classroom.configuration_ref}:{})});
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
      n.textContent=result.error==='csrf_failed'?'其他标签页可能已更新登录。请刷新页面重新核验当前账号后重试；原账号草稿保留，不会跨账号补传。':result.attention?'部分本机记录被后端拒绝，已保留待处理；不会反复提交或自动计零分。':total?'有 '+total+' 条本机记录待同步。请保持当前账号，联网后点击重试。':c.classroomLatePending?'晚到原记录已持久接收，待教师接纳；尚未形成有效提交。':c.task.submission_ref||c.authority?.submission_ref?'作答已最终提交；批改和反馈以教师发布为准。':'作答已同步 · 未交卷';
      if(total&&!document.getElementById('retry-sync'))button(n,'重试同步',syncCurrent,{id:'retry-sync',cls:'quiet'});
    }return result;
  }
  function feedback(f,target=body){
    const panel=el('section','wf-feedback');panel.append(el('h3','','教师反馈'),el('p','',f.score===null?'尚有题目待复核 · 已评分小计 '+f.graded_subtotal+' 分':`得分 ${f.score} / ${f.max_score}`));
    if(f.correction_pending)panel.append(el('p','wf-banner','反馈正在更正；待复核题目不计为已确认错误，分数与依据以当前有效记录为准。'));
    for(const row of f.items){const n=el('article','wf-question');n.append(el('h4','',`第${row.number}题 · ${row.score===null?'待复核':row.score+'分'}`));chips(n,row.skills);text(n,row.teacher_comment);if(Object.hasOwn(row,'answer')){const a=el('div');a.dataset.referenceAnswer='true';text(a,'参考答案：'+(Array.isArray(row.answer)?row.answer.join('、'):row.answer));text(a,row.explanation||'');n.append(a);}panel.append(n);}target.append(panel);math(panel);
  }
  async function teacherTask(task,g,v){
    const rows=await api('/tasks/'+task.id+'/submissions');if(!valid(g,v))return;heading(task.title,'只显示当前有效绑定学生；未提交不自动打零分。原卷、首答与修改记录保留。');
    body.append(el('p','muted',date(task.deadline)+' · '+(states[task.status]||task.status)));const toolbar=el('div','wf-toolbar');body.append(toolbar);button(toolbar,'返回任务列表',tasks);
    if(task.status==='open')button(toolbar,'结束此任务',async()=>{const reason=prompt('请输入结束原因（至少5个字），不删除已交作答：');if(!reason)return;await command('/tasks/'+task.id+'/close',{reason});await taskDetail(task.id);});
    if(!rows.items.length)body.append(el('p','empty','当前没有可查看的有效绑定接收人。'));
    for(const row of rows.items){const n=el('div','wf-task-row');n.append(el('strong','',row.display_name),el('span','pill',row.submission_ref?'已提交':'未提交'));if(row.submission_ref)button(n,'批改与复核',()=>mark(task,row),{data:{gradeStudent:row.student_id}});body.append(n);}
    void homeworkPhotos(g,v,task);
  }
  function aiMarks(target,value,findings){
    const marks=findings.map(x=>({...x,at:value.indexOf(x.quote)})).filter(x=>x.at>=0).sort((a,b)=>a.at-b.at||b.quote.length-a.quote.length);
    let cursor=0;
    for(const match of marks){
      if(match.at<cursor)continue;
      target.append(document.createTextNode(value.slice(cursor,match.at)));
      const tag=el('mark','wf-ai-'+match.kind,match.quote);tag.title=match.reason;target.append(tag);
      cursor=match.at+match.quote.length;
    }
    target.append(document.createTextNode(value.slice(cursor)));
  }
  const aiPendingLabels={
    no_answer:'提交记录没有作答',
    declared_unknown:'学生已标记暂不会',
    photo_unreadable:'尚无可核对的纸面转录',
    too_long:'材料超出本次分析长度',
    too_many_criteria:'评分点数量超出 AI 协助上限，请按原评分点人工批改',
    model_abstained:'模型选择不判分，请按评分点复核',
    model_incomplete_scores:'模型返回的评分点不完整或无效，可重试或人工批改',
    model_no_result:'未收到本题的模型结果，可重试或人工批改',
    model_doubt:'上次模型未提供可核对的完整评分，请人工批改',
    answer_attachment_manual_review:'AI 未读取作答附件，请查看附件后人工评分'
  };
  const aiPendingLabel=row=>aiPendingLabels[row.pending]||'缺少可核对的评分依据';
  function renderGradingAssist(summary,inputs,result,g,v){
    summary.hidden=false;summary.replaceChildren(el('h3','','AI 批改建议'));
    const scored=result.items.filter(i=>i.score!==null);
    summary.append(el('p','',scored.length+'／'+result.items.length+' 题已给出建议分 · 尚未写入成绩'));
    if(!scored.length)summary.append(el('p','wf-banner','本次未给出建议分，不等于学生得 0 分。请人工批改。'));
    if(result.partial)summary.append(el('p','muted','本次未收到全部模型分析结果。'));
    const pending=new Map();
    for(const row of result.items)if(row.score===null){
      const label=aiPendingLabel(row);
      if(!pending.has(label))pending.set(label,[]);
      pending.get(label).push(row.number);
    }
    if(pending.size){
      const list=el('ul','wf-ai-pending');
      for(const [label,numbers] of pending)list.append(el('li','','第 '+numbers.join('、')+' 题：'+label));
      summary.append(list);
    }
    if(result.gaps.length){
      summary.append(el('h4','','疑似薄弱知识点'),el('p','muted','百分比是模型对该提示的把握（同一知识点取最高值），不是学生真实掌握率。'));
      const list=el('ul','wf-ai-gaps');
      for(const gap of result.gaps){
        const item=el('li');item.append(el('strong','',gap.title),el('span','wf-ai-confidence',gap.confidence+'%'),
          el('p','','第 '+gap.numbers.join('、')+' 题 · '+gap.reason));list.append(item);
      }
      summary.append(list);
    }else if(scored.length)summary.append(el('p','muted','本次没有足够依据提示薄弱知识点，不代表已掌握。'));
    const fills=[];
    for(const x of inputs){
      const row=result.items.find(i=>i.number===x.number);x.ai.replaceChildren();x.ai.hidden=!row;if(!row)continue;
      x.ai.append(el('strong','',row.score===null?'待人工批改 · '+aiPendingLabel(row):'建议 '+row.score+'／'+row.max_score+' 分'));
      if(row.findings.length){
        const passage=el('p','wf-ai-passage',row.source==='photo_transcript'?'纸面作答转录：':'作答标记：');
        aiMarks(passage,row.source==='photo_transcript'?row.transcript:x.answer,row.findings);x.ai.append(passage);
        const notes=el('ul');
        for(const find of row.findings)notes.append(el('li','','【'+(find.kind==='error'?'错误':'疑点')+'】「'+find.quote+'」：'+find.reason));
        x.ai.append(notes);
      }
      if(row.score!==null)for(const [id,input] of x.scores){
        const s=row.criteria_scores.find(score=>score.criterion_id===id);
        if(s&&!input.disabled)fills.push([input,s.score]);
      }
    }
    if(fills.some(([input])=>input.value===''))button(summary,'带入未填评分项',()=>{
      if(!valid(g,v))return;
      let count=0;for(const [input,score] of fills)if(!input.disabled&&input.value===''){input.value=String(score);count++;}
      ctx.notice(count?'已带入 '+count+' 个评分项，核对后保存即可。':'没有需要带入的空白评分项。');
    },{cls:'secondary',id:'use-ai-scores'});
  }
  async function mark(task,student){
    const [g,v]=await begin();const base='/tasks/'+task.id+'/students/'+student.student_id;const data=await api(base+'/grading');if(!valid(g,v))return;
    const recipients=await api('/tasks/'+task.id+'/submissions');if(!valid(g,v))return;const fresh=recipients.items.find(r=>r.student_id===student.student_id);
    if(!fresh||!sameArtifactRef(fresh.submission_ref,data.submission_ref))error('该学生的答卷或绑定正在变化，请重新核对接收名单后进入批改；未自动套用旧作答。');student=fresh;
    const photos=student.attempts.filter(a=>a.answer_origin==='paper_scan'),photoWorks=new Map(),currentPhotoRefs=data.current_photo_review_refs||(data.current_photo_review_ref?[data.current_photo_review_ref]:[]);
    if(photos.length&&window.ICTScan&&meta.photo_intake==='manual_only')for(const id of new Set(photos.map(a=>a.source_scan_ref.id))){const work=await api('/scans/'+id+'/work');if(!valid(g,v))return;photoWorks.set(id,work);}
    const photoVersionCurrent=photos.every(a=>{const work=photoWorks.get(a.source_scan_ref.id);return !!(work?.review?.review_ref&&currentPhotoRefs.some(r=>sameArtifactRef(r,work.review.review_ref))&&['ready','linked','submitted'].includes(work.scan.state));});
    const photoStale=data.grading?.photo_context_current===false;
    heading(task.title+' · '+student.display_name,'按冻结评分点填写；空白本题保持待复核。规则核对只提供建议，不替代教师确认。');
    const tools=el('div','wf-toolbar');body.append(tools);button(tools,'返回接收名单',()=>taskDetail(task.id));
    button(tools,'运行规则核对（不发布）',async()=>{await command(base+'/rules',{expected_submission_ref:data.submission_ref});await mark(task,student);},{id:'load-rules'});
    const aiSummary=el('section','wf-ai-summary');aiSummary.id='grading-ai-summary';aiSummary.hidden=true;aiSummary.setAttribute('aria-live','polite');body.append(aiSummary);
    if(meta.grading_assist)button(tools,'AI协助',async()=>{
      if(meta.grading_assist!=='local_model_v1'){error('本机批改模型尚未配置。');return;}
      aiSummary.hidden=false;aiSummary.replaceChildren(el('p','','正在分析这份答卷，建议不会自动保存。'));
      for(const x of inputs){x.ai.hidden=true;x.ai.replaceChildren();}
      try{
        const result=await scopedCommand(g,v,base+'/ai-assist',{expected_submission_ref:data.submission_ref});
        if(valid(g,v))renderGradingAssist(aiSummary,inputs,result,g,v);
      }catch(e){
        if(!valid(g,v))return;
        const messages={local_vision_unavailable:'本机模型暂不可用，请确认服务已启动后重试。',local_vision_busy:'本机模型正在处理另一项任务，请稍后重试。',local_vision_invalid_output:'模型未给出可用结果；请重试或人工批改。',revision_changed:'答卷或纸面转录版本已变化，请重新打开批改。'};
        aiSummary.replaceChildren(el('p','',messages[e.code]||'本次 AI 协助未完成；没有写入分数。'));
      }
    },{id:'grading-ai-assist',cls:'primary'});
    const items=task.paper.teacher_key.items;
    const questions=new Map(task.paper.student_paper.sections.flatMap(s=>s.items.map(q=>[JSON.stringify(q.question_ref),q])));
    const inputs=[];let reason;
    const [f,end]=form(body,async()=>{
      const rows=inputs.map(x=>{const values=x.scores.map(([id,n])=>({criterion_id:id,score:nullable(n)}));return {number:x.number,criteria_scores:values.some(v=>v.score===null)?null:values,teacher_comment:x.comment.value};});
      await scopedCommand(g,v,base+(data.last_released_feedback?'/correct':'/grade'),{expected_submission_ref:data.submission_ref,expected_grading_ref:data.grading?.grading_ref||null,items:rows,review_reason:reason.value,...(currentPhotoRefs.length>1?{expected_photo_review_refs:currentPhotoRefs}:currentPhotoRefs.length===1?{expected_photo_review_ref:currentPhotoRefs[0]}:{})});if(!valid(g,v))return;await mark(task,student);if(valid(g))ctx.notice('批改已保存，尚须单独发布反馈。');
    },data.last_released_feedback?'保存更正版本':'保存教师批改','save-grade');
    for(const key of items){const q=questions.get(JSON.stringify(key.question_ref)),attempt=student.attempts.find(a=>a.number===q.number),old=data.marked_items.find(x=>x.number===q.number);const photoWork=photoWorks.get(attempt.source_scan_ref?.id),photoRow=photoWork?.review?.items.find(r=>sameArtifactRef(r.question_snapshot,attempt.question_snapshot));const itemPhotoCurrent=!!(photoWork?.review?.review_ref&&currentPhotoRefs.some(r=>sameArtifactRef(r,photoWork.review.review_ref))&&['ready','linked','submitted'].includes(photoWork.scan.state));const photoUnknown=attempt.answer_origin==='paper_scan'&&(!itemPhotoCurrent||!photoRow||!['readable','blank'].includes(photoRow.answer_state));const stalePhotoItem=attempt.answer_origin==='paper_scan'&&old&&!sameArtifactRef(old.photo_review_ref,photoWork?.review?.review_ref);
      const panel=el('fieldset','wf-mark-item');panel.append(el('legend','',`第${q.number}题 · ${q.points}分`));if(photoUnknown)panel.append(el('p','wf-banner','照片区域不清楚、缺失或待重新确认；保持待复核，不计零分。'));text(panel,q.stem);
      if(q.options.length){const options=el('ul');for(const option of q.options)options.append(el('li','wf-rich',option.id+'．'+option.text));panel.append(options);}
      if(attempt.answer_origin==='paper_scan'&&window.ICTScan&&meta.photo_intake==='manual_only'){text(panel,'照片作答：原始作答时间及独立性未知；文字首答没有被人工转录替代。');button(panel,'查看当前照片与人工定位',()=>scans(task.id,attempt.source_scan_ref.id),{data:{gradePhoto:attempt.source_scan_ref.id}});}text(panel,'首答：'+(attempt.first_answer??(attempt.answer_origin==='paper_scan'?'未记录文字首答':'未作答')));text(panel,'最终作答：'+(Array.isArray(attempt.final_answer)?attempt.final_answer.join('、'):attempt.final_answer??(attempt.answer_origin==='paper_scan'?'以当前照片为准，未记录文字作答':'未作答')));text(panel,'原卷参考答案：'+(Array.isArray(key.answer)?key.answer.join('、'):key.answer));
      if(attempt.final_response_kind==='declared_unknown')text(panel,'学生声明暂不会：这是作答决定，不代表系统已判断错误或掌握。');
      else if(attempt.first_response_kind==='declared_unknown')text(panel,'学生最初声明暂不会，之后继续作答；原决定保留，不算独立首答。');
      if(attempt.attachments?.length){
        const submitted=el('section','mark-answer-files');submitted.append(el('h4','','学生提交的附件'));
        const list=el('ul','answer-file-list');for(const file of attempt.attachments)list.append(attachmentRow(task.id,file));submitted.append(list);panel.append(submitted);
      }
      if(old?.rule_conflict)panel.append(el('p','wf-banner','教师评分与规则建议不同，请再次复核依据。'));
      if(old)text(panel,'当前生效参考答案：'+(Array.isArray(old.effective_answer)?old.effective_answer.join('、'):old.effective_answer));
      const suggestion=data.rule_suggestions?.items.find(x=>x.number===q.number);if(suggestion)panel.append(el('p','muted','规则建议：'+(suggestion.score===null?'待人工确认':suggestion.score+'分')+'（未确认）'));
      const ai=el('section','wf-ai-item');ai.hidden=true;panel.append(ai);
      const scores=key.criteria.map(c=>{const n=field(panel,c.description+`（0～${c.points}分）`,{id:'grade-score-'+q.number+'-'+c.criterion_id,type:'number',value:photoUnknown||stalePhotoItem?'':old?.criteria_scores?.find(s=>s.criterion_id===c.criterion_id)?.score??''});n.min='0';n.max=String(c.points);n.disabled=photoUnknown;return [c.criterion_id,n];});
      const comment=field(panel,'给学生的意见',{type:'textarea',value:stalePhotoItem?'':old?.teacher_comment||''});
      f.append(panel);inputs.push({number:q.number,scores,comment,ai,answer:Array.isArray(attempt.final_answer)?attempt.final_answer.join('、'):attempt.final_answer??''});
    }reason=field(f,'评分／更正依据（选填）',{id:'grade-reason',type:'textarea'});reason.maxLength=2000;
    const save=end();if(!photoVersionCurrent)save.disabled=true;math(f);
    if(data.grading){const release=el('section','wf-feedback');const state=el('p','',photoStale?'照片依据已变化，旧评分待复核':data.grading.feedback_released?'反馈已发布':'批改已保存，尚未发布');state.id='grading-release-state';release.append(state);const include=check(release,'同时向学生发布参考答案与解析',{id:'release-answers',checked:data.grading.answers_released});
      if(!photoStale)button(release,'发布反馈',async()=>{await scopedCommand(g,v,base+'/release',{expected_grading_ref:data.grading.grading_ref,include_answers:include.checked});if(!valid(g,v))return;await mark(task,student);if(valid(g))ctx.notice('反馈已发布给该学生。');},{id:'publish-feedback',cls:'primary'});body.append(release);}
  }
  function questionPreview(parent,q){
    text(parent,q.content.stem,'wf-rich bank-question-stem');
    if(q.content.options?.length){
      const list=el('ul','bank-question-options');parent.append(list);
      for(const option of q.content.options)list.append(el('li','wf-rich',option.id+'. '+option.text));
    }
  }
  function bankPicker(rows,picker,tools){
    const ids=new Set(rows.filter(q=>picker.chosen.includes(q.id)).map(q=>q.id));
    tools.classList.add('paper-bank-toolbar');
    button(tools,'取消选题',picker.cancel);
    button(tools,'带回组卷',()=>picker.apply([...ids]),{id:'paper-bank-apply',cls:'primary'});
    const summary=el('span','muted');summary.setAttribute('aria-live','polite');tools.append(summary);
    const count=()=>{const qs=rows.filter(q=>ids.has(q.id));summary.textContent='已选 '+qs.length+' 题 · '+paperTotal(qs)+' 分';};
    const filter=field(body,'搜索题干或知识点',{id:'paper-bank-search',type:'search'});
    const list=el('div'),entries=[];body.append(list);
    for(const q of rows){
      const n=el('article','wf-task-row bank-paper-row'),t=el('div');n.dataset.teacherQuestion=q.id;
      questionPreview(t,q);chips(t,q.content.skills);
      t.append(el('span','pill',types[q.content.question_type]+' · '+q.content.rubric.max_score+' 分'));
      n.append(t);const control=check(t,'选入本卷',{checked:ids.has(q.id)});control.dataset.bankPaperChoice=q.id;
      control.addEventListener('change',()=>{if(control.checked)ids.add(q.id);else ids.delete(q.id);count();});
      const titles=q.content.skills.map(id=>meta.catalog.skills.find(s=>s.id===id)?.title||id);
      entries.push([n,[q.content.stem,...titles].join(' ').toLowerCase()]);list.append(n);
    }
    const empty=el('p','empty','没有匹配的可组卷题。');list.append(empty);
    filter.addEventListener('input',()=>{const query=filter.value.trim().toLowerCase();let n=0;
      for(const [row,value] of entries){row.hidden=!value.includes(query);if(!row.hidden)n++;}
      empty.hidden=n>0;
    });
    empty.hidden=!!rows.length;count();math(list);window.scrollTo(0,0);filter.focus({preventScroll:true});
  }
  async function questions(picker=null){
    const [g,v]=await begin(null,questions),data=await api('/questions');if(!valid(g,v))return;
    heading(picker?'教师题库 · 组卷选题':'教师题库',picker?'勾选要加入试卷的题，再带回组卷；此步不会发卷。':'正式题库中的题目可直接用于组卷；可在题面下方查看或修订。');
    const tools=el('div','wf-toolbar');body.append(tools);
    if(picker)return bankPicker(data.items.filter(q=>q.status==='confirmed'&&(!picker.skillId||q.content.skills.includes(picker.skillId))),picker,tools);
    button(tools,'录入新题',()=>editQuestion(null));button(tools,'查看待审来源',sources,{id:'question-sources'});
    if(!data.items.length)body.append(el('p','empty','当前教师账号还没有导入或录入题目；本地源题库仍可浏览。'));
    const picked=new Set(),confirmed=data.items.filter(q=>q.status==='confirmed'),variants=[['student','学生练习版'],['teacher','教师答案与细则']];
    const batch=confirmed.length?documentControl(body,()=>picked.size?{kind:'bank',question_refs:confirmed.filter(q=>picked.has(q.id)).map(q=>q.artifact_ref)}:null,g,v,{kind:'selection',title:'题库选题资料（不是已批准试卷）',label:'下载所选题PDF',variants,allowDisplay:true}):null;
    for(const q of data.items){const n=el('div','wf-task-row');n.dataset.teacherQuestion=q.id;const t=el('div');questionPreview(t,q);
      button(t,'查看／修订',()=>editQuestion(q),{cls:'quiet question-edit-link',data:{questionEdit:q.id}});
      chips(t,q.content.skills);n.append(t,el('span','pill',q.status==='confirmed'?'可组卷':'待补全'));body.append(n);
      if(batch&&q.status==='confirmed'){documentPick(t,{docQuestion:q.id},'选入下载资料',picked,batch);documentControl(t,()=>({kind:'bank',question_refs:[q.artifact_ref]}),g,v,{title:'本题资料',variants,allowDisplay:true});}}math(body);
  }
  async function sources(){
    const [g,v]=await begin(null,questions),[data,bank]=await Promise.all([api('/sources'),api('/questions')]);if(!valid(g,v))return;
    const reviewed=new Set(bank.items.filter(q=>q.status==='confirmed').map(q=>q.canonical?.review?.source_hash).filter(Boolean));
    const pending=data.items.filter(row=>!reviewed.has(row.source_hash));
    heading('本地题目来源','待审 '+pending.length+' 道。已入正式题库的审订版本不在这里重复显示。');button(body,'返回教师题库',questions);
    if(!pending.length)body.append(el('p','empty','当前没有待审来源。'));
    for(const row of pending){const n=el('div','wf-task-row');const t=el('div');text(t,row.question.stem||row.draft_id);
      if(row.issues.includes('media_requires_verified_adapter'))text(t,'含图，需要图片适配后才能组卷。','muted');n.append(t);
      button(n,'导入草稿',async()=>{const quick=meta.question_editor==='adopt_v1';
        const q=await scopedCommand(g,v,quick?'/questions/adopt':'/questions/import',{draft_id:row.draft_id,expected_hash:row.source_hash});
        if(!valid(g,v))return;await questions();
        ctx.notice(!quick?'已导入草稿；当前联调是旧进程，新版的一键选用需要重新启动。':questionStatus(q));},{data:{sourceImport:row.draft_id}});body.append(n);}math(body);
  }
  function questionStatus(q){
    if(q.status==='confirmed')return '已保存，可用于组卷。';
    const reasons={rubric_required:'缺少满分或评分依据',rubric_total_mismatch:'各评分点之和与满分不一致',knowledge_mapping_unconfirmed:'等待本机 AI 分类',question_confirmation_incomplete:'缺少答案或必要信息',invalid_options:'选项不完整',answer_option_mismatch:'答案与选项不匹配',source_media_requires_verified_adapter:'图片尚未适配'};
    return '已保存为草稿，暂不进入组卷：'+(reasons[q.adoption_blocker]||'信息尚不完整，请核对题目')+'。';
  }
  function renderedQuestionField(parent,title,id,{value='',required=false,format=x=>x}={}){
    const section=el('section','question-rendered-field');section.dataset.questionField=id;
    const preview=el('div','wf-rich question-rendered-value'),details=el('details','question-edit-text');
    preview.id=id+'-preview';
    section.append(el('h3','',title),preview);details.append(el('summary','','编辑'+title));
    const input=field(details,title,{id,type:'textarea',required,value});section.append(details);parent.append(section);
    const update=()=>{preview.textContent=format(input.value)||'尚未填写';math(preview);};
    input.addEventListener('input',update);
    input.addEventListener('invalid',()=>{details.open=true;});
    update();return {input,section};
  }
  async function editQuestion(q){
    const [g,v]=await begin(null,questions);if(!valid(g,v))return;
    heading(q?'查看／修订题目':'录入题目','默认显示渲染效果。需要修改的字段单独展开；组卷与发布仍分开。');
    button(body,'返回教师题库',questions,{id:'question-bank-return'});
    const content=q?.content||{},quick=meta.question_editor==='adopt_v1',criteria=[];
    const [f,end]=form(body,async()=>{
      if(!quick)error('当前联调服务是旧进程。可查看渲染效果，启用新版保存需重新启动联调服务。');
      const questionType=typ.value;
      const optionRows=options.input.disabled?[]:options.input.value.split('\n').filter(x=>x.trim()).map(line=>{
        const p=line.indexOf('|');if(p<1)error('每个选项请按 A|选项内容 的格式填写。');
        return {id:line.slice(0,p).trim(),text:line.slice(p+1).trim()};
      });
      const inputAnswer=answer.input.value;
      const points=nullable(max),rubric=points===null?null:{max_score:points,criteria:criteria
        .filter(x=>x.points.value.trim()||x.description.value.trim())
        .map(x=>({criterion_id:x.id,points:Number(x.points.value),description:x.description.value}))};
      const c={stem:stem.input.value,question_type:questionType,options:optionRows,
        answer:questionType==='multiple_choice'?inputAnswer.split(/[,，]/).map(x=>x.trim()).filter(Boolean):inputAnswer,
        explanation:explanation.input.value,rubric:rubric?.criteria.length?rubric:null};
      if(points!==null&&rubric.criteria.length===0)c.rubric={max_score:points,criteria:[{criterion_id:'final',points,description:'按参考答案核对整题；答案正确得满分，不自动判过程。'}]};
      const saved=await scopedCommand(g,v,'/questions/save-for-use',{content:c,teacher_note:note.value,...(q?{question_id:q.id,expected_ref:q.artifact_ref}:{})});
      if(!valid(g,v))return;
      await questions();ctx.notice(questionStatus(saved));
    },'保存题目','save-question');
    const stem=renderedQuestionField(f,'题面','question-stem',{value:content.stem||'',required:true});
    const typ=field(f,'题型',{id:'question-type',options:types,value:content.question_type||'number'});
    const options=renderedQuestionField(f,'选项','question-options',{value:(content.options||[]).map(o=>o.id+'|'+o.text).join('\n'),format:x=>x.split('\n').map(line=>line.replace(/^([^|]+)\|/,'$1. ')).join('\n')});
    options.input.placeholder='每行一项：A|内容；判断题用 true|正确 和 false|错误';
    const answer=renderedQuestionField(f,'参考答案','question-answer',{value:Array.isArray(content.answer)?content.answer.join(','):content.answer||'',required:true,
      format:x=>typ.value==='judgment'?({true:'正确',false:'错误'}[x.trim()]||x):typ.value==='multiple_choice'?x.replace(/,/g,'、'):x});
    const explanation=renderedQuestionField(f,'解析与思路','question-explanation',{value:content.explanation||''});
    function syncType(){
      const show=['choice','multiple_choice','judgment'].includes(typ.value);
      options.section.hidden=!show;options.input.disabled=!show;
      answer.input.placeholder=typ.value==='multiple_choice'?'用逗号分隔选项编号':typ.value==='judgment'?'输入 true（正确）或 false（错误）':'';
      answer.input.dispatchEvent(new Event('input'));
    }
    typ.addEventListener('change',syncType);syncType();
    const max=field(f,'满分',{id:'question-max',type:'number',value:content.rubric?.max_score??''});max.min='0.01';
    const scoring=el('details','question-edit-text');scoring.append(el('summary','','修改评分点（可选）'));f.append(scoring);
    const scoreRows=el('div');scoring.append(scoreRows);
    function addCriterion(c={}){
      const row=el('div','wf-grid');scoreRows.append(row);
      const id=c.criterion_id||crypto.randomUUID(),points=field(row,'分值',{type:'number',value:c.points??'',id:'question-criterion-points-'+criteria.length}),
        description=field(row,'评分依据',{type:'textarea',value:c.description||'',id:'question-criterion-text-'+criteria.length});
      criteria.push({id,points,description});
    }
    for(const c of content.rubric?.criteria||[])addCriterion(c);
    button(scoring,'增加评分点',()=>addCriterion());
    const note=field(f,'备注（仅自己可见，可留空）',{id:'question-note',type:'textarea',value:q?.teacher_note||''});note.maxLength=2000;
    const classification=q?.classification;
    const status=classification==='curated_source_review'?'这道题来自已审订的本地题库。':classification==='local_ai'?'这道题的知识点来自本机 AI。':
      classification==='source_metadata'?'这道题沿用了原有题源分类。':'';
    f.append(el('p','muted',status+(status?' ':'')+(meta.question_classification==='local_ai_configured'?'保存时由本机 AI 分类。':'本机 AI 分类未启用。新题或改过题面的题会先保存为草稿。')));
    if(!quick)f.append(el('p','wf-banner','旧联调进程仅支持查看新版题面。启动新版联调服务后可保存修订。'));
    end().disabled=!quick;
  }
  async function papers(){
    const [g,v]=await begin(null,papers),[data,bank]=await Promise.all([api('/papers'),api('/questions')]);if(!valid(g,v))return;
    heading('组卷与发布',directPublication()?'选题生成草稿，确认上传后才发给学生。':'完整学生卷、教师答案与评分细则共用同一版本；先复核，再明确确认发布。');
    if(bank.items.some(q=>q.status==='confirmed')){const tools=el('div','wf-toolbar');body.append(tools);button(tools,'从审定题组卷',newPaper);}
    else missingPaperQuestions();
    if(!data.items.length)body.append(el('p','empty','尚未组卷。请先在题库审阅中完成题目审定。'));
    for(const p of data.items)paperRow(p,g,v);
  }
  function paperRow(p,g,v){
    const id=p.id,scan=p.paper.work_origin==='paper_scan_only',row=el('div','wf-task-row'),name=el('strong'),status=el('span','pill');
    const labels={ready:'可发布',reviewed:'待最终确认',stale:'依据已变化',draft:directPublication()&&!scan?'草稿':'待复核'};
    function paint(){name.textContent=p.paper.student_paper.title;status.textContent=labels[p.status];}
    paint();row.dataset.paperId=id;row.append(name,status);body.append(row);
    button(row,'查看整卷',()=>paperDetail(id));
    if(scan||meta?.paper_rename!=='versioned_title_v1')return;
    let editor=null;
    const edit=button(row,'重命名',()=>{
      if(editor){titleFocus();return;}
      let title,cancel;
      const [f,end]=form(body,async()=>{
        const value=title.value.trim();
        if(!value||value.length>200){title.focus();error('请填写 1 至 200 字的试卷名称。');}
        title.disabled=cancel.disabled=true;
        try{
          const saved=await scopedCommand(g,v,'/papers/'+id+'/rename',{expected_ref:p.artifact_ref,title:value});
          if(!valid(g,v))return;
          p=saved;paint();close();ctx.notice('试卷名称已保存。');
        }catch(e){
          if(e.code==='revision_changed'&&!e.stale)error('试卷已在其他页面更新，请刷新卷库后重试。');
          throw e;
        }finally{title.disabled=cancel.disabled=false;}
      },'保存名称');
      editor=f;f.id='paper-rename-'+id;row.after(f);edit.setAttribute('aria-expanded','true');
      title=field(f,'试卷名称',{id:'paper-rename-title-'+id,value:p.paper.student_paper.title,required:true});title.maxLength=200;
      end().dataset.paperRenameSave=id;
      cancel=button(f,'取消',close,{data:{paperRenameCancel:id}});
      titleFocus();title.select();
    },{data:{paperRename:id}});
    edit.setAttribute('aria-controls','paper-rename-'+id);edit.setAttribute('aria-expanded','false');
    function titleFocus(){editor?.querySelector('input')?.focus();}
    function close(){editor?.remove();editor=null;edit.setAttribute('aria-expanded','false');edit.focus();}
  }
  async function activeClasses(){const rows=await ctx.api('/classes');return rows.items.filter(c=>c.status==='active');}
  function missingPaperQuestions(filtered=false){
    const box=el('section','wf-banner');box.id='paper-questions-required';
    box.append(el('strong','',filtered?'没有符合这个知识点的审定题':'当前账号还没有可用于组卷的审定题'),
      el('div','',filtered?'可以导入相关题，或返回卷库从全部可用题中选题。':'从本地题库导入草稿；信息完整的题目可直接用于组卷。'));
    const actions=el('div','wf-panel-actions');button(actions,'查看待审来源',sources,{cls:'primary'});button(actions,'录入新题',()=>editQuestion(null));button(actions,'进入题库审阅',questions);box.append(actions);body.append(box);
  }
  function paperTotal(rows){return Number(rows.reduce((sum,q)=>sum+q.content.rubric.max_score,0).toPrecision(15));}
  async function newPaper(initial={}){
    const [g,v]=await begin(null,papers),[bank,classes]=await Promise.all([api('/questions'),activeClasses()]);if(!valid(g,v))return;heading('创建整卷草稿','从教师题库选题，自动汇总题量、总分和知识点。创建草稿不会发卷。');let title,goal,cls,time;
    const skill=meta.catalog.skills.find(s=>s.id===initial.skillId);
    const eligible=bank.items.filter(q=>q.status==='confirmed'&&(!skill||q.content.skills.includes(skill.id)));
    if(!eligible.length){missingPaperQuestions(!!skill);return;}
    if(!classes.length){body.append(el('p','wf-banner','组卷需要先有一个可用班级。创建草稿不需要先有学生。'));button(body,'打开班级设置',settings,{cls:'primary'});return;}
    const chosen=eligible.filter(q=>(initial.chosen||[]).includes(q.id)),skills=[...new Set(chosen.flatMap(q=>q.content.skills))],total=paperTotal(chosen);
    const [f,end]=form(body,async()=>{if(!chosen.length)error('请先从题库选题。');
      const direct=directPublication(),duration=nullable(time);
      const p=await scopedCommand(g,v,'/papers',{class_id:cls.value,question_refs:chosen.map(q=>q.artifact_ref),title:title.value,teaching_goal:goal.value,
        ...(direct?{answer_duration_minutes:duration}:{}),
        requirements:{paper_type:'unit',requested_items:chosen.length,total_points:total,max_minutes:direct?null:duration,question_types:[...new Set(chosen.map(q=>q.content.question_type))],target_skills:skills,allow_family_repeat:false,avoid_recent:false}});
      if(valid(g,v))await paperDetail(p.id);
    },'创建完整卷草稿','create-paper');
    cls=field(f,'班级（此步尚不发卷）',{id:'paper-class',options:Object.fromEntries(classes.map(c=>[c.id,c.name])),value:initial.classId||classes[0]?.id||''});
    title=field(f,'试卷名称',{id:'paper-title',required:true,value:initial.title??(skill?skill.title+'巩固练习':'')});
    goal=field(f,'教学目标',{id:'paper-goal',type:'textarea',required:true,value:initial.goal??(skill?'根据真实学习证据，巩固'+skill.title+'。':'')});
    const pick=el('section','paper-bank-selection');f.append(pick);
    const choose=button(pick,chosen.length?'返回题库修改选题':'从题库选题',()=>{
      const draft={...initial,classId:cls.value,title:title.value,goal:goal.value,time:time.value,chosen:chosen.map(q=>q.id)};
      return questions({skillId:skill?.id,chosen:draft.chosen,cancel:()=>newPaper(draft),apply:chosen=>newPaper({...draft,chosen})});
    },{id:'paper-choose-bank'});
    if(chosen.length){
      const preview=el('details');preview.id='paper-selected-questions';preview.append(el('summary','','预览已选 '+chosen.length+' 道题'));pick.append(preview);
      for(const [i,q] of chosen.entries()){const row=el('article','wf-question');row.append(el('strong','','第 '+(i+1)+' 题 · '+q.content.rubric.max_score+'分'));questionPreview(row,q);preview.append(row);}math(preview);
    }
    const grid=el('div','wf-grid');f.append(grid);
    field(grid,'题量',{id:'paper-count',type:'number',value:chosen.length}).readOnly=true;
    field(grid,'总分',{id:'paper-points',type:'number',value:total}).readOnly=true;
    time=field(grid,directPublication()?'学生作答限时（分钟，留空不限）':'预计用时上限（旧版，不限制留空）',{id:'paper-time',type:'number',value:initial.time??''});
    if(directPublication()){time.min='1';time.max='1440';time.step='1';}
    const coverage=el('p','muted',skills.length?'覆盖知识点：':'选题后显示覆盖知识点。');coverage.id='paper-skill-summary';f.append(coverage);chips(coverage,skills);
    end().disabled=!chosen.length;if(initial.chosen){window.scrollTo(0,0);choose.focus({preventScroll:true});}
  }
  async function paperDetail(id){
    const [g,v]=await begin(null,papers),p=await api('/papers/'+id);if(!valid(g,v))return;
    const sourceScan=p.paper.work_origin==='paper_scan_only'?p.paper.source_scan_ref?.id:null;
    const oneClick=directPublication()&&!sourceScan;
    const cloudPaper=p.paper.origin==='agentarts_cloud'&&p.agent_a5_called===true;
    heading(p.paper.student_paper.title,cloudPaper?'AgentArts 已复核的本地草稿；仍需教师确认发布。':oneClick?'确认上传前，学生不会收到这份试卷。':'版本 v'+p.artifact_ref.version+' · '+p.artifact_ref.digest.slice(0,12)+' · 人工流程（未调用A5）');
    const toolbar=el('div','wf-toolbar');body.append(toolbar);button(toolbar,'下载学生卷',()=>download('/papers/'+id+'/export',{variant:'student'}));
    if(!oneClick)button(toolbar,'下载教师答案／细则',()=>download('/papers/'+id+'/export',{variant:'teacher'}));
    button(toolbar,'返回卷库',papers);
    const labels={class_archived:'班级已归档',input_revision_changed:'题库题目已有新版本，请用新版重新组卷',photo_review_changed:'纸卷复核依据已更新，请返回纸卷核对',confirmed_error_basis_changed:'错题依据已变化，请重新选题',verified_cloud_review_not_available:'AgentArts 回执或授权已失效，请返回错题巩固核对'};
    const blockers=p.release_blockers.filter(x=>!['quality_review_missing_or_stale','teacher_approval_missing_or_stale'].includes(x));
    if(blockers.length){
      text(body,'暂不可发布：'+blockers.map(x=>labels[x]||'未通过发布检查（'+x+'）').join('；'),'wf-banner');
      if(!cloudPaper&&blockers.includes('input_revision_changed')&&p.paper.paper_type==='unit'&&!p.paper.learner_id&&p.paper.work_origin!=='paper_scan_only'){
        button(toolbar,'用新版题目重新组卷',()=>newPaper({
          classId:p.class_id,title:p.paper.student_paper.title,goal:p.paper.selection_rationale?.[0]?.reason||'',
          time:(directPublication()?p.paper.answer_duration_minutes:p.paper.requirements?.max_minutes)??'',chosen:Object.values(p.paper.question_snapshots||{}).map(ref=>ref.id)
        }),{id:'paper-rebuild',cls:'primary'});
      }
    }else if(!oneClick){
      if(p.status==='ready')text(body,'整卷已确认。选择接收学生并点击发布，才会发给学生。','wf-banner');
      else button(toolbar,'前往整卷复核与确认',()=>document.getElementById('paper-review')?.scrollIntoView());
    }
    paperSheet(body,p.paper.student_paper);
    if(!oneClick){
      const key=el('details','wf-feedback');key.append(el('summary','','教师参考答案与评分细则'));for(const item of p.paper.teacher_key.items){const n=el('article','wf-question');text(n,'参考答案：'+(Array.isArray(item.answer)?item.answer.join('、'):item.answer));for(const c of item.criteria)text(n,c.description+' · '+c.points+'分');key.append(n);}body.append(key);math(key);
      if(p.status!=='ready'&&!blockers.length)paperReview(p,g,v);
    }
    if(sourceScan&&window.ICTScan&&meta.photo_intake==='manual_only')button(toolbar,'返回纸卷发布／核对',()=>scans(null,sourceScan),{id:'paper-scan-return'});
    if(!sourceScan&&!blockers.length&&(oneClick||p.status==='ready')){
      const members=await ctx.api('/classes/'+p.class_id+'/members');if(!valid(g,v))return;let deadline;const recipients=[];
      const [f,end]=form(body,async()=>{const ids=selected(recipients);if(!ids.length){hint.textContent='请先选择接收学生。';return;}await scopedCommand(g,v,'/tasks',{paper_ref:p.artifact_ref,recipient_ids:ids,deadline:deadline.value?new Date(deadline.value).getTime()/1000:null,...(oneClick?{confirmed:true}:{})});if(!valid(g,v))return;await tasks();ctx.notice('试卷已发给 '+ids.length+' 位学生。');},oneClick?'确认上传':'向所选学生发布任务','publish-task');
      f.id='paper-publication';f.append(el('h3','','发布给学生'));const hint=el('p','muted');hint.setAttribute('role','status');f.append(hint);
      const roster=members.items.filter(s=>!p.paper.learner_id||s.student_id===p.paper.learner_id);
      if(!roster.length){hint.textContent='本班暂无可接收的学生，请先在班级设置中添加成员。';return;}
      let submitButton;
      const refresh=()=>{const n=selected(recipients).length;hint.textContent='接收学生：'+n+' / '+roster.length+' 位。'+(oneClick?'作答限时：'+(p.paper.answer_duration_minutes?p.paper.answer_duration_minutes+' 分钟。':'不限。'):'点击发布才会发卷。');if(oneClick&&submitButton)submitButton.disabled=!n;};
      const names=oneClick?el('details'):f;
      if(oneClick){names.append(el('summary','','查看或调整接收学生'));f.append(names);}
      else if(!p.paper.learner_id)button(f,'选择全班',()=>{for(const [,n] of recipients)n.checked=true;refresh();});
      for(const s of roster){const control=check(names,s.display_name,{checked:oneClick});recipients.push([s.student_id,control]);control.addEventListener('change',refresh);}
      const settingsBox=oneClick?el('details'):f;
      if(oneClick){settingsBox.append(el('summary','','其他发布设置'));f.append(settingsBox);}
      deadline=field(settingsBox,'截止时间（本地时区，不设留空）',{type:'datetime-local'});
      submitButton=end();refresh();
    }
  }
  function paperReview(p,g,v){
    const id=p.id,review=el('section','wf-feedback');review.id='paper-review';review.append(el('h3','','整卷复核'));
    const guide=el('p','muted');guide.id='paper-review-guidance';guide.setAttribute('role','status');review.append(guide);
    const area=el('div');review.append(area);body.append(review);
    const cache='ict-paper-review:'+actor().id+':'+p.artifact_ref.digest;
    let saved=null;try{saved=JSON.parse(sessionStorage.getItem(cache)||'null');}catch(_){}
    function allowApproval(ref){
      area.replaceChildren();guide.textContent='人工复核已保存。下一步确认整卷；确认不会发给学生。';
      const yes=check(area,'我确认当前整卷、答案和评分细则可用于本次任务。');
      button(area,'最终确认这份卷',async()=>{
        if(!yes.checked){guide.textContent='请先勾选确认。';yes.focus();return;}
        try{await scopedCommand(g,v,'/papers/'+id+'/approve',{expected_ref:p.artifact_ref,review_ref:ref,confirmed:true});}
        catch(e){if(e.code==='review_missing_or_stale'){try{sessionStorage.removeItem(cache);}catch(_){}await paperDetail(id);return;}throw e;}
        if(!valid(g,v))return;
        try{sessionStorage.removeItem(cache);}catch(_){}
        await paperDetail(id);document.getElementById('paper-publication')?.scrollIntoView();
      },{id:'paper-approve',cls:'primary'});
    }
    if(p.status==='reviewed'&&(p.review_ref||saved)){allowApproval(p.review_ref||saved);return;}
    guide.textContent='请核对下列各项，填写至少 5 个字的复核依据，再保存。';
    const items=checks(area,meta.paper_quality_checks),reason=field(area,'复核依据（至少 5 个字）',{id:'paper-review-reason',type:'textarea',required:true});reason.minLength=5;reason.maxLength=2000;
    button(area,'保存人工复核',async()=>{
      const missing=items.filter(([,n])=>!n.checked),short=reason.value.trim().length<5;
      if(missing.length||short){
        guide.textContent=[missing.length?'尚未确认：'+missing.map(([k])=>checkNames[k]||k).join('、'):'',short?'复核依据至少填写 5 个字。':''].filter(Boolean).join('。');
        (missing[0]?.[1]||reason).focus({preventScroll:true});return;
      }
      try{
        const r=await scopedCommand(g,v,'/papers/'+id+'/review',{expected_ref:p.artifact_ref,checks:selected(items),verdict:'pass',review_reason:reason.value.trim()});
        if(!valid(g,v))return;
        try{sessionStorage.setItem(cache,JSON.stringify(r.review_ref));}catch(_){}
        allowApproval(r.review_ref);document.getElementById('paper-approve')?.focus();
      }catch(e){if(!e.stale){guide.textContent=e.code==='explicit_quality_review_required'?'请勾选全部复核项，并填写至少 5 个字的依据。':e.message;return;}throw e;}
    },{id:'paper-save-review',cls:'primary'});
  }
  async function remedial(){
    const [g,v]=await begin(null,remedial);if(!valid(g,v))return;
    heading('将错题知识点转化为试卷','查看本班哪些知识点错得最集中，再从已审定题库生成一份试卷');
    const classes=await activeClasses();if(!valid(g,v))return;
    const page=el('section','class-remedial');body.append(page);
    if(!classes.length){page.append(el('p','empty','暂时没有可用班级。创建或恢复班级后即可查看错题统计。'));return;}
    const toolbar=el('div','class-remedial-toolbar'),actions=el('div','class-remedial-actions');page.append(toolbar);
    const cls=field(toolbar,'班级',{id:'class-remedial-class',options:Object.fromEntries(classes.map(c=>[c.id,c.name]))});toolbar.append(actions);
    const note=el('p','muted class-remedial-template-note'),status=el('div','class-remedial-status'),chart=el('div','class-remedial-chart');
    status.setAttribute('role','status');status.setAttribute('aria-live','polite');page.append(note,status,chart);
    const cloud=meta?.agentarts_remedial;
    const sourceName={agentarts_live:'AgentArts 云端',fixture:'本地测试替身',replay:'记录回放（不可采纳）',unconfigured:'AgentArts 未配置 · 本地规则'};
    const cloudSource=cloud?.configured===true&&Object.hasOwn(sourceName,cloud?.source)&&cloud.source!=='unconfigured'?cloud.source:null;
    const cloudRoot='/teacher/agentarts/remedial-runs';
    const detail=el('details','wf-feedback'),proof=el('p','muted'),runControls=el('div','wf-toolbar');
    detail.id='class-remedial-run-detail';detail.append(el('summary','','运行来源与依据'),proof,runControls);page.append(detail);
    const route=cid=>'/class-remedial/'+encodeURIComponent(cid);
    const labels={...types,choice:'单项选择题',number:'数值填空题',multiple_choice:'多项选择题',judgment:'判断题'};
    let seq=0,data=null,dialog=null,run=null,runReady=false,busyCloud=false;
    const still=(epoch,cid)=>valid(g,v)&&seq===epoch&&cls.value===cid;
    const canGenerate=()=>!!data?.items.some(row=>row.affected_students>0);
    const waiting=()=>['queued','running'].includes(run?.status);
    const canAdopt=()=>run?.status==='response_ready'&&run.outcome==='completed'&&run.execution_source==='agentarts_live'&&cloudSource==='agentarts_live';
    const runPath=()=>cloudRoot+'/'+encodeURIComponent(run.run_id);
    function updateActions(){
      edit.disabled=!data;
      if(!cloudSource){generate.disabled=!canGenerate();proof.textContent=sourceName.unconfigured+'；从已审定题库选题，不调用云端。';return;}
      generate.disabled=busyCloud||!data||(!run&&runReady&&!canGenerate());
      generate.textContent=canAdopt()?'打开待确认草稿':run?.status==='needs_reconciliation'?'核对运行结果':
        run||!runReady?'查看运行状态':cloudSource==='agentarts_live'?'发起 AgentArts 生卷':'运行隔离测试';
      proof.textContent=sourceName[cloudSource]+'；'+(run?('本次记录来源：'+(sourceName[run.execution_source]||'未核实')+'。'):'没有已读取的运行记录。')+
        (waiting()?'读取状态不会重复派发。':'');
      runControls.replaceChildren();
      if(run&&waiting())button(runControls,'取消本次运行',async()=>{
        const epoch=seq,cid=cls.value,path=runPath();
        try{const next=await ctx.command(path+'/cancel',{});if(still(epoch,cid)){run=next;showRun();updateActions();}}
        catch(e){if(still(epoch,cid)&&!e.stale)message('未确认取消，请先查看运行状态。未切换成本地生卷。',true);}
      },{cls:'quiet'});
      if(run&&runReady&&!waiting()&&run.status!=='needs_reconciliation'&&canGenerate())button(runControls,'准备下一次运行',async()=>{
        // Never submit a second request via status refresh or acknowledgement.
        run=null;message('已准备下一次运行；只有再次点击主按钮才会提交。');updateActions();
      },{cls:'quiet'});
    }
    function message(copy,alert=false){status.replaceChildren();if(copy)status.append(el('p',alert?'wf-banner':'muted',copy));}
    function showRun(){
      if(!run){message('');return;}
      const states={queued:'已排队，尚未确认云端接收。',running:'运行中，尚未确认终态。',
        needs_reconciliation:'发送结果待核对；不会补发同一请求。',unresolved_final:'未取得可用结果，不会自动补跑。',
        stale_input:'授权或错题依据已变化；此结果不可采纳。',cancelled:'本次运行已取消。'};
      if(run.status==='response_ready'){
        if(run.execution_source!=='agentarts_live'){message('测试记录不可采纳，未生成或发布本地草稿。');return;}
        if(canAdopt()){message('云端返回已校验；打开草稿后仍需教师确认发布。');return;}
        message(({needs_input:'需要补齐错题证据或候选；没有生成草稿。',needs_human:'需要人工核对；没有生成草稿。',
          blocked:'触发限制，未生成草稿。',failed:'运行失败，未生成草稿。',cancelled:'本次运行已取消。'})[run.outcome]||'当前配置或回执未确认，不可采纳。',true);return;
      }
      message(states[run.status]||'运行状态未知；未切换成本地生卷。');
    }
    async function restoreRun(epoch,cid){
      try{
        const result=await ctx.api(cloudRoot+'/latest/'+encodeURIComponent(cid));if(!still(epoch,cid))return;
        run=result.run;runReady=true;showRun();
      }catch(e){if(still(epoch,cid)&&!e.stale){runReady=false;message('未能核对运行状态；未切换成本地生卷。',true);}}
    }
    async function cloudAction(){
      if(busyCloud)return;const epoch=seq,cid=cls.value;
      busyCloud=true;
      try{
        if(!runReady){await restoreRun(epoch,cid);return;}
        if(canAdopt()){
          const p=await ctx.command(runPath()+'/adopt',{expected_run_ref:run.run_ref});
          if(still(epoch,cid))await paperDetail(p.paper_id);
          return;
        }
        if(run){
          const next=run.status==='needs_reconciliation'?await ctx.command(runPath()+'/reconcile',{expected_run_ref:run.run_ref}):await ctx.api(runPath());
          if(still(epoch,cid)){run=next;showRun();}
          return;
        }
        if(!canGenerate())return;
        const next=await ctx.command(cloudRoot,{class_id:cid,expected_evidence:data.evidence_version,expected_template_ref:data.template.artifact_ref});
        if(!still(epoch,cid))return;
        if(next.status==='needs_input'){shortfall(next.shortages||[]);return;}
        run=next;showRun();
      }catch(e){
        if(still(epoch,cid)&&!e.stale){runReady=false;message('操作结果尚未确认，请先查看运行状态；未切换成本地生卷。',true);}
      }finally{
        busyCloud=false;if(valid(g,v))setTimeout(()=>{if(valid(g,v))updateActions();},0);
      }
    }
    function shortfall(rows){
      const box=el('div','wf-banner');box.append(el('strong','','没有生成草稿'));
      const list=el('ul');box.append(list);
      for(const row of rows){
        let label='试卷生成条件已变化，请重新进入本页核对后再试。';
        if(row.code==='question_type_shortage')label=`${labels[row.question_type]||row.question_type}：需要 ${row.required} 题，当前 ${row.available} 道符合条件（不重复题族）。`;
        if(row.code==='question_family_conflict')label=`同一题族不重复时，需要 ${row.required} 题，当前最多可排 ${row.available} 题。`;
        if(row.code==='no_confirmed_errors')label='当前没有可作为选题依据的已核实错题。';
        if(row.code==='candidate_scan_limit')label='本班范围内的审定题太多，未能核对全部候选。请手动在组卷页选题。';
        if(row.code==='evidence_lineage_limit')label='已核实记录的关联链超出核对上限。请缩短模板，或在组卷页手动选题。';
        if(row.code==='synthetic_cloud_permit_required')label='当前班级没有已批准的云端测试资料。';
        if(row.code==='approved_released_answer_required'||row.code==='approved_released_answer_coverage_incomplete')label='缺少已审核、已允许外发的实际作答证据；没有发起模型调用。';
        list.append(el('li','',label));
      }
      box.append(el('p','', '可调整试卷模板，或在题库审阅中补充对应知识点的题目。'));status.replaceChildren(box);
    }
    function render(){
      note.textContent='当前模板：'+data.template.sections.map(s=>`第 ${s.start===s.end?s.start:s.start+'–'+s.end} 题 ${labels[s.question_type]}`).join(' ／ ');
      const title=el('h3','','知识点错题分布');title.id='class-remedial-chart-title';
      const caption=el('p','muted','按有错题的学生人数从多到少排列；同一学生在同一知识点只计一次。条长表示错题人数占该知识点已有评分作答人数的比例，不代表班级掌握率。');
      chart.setAttribute('aria-labelledby',title.id);chart.replaceChildren(title,caption);
      if(!data.items.length){chart.append(el('p','empty','本班暂无已发布评分的作答记录。待确认、未发布或未作答的记录不计入统计。'));return;}
      if(!canGenerate())chart.append(el('p','class-remedial-no-errors','在当前已评分记录中，没有发现错答或部分得分的作答。'));
      const list=el('ol','class-remedial-bars');chart.append(list);
      for(const row of data.items){
        const item=el('li','class-remedial-bar');item.dataset.skillId=row.skill_id;
        const gauge=el('meter');gauge.min=0;gauge.max=row.graded_students;gauge.value=row.affected_students;gauge.setAttribute('aria-hidden','true');
        const rate=new Intl.NumberFormat('zh-CN',{style:'percent',maximumFractionDigits:1}).format(row.affected_students/row.graded_students);
        const count=el('span','class-remedial-count');count.append(el('strong','',rate),el('span','',`${row.affected_students} / ${row.graded_students} 人`));
        item.append(el('strong','class-remedial-skill',row.title),gauge,count);list.append(item);
      }
    }
    async function load(copy=''){
      const epoch=++seq,cid=cls.value;if(dialog?.open)dialog.close();data=null;run=null;runReady=false;note.textContent='';chart.replaceChildren();updateActions();message('正在读取本班错题记录…');
      try{
        const next=await api(route(cid));if(!still(epoch,cid))return;
        data=next;render();if(cloudSource)await restoreRun(epoch,cid);else message(copy,!!copy);
        if(still(epoch,cid))updateActions();
      }catch(e){if(still(epoch,cid)&&!e.stale)message('未能读取本班错题。请重新打开错题巩固，或切换班级后重试。',true);}
    }
    const generate=button(actions,'一键生卷',async()=>{
      if(cloudSource){await cloudAction();return;}
      if(!canGenerate())return;const cid=cls.value,epoch=seq,old=data;message('正在查找符合模板的审定题…');
      try{
        const r=await scopedCommand(g,v,route(cid)+'/generate',{expected_ref:old.template.artifact_ref,expected_evidence:old.evidence_version});
        if(!still(epoch,cid))return;
        if(r.status==='draft_created'&&r.paper){await paperDetail(r.paper.id);return;}
        if(r.status==='needs_replan'){
          await load('上次生成的草稿依据已变化。已重新读取本班错题，请核对后重新生卷。');return;
        }
        shortfall(r.shortages.length?r.shortages:[{code:'class_remedial_evidence_changed'}]);
      }catch(e){
        if(!still(epoch,cid)||e.stale)return;
        if(e.code==='class_remedial_evidence_changed'||e.code==='class_remedial_template_changed'){
          await load('班级记录或试卷模板刚刚更新。已重新读取，没有生成试卷；请核对后重试。');return;
        }
        message('未确认试卷生成成功。请重试，或到组卷与发布查看是否已有草稿。',true);
      }finally{if(valid(g,v))setTimeout(()=>{if(valid(g,v))updateActions();},0);}
    },{id:'class-remedial-generate',cls:'primary'});
    const edit=button(actions,'试卷模板',async()=>{
      if(!data)return;const cid=cls.value,epoch=seq,original=data.template;
      dialog?.remove();const modal=el('dialog','class-remedial-dialog');dialog=modal;page.append(modal);modal.setAttribute('aria-labelledby','class-remedial-template-title');
      const title=el('h3','','试卷模板'),copy=el('p','muted','从第 1 题开始，各段题号必须连续且互不重叠。模板只用于本班新生成的试卷。');title.id='class-remedial-template-title';modal.append(title,copy);
      const inputs=[],rows=el('div','class-remedial-template-rows'),feedback=el('p','class-remedial-form-error');feedback.setAttribute('role','alert');
      const [f,end]=form(modal,async()=>{
        if(!still(epoch,cid)||!modal.open)return;
        const specs=inputs.map(({first,last,type})=>({start:Number(first.value),end:Number(last.value),question_type:type.value}));
        let start=1;
        for(const spec of specs){if(!Number.isInteger(spec.start)||!Number.isInteger(spec.end)||spec.start!==start||spec.end<start||spec.end>256){feedback.textContent='请填连续的整数题号：从 1 开始，每段起始题号等于上一段末题号加 1，最后一题不超过 256。';return;}start=spec.end+1;}
        try{
          const saved=await scopedCommand(g,v,route(cid)+'/template',{sections:specs,expected_ref:original.artifact_ref});
          if(!still(epoch,cid))return;
          data={...data,template:saved};if(modal.open)modal.close();render();message('已保存本班试卷模板。');
        }catch(e){
          if(!still(epoch,cid)||e.stale||!modal.open)return;
          if(e.code==='class_remedial_template_changed'){await load('模板已在其他位置更新。请重新打开试卷模板后编辑。');return;}
          feedback.textContent=e.code==='invalid_class_remedial_template'?'请检查各段题号和题型。':'模板尚未确认保存，请重试。';
        }
      },'保存模板','class-remedial-save-template');
      f.append(rows,feedback);
      rows.addEventListener('input',()=>{feedback.textContent='';});
      function append(spec){
        const wrap=el('div','class-remedial-template-row');rows.append(wrap);
        const first=field(wrap,'起始题号',{type:'number',value:spec.start,required:true}),last=field(wrap,'结束题号',{type:'number',value:spec.end,required:true}),type=field(wrap,'题型',{value:spec.question_type,options:labels});
        for(const n of [first,last]){n.step='1';n.min='1';n.max='256';}
        const row={wrap,first,last,type};inputs.push(row);
        row.remove=button(wrap,'删除',async()=>{if(inputs.length<=1)return;inputs.splice(inputs.indexOf(row),1);wrap.remove();updateRows();},{cls:'quiet'});
        updateRows();return first;
      }
      function updateRows(){for(const row of inputs)row.remove.disabled=inputs.length===1;}
      for(const spec of original.sections)append(spec);
      const controls=el('div','class-remedial-dialog-actions');f.append(controls);
      button(controls,'添加一段',async()=>{
        const next=Number(inputs.at(-1).last.value)+1;
        if(!Number.isInteger(next)||next<2||next>256||inputs.length>=256){feedback.textContent='请先确认末段结束题号；模板最多 256 题。';return;}
        append({start:next,end:next,question_type:'number'}).focus();
      },{cls:'secondary'});
      button(controls,'取消',async()=>modal.close(),{cls:'quiet'});
      controls.append(end());modal.addEventListener('close',()=>{if(still(epoch,cid)&&dialog===modal)edit.focus();});modal.showModal();
    },{id:'class-remedial-template'});
    cls.addEventListener('change',()=>void load());await load();
  }
  async function personalRemedial(){
    const [g,v]=await begin(null,remedial),classes=await activeClasses();if(!valid(g,v))return;heading('从确认错题拟卷','使用已发布、未被纠正撤回的错题依据，检索本教师已审定题库；不是AI生成。曝光仅覆盖本班当前绑定的任务。');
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
  const studentModules={assignments:[null,tasks],lesson:['classroom-nav',classrooms],scans:[null,scans],
    points:['points-nav',points],knowledge:['knowledge-nav',knowledge]};
  function hasStudentModule(name){
    const feature=Object.hasOwn(studentModules,name)?studentModules[name]:null;
    return !!(actor()?.role==='student'&&body?.isConnected&&feature&&(!feature[0]||root.querySelector('#'+feature[0]))
      &&(name!=='scans'||window.ICTScan&&meta.photo_intake==='manual_only'));
  }
  async function studentModule(name,selection){
    if(!hasStudentModule(name))return false;
    if(name==='knowledge')await knowledge(selection);else await studentModules[name][1]();
    return true;
  }
  async function suspendStudentModule(){
    if(actor()?.role==='student'&&body?.isConnected&&await begin([generation,view]))body.replaceChildren();
  }
  return {mount,reset,beforeLogout:persistDirty,previewExit,hasStudentModule,studentModule,suspendStudentModule,
    openPersonalRemedial:()=>actor()?.role==='teacher'&&personalRemedial()};
})();
