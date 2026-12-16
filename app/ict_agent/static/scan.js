'use strict';
window.ICTScan=(()=>{
  const S='http://www.w3.org/2000/svg',clone=x=>JSON.parse(JSON.stringify(x));
  const names={draft:'草稿',submitted_for_review:'等待教师整理',reviewing:'人工整理中',needs_pages:'需要补拍',ready:'人工确认完成',linked:'已生成任务',submitted:'已提交作答',restricted:'当前受限'};
  const clarity={readable:'清晰可读',partially_readable:'部分不清楚',unreadable:'无法看清',blank:'已确认该作答区域空白',not_provided:'没有提供作答区域'};
  const kinds={answer:'学生作答',question:'题面',existing_mark:'已有批改痕迹'};
  let ctx=null,host=null,root=null,panel=null,message=null,generation=0,view=0,who=null,classId=null,classes=[],scan=null,review=null,task=null,questions=[],learnerId=null,members=[],studentSelect=null,submissionSources=[],canChangeMapping=false,classroomLate=null,lateReadError=null;
  const pendingMemory=new Map();
  const photoLateActive=new Map();
  const geometry={
    toDisplay(p,r){return r===90?{x:1-p.y,y:p.x}:r===180?{x:1-p.x,y:1-p.y}:r===270?{x:p.y,y:1-p.x}:{x:p.x,y:p.y};},
    toPreview(p,r){return geometry.toDisplay(p,(360-r)%360);},
    rectangle(a,b){return {x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),width:Math.abs(a.x-b.x),height:Math.abs(a.y-b.y)};}
  };
  const E=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=String(text);return e;};
  const svg=(tag,attrs={})=>{const e=document.createElementNS(S,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));return e;};
  function valid(g,v){const a=ctx?.actor();return !!(ctx&&g===generation&&(v===undefined||v===view)&&ctx.valid()&&a?.id===who?.id&&a?.epoch===who?.epoch);}
  function tell(text,bad=false){if(!message)return;message.textContent=text;message.classList.toggle('scan-error',bad);}
  function fail(text){throw new Error(text);}
  function button(p,text,fn,id,attrs={}){const b=E('button','secondary',text);b.type='button';if(id)b.id=id;Object.assign(b.dataset,attrs);b.addEventListener('click',()=>run(b,fn));p.append(b);return b;}
  async function run(b,fn){const g=generation,v=view;if(!valid(g,v)||b?.disabled)return;if(b)b.disabled=true;try{await fn(g,v);}catch(e){const errors={photo_sources_overlap:'多份照片重复关联同一道题，请教师先修正或撤回误确认的来源；尚未提交。',photo_sources_changed:'待提交原件或复核版本已变化，请刷新并重新核对所有来源。',photo_sources_confirmation_required:'需要核对本任务的所有已确认照片来源，请刷新后再提交。'};if(valid(g,v)&&!e.stale)tell(errors[e.code]||e.message||'操作未完成，请刷新核对。',true);}finally{if(valid(g,v)&&b?.isConnected)b.disabled=false;}}
  function input(p,label,id,value='',options=null,type='text'){const l=E('label','scan-field'),n=E(options?'select':type==='textarea'?'textarea':'input');l.append(E('span','',label));n.id=id;
    if(options)for(const [value,text] of Object.entries(options)){const o=E('option','',text);o.value=value;n.append(o);}else if(type==='textarea')n.rows=3;else n.type=type;
    n.value=value??'';if(options&&!Object.hasOwn(options,String(value??''))&&n.options.length)n.selectedIndex=0;if(type==='number')n.step='any';l.append(n);p.append(l);return n;}
  function checkbox(p,text,id){const l=E('label','scan-check'),n=E('input');n.type='checkbox';n.id=id;l.append(n,document.createTextNode(text));p.append(l);return n;}
  function unmount(){generation++;view++;host?.replaceChildren();ctx=host=root=panel=message=who=scan=review=task=null;classes=[];questions=[];classId=learnerId=studentSelect=null;members=[];pendingMemory.clear();classroomLate=null;lateReadError=null;}
  function clear(){view++;panel.replaceChildren();root.dataset.state='loading';delete root.dataset.scanId;delete root.dataset.scanState;delete root.dataset.uploading;scan=review=task=null;submissionSources=[];canChangeMapping=false;classroomLate=null;lateReadError=null;tell('');return [generation,view];}
  function loadError(g,v,e){if(!valid(g,v)||e.stale)return;root.dataset.state='error';panel.replaceChildren(E('p','scan-warning','未能读取当前记录。请返回上一级并重新核对权限。'));tell(e.message||'读取未完成。',true);if(!ctx.teacherContext)button(panel,'重新读取列表',()=>list());}
  async function mount(target,context){unmount();ctx=context;host=target;who={...ctx.actor()};root=E('section','scan-app');root.id='scan-app';root.dataset.state='loading';host.append(root);
    message=E('p','scan-message');message.id='scan-message';message.setAttribute('role','status');message.setAttribute('aria-live','polite');root.append(E('p','scan-note','照片原件 → 人工整理 → 真实作答记录。当前未连接AI，不自动识卷或判分。'),message);
    const g=generation,v=view;try{
      if(who.role==='teacher'&&ctx.teacherContext&&ctx.scanId){panel=E('div','scan-panel');root.append(panel);await show(ctx.scanId);return;}
      classes=await ctx.listClasses();if(!valid(g,v))return;
      if(ctx.taskId){task=await ctx.api('/tasks/'+ctx.taskId);if(!valid(g,v))return;classId=task.class_id;}
      classId=classId||classes[0]?.id||null;const line=E('div','scan-toolbar');const opts=classes.length?Object.fromEntries(classes.map(c=>[c.id,c.name])):{'':'历史记录（暂无活动班级）'};const select=input(line,'所属班级','scan-class',classId||'',opts);root.append(line);
      if(who.role==='teacher'){studentSelect=input(line,'学生','scan-student','',{'':'全部当前学生'});studentSelect.addEventListener('change',()=>{learnerId=studentSelect.value||null;run(null,()=>list());});}
      panel=E('div','scan-panel');root.append(panel);select.addEventListener('change',()=>{classId=select.value||null;learnerId=null;run(null,()=>list());});await list();if(valid(g)&&ctx.scanId)await show(ctx.scanId);
    }catch(e){if(valid(g)){root.dataset.state='error';tell(e.message,true);}}}
  async function list(){const [g,v]=clear();try{
    const data=who.role==='teacher'&&!classId?{items:[]}:await ctx.api(who.role==='teacher'?'/scans/classes/'+classId:'/scans');if(!valid(g,v))return;
    members=who.role==='teacher'&&classId?(await ctx.listMembers(classId)).items:[];if(!valid(g,v))return;
    if(studentSelect){studentSelect.replaceChildren();for(const [id,name] of [['','全部当前学生'],...members.map(m=>[m.student_id,m.display_name])]){const o=E('option','',name);o.value=id;studentSelect.append(o);}if(learnerId&&!members.some(m=>m.student_id===learnerId))learnerId=null;studentSelect.value=learnerId||'';}
    panel.append(E('h3','',who.role==='teacher'?'学生提交的纸卷':'我的纸上作答'));
    if(who.role==='student'&&classId&&classes.some(c=>c.id===classId)){const area=E('div','scan-new');const title=input(area,'纸卷名称','scan-new-title','我的纸上作答');button(area,ctx.taskId?'为这份作业上传照片':'新建纸卷',async(g,v)=>{const s=await ctx.command('/scans',{class_id:classId,title:title.value,task_id:ctx.taskId||null});if(valid(g,v))await show(s.id);},'scan-create');panel.append(area);}
    const rows=data.items.filter(s=>(!classId||s.class_id===classId)&&(!learnerId||s.student_id===learnerId)&&(!ctx.taskId||s.task_id===ctx.taskId));if(!rows.length)panel.append(E('p','empty','还没有纸卷。原件未分享前，只有学生本人能看见。'));
    for(const s of rows){const row=E('div','scan-list-row'),text=E('div');text.append(E('h4','',s.title),E('p','muted',(members.find(m=>m.student_id===s.student_id)?.display_name||'本人记录')+' · '+(names[s.state]||s.state)+(s.related_thinking_locked?' · 原件和历史保留，当前不提供页面内容':' · '+s.pages.length+'页')));row.append(text);button(row,s.related_thinking_locked?'核对当前纸卷权限':'打开纸卷',()=>show(s.id),null,{openScan:s.id});panel.append(row);}root.dataset.state='ready';
    }catch(e){loadError(g,v,e);}}
  async function show(id,note=''){const [g,v]=clear();try{const data=await ctx.api('/scans/'+id+'/work');if(!valid(g,v))return;
    scan=data.scan;review=data.review;submissionSources=data.submission_sources||[];canChangeMapping=data.can_change_mapping===true;
    if(who.role==='teacher'){const current=(await ctx.listMembers(scan.class_id)).items;if(!valid(g,v))return;const m=current.find(x=>x.student_id===scan.student_id);if(!m||m.version!==scan.membership_version)fail('师生关系版本已变化，请重新选择当前学生。');if(learnerId&&learnerId!==scan.student_id)fail('当前选择的学生已变化。');}
    if(scan.task_id){task=await ctx.api('/tasks/'+scan.task_id);if(!valid(g,v))return;}
    if(who.role==='student'&&task?.classroom){try{classroomLate=(await ctx.api('/classrooms/'+task.classroom.id+'/late')).items;if(!valid(g,v))return;}catch(e){if(!valid(g,v)||e.stale)throw e;lateReadError='晚到接收状态暂未读到；不代表没有接收记录，原操作仍可按原编号核实。';}}
    if(who.role==='teacher'){const data=await ctx.api('/questions');if(!valid(g,v))return;questions=data.items.filter(q=>q.status==='confirmed').map(q=>({id:q.id,ref:q.artifact_ref,title:q.content.stem}));
      if(task){questions=task.paper.student_paper.sections.flatMap(s=>s.items).map(q=>{const r=q.question_ref,ref=task.paper.question_snapshots['question:'+r.namespace+':'+r.question_id+':'+r.content_hash];return {id:ref.id,ref,title:'任务第'+q.number+'题 · '+q.stem,number:q.number};});}}
    if(classes.some(c=>c.id===scan.class_id)){classId=scan.class_id;document.getElementById('scan-class').value=classId;}
    render();root.dataset.scanId=scan.id;root.dataset.scanState=scan.state;root.dataset.learnerId=scan.student_id;root.dataset.membershipVersion=String(scan.membership_version);root.dataset.state='ready';tell(note);
    }catch(e){loadError(g,v,e);}}
  function uploadKey(s){return 'ict-scan-upload:'+(s.owner_id||s.student_id)+':'+s.id+':'+s.membership_version;}
  function readPending(s){const k=uploadKey(s);let value=pendingMemory.get(k);try{value=value||JSON.parse(sessionStorage.getItem(k)||'null');}catch(_){}return value&&value.member===s.membership_version&&/^[a-f0-9]{64}$/.test(value.sha256)&&Number.isInteger(value.size)&&value.size>0&&value.size<=8*1024*1024&&(value.id===null||/^[a-f0-9]{32}$/.test(value.id))&&['image/png','image/jpeg'].includes(value.mime)?value:null;}
  function savePending(s,value){const k=uploadKey(s);if(value)pendingMemory.set(k,value);else pendingMemory.delete(k);try{if(value)sessionStorage.setItem(k,JSON.stringify(value));else sessionStorage.removeItem(k);}catch(_){/* No bytes are persisted; UI always requires reselect. */}}
  function sameRef(x,y){return !!(x&&y&&['kind','id','version','digest'].every(k=>x[k]===y[k]));}
  function sourceKey(sources){return JSON.stringify(sources.map(x=>[x.scan_ref,x.review_ref].map(r=>[r.kind,r.id,r.version,r.digest])).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b))));}
  function artifactRef(r,kind){return !!(r&&typeof r==='object'&&!Array.isArray(r)&&Object.keys(r).sort().join(',')==='digest,id,kind,version'&&r.kind===kind&&typeof r.id==='string'&&/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(r.id)&&Number.isSafeInteger(r.version)&&r.version>0&&/^[a-f0-9]{64}$/.test(r.digest));}
  function photoLateAck(r,original,owner,taskId){const p=original.request;
    if(!r||r.kind!=='photo'||r.task_id!==taskId||r.student_id!==owner||r.session_id!==p.configuration_ref.id||r.scan_id!==p.scan_id||!artifactRef(r.late_ref,'run')||!/^late-[a-f0-9]{64}$/.test(r.late_ref.id)||!sameRef(r.configuration_ref,p.configuration_ref)||!Array.isArray(r.photo_sources)||!r.photo_sources.every(x=>artifactRef(x.scan_ref,'scan')&&artifactRef(x.review_ref,'review'))||sourceKey(r.photo_sources)!==sourceKey(p.expected_sources))return false;
    if(r.status==='pending')return r.submission_ref===null&&r.acceptance_ref===null;
    return artifactRef(r.submission_ref,'submission')&&r.submission_ref.id===taskId+'-'+owner&&
      (r.status==='accepted'&&artifactRef(r.acceptance_ref,'review')||r.status==='submitted_in_new_window'&&r.acceptance_ref===null);
  }
  function photoLateKey(owner,taskId){return 'ict-classroom-photo-late:'+owner+':'+taskId;}
  function readPhotoLate(owner,taskId){let raw;try{raw=sessionStorage.getItem(photoLateKey(owner,taskId));}catch(_){fail('原照片接收恢复记录暂不可读，未发送新操作。');}if(raw===null)return null;
    try{if(raw.length>262144)throw new Error();const p=JSON.parse(raw),r=p.request;if(p.schema!==1||p.actor_id!==owner||p.task_id!==taskId||!r||!/^[a-f0-9]{32}$/.test(r.scan_id)||r.expected_ref?.kind!=='scan'||r.expected_ref.id!==r.scan_id||r.configuration_ref?.kind!=='classroom_session'||!/^[a-f0-9]{32}$/.test(r.configuration_ref.id)||!Number.isSafeInteger(r.configuration_ref.version)||r.configuration_ref.version<1||!/^[a-f0-9]{64}$/.test(r.configuration_ref.digest)||!/^[a-f0-9-]{36}$/.test(r.client_event_id)||!Array.isArray(r.expected_sources))throw new Error();return p;}catch(_){fail('原照片接收恢复信息不完整，未重放；原记录保留待核对。');}}
  function clearPhotoLate(owner,taskId,p){try{if(readPhotoLate(owner,taskId)?.request.client_event_id===p.request.client_event_id)sessionStorage.removeItem(photoLateKey(owner,taskId));}catch(_){/* A known ACK remains known; any replay keeps the original event ID. */}}
  async function postPhotoLate(g,v,s,sourceTask,sources,restore=false){if(!valid(g,v))return;const bridge=ctx,owner=who.id,taskId=s.task_id,key=photoLateKey(owner,taskId);
    let pending=readPhotoLate(owner,taskId);if(restore&&!pending)fail('本机已无待核实原操作，请刷新服务端接收记录。');
    const candidate={scan_id:s.id,expected_ref:clone(s.scan_ref),expected_sources:sources.map(({scan_ref,review_ref})=>({scan_ref:clone(scan_ref),review_ref:clone(review_ref)})),configuration_ref:clone(sourceTask.classroom.configuration_ref)};
    const compatible=p=>p.request.scan_id===candidate.scan_id&&sameRef(p.request.expected_ref,candidate.expected_ref)&&sameRef(p.request.configuration_ref,candidate.configuration_ref)&&sourceKey(p.request.expected_sources)===sourceKey(candidate.expected_sources);
    if(pending&&!restore&&!compatible(pending))fail('本任务原照片接收操作尚未核实；请先恢复原操作，不替换为当前来源。');
    if(!pending){const actual=(await bridge.api('/classrooms/'+sourceTask.classroom.id+'/late')).items;if(!valid(g,v))return;
      const received=actual.find(r=>r.kind==='photo'&&sameRef(r.configuration_ref,candidate.configuration_ref)&&sourceKey(r.photo_sources||[])===sourceKey(candidate.expected_sources));if(received)return {record:received,sent:false};
      // A per-task key also prevents another source tab from generating a new
      // nonce for an original unknown-ACK package in this browser session.
      pending=readPhotoLate(owner,taskId);if(pending&&!compatible(pending))fail('原照片操作正在恢复，未另发一份来源。');
      if(!pending){pending={schema:1,actor_id:owner,task_id:taskId,source_title:s.title,request:{...candidate,client_event_id:crypto.randomUUID()}};
        try{sessionStorage.setItem(key,JSON.stringify(pending));if(readPhotoLate(owner,taskId)?.request.client_event_id!==pending.request.client_event_id)throw new Error();}catch(_){fail('原照片操作未可靠保存在本机，本次未发送；请恢复本机存储后重试。');}}
    }
    if(photoLateActive.has(key))return photoLateActive.get(key);const original=pending;
    const work=(async()=>{try{const result=await bridge.api('/classrooms/'+original.request.configuration_ref.id+'/late-photo',clone(original.request));
      if(!photoLateAck(result,original,owner,taskId))throw Object.assign(new Error('照片接收回执尚未核实，原编号与来源保留，请重试原操作。'),{status:0,code:'invalid_late_photo_ack'});
      clearPhotoLate(owner,taskId,original);return {record:result,sent:true};
    }catch(e){if(e.status>=400&&e.status<500&&![401,403,408,425,429].includes(e.status))clearPhotoLate(owner,taskId,original);throw e;}})();photoLateActive.set(key,work);try{return await work;}finally{if(photoLateActive.get(key)===work)photoLateActive.delete(key);}
  }
  function photoLateControls(aside,s,sourceTask,sources,yes,g,v){
    if(!sourceTask?.classroom||who.role!=='student')return;const area=E('section','scan-classroom-late');aside.append(area);area.append(E('h4','','课堂原图接收'));
    const related=(classroomLate||[]).filter(r=>r.kind==='photo'&&(r.scan_id===s.id||r.photo_sources?.some(x=>x.scan_ref.id===s.id))),samePackage=related.find(r=>sameRef(r.configuration_ref,sourceTask.classroom.configuration_ref)&&sourceKey(r.photo_sources||[])===sourceKey(sources));
    if(related.length){const item=samePackage||related[related.length-1],status=E('p','scan-note');status.id='scan-classroom-late-status';status.dataset.status=item.status;status.textContent=item.status==='pending'?'原图接收记录：等待教师明确接纳；不是有效提交或评分。':item.status==='accepted'?'原接收版本已由教师接纳；实际提交与成绩请查看真实任务。':'原接收图像已在新窗口形成实际提交。';area.append(status);}
    if(lateReadError)area.append(E('p','scan-warning',lateReadError));
    let pending;try{pending=readPhotoLate(who.id,s.task_id);}catch(e){area.append(E('p','scan-warning',e.message));return;}
    if(pending){area.append(E('p','scan-warning','本任务原照片接收操作待核实；恢复时保留原来源与原版本，不换成当前图片。'));
      button(area,'重试原照片接收操作',async(g,v)=>{const result=await postPhotoLate(g,v,s,sourceTask,sources,true);if(valid(g,v)&&result)await show(s.id,'原照片接收回执已核实；学业提交仍以教师接纳或新窗口提交为准。');},'scan-retry-late');}
    if(yes&&review&&['ready','linked'].includes(s.state)&&sources.length){area.append(E('p','scan-note','如窗口已截止、暂停或需要教师处理，可明确发送原图晚到记录。此操作不提交本机待同步文字，也不自动判错、评分或加进度。'));
      const late=button(area,'明确发送原图晚到记录',async(g,v)=>{if(!yes.checked)fail('请先核对并确认以上原图来源。');const result=await postPhotoLate(g,v,s,sourceTask,sources);if(valid(g,v)&&result)await show(s.id,result.sent?'原图接收回执已核实，等待教师处理；不是有效提交。':'这些原来源已有真实接收记录，未重复发送。');},'scan-send-late');late.disabled=classroomLate===null||!!samePackage;}
  }
  function render(){panel.replaceChildren();const s=scan,g=generation,v=view;panel.append(E('h3','',s.title));const head=E('div','scan-toolbar');head.append(E('span','pill',names[s.state]||s.state));if(!ctx.teacherContext)button(head,'返回纸卷列表',()=>list());button(head,'刷新当前记录',()=>show(s.id));if(s.task_id&&!ctx.teacherContext)button(head,'查看真实任务与反馈',()=>ctx.openTask(s.task_id));panel.append(head);
    for(const issue of s.issues)panel.append(E('p','scan-warning','教师补拍要求：'+issue.reason));
    const local=clone(s.pages),annotations=clone(s.annotations);let selected=local[0]?.id,dirty=false;const viewport={id:null,rotation:null,zoom:1,x:0,y:0,mode:s.can_edit||who.role==='teacher'?'select':'pan'};
    const layout=E('div','scan-layout'),sheet=E('section','scan-sheet'),aside=E('section','scan-tools');layout.append(sheet,aside);panel.append(layout);
    let tools,canvas,viewTools,fields,regionKind,regionNumber,regionClarity,drawGroups={question:[],answer:[],existing_mark:[]};let rows=clone(review?.items||[]).map(rawRow);
    function rawRegion(r){return {page_id:r.page_id,box:clone(r.box)};}
    function rawRow(row){return {...row,question_regions:row.question_regions.map(rawRegion),answer_regions:row.answer_regions.map(rawRegion),mark_regions:row.mark_regions.map(rawRegion)};}
    function page(){return local.find(x=>x.id===selected);}
    function box(){const b=Object.fromEntries(Object.entries(fields).map(([k,n])=>[k,Number(n.value)]));if(Object.values(b).some(x=>!Number.isFinite(x))||b.x<0||b.y<0||b.width<=0||b.height<=0||b.x+b.width>1.000000000001||b.y+b.height>1.000000000001)fail('区域须在原预览范围内；位置与宽高使用0到1的小数。');return b;}
    function region(){if(!page())fail('先上传并选择一页。');return {page_id:selected,box:box()};}
    function allRegions(){return [...annotations,...rows.flatMap(r=>[...r.question_regions.map(x=>({...x,kind:'question'})),...r.answer_regions.map(x=>({...x,kind:'answer'})),...r.mark_regions.map(x=>({...x,kind:'existing_mark'}))]),...Object.entries(drawGroups).flatMap(([kind,rs])=>rs.map(r=>({...r,kind})))];}
    function preview(){tools.replaceChildren();canvas.replaceChildren();viewTools.replaceChildren();
      for(const [i,p] of local.entries()){const b=button(tools,'第'+(i+1)+'页',()=>{selected=p.id;preview();},null,{scanPage:p.id});b.setAttribute('aria-pressed',String(p.id===selected));}
      const p=page();if(!p){canvas.append(E('p','empty','尚无完整上传的页面。'));return;}
      const rotated=p.rotation%180!==0,W=p.width,H=p.height,graphic=svg('svg',{viewBox:`0 0 ${rotated?H:W} ${rotated?W:H}`,width:rotated?H:W,height:rotated?W:H,role:'img','aria-label':'当前纸卷预览，可拖动选择区域'});graphic.id='scan-preview';
      graphic.setAttribute('tabindex','0');graphic.setAttribute('aria-describedby','scan-view-hint');const BW=rotated?H:W,BH=rotated?W:H;
      if(viewport.id!==p.id||viewport.rotation!==p.rotation)Object.assign(viewport,{id:p.id,rotation:p.rotation,zoom:1,x:0,y:0});
      function apply(){viewport.x=Math.max(0,Math.min(BW-BW/viewport.zoom,viewport.x));viewport.y=Math.max(0,Math.min(BH-BH/viewport.zoom,viewport.y));graphic.setAttribute('viewBox',`${viewport.x} ${viewport.y} ${BW/viewport.zoom} ${BH/viewport.zoom}`);Object.assign(graphic.dataset,{zoom:String(viewport.zoom),panX:String(viewport.x/BW),panY:String(viewport.y/BH),mode:viewport.mode});}
      function zoom(value){const cx=viewport.x+BW/(viewport.zoom*2),cy=viewport.y+BH/(viewport.zoom*2);viewport.zoom=Math.max(1,Math.min(4,value));viewport.x=cx-BW/(viewport.zoom*2);viewport.y=cy-BH/(viewport.zoom*2);apply();}
      function pan(x,y){viewport.x+=x*BW/viewport.zoom*.2;viewport.y+=y*BH/viewport.zoom*.2;apply();}
      button(viewTools,'放大',()=>zoom(viewport.zoom*2),'scan-zoom-in');button(viewTools,'缩小',()=>zoom(viewport.zoom/2),'scan-zoom-out');button(viewTools,'适应整页',()=>{viewport.zoom=1;viewport.x=viewport.y=0;apply();},'scan-fit');
      const mode=button(viewTools,'移动预览',()=>{viewport.mode=viewport.mode==='pan'?'select':'pan';mode.setAttribute('aria-pressed',String(viewport.mode==='pan'));apply();},'scan-pan-mode');mode.setAttribute('aria-pressed',String(viewport.mode==='pan'));
      for(const [label,x,y] of [['向左',-1,0],['向右',1,0],['向上',0,-1],['向下',0,1]])button(viewTools,label,()=>pan(x,y));
      graphic.addEventListener('keydown',e=>{const keys={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]};if(keys[e.key]){e.preventDefault();pan(...keys[e.key]);}else if(e.key==='0'){e.preventDefault();zoom(1);}});apply();
      const transform=p.rotation===90?`translate(${H} 0) rotate(90)`:p.rotation===180?`translate(${W} ${H}) rotate(180)`:p.rotation===270?`translate(0 ${W}) rotate(270)`:'translate(0 0)';const group=svg('g',{transform});graphic.append(group);
      const image=svg('image',{href:p.preview_url,width:W,height:H,preserveAspectRatio:'none'});image.addEventListener('error',()=>{if(valid(g,v))tell('预览读取失败，请刷新并核对当前权限；不要据此判错。',true);});group.append(image);
      for(const r of allRegions().filter(x=>x.page_id===p.id)){const b=r.box;const mark=svg('rect',{x:b.x*W,y:b.y*H,width:b.width*W,height:b.height*H,class:'scan-region scan-region-'+(r.kind||'answer')});const title=svg('title');title.textContent=kinds[r.kind||'answer'];mark.append(title);group.append(mark);}
      const current=svg('rect',{class:'scan-region scan-region-selection',x:0,y:0,width:0,height:0});group.append(current);
      function point(e){const rect=graphic.getBoundingClientRect();return geometry.toPreview({x:(viewport.x+Math.max(0,Math.min(1,(e.clientX-rect.left)/rect.width))*BW/viewport.zoom)/BW,y:(viewport.y+Math.max(0,Math.min(1,(e.clientY-rect.top)/rect.height))*BH/viewport.zoom)/BH},p.rotation);}
      let start=null;graphic.addEventListener('pointerdown',e=>{if(viewport.mode==='pan')start={pan:true,cx:e.clientX,cy:e.clientY,x:viewport.x,y:viewport.y};else{if(!s.can_edit&&who.role!=='teacher')return;start=point(e);}graphic.setPointerCapture(e.pointerId);});
      function move(e){if(!start)return;if(start.pan){const r=graphic.getBoundingClientRect();viewport.x=start.x-(e.clientX-start.cx)*BW/viewport.zoom/r.width;viewport.y=start.y-(e.clientY-start.cy)*BH/viewport.zoom/r.height;apply();return;}const b=geometry.rectangle(start,point(e));for(const [k,n] of Object.entries(fields))n.value=String(Math.round(b[k]*1000000)/1000000);for(const [k,factor] of [['x',W],['y',H],['width',W],['height',H]])current.setAttribute(k,String(b[k]*factor));}
      graphic.addEventListener('pointermove',move);graphic.addEventListener('pointerup',e=>{move(e);start=null;});graphic.addEventListener('pointercancel',()=>{start=null;});canvas.append(graphic);
      const original=E('a','scan-original','下载此页原件');original.href=p.original_url;original.download='';const hint=E('p','muted','拖动框选；放大后可切换移动预览。预览聚焦时用方向键移动、0恢复整页。');hint.id='scan-view-hint';canvas.append(hint);canvas.append(original,E('p','muted','原件保留；预览已归一方向。显示旋转 '+p.rotation+'°，区域始终绑定原预览。'));
    }
    if(s.can_edit){const area=E('div','scan-upload');const file=input(area,'选择多页照片（PNG/JPEG，单张8MiB以内）','scan-files');file.type='file';file.accept='image/png,image/jpeg';file.multiple=true;
      const pending=readPending(s);if(pending){const n=E('p','scan-warning','存在未完成上传，请先重选同一个未完成文件，校验摘要后续传。未完成的照片字节没有保存在浏览器离线库。');n.id='scan-resume-note';area.append(n);if(pending.id)button(area,'取消这次未完成上传',async(g,v)=>{await ctx.command('/scan-uploads/'+pending.id+'/cancel',{});if(!valid(g,v))return;savePending(s,null);await show(s.id,'上传已取消；历史原件和实际磁盘副本不会被悄悄删除。');},'scan-cancel-upload');}
      const status=E('p','muted','尚未选择新文件。刷新或离开后，未完成文件需要重选。');status.id='scan-upload-status';const progress=E('progress');progress.max=1;progress.value=0;progress.setAttribute('aria-label','服务器已接收字节');area.append(status,progress);sheet.append(area);
      file.addEventListener('change',()=>run(null,async()=>{if(dirty)fail('请先保存版面，再上传新页面。');const files=Array.from(file.files);if(!files.length)return;file.disabled=true;root.dataset.uploading='1';let current=s,complete=0;
        try{for(const f of files){if(!valid(g,v))return;if(f.size<1||f.size>8*1024*1024)fail('单张照片须为1字节到8MiB。');const bytes=new Uint8Array(await f.arrayBuffer());if(!valid(g,v))return;
            const mime=bytes[0]===137&&bytes[1]===80&&bytes[2]===78&&bytes[3]===71?'image/png':bytes[0]===255&&bytes[1]===216?'image/jpeg':null;if(!mime)fail('当前只支持PNG/JPEG，请先转换不支持的格式。');
            const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');if(!valid(g,v))return;
            let pending=readPending(s);if(pending&&(pending.sha256!==sha||pending.size!==f.size||pending.mime!==mime))fail('摘要不匹配，请重选原来未完成的文件，或明确取消该上传。');
            pending=pending||{id:null,sha256:sha,size:f.size,mime,member:s.membership_version,expected_ref:current.scan_ref};pending.start_intent_id=pending.start_intent_id||crypto.randomUUID();savePending(s,pending);
            // The reservation identity belongs to this owner/scan, not the current view.
            // Persist it before the request; a late successful ACK or logout must not
            // clear the only way to recover an already committed reservation.
            let u=pending.id?await ctx.api('/scan-uploads/'+pending.id):await ctx.api('/scans/'+s.id+'/uploads',{expected_ref:pending.expected_ref,size:f.size,sha256:sha,mime,command_id:pending.start_intent_id});
            if(u.scan_id!==s.id||u.sha256!==sha||u.size!==f.size||u.mime!==mime)fail('续传记录与当前原件不一致。');const saved=readPending(s);if(saved?.start_intent_id===pending.start_intent_id){pending.id=u.id;savePending(s,pending);}if(!valid(g,v))return;
            if(u.state==='complete'){savePending(s,null);current=await ctx.api('/scans/'+s.id);if(!valid(g,v))return;complete++;continue;}
            if(u.state!=='open'||!Number.isInteger(u.received_bytes)||u.received_bytes<0||u.received_bytes>bytes.length||u.received_bytes!==bytes.length&&u.received_bytes%32768!==0)fail('上传状态不可续传，请核对或取消该上传。');
            for(let off=u.received_bytes;off<bytes.length;off+=32768){const data=btoa(String.fromCharCode(...bytes.subarray(off,off+32768)));const ack=await ctx.command('/scan-uploads/'+u.id+'/chunks',{offset:off,data_b64:data});if(!valid(g,v))return;status.textContent=f.name+'：服务器已接收 '+ack.received_bytes+' / '+f.size+' 字节';progress.value=ack.received_bytes/f.size;}
            current=await ctx.command('/scan-uploads/'+u.id+'/finish',{expected_ref:current.scan_ref});if(!valid(g,v))return;savePending(s,null);complete++;}
          if(valid(g,v))await show(s.id,complete+'页已完整上传；尚未识别或批改。');
        }catch(e){if(valid(g,v))await show(s.id,'上传未全部完成，已完成页保留；未完成文件请重选。'+(e.message||''));}
        finally{if(valid(g,v)){file.disabled=false;file.value='';delete root.dataset.uploading;}}
      }));}
    tools=E('div','scan-pages');tools.setAttribute('aria-label','纸卷页码');canvas=E('div','scan-canvas');viewTools=E('div','scan-toolbar');sheet.append(tools,viewTools,canvas);
    const editTools=E('div','scan-toolbar');sheet.append(editTools);
    if(s.can_edit){button(editTools,'向右旋转90°',()=>{if(page()){page().rotation=(page().rotation+90)%360;dirty=true;preview();}},'scan-rotate-right');button(editTools,'当前页前移',()=>{const i=local.findIndex(p=>p.id===selected);if(i>0){[local[i-1],local[i]]=[local[i],local[i-1]];dirty=true;preview();}},'scan-move-up');
      button(editTools,'保存版面',async(g,v)=>{await ctx.command('/scans/'+s.id+'/layout',{expected_ref:s.scan_ref,pages:local.map(p=>({id:p.id,rotation:p.rotation})),annotations});if(valid(g,v))await show(s.id,'版面已保存；标注不是教师判分。');},'scan-save-layout');}
    const coords=E('fieldset','scan-coordinates');coords.append(E('legend','','区域坐标（原预览0～1，可用键盘填写）'));fields={};for(const [key,label,value] of [['x','左侧',.1],['y','顶部',.1],['width','宽度',.5],['height','高度',.3]]){fields[key]=input(coords,label,'scan-box-'+key,value,null,'number');fields[key].min='0';fields[key].max='1';}aside.append(coords);
    if(s.can_edit){regionKind=input(aside,'标注内容','scan-region-kind','answer',kinds);regionNumber=input(aside,'原卷题号','scan-region-number','1');regionClarity=input(aside,'观察到的清晰程度','scan-region-clarity','readable',clarity);
      button(aside,'添加观察区域',()=>{annotations.push({id:crypto.randomUUID().replaceAll('-',''),...region(),kind:regionKind.value,printed_number:regionNumber.value,readability:regionClarity.value});dirty=true;preview();tell('已添加观察区域，请保存版面。');},'scan-add-region');
      button(aside,'清除当前页观察标注',()=>{for(let i=annotations.length-1;i>=0;i--)if(annotations[i].page_id===selected)annotations.splice(i,1);dirty=true;preview();tell('已清除当前页观察标注，请保存版面；原件和历史版本保留。');},'scan-clear-observations');
      button(aside,'交给教师整理',async(g,v)=>{if(dirty)fail('请先保存版面。');await ctx.command('/scans/'+s.id+'/request-review',{expected_ref:s.scan_ref});if(valid(g,v))await show(s.id);},'scan-share');}
    if(who.role==='teacher'){
      aside.append(E('h4','','人工确认题目与作答'));const q=input(aside,'选择已审定题目／冻结任务题目','scan-review-question','',Object.fromEntries(questions.map(q=>[q.id,q.title.slice(0,100)])));
      const number=input(aside,'来源题序（任务已有题目须使用冻结题号）','scan-review-number','1'),printed=input(aside,'原卷标注的题号','scan-review-printed','1');
      const groups=E('p','muted');aside.append(groups);function counts(){groups.textContent='待添加：题面'+drawGroups.question.length+'处、作答'+drawGroups.answer.length+'处、原批改'+drawGroups.existing_mark.length+'处。';}counts();
      for(const [kind,label,id] of [['question','采用当前框作为题面','scan-set-question-region'],['answer','采用当前框作为学生作答','scan-set-answer-region'],['existing_mark','采用当前框作为原有批改','scan-set-mark-region']])button(aside,label,()=>{drawGroups[kind].push(region());counts();preview();},id);
      for(const [kind,label,id] of [['question','清空待添加题面框','scan-clear-question-regions'],['answer','清空待添加作答框','scan-clear-answer-regions'],['existing_mark','清空待添加原批注框','scan-clear-mark-regions']])button(aside,label,()=>{drawGroups[kind]=[];counts();preview();},id);
      const readable=input(aside,'作答清晰程度（未知不判错）','scan-review-readability','readable',clarity),transcript=input(aside,'可选人工抄录（不是学生新的首答）','scan-review-transcript','',null,'textarea');const rowList=E('div','scan-review-rows');aside.append(rowList);
      let editingRow=null;
      function renderRows(){rowList.replaceChildren();for(const row of rows){const item=E('div','scan-review-item');item.append(E('p','','来源第'+row.number+'项／原题号'+row.printed_number+' · '+clarity[row.answer_state]));button(item,'编辑此项区域',()=>{editingRow=row;q.value=row.question_snapshot.id;number.value=row.number;printed.value=row.printed_number;readable.value=row.answer_state;transcript.value=row.answer_text??'';drawGroups={question:clone(row.question_regions),answer:clone(row.answer_regions),existing_mark:clone(row.mark_regions)};counts();preview();});if(canChangeMapping)button(item,'删除误加确认项',()=>{rows=rows.filter(x=>x!==row);if(editingRow===row){editingRow=null;drawGroups={question:[],answer:[],existing_mark:[]};counts();}renderRows();preview();tell('已移除误加项，须填写原因并保存更正；原件与旧复核版本保留。');},null,{deletePhotoRow:row.number});rowList.append(item);}}
      button(aside,'添加／更新确认项',()=>{const chosen=questions.find(x=>x.id===q.value);if(!chosen)fail('请先在题库审定并选择完整题目。');if(!drawGroups.question.length||readable.value!=='not_provided'&&!drawGroups.answer.length)fail('请分别框定题面与学生作答；缺图应明确标记。');
        const row={number:number.value,printed_number:printed.value,question_snapshot:chosen.ref,question_regions:clone(drawGroups.question),answer_regions:readable.value==='not_provided'?[]:clone(drawGroups.answer),mark_regions:clone(drawGroups.existing_mark),answer_state:readable.value,answer_text:readable.value==='readable'&&transcript.value.trim()?transcript.value:null,blank_confirmed:readable.value==='blank'};
        if(rows.some(x=>x!==editingRow&&x.number===row.number))fail('该来源题序已存在，请先编辑对应项；不会覆盖另一道题。');
        rows=rows.filter(x=>x!==editingRow);rows.push(row);editingRow=null;drawGroups={question:[],answer:[],existing_mark:[]};counts();renderRows();preview();},'scan-add-review-item');renderRows();
      const reason=input(aside,'人工确认／修正依据','scan-review-reason','',null,'textarea');button(aside,review?'保存照片复核更正':'保存人工确认',async(g,v)=>{if(review&&rows.length===0){await ctx.command('/scans/'+s.id+'/withdraw-review',{expected_ref:s.scan_ref,reason:reason.value});if(valid(g,v))await show(s.id,'已撤回误确认；原件与旧版本保留，需重新整理后才能作为作答提交。');}else{await ctx.command('/scans/'+s.id+(review?'/correct-review':'/review'),{expected_ref:s.scan_ref,items:rows,reason:reason.value});if(valid(g,v))await show(s.id,'当前人工复核已保存；评分仍须单独确认。');}},'scan-confirm-review');
      if(s.can_request_pages){const reshoot=input(aside,'缺页／补拍说明','scan-reshoot-reason','',null,'textarea');button(aside,'请学生补拍',async(g,v)=>{await ctx.command('/scans/'+s.id+'/request-pages',{expected_ref:s.scan_ref,reason:reshoot.value});if(valid(g,v))await show(s.id);},'scan-request-pages');}
      if(s.prepared_paper_ref){button(aside,'核对完整卷、答案与评分细则',()=>ctx.openPaper(s.prepared_paper_ref.id),'scan-open-paper');
        if(!s.task_id&&s.state==='ready'){const deadline=input(aside,'任务截止时间（可选）','scan-deadline','',null,'datetime-local');button(aside,'发布这份纸卷确认任务',async(g,v)=>{await ctx.command('/scans/'+s.id+'/publish',{expected_ref:s.scan_ref,paper_ref:s.prepared_paper_ref,deadline:deadline.value?new Date(deadline.value).getTime()/1000:null});if(valid(g,v))await show(s.id,'个人任务已真实发布，等待学生确认原作答。');},'scan-publish');}}
      if(s.state==='ready'&&!s.task_id){const title=input(aside,'整理后的个人试卷名称','scan-paper-title',s.title),goal=input(aside,'整理目标','scan-paper-goal','依据原纸卷作答整理错误与知识点。',null,'textarea');
        button(aside,'建立真实个人卷草稿',async(g,v)=>{const prepared=await ctx.command('/scans/'+s.id+'/prepare-paper',{expected_ref:s.scan_ref,title:title.value,teaching_goal:goal.value});if(valid(g,v))await ctx.openPaper(prepared.paper.id);},'scan-prepare-paper');}
    }else{
      if(review)aside.append(E('p','scan-note','教师已人工定位'+review.items.length+'题；照片的答题时间、提示使用和独立性不由上传推断。'));
      let confirmed=null;const sourceTask=task?clone(task):null,sourceSet=clone(submissionSources);
      if(s.task_id&&['ready','linked'].includes(s.state)&&review){const sources=sourceSet;aside.append(E('h4','','本次将合并提交的原件来源'));
        for(const source of sources){const row=E('div','scan-list-row');row.dataset.photoSubmitSource=source.scan_ref.id;row.append(E('p','',source.title+' · '+source.page_count+'页 · 人工复核v'+source.review_ref.version));if(source.scan_ref.id!==s.id)button(row,'核对此来源',()=>show(source.scan_ref.id));aside.append(row);}
        aside.append(E('p','scan-note','以上已确认来源与当前线上作答一起提交为一次任务。若存在重复关联，请教师修正或撤回误确认；未整理的照片不会伪装为作答。'));
        const yes=checkbox(aside,sourceTask?.classroom?'我已核对以上所有来源；如作为晚到发送，仅先接收原记录，不等于正式提交。':'我已核对以上所有来源及线上作答，确认作为当前任务提交。','scan-submit-confirm');confirmed=yes;
        const submit=button(aside,'确认提交纸上作答',async(g,v)=>{if(!yes.checked)fail('请先确认已核对纸上作答。');if(dirty)fail('请先保存版面。');const current=ctx.beforeSubmit?await ctx.beforeSubmit(s.task_id):await ctx.api('/tasks/'+s.task_id);if(!valid(g,v))return;
          if(sourceTask?.classroom&&!sameRef(sourceTask.classroom.configuration_ref,current.classroom?.configuration_ref))fail('课堂窗口或策略已变化，请刷新并重新核对来源；不自动换用新配置。');
          const kindChanged=Object.keys({...current.response_kinds,...sourceTask.response_kinds}).some(n=>(current.response_kinds?.[n]??'answer')!==(sourceTask.response_kinds?.[n]??'answer'));if(JSON.stringify(current.answers)!==JSON.stringify(sourceTask.answers)||kindChanged)fail('线上作答已变化，请刷新核对文字作答与暂不会声明后再确认照片提交。');await ctx.command('/scans/'+s.id+'/submit',{task_id:s.task_id,expected_ref:s.scan_ref,expected_sources:sources.map(({scan_ref,review_ref})=>({scan_ref,review_ref})),last_event_id:current.last_event_id,...(sourceTask?.classroom?{expected_configuration_ref:sourceTask.classroom.configuration_ref}:{})});if(valid(g,v))await show(s.id,'作答已提交，等待教师批改。');},'scan-submit');
        if(sourceTask?.classroom)submit.disabled=!sourceTask.can_answer;
      }
      if(sourceTask?.classroom)photoLateControls(aside,s,sourceTask,sourceSet,confirmed,g,v);
    }
    preview();
  }
  return {mount,unmount,geometry};
})();
