'use strict';
// Student workspace adapter; app.js remains the account and role authority.
(()=>{
  const base=window.ICTWorkflow,copy=v=>structuredClone(v),canon=v=>JSON.stringify(v);
  const ratings={all_correct:'全对',method_correct:'方法对了',partial:'部分完成',cannot:'还需帮助'};
  const kinds={attempt:'核对作答',check:'核对作答',draft:'选择／修改',paper_attempt:'纸上完成声明',reveal:'查看参考答案',reveal_request:'查看参考答案',self_report:'自评',rate:'自评',finish:'完成本题',hint_request:'查看思路'};
  const state={ctx:null,root:null,body:null,serial:0,view:0,identity:null,home:null,classes:[],meta:null,bank:null,items:[],current:null,box:null,cache:null,mode:'home',csrf:null,chain:Promise.resolve(),persistTail:Promise.resolve(),activeOps:0,pendingCount:0};
  const urls=new Set(),dailyAssessments=new Map();let timer=null,mapRequest=null;
  const studentRoot='/ict/student';
  const studentNames={home:'学生首页',group:'每日练习','daily-bank':'每日练习题库',bank:'自由题库',answer:'作答',history:'作答与反馈',
    classroom:'我的班级',assignments:'我的作业',lesson:'随堂课堂',scans:'班级纸质作业',points:'班级积分',
    knowledge:'知识导图',photo:'拍照组卷',recovery:'找回旧练习记录'};
  const moduleViews=new Set(['assignments','lesson','scans','points','knowledge']);
  const marks={home:'M3 11l9-7 9 7v9H3z M9 20v-6h6v6',group:'M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h4',
    classroom:'M3 5h18v14H3z M3 9h18 M7 14h7',assignments:'M7 5H4v16h16V5h-3 M8 3h8v5H8z M8 13h8 M8 17h5',
    lesson:'M3 4h18v12H3z M12 16v5 M8 21h8 M8 10h8',
    points:'M12 3l3 6 7 1-5 5 1 6-6-3-6 3 1-6-5-5 7-1z',
    knowledge:'M12 7v5m-6 5v-5h12v5 M10 3h4v4h-4z M4 17h4v4H4z M16 17h4v4h-4z',
    photo:'M3 7h5l2-3h4l2 3h5v13H3z M15 13a3 3 0 1 0-6 0 3 3 0 1 0 6 0',
    more:'M4 7h16 M4 12h16 M4 17h16'};
  let studentSlots=null,routeIntent=0;
  function mark(key){
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.classList.add('student-mark');
    path.setAttribute('d',marks[key]||marks.group);svg.append(path);return svg;
  }
  function studentAvailable(key){
    return Object.hasOwn(studentNames,key)&&(!moduleViews.has(key)||base.hasStudentModule(key))
      &&(key!=='recovery'||window.ICTWorkflow.studentRecoveryAvailable===true);
  }
  function initStudentShell(nav,heading){
    heading.setAttribute('tabindex','-1');
    state.root.setAttribute('aria-label','循知学生工作台');
    document.querySelector('.topbar .brand').setAttribute('href',studentRoot);
    const links=el('div','student-nav-links'),main=el('div','student-nav-primary'),extra=el('div','student-nav-extra');extra.id='student-nav-extra';
    const classEntry=el('div','student-nav-class');
    for(const [group,keys] of [[main,['home','group','assignments','photo']],
      [extra,['lesson','points','knowledge',...(catalogBrowsing()?['bank']:[])]],[classEntry,['classroom']]]){
      for(const key of keys.filter(studentAvailable)){
        const n=button(group,studentNames[key],()=>goStudent(key),'practice-'+key);n.dataset.studentView=key;n.prepend(mark(key));
      }
    }
    const more=el('button','student-nav-more','更多');more.id='student-more';more.type='button';
    more.prepend(mark('more'));more.setAttribute('aria-expanded','false');more.setAttribute('aria-controls',extra.id);
    more.addEventListener('click',()=>more.setAttribute('aria-expanded',String(more.getAttribute('aria-expanded')!=='true')));
    nav.addEventListener('keydown',e=>{if(e.key==='Escape'&&more.getAttribute('aria-expanded')==='true'){
      more.setAttribute('aria-expanded','false');more.focus();e.preventDefault();
    }});
    nav.setAttribute('aria-label','学生工作台');links.append(main,more,extra);nav.append(links,classEntry);
    studentSlots={moves:[],heading,more,extra,
      classHost:el('section','student-class-slot'),workflow:el('section','student-workflow-slot'),
      recovery:el('section','student-recovery-slot')};
    studentSlots.workflow.id='student-workflow-slot';studentSlots.recovery.id='student-recovery-slot';
    for(const slot of [studentSlots.classHost,studentSlots.workflow,studentSlots.recovery]){slot.hidden=true;state.root.append(slot);}
    function relocate(node,host){
      const anchor=document.createComment('student shell origin');node.before(anchor);host.append(node);studentSlots.moves.push([anchor,node]);
    }
    const actions=el('div','student-class-actions');
    studentSlots.classHost.append(actions);
    const dialog=el('dialog','student-join-dialog'),label=el('h3','sr-only','加入班级');
    label.id='student-join-title';dialog.setAttribute('aria-labelledby',label.id);dialog.append(label);
    relocate(document.getElementById('refresh-classes'),actions);
    const status=el('p','student-join-message');status.dataset.joinMessage='';status.setAttribute('role','alert');status.hidden=true;
    const join=button(actions,'加入班级',()=>{status.hidden=true;dialog.showModal();document.getElementById('join-code').focus();},'student-join','primary');
    button(dialog,'关闭',()=>dialog.close(),'student-join-close','secondary');
    relocate(document.getElementById('student-tools'),dialog);dialog.append(status);
    dialog.addEventListener('close',()=>{if(!studentSlots?.classHost.hidden)join.focus();});
    studentSlots.classHost.append(dialog);studentSlots.dialog=dialog;
    relocate(document.querySelector('#workspace .class-layout'),studentSlots.classHost);
    relocate(document.getElementById('workflow-root'),studentSlots.workflow);
  }
  function resetStudentShell(){
    routeIntent++;
    if(!studentSlots)return;
    studentSlots.dialog.close();
    for(const [anchor,node] of studentSlots.moves)anchor.replaceWith(node);
    document.querySelector('.topbar .brand')?.setAttribute('href','/ict');
    state.root?.setAttribute('aria-label','练习与复核');
    studentSlots=null;
  }
  const catalogBrowsing=()=>state.identity?.catalog_browsing===true;
  let bankQuery={q:'',grade:'',type:'',page:'1'};
  const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;};
  const actor=()=>state.ctx?.actor(),token=()=>({generation:state.serial,epoch:actor()?.epoch,id:actor()?.id});
  const alive=t=>state.ctx&&state.serial===t.generation&&actor()?.epoch===t.epoch&&actor()?.id===t.id;
  const stale=()=>Object.assign(Error('身份或页面已变化，原待传记录保留。'),{stale:true});
  function ensure(t){if(!alive(t))throw stale();}
  const api=(path,data)=>state.ctx.api('/practice'+path,data);
  const owner=()=>state.identity&&JSON.stringify([state.identity.account_id,state.identity.learner_id,state.identity.practice_instance_id]);
  function message(text,bad=false){const n=document.getElementById('practice-message');if(n){n.textContent=text;n.dataset.error=String(bad);}}
  function normalizeMath(n,compact=false){
    const walker=document.createTreeWalker(n,NodeFilter.SHOW_TEXT,{acceptNode:t=>t.parentElement?.closest('.katex, .katex-display, script, style, pre, textarea')?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT});
    while(walker.nextNode()){
      const node=walker.currentNode,text=node.nodeValue;
      node.nodeValue=text.replace(/(?<!\\)\$\$([\s\S]*?)(?<!\\)\$\$/g,(span,formula,offset)=>{
        const head=text.slice(text.lastIndexOf('\n',offset-1)+1,offset),end=text.indexOf('\n',offset+span.length);
        const tail=text.slice(offset+span.length,end<0?text.length:end),tex=formula.trim();
        if(!tex)return span;
        const block=!compact&&!node.parentElement?.closest('.pr-option-copy')&&!head.trim()&&!tail.trim()&&(tex.length>30||/\\begin\{(?:matrix|aligned|align|cases|gather)/.test(tex));
        return (block?'$$':'$')+tex+(block?'$$':'$');
      });
    }
  }
  function displayMatrix(text,spaced=false){
    // This particular operation explicitly defines ad-bc; its two four-entry matrices lost a row separator in the collected TeX.
    if(!text.includes('定义新运算')||!text.includes('=ad-bc'))return text;
    const fixed=text.replace(/\\begin\{matrix\}\s*a\s+b\s+c\s+d\s*\\end\{matrix\}/g,()=>String.raw`\begin{matrix}a & b \\ c & d\end{matrix}`)
      .replace(/\\begin\{matrix\}\s*2x\s+-4\s+x\s+1\s*\\end\{matrix\}/g,()=>String.raw`\begin{matrix}2x & -4 \\ x & 1\end{matrix}`);
    return spaced?fixed.replace(/(定义新运算：)\s*\$\$/u,'$1\n$$$$').replace(/\$\$\s*已知\s*\$\$/u,'$$$$\n已知\n$$$$').replace(/\$\$[，,]\s*则/u,'$$$$\n则'):fixed;
  }
  function math(n,compact=false){normalizeMath(n,compact);window.renderMathInElement?.(n,{delimiters:[{left:'$$',right:'$$',display:true},{left:'$',right:'$',display:false},{left:'\\(',right:'\\)',display:false}],trust:false,throwOnError:false,maxExpand:500});}
  function media(parent,c,items){for(const item of items||[]){let src;
    if(c.source==='library'){if(!/^assets\/[a-f0-9]{64}\.(png|jpe?g|webp|gif)$/.test(item.path||''))continue;src='/api/ict/practice/library/media?'+new URLSearchParams({question_id:c.q.source_ref.question_id,content_hash:c.q.source_ref.content_hash,path:item.path});}
    else{const u=new URL(item.path||'',location.origin);if(u.origin!==location.origin||!['/api/learning/media','/api/ict/practice/learning/media'].includes(u.pathname)||u.searchParams.get('session_id')!==c.s.id||[...u.searchParams.keys()].sort().join(',')!=='path,session_id')continue;src='/api/ict/practice/learning/media?'+u.searchParams;}
    const img=el('img');img.alt=item.role==='solution'?'参考解答配图':'题目配图';img.loading='eager';img.referrerPolicy='same-origin';img.onerror=()=>img.replaceWith(el('p','pr-muted','图片暂不可用，请联网后重试；这不影响对作答的判断。'));img.src=src;parent.append(img);
  }}
  function invalidateTeacherReview(text){body();state.current=null;state.mode='teacher_unverified';state.body.append(el('p','pr-note',text));}
  async function currentTeacherReview(target,grant,t,v){if(!alive(t)||v!==state.view)return false;
    try{const result=await api('/assessments/review-authority',{...target,expected_grant_ref:grant});if(!alive(t)||v!==state.view)return false;
      if(result.current===true)return true;
    }catch(e){if(!alive(t)||v!==state.view)return false;}
    invalidateTeacherReview('当前无法核验共享授权，请刷新后重试。');return false;
  }
  async function teacherMedia(parent,target,grant,items,t,v){for(const item of items||[]){const img=el('img','pr-review-media');img.alt=item.role==='solution'?'教师核对用参考解答配图':'原题配图';parent.append(img);
    let data=null;
    try{const r=await fetch('/api/ict/practice/assessments/media',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-CSRF-Token':state.csrf||''},body:JSON.stringify({...target,path:item.path})});if(!alive(t)||v!==state.view)return;
      if(r.ok)data=await r.blob();
    }catch(e){if(!alive(t)||v!==state.view)return;}
    if(!await currentTeacherReview(target,grant,t,v)||!alive(t)||v!==state.view)return;
    if(!data){img.replaceWith(el('p','pr-note','原图目前无法加载，请刷新后重试。'));continue;}
    if(!data.type.startsWith('image/')||data.size>8*1024*1024){img.replaceWith(el('p','pr-note','原图格式暂不可显示。'));continue;}
    const url=URL.createObjectURL(data);urls.add(url);img.src=url;
  }}
  function button(p,label,fn,id,cls='secondary'){const b=el('button',cls,label);b.type='button';if(id)b.id=id;b.onclick=()=>run(fn,b);p.append(b);return b;}
  function field(p,label,{id,value='',type='text',options}={}){const l=el('label','',label),n=el(options?'select':type==='textarea'?'textarea':'input');if(!options&&type!=='textarea')n.type=type;if(id)n.id=id;
    if(options)for(const [key,text] of Object.entries(options)){const o=el('option','',text);o.value=key;n.append(o);}n.value=value;l.append(n);p.append(l);return n;}
  function check(p,label,id){const l=el('label','pr-check'),n=el('input');n.type='checkbox';if(id)n.id=id;l.append(n,el('span','',label));p.append(l);return n;}
  async function run(fn,b){const t=token();if(b)b.disabled=true;try{await fn();}catch(e){if(alive(t)&&!e.stale)message(e.message||'操作未确认，请保留原记录重试。',true);}finally{if(alive(t)&&b?.isConnected)b.disabled=false;}}
  function wipe(){resetStudentShell();state.serial++;state.view++;clearInterval(timer);timer=null;mapRequest=null;dailyAssessments.clear();state.identity=null;state.current=null;state.box=null;state.selections=null;state.items=[];state.cache=null;state.bank=null;bankQuery={q:'',grade:'',type:'',page:'1'};delete document.documentElement.dataset.studentPractice;state.chain=Promise.resolve();state.persistTail=Promise.resolve();state.activeOps=0;state.pendingCount=0;for(const u of urls)URL.revokeObjectURL(u);urls.clear();if(state.root){state.root.replaceChildren();state.root.hidden=true;delete state.root.dataset.ready;}state.ctx=null;}
  function saveCache(){if(!state.identity||!state.cache)return;const data={schema:1,owner:owner(),...state.cache};localStorage.setItem('ict-practice-page:'+owner(),JSON.stringify(data));}
  function loadCache(){const raw=localStorage.getItem('ict-practice-page:'+owner());if(!raw)return {drafts:{},contexts:{},completed:{}};const p=JSON.parse(raw);if(p.schema!==1||p.owner!==owner()||!p.drafts||!p.contexts||!p.completed)throw Error('本机练习记录需核对；没有恢复其他身份的数据。');return p;}
  const commandPaths={student:new Set(['/courses/rounds','/courses/library-contexts','/courses/library-contexts/revoke']),teacher:new Set(['/assessments/draft','/assessments/release'])};
  const commandPrefix=()=> 'ict-practice-command:'+actor()?.id+':',instanceId=id=>typeof id==='string'&&/^[a-f0-9]{32}$/.test(id);
  function validCommand(record,fp){if(!record||!commandPaths[actor()?.role]?.has(record.path)||typeof record.command_id!=='string'||!/^[a-f0-9-]{36}$/.test(record.command_id)||!record.data||typeof record.data!=='object'||Array.isArray(record.data)||'command_id' in record.data||JSON.stringify([record.path,record.data])!==fp)throw Error('本机操作记录需要核对，未改写原文。');return record;}
  function commandRecords(key){const raw=JSON.parse(localStorage.getItem(key)||'{}');if(!raw||typeof raw!=='object'||Array.isArray(raw))throw Error('本机操作索引需要核对，未改写原文。');return raw;}
  function savedCommands(){const prefix=commandPrefix();return Object.keys(localStorage).filter(key=>key.startsWith(prefix)).flatMap(key=>{const instance=key.slice(prefix.length);
    if(!instanceId(instance)||actor()?.role==='student'&&instance!==state.identity?.practice_instance_id)return [];
    return Object.entries(commandRecords(key)).map(([fp,r])=>({...validCommand(r,fp),instance_id:instance}));});}
  function removeCommand(record){const key=commandPrefix()+record.instance_id,fp=JSON.stringify([record.path,record.data]),records=commandRecords(key),r=records[fp];if(r&&validCommand(r,fp).command_id===record.command_id){delete records[fp];localStorage.setItem(key,JSON.stringify(records));}}
  async function teacherCommandStatus(record){const t=token(),status=await api('/assessments/command-status',{operation:record.path.split('/').at(-1),command_id:record.command_id,instance_id:record.instance_id,request:record.data});ensure(t);
    if(status.schema_version!==1||status.command_id!==record.command_id||!['confirmed_current','retry_original','superseded'].includes(status.status))throw Error('原操作的最新状态没有得到确认。');return status;}
  const supersededCommand=()=>Object.assign(Error('原操作依据或结果已被更新，不重发旧操作；原记录可下载。'),{code:'command_superseded'});
  async function executeSaved(record,{checkFirst=false,recover=false}={}){const t=token(),teacher=record.path.startsWith('/assessments/');let result;
    if(teacher&&checkFirst){const current=await teacherCommandStatus(record);ensure(t);if(current.status==='superseded')throw supersededCommand();if(current.status==='confirmed_current'){removeCommand(record);return current.result;}}
    result=await api(record.path,{...record.data,command_id:record.command_id});ensure(t);
    if(teacher){const current=await teacherCommandStatus(record);ensure(t);if(current.status==='superseded')throw supersededCommand();if(current.status!=='confirmed_current')throw Error('原操作尚未得到当前版本确认。');result=current.result;}
    else if(recover&&record.path==='/courses/rounds'){const source=await api('/courses/source-context',{source_kind:'learning_round',source_id:result.source.id});ensure(t);
      if(!source.contexts.some(c=>c.class_id===record.data.class_id&&c.current_state==='active'&&canon(c.context_ref)===canon(result.context_ref)))throw supersededCommand();}
    else if(recover){const current=await api('/courses/library-contexts/status',{class_context_ref:result.class_context_ref});ensure(t);
      if(current.current_state!==(record.path.endsWith('/revoke')?'revoked':'active'))throw supersededCommand();}
    removeCommand(record);return result;
  }
  async function command(path,data,instance){const scope=instance||state.identity?.practice_instance_id||state.current?.row?.practice_instance_id;
    if(!instanceId(scope)||!actor()?.id)throw stale();const key=commandPrefix()+scope,fp=JSON.stringify([path,data]),records=commandRecords(key),original=records[fp];
    const record=validCommand(original||{command_id:crypto.randomUUID(),path,data:copy(data)},fp);records[fp]=record;localStorage.setItem(key,JSON.stringify(records));
    if(commandRecords(key)[fp]?.command_id!==record.command_id)throw Error('原操作编号尚未持久保存，没有发送请求。');
    return executeSaved({...record,instance_id:scope},{checkFirst:!!original});}
  async function transport(path,data){const t=token();if(!state.identity?.ready)throw stale();const r=await fetch('/api/ict/practice'+path,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':state.csrf||''},body:JSON.stringify(data),cache:'no-store'});ensure(t);
    let result;try{result=await r.json();}catch{throw Error('回执不完整，原编号保留待重试。');}ensure(t);
    const consumedDenial=path==='/learning/events'&&r.status===403&&result.schema_version===1&&result.event_id===data.event_id&&result.status===403&&result.outcome==='rejected'&&result.sequence_consumed===true;
    if(r.status===401||r.status===403&&!consumedDenial){const common=state.ctx;common.notice(r.status===401?'登录已失效，请重新登录；原待传记录仍保留。':'练习操作凭证失效，请刷新页面重新核对；原待传记录仍保留。',true);wipe();await common.api('/session').catch(()=>{});throw stale();}
    return {status:r.status,data:result};}
  const sourceKey=c=>c.source==='library'?canon(c.q.source_ref):c.s.id+':'+c.s.question_ref.content_hash;
  async function pendingBank(q){const rows=await state.box.list();return rows.filter(r=>canon(r.intent.source_ref)===canon(q.source_ref)&&['draft','check'].includes(r.intent.action)).sort((a,b)=>a.intent.client_seq-b.intent.client_seq);}
  async function pendingCore(s){const key=owner(),rows=await LearningOffline.pending(key);return rows.filter(r=>r.learner===key&&r.session_id===s.id&&r.event.session_id===s.id&&r.content_hash===s.question_ref.content_hash&&r.event.kind==='attempt').sort((a,b)=>a.event.client_seq-b.event.client_seq);}
  const isObjective=q=>['choice','judgment','multiple_choice'].includes(q.question_type);
  async function selectionHistory(s){const t=token(),data=await api('/selections/history?session_id='+encodeURIComponent(s.id));ensure(t);
    if(data.protocol!==ICTPracticeOutbox.selectionProtocol||data.session_id!==s.id||canon(data.question_ref)!==canon(s.question_ref)||canon(data.authenticated_identity)!==canon(state.home.authenticated_identity)||!Number.isSafeInteger(data.next_client_seq)||data.next_client_seq<1||!Array.isArray(data.items))throw Error('选择记录来源未对齐，原草稿保留。');return data;}
  function selectedClass(){return document.getElementById('practice-class')?.value||'';}
  function selectedName(cid){return state.classes.find(x=>x.id===cid)?.name||'原关联班级';}
  function coreContext(status){return status.contexts.length===1&&!status.has_more?status.contexts[0]:null;}
  function unresolvedCoreContext(status){return status.has_more||status.contexts.length?'ambiguous_context':'private_unqualified';}
  function body(){state.view++;for(const u of urls)URL.revokeObjectURL(u);urls.clear();state.body.replaceChildren();message('');return state.view;}
  function syncNode(pending,text){state.pendingCount=pending;const n=document.getElementById('practice-sync');if(n){n.dataset.pending=state.activeOps&&!pending?'saving':String(pending);n.textContent=text||(pending&&!state.activeOps?'本机待同步 '+pending+' 条。':'');n.hidden=!n.textContent;}}
  async function pendingLists(){return Promise.all([LearningOffline.pending(owner()),state.box.list(),state.selections.list()]);}
  const pairPrefix=()=> 'ict-practice-core-check:'+owner()+':';
  function coreCheckPairs(){const prefix=pairPrefix();return Object.keys(localStorage).filter(k=>k.startsWith(prefix)).map(key=>{const raw=localStorage.getItem(key),pair=JSON.parse(raw);if(!pair||pair.owner!==owner()||key!==prefix+pair.attempt?.event_id||pair.attempt?.kind!=='attempt'||pair.finish?.kind!=='finish'||pair.session?.question_ref?.namespace!=='core')throw Error('原提交检查记录需要核对，未改写原文。');return {key,raw,pair};});}
  async function materializeCoreChecks(t){const key=owner();for(const item of coreCheckPairs()){const {session,attempt,finish}=item.pair;ensure(t);await LearningOffline.enqueue(key,session,attempt);ensure(t);await LearningOffline.enqueue(key,session,finish);ensure(t);if(localStorage.getItem(item.key)===item.raw)localStorage.removeItem(item.key);}}
  async function syncAll(){const t=token();if(!state.identity?.ready)return;const replies=[];
    // A check-mode submit owns both original IDs before either event can go to the network.
    await persist(()=>materializeCoreChecks(t));ensure(t);
    await state.selections.flush();ensure(t);
    const core=await LearningOffline.drain(owner(),async(event,scope)=>{ensure(t);if(scope.learner!==owner())throw stale();const selections=await state.selections.list();ensure(t);if(selections.some(r=>r.intent.session_id===scope.session_id&&r.intent.question_ref.content_hash===scope.content_hash))throw Error('原选项变更待确认，正式作答仍保存在本机。');const r=await transport('/learning/events',event);ensure(t);if(r.status>=500||!r.data?.event_id)throw Error('暂未收到有效回执。');
      if(r.data?.data?.content)replies.push([copy(event),copy(r.data)]);return r.data;});ensure(t);
    for(const [event,receipt] of replies){const s=await api('/learning/session?id='+encodeURIComponent(event.session_id));ensure(t);await LearningOffline.storeGrantedContent(owner(),s,receipt,receipt.data.content);ensure(t);}
    if(catalogBrowsing()){const pending=await state.box.list();ensure(t);for(const ref of [...new Map(pending.map(r=>[canon(r.intent.source_ref),r.intent.source_ref])).values()]){await state.box.flush(ref);ensure(t);}}
    const n=(await pendingLists()).reduce((sum,items)=>sum+items.length,0);ensure(t);syncNode(n);return {core,pending:n};}
  function persist(fn){const t=token(),saved=state.persistTail.catch(()=>{}).then(()=>{ensure(t);return fn();});state.persistTail=saved;return saved;}
  async function selectCore(c,answer){const t=token(),queue=state.selections,session=copy(c.s);await persist(()=>queue.enqueue(session,answer,c.selectionSeq));ensure(t);await syncAll();ensure(t);}
  async function bankEvent(c,action,payload={},options={}){const t=token(),box=state.box,q=copy(c.q),input=copy({action,...payload}),context=c.context?.current_state==='active'?{class_context:copy(c.context)}:{};await persist(()=>box.enqueue(q,input,{...options,...context}));ensure(t);await syncAll();ensure(t);
      try{const q=await api('/library/question?id='+encodeURIComponent(c.q.source_ref.question_id));ensure(t);if(canon(q.source_ref)!==canon(c.q.source_ref))throw Error('题面版本已变化；原作答保留，请从题库重新选择。');if(q.next_client_seq>=c.q.next_client_seq)c.q=q;c.pendingAnswer=(await pendingBank(q)).length>0;ensure(t);}catch(e){if(e.status!==0)throw e;}
    const requestedContext=c.context;
    if(requestedContext&&requestedContext.current_state!=='revoked')try{const status=await api('/courses/library-contexts/status',{class_context_ref:requestedContext.class_context_ref});ensure(t);if(c.context===requestedContext){c.context=status;c.sharingState=status.current_state;state.cache.contexts[canon(c.q.source_ref)]=status;saveCache();}}catch(e){if(e.status!==0)throw e;if(c.context===requestedContext)c.sharingState='unverified';}
    return c;}
  async function coreEvent(c,kind,payload={}){const t=token(),key=owner(),session=copy(c.s),event=copy({kind,payload});await persist(()=>LearningOffline.enqueue(key,session,event));ensure(t);await syncAll();ensure(t);try{c.s=await api('/learning/session?id='+encodeURIComponent(c.s.id));ensure(t);c.pendingAnswer=(await pendingCore(c.s)).length>0;ensure(t);}catch(e){if(e.status!==0)throw e;}return c;}
  async function coreCheck(c,answer){const t=token(),{id,question_ref,last_client_seq}=c.s,occurred_at=new Date().toISOString();
    const attempt={kind:'attempt',payload:{answer},event_id:crypto.randomUUID(),occurred_at},finish={kind:'finish',payload:{},event_id:crypto.randomUUID(),occurred_at};
    const key=pairPrefix()+attempt.event_id,raw=JSON.stringify({owner:owner(),session:{id,question_ref,last_client_seq},attempt,finish});localStorage.setItem(key,raw);
    if(localStorage.getItem(key)!==raw)throw Error('本次提交尚未保存在本机。');
    await syncAll();ensure(t);try{c.s=await api('/learning/session?id='+encodeURIComponent(id));ensure(t);c.pendingAnswer=(await pendingCore(c.s)).length>0;ensure(t);}catch(e){if(e.status!==0)throw e;}}
  async function coreContinuation(c){const t=token(),key=owner(),row=await LearningOffline.continuation(key,c.s);ensure(t);if(row&&(row.learner!==key||row.session_id!==c.s.id||row.content_hash!==c.s.question_ref.content_hash))throw Error('原续做记录与当前题面不一致，原记录保留待核对。');return row;}
  async function continueCoreSelf(c){const t=token(),v=state.view,row=await coreContinuation(c);ensure(t);if(state.current!==c||state.view!==v||state.mode!=='question'||c.continuing)return;
    if(row?.state==='accepted'&&c.s.state!=='open'&&c.s.progress?.has_self_report){c.continuing=true;try{await nextQuestion(c,true);}finally{c.continuing=false;}}
  }
  async function libraryContinuation(c){const t=token(),ref=copy(c.q.source_ref),row=await state.box.continuation(ref);ensure(t);if(canon(c.q.source_ref)!==canon(ref))throw stale();return row;}
  async function continueLibrarySelf(c){const t=token(),v=state.view,row=await libraryContinuation(c);ensure(t);if(state.current!==c||state.view!==v||state.mode!=='question'||c.continuing)return;
    if(row?.state==='confirmed'&&c.q.progress?.rating){c.continuing=true;try{await nextQuestion(c,true);}finally{c.continuing=false;}}
  }
  async function refreshQuestion(c,{continueSelf=false}={}){const t=token(),v=state.view;if(c.source==='core'){const s=await api('/learning/session?id='+encodeURIComponent(c.s.id));ensure(t);if(canon(s.question_ref)!==canon(c.s.question_ref))throw Error('题面版本已变化；原待传记录保留，尚未自动切换。');c.s=s;c.pendingAnswer=(await pendingCore(s)).length>0;ensure(t);c.checked=!!s.progress?.has_attempt&&!c.pendingAnswer;c.paperDone=!!s.progress?.has_attempt||c.paperDone;}
    else{const q=await api('/library/question?id='+encodeURIComponent(c.q.source_ref.question_id));ensure(t);if(canon(q.source_ref)!==canon(c.q.source_ref))throw Error('题面版本已变化；原待传记录保留，尚未自动切换。');c.q=q;c.pendingAnswer=(await pendingBank(q)).length>0;ensure(t);c.checked=!c.pendingAnswer&&typeof q.progress?.correct==='boolean';c.paperDone=!!q.progress?.paper_attempted||c.paperDone;}
    if(state.current!==c||state.view!==v||state.mode!=='question')return;await renderQuestion();ensure(t);if(continueSelf&&state.current===c&&state.mode==='question')await(c.source==='core'?continueCoreSelf(c):continueLibrarySelf(c));
  }
  function schedule(fn){const t=token();state.activeOps++;syncNode(state.pendingCount);const operation=(async()=>{ensure(t);return fn();})().finally(()=>{if(alive(t)){state.activeOps--;syncNode(state.pendingCount);}});state.chain=Promise.allSettled([state.chain,operation]);return operation;}
  function studentLocation(){
    const path=location.pathname.replace(/\/$/,''),p=new URLSearchParams(location.search);
    const legacyHandoff=path==='/ict'&&p.get('recovery')==='legacy';
    const view=legacyHandoff?'recovery':
      path===studentRoot?'home':path.startsWith(studentRoot+'/')?path.slice(studentRoot.length+1):p.get('practice')||'home';
    return {view:view==='pending'?'history':studentAvailable(view)?view:'home',p};
  }
  function filterBank(p){
    const grade=p.get('grade')||'',type=p.get('type')||'',page=p.get('page')||'1';
    return {q:(p.get('q')||'').slice(0,150),grade:/^(7|8|9|10|11|12)$/.test(grade)?grade:'',
      type:/^(choice|multiple_choice|judgment|fill|written)$/.test(type)?type:'',page:/^[1-9]\d{0,4}$/.test(page)?page:'1'};
  }
  function bankParams(){
    return Object.fromEntries(Object.entries(bankQuery).filter(([k,v])=>v&&(k!=='page'||v!=='1')));
  }
  function studentRoute(view,query={},mode='push'){
    if(actor()?.role!=='student')return;
    const search=new URLSearchParams(query).toString(),path=studentRoot+(view==='home'?'':'/'+view)+(search?'?'+search:'');
    if(location.pathname+location.search!==path)historyObject()[mode==='replace'?'replaceState':'pushState'](null,'',path);
    document.documentElement.dataset.studentPractice=view;
    document.title=studentNames[view]+' · 循知';
    const heading=state.root.querySelector('.pr-head h2');if(heading)heading.textContent=studentNames[view];
    const localTag=document.getElementById('local-tag');if(localTag&&actor()?.role==='student')localTag.textContent='本地联调 · 无云端调用';
    if(studentSlots){
      studentSlots.more.setAttribute('aria-expanded','false');
      studentSlots.more.classList.toggle('current',!!studentSlots.extra.querySelector('[data-student-view="'+view+'"]'));
    }
    for(const a of state.root.querySelectorAll('.pr-nav [data-student-view]')){
      if(a.dataset.studentView===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');
    }
  }
  const historyObject=()=>window.history;
  function goStudent(view){return showStudent(view,new URLSearchParams(view==='bank'?bankParams():{}),'push',{focus:true});}
  async function showStudent(view,p=new URLSearchParams(),mode='push',{focus=false,selection=null,feedback=null}={}){
    if(!studentAvailable(view))view='home';
    if(!catalogBrowsing()&&(view==='bank'||view==='answer'&&p.get('source')==='library')){view='group';p=new URLSearchParams();mode='replace';}
    const t=token(),intent=++routeIntent,previous=document.documentElement.dataset.studentPractice;
    if(moduleViews.has(previous)){
      try{await base.suspendStudentModule();}
      catch(e){
        if(alive(t)&&intent===routeIntent&&mode==='replace'&&previous)studentRoute(previous,{},'replace');
        throw e;
      }
      if(!alive(t)||intent!==routeIntent)return;
    }
    if(previous==='recovery'&&view!=='recovery')window.ICTWorkflow.unmountStudentRecovery?.();
    state.current=null;state.view++;
    if(view==='bank'||view==='answer'&&p.get('source')==='library')bankQuery=filterBank(p);
    const slots=studentSlots;
    if(slots){
      if(view!=='classroom'&&slots.dialog.open)slots.dialog.close();
      slots.classHost.hidden=view!=='classroom';slots.workflow.hidden=!moduleViews.has(view);slots.recovery.hidden=view!=='recovery';
      state.body.hidden=view==='classroom'||view==='recovery'||moduleViews.has(view);
    }
    const atlasQuery=view==='knowledge'?Object.fromEntries(['galaxy','example']
      .filter(k=>p.getAll(k).length===1&&/^[a-z0-9-]{1,80}$/.test(p.get(k)))
      .map(k=>[k,p.get(k)])):{};
    const importedId=view==='daily-bank'&&p.getAll('id').length===1&&/^[a-f0-9]{32}$/.test(p.get('id'))?p.get('id'):null;
    studentRoute(view,view==='bank'?bankParams():view==='answer'?Object.fromEntries(p):importedId?{id:importedId}:atlasQuery,mode);
    if(focus&&view!=='answer'&&slots){slots.heading.focus({preventScroll:true});window.scrollTo(0,0);}
    if(view==='home'){
      body();state.mode='overview';
      const links=[['assignments','我的作业','查看老师发布的任务'],['knowledge','知识导图','看证据对应的知识点'],
        ...(catalogBrowsing()?[['bank','自由题库','按年级、题型或关键词找题']]:[])].filter(([key])=>studentAvailable(key));
      window.ICTXunZhiStudio.home(state.body,{button,go:goStudent,started:!!state.home?.round_id,allowPhoto:studentAvailable('photo'),links,
        startDaily:async()=>{await goStudent('group');if(document.documentElement.dataset.studentPractice==='group')await startGroup(state.view);}});
    }else if(view==='group')await home();
    else if(view==='daily-bank'){if(importedId)await dailyBankQuestion(importedId);else await dailyBank();}
    else if(view==='bank')await bankList();
    else if(view==='history'){if(feedback)await showFeedback(...feedback);else await history();}
    else if(view==='photo'){const v=body();state.mode='photo';await window.ICTPersonalPaper.mount(state.body,{api:state.ctx.api,active:()=>alive(t)&&state.view===v});}
    else if(view==='classroom'||view==='recovery'){body();state.mode=view;if(view==='recovery')window.ICTWorkflow.mountStudentRecovery?.(state.ctx);}
    else if(moduleViews.has(view)){body();state.mode=view;await base.studentModule(view,selection);}
    else if(view==='answer'){
      const id=p.get('id')||'';
      if(!/^[A-Za-z0-9_-]{1,128}$/.test(id))return goStudent(p.get('source')==='library'?'bank':'group');
      body();state.mode='opening';state.body.append(el('p','pr-muted','正在恢复本次练习…'));
      const v=state.view;
      try{
        if(p.get('source')==='library'){
          await loadBankItems();ensure(t);if(v!==state.view)return;await openBank(id,{resume:true,routeMode:'replace'});
        }else if(p.get('source')==='core'){
          const roundId=p.get('round')||'';
          if(!/^[A-Za-z0-9_-]{1,128}$/.test(roundId))return goStudent('group');
          await syncAll();ensure(t);if(v!==state.view)return;
          const round=await api('/learning/round?id='+encodeURIComponent(roundId));ensure(t);if(v!==state.view)return;
          const index=round.items.findIndex(x=>x.id===id);
          if(index<0)return goStudent('group');
          state.items=round.items;state.coreRoundStage=round.stage;state.cache.roundId=round.id;await openCore(index,{resume:true,routeMode:'replace'});
        }else return goStudent('group');
      }catch(e){if(!alive(t)||e.stale||v!==state.view)return;body();state.mode='opening';state.body.append(el('p','pr-note','暂时无法打开这道题；原作答和待同步记录已保留。'));button(state.body,'返回练习入口',()=>goStudent(p.get('source')==='library'?'bank':'group'));}
    }
  }
  window.addEventListener('popstate',()=>{
    if(actor()?.role!=='student'||!state.identity?.ready)return;
    const {view,p}=studentLocation();
    if(view==='knowledge'&&document.documentElement.dataset.studentPractice==='knowledge'
      &&window.ICTStudentAtlas?.restoreLocation(p))return;
    run(()=>showStudent(view,p,'replace'));
  });
  async function mount(ctx){wipe();state.ctx=ctx;state.root=document.getElementById('practice-root');if(!state.root)return;const t=token();
    try{const [classes,meta]=await Promise.all([ctx.api('/classes'),ctx.api('/workflow/meta')]);ensure(t);state.classes=classes.items.filter(c=>c.status==='active');state.meta=meta;
      if(actor().role==='student'){const [home,bank]=await Promise.all([api('/learning/home'),api('/library/bootstrap')]);ensure(t);if(home.authenticated_identity.account_id!==actor().id||canon(home.authenticated_identity)!==canon(bank.authenticated_identity))throw Error('练习身份未对齐，请重新登录。');
        state.home=home;state.csrf=home.csrf;state.identity={...bank.authenticated_identity,catalog_browsing:bank.catalog_browsing===true,ready:true,epoch:actor().epoch};state.cache=loadCache();state.box=ICTPracticeOutbox.create({identity:()=>state.identity,send:input=>transport('/library/respond',input)});state.selections=ICTPracticeOutbox.createSelections({identity:()=>state.identity,send:input=>transport('/selections/respond',input)});}
      state.root.hidden=false;const head=el('div','pr-head');head.append(el('h2','',actor().role==='teacher'?'练习复核':'练习与成长'),el('span','pr-source',actor().role==='teacher'?'本地联动 · AI未连接':'本地学习空间'));state.root.append(head,el('p','pr-muted','原始作答、教师复核和后续巩固共用学习记录。自评不是掌握结论。'));
      if(actor().role==='teacher'){
        const toolbar=el('div','pr-toolbar pr-form'),opts=Object.fromEntries(state.classes.map(c=>[c.id,c.name]));
        const cls=field(toolbar,'查看班级',{id:'practice-class',options:opts});cls.onchange=()=>run(teacher);state.root.append(toolbar);
      }
      const nav=el('nav','pr-nav');nav.setAttribute('aria-label','练习与复核');state.root.append(nav);
      if(actor().role==='student')initStudentShell(nav,head.querySelector('h2'));
      else{button(nav,'刷新练习记录',teacher,'practice-teacher');button(nav,'待同步记录',pendingView,'practice-pending');}
      const msg=el('p','pr-note');msg.id='practice-message';msg.setAttribute('role','status');msg.setAttribute('aria-live','polite');state.body=el('div','pr-body');state.root.append(msg,state.body);state.root.dataset.ready='true';
      if(actor().role==='student'){
        const {view,p}=studentLocation();await showStudent(view,p,'replace');ensure(t);
      }else{if(location.pathname.startsWith(studentRoot))window.history.replaceState(null,'','/ict');await teacher();}ensure(t);
    }catch(e){if(alive(t)){
      if(studentSlots){state.ctx.notice('页面暂时无法载入，请切换入口重试；原记录仍保留。',true);}
      else{state.root.hidden=false;state.root.replaceChildren(el('p','pr-note','练习身份或数据暂不可核验，请联网刷新；原待传记录没有清空。'));}
    }}
  }
  async function home(){const homeView=body(),ownerToken=token();state.mode='home';
    const head=el('div','pr-daily-head');head.append(el('h3','pr-panel-title','每日练习'));
    button(head,'打开题库',()=>goStudent('daily-bank'),'daily-bank-open','secondary');
    state.body.append(head,el('p','pr-muted','答错后可以重试。想核对思路时，可手动查看参考答案。'));
    if(state.home.round_id){
      const round=await api('/learning/round?id='+encodeURIComponent(state.home.round_id));ensure(ownerToken);if(state.view!==homeView)return;
      state.items=round.items;state.coreRoundStage=round.stage;state.cache.roundId=round.id;
      const progress=el('p','pr-group-progress','本组进度 '+round.completed+' / '+round.total);state.body.append(progress);
      const jump=el('nav','pr-numbers');jump.setAttribute('aria-label','每日练习题号');
      round.items.forEach((item,i)=>{const b=button(jump,String(i+1),()=>openCore(i,{resume:true}));b.setAttribute('aria-label','第 '+(i+1)+' 题'+(item.state==='submitted'?'，已完成':''));});state.body.append(jump);
    }
    button(state.body,state.home?.round_id?'继续每日练习':'开始每日练习',()=>startGroup(homeView),'practice-start-group','primary');
    void showImportedOnDaily(state.body,ownerToken,homeView);
    if(catalogBrowsing()&&state.cache.last?.source==='library')button(state.body,'继续上次题库练习',async()=>{const id=state.cache.last.id;await goStudent('bank');await openBank(id,{resume:true});},'practice-resume');
  }
  async function startGroup(homeView){const t=token();let round;
      await syncAll();ensure(t);if(state.view!==homeView)return;
      if(state.home.round_id)round=await api('/learning/round?id='+encodeURIComponent(state.home.round_id));
      else round=await api('/learning/rounds',{request_id:crypto.randomUUID(),stage:'daily'});
      ensure(t);if(state.view!==homeView)return;if(!round.items?.length)throw Error('当前没有满足条件的已审定题目，没有生成虚构练习。');const status=await api('/courses/source-context',{source_kind:'learning_round',source_id:round.id});ensure(t);if(state.view!==homeView)return;state.cache.roundContext={round_id:round.id,...(coreContext(status)||{current_state:unresolvedCoreContext(status)})};state.home.round_id=round.id;state.items=round.items;state.coreRoundStage=round.stage;state.cache.roundId=round.id;
      const last=state.cache.last;let index=last?.source==='core'&&(!last.round_id||last.round_id===round.id)?round.items.findIndex(i=>i.id===last.item_id||i.session?.id===last.id):-1;
      if(index<0||(round.items[index].state!=='open'&&round.items.some(i=>i.state==='open')))index=Math.max(0,round.items.findIndex(i=>i.state==='open'));
      saveCache();await openCore(index,{resume:true});
  }
  async function restartDaily(c,v){
    const t=token(),roundId=state.cache.roundId;
    await syncAll();ensure(t);if(state.current!==c||state.view!==v)return;
    const round=await api('/learning/restart',{request_id:'ui-repeat-'+roundId,round_id:roundId});ensure(t);
    if(state.current!==c||state.view!==v)return;
    if(!round.items?.length)throw Error('暂时不能重新练习这组题，原记录未改动。');
    state.home.round_id=round.id;state.cache.roundId=round.id;state.items=round.items;state.coreRoundStage=round.stage;
    saveCache();await openCore(Math.min(c.index,state.items.length-1),{direction:'next'});
  }
  const dailyKind={choice:'选择题',fill:'填空题',written:'解答题'};
  const dailyAccept='.jpg,.jpeg,.png,.webp,.pdf,.docx';
  function dailyFileData(file){return new Promise((resolve,reject)=>{
    const reader=new FileReader();reader.onload=()=>{const value=String(reader.result||'');resolve(value.slice(value.indexOf(',')+1));};
    reader.onerror=reader.onabort=()=>reject(Error('读取文件未完成，请重新选择。'));reader.readAsDataURL(file);
  });}
  function goImported(id){return showStudent('daily-bank',new URLSearchParams({id}),'push',{focus:true});}
  function dailySource(q){return [q.source?.filename,q.source?.page?'第 '+q.source.page+' 页':''].filter(Boolean).join(' · ');}
  function importedRows(list,rows){
    for(const q of rows){
      const row=el('article','pr-item pr-imported-row'),copy=el('div');
      copy.append(el('p','pr-imported-meta',[dailyKind[q.kind]||'练习题',dailySource(q),q.has_answer?'有参考答案':'自核练习'].filter(Boolean).join(' · ')),
        el('h4','pr-rich',q.stem));
      const open=button(row,'练习这题',()=>goImported(q.id));open.dataset.dailyItem=q.id;row.prepend(copy);list.append(row);
    }
    math(list,true);
  }
  async function showImportedOnDaily(parent,t,v){
    try{
      const data=await api('/daily-bank/items');if(!alive(t)||state.view!==v||!data.items?.length)return;
      const section=el('section','pr-imported-section');section.id='daily-imported-practice';
      const head=el('div','pr-daily-head');head.append(el('h4','','已导入练习'),el('span','pr-imported-meta',data.items.length+' 道'));section.append(head);
      const list=el('div','pr-imported-list');section.append(list);importedRows(list,data.items.slice(0,6));
      if(data.items.length>6)button(section,'查看全部导入题',()=>goStudent('daily-bank'));
      parent.append(section);
    }catch(e){if(e.stale)return;/* Optional personal bank must not block the standard round. */}
  }
  async function dailyBank(){
    const v=body(),t=token();state.mode='daily-bank';const still=()=>alive(t)&&state.view===v;
    const head=el('div','pr-daily-head');head.append(el('h3','pr-panel-title','我导入的题目'));
    const add=button(head,'添加题目',()=>openIntake(),'daily-bank-add','primary');add.disabled=true;
    state.body.append(head,el('p','pr-muted','这里的题仅加入你的每日练习，不会进入教师题库或自动共享给班级。'));
    const list=el('div','pr-imported-list');state.body.append(list);button(state.body,'返回每日练习',()=>goStudent('group'),'daily-bank-return');
    let info,loadFailed=false;
    async function load(){
      list.replaceChildren(el('p','pr-muted','正在读取题库…'));
      try{const current=await api('/daily-bank/items');if(!still())return;info=current;loadFailed=false;list.replaceChildren();
        if(info.items?.length)importedRows(list,info.items);else list.append(el('p','pr-empty','还没有导入的题目。点击右上角添加题目。'));
        if(info.vision_configured===false)list.append(el('p','pr-muted','尚未配置本机识题模型，已有题目仍可练习。'));
      }catch(e){if(!still()||e.stale)return;loadFailed=true;list.replaceChildren(el('p','pr-note','暂时读不到每日练习题库。'));button(list,'重新读取',load);}
      finally{if(still())add.disabled=loadFailed;}
    }
    function openIntake(){
      if(!still())return;
      const dialog=el('dialog','pr-intake-dialog'),title=el('h3','','添加题目');title.id='daily-intake-title';dialog.setAttribute('aria-labelledby',title.id);dialog.append(title);
      const limits=info?.limits||{},bytes=limits.file_bytes||8*1024*1024;
      dialog.append(el('p','pr-muted','上传清晰照片、PDF 或 Word（.docx）。识别后先确认题面和参考答案，再加入每日练习。'));
      const line=el('div','pr-intake-input'),upload=field(line,'选择文件',{id:'daily-bank-file',type:'file'});upload.accept=dailyAccept;
      const progress=el('p','pr-imported-progress');progress.setAttribute('role','status');const results=el('div','pr-extracted');
      let waiting=false;const buttons=el('div','pr-actions');
      function busy(flag){waiting=flag;upload.disabled=flag;close.disabled=flag;extract.disabled=flag;dialog.setAttribute('aria-busy',String(flag));}
      const extract=button(buttons,'识别题目',async()=>{
        if(waiting)return;
        const file=upload.files?.[0];if(!file){progress.textContent='请先选择文件。';return;}
        if(!file.size||file.size>bytes||!/\.(?:jpeg|jpg|png|webp|pdf|docx)$/i.test(file.name)){
          progress.textContent='请选择支持的非空文件，单个不超过 '+Math.floor(bytes/(1024*1024))+' MB。';return;
        }
        busy(true);results.replaceChildren();progress.textContent='本机 AI 正在识别题目…';
        try{
          const data_b64=await dailyFileData(file);if(!still())return;
          const reply=await api('/daily-bank/extract',{filename:file.name,data_b64});if(!still())return;
          if(!reply.items?.length){progress.textContent='未识别到完整题目。请换一张更清楚的照片或文件。';return;}
          progress.textContent='识别到 '+reply.items.length+' 道题。可取消不需要的题目；没有参考答案的题可以补填。';
          const rows=[];
          for(const [index,q] of reply.items.entries()){
            const item=el('article','pr-intake-question'),pickLabel=el('label','pr-extract-pick'),pick=el('input');
            pick.type='checkbox';pick.checked=true;pickLabel.append(pick,el('strong','','第 '+(index+1)+' 道 · '+(dailyKind[q.kind]||'练习题')));item.append(pickLabel,el('p','pr-rich',q.stem));
            if(q.options?.length){const list=el('ul','pr-extracted-options');for(const o of q.options)list.append(el('li','pr-rich',o.label+'．'+o.text));item.append(list);}
            const label=q.has_answer?'参考答案（可核对修正）':'参考答案（选填）';
            const answer=q.kind==='choice'?field(item,label,{options:{'':'不设参考答案',...Object.fromEntries((q.options||[]).map(o=>[o.label,o.label]))},value:q.answer||''}):
              field(item,label,{value:q.answer||'',type:q.kind==='written'?'textarea':'text'});
            if(q.kind!=='choice')answer.maxLength=500;
            pick.addEventListener('change',()=>{answer.disabled=!pick.checked;});
            item.append(el('p','pr-imported-meta',dailySource(q)));rows.push({q,pick,answer});results.append(item);
          }
          const save=button(results,'确认加入每日练习',async()=>{
            if(waiting)return;
            const chosen=rows.filter(x=>x.pick.checked);if(!chosen.length){progress.textContent='请至少选择一道题。';return;}
            const overrides=Object.fromEntries(chosen.filter(({q,answer})=>answer.value.trim()!==(q.answer||'')).map(({q,answer})=>[q.id,answer.value.trim()]));
            busy(true);progress.textContent='正在加入每日练习…';
            try{const confirmed=await api('/daily-bank/confirm',{draft_id:reply.draft_id,item_ids:chosen.map(x=>x.q.id),answer_overrides:overrides});if(!still())return;
              dialog.close();await load();if(still())message('已加入 '+confirmed.items.length+' 道题，可在每日练习中直接打开。');
            }catch(e){if(still()&&!e.stale)progress.textContent='保存未完成：'+e.message;}
            finally{if(still()&&dialog.open)busy(false);}
          },'daily-import-confirm','primary');
          save.parentElement.classList.add('pr-extracted-ready');math(results,true);
        }catch(e){if(still()&&!e.stale)progress.textContent='识题未完成：'+e.message;}
        finally{if(still()&&dialog.open)busy(false);}
      },'daily-import-extract','primary');
      const close=button(buttons,'关闭',()=>dialog.close(),'daily-import-close');
      dialog.addEventListener('cancel',e=>{if(waiting)e.preventDefault();});dialog.addEventListener('close',()=>{dialog.remove();if(still())add.focus();},{once:true});
      dialog.append(line,buttons,progress,results);state.body.append(dialog);dialog.showModal();upload.focus();
    }
    await load();
  }
  async function dailyBankQuestion(id){
    const t=token(),v=body();state.mode='daily-bank-question';const still=()=>alive(t)&&state.view===v;
    const returned=await api('/daily-bank/item?id='+encodeURIComponent(id));if(!still())return;
    const q=returned.item;let progress=q.progress||{},answer='',busy=false,revealEvent=null,checkEvent=null;
    const card=el('article','pr-question pr-imported-question');card.dataset.questionMotion='enter';card.dataset.dailyQuestion=q.id;state.body.append(card);
    const top=el('header','pr-answer-topline');top.append(el('span','pr-imported-meta',dailyKind[q.kind]||'练习题'));
    button(top,'返回题库',()=>goStudent('daily-bank'),'daily-bank-list');card.append(top,el('h3','pr-rich',q.stem));
    const form=el('div','pr-form'),controls=el('div','pr-actions'),verdict=el('p','pr-verdict'),insight=el('div'),reference=el('section','pr-answer');
    verdict.hidden=reference.hidden=true;verdict.id='daily-bank-verdict';verdict.setAttribute('role','status');
    function reset(){delete card.dataset.attemptMotion;delete verdict.dataset.verdict;verdict.hidden=true;for(const el of form.querySelectorAll('[data-verdict]'))delete el.dataset.verdict;}
    if(q.kind==='choice'){
      const opts=el('fieldset','pr-options');opts.append(el('legend','','选择你的答案'));form.append(opts);
      for(const o of q.options||[]){
        const label=el('label','pr-option'),box=el('input');box.type='radio';box.name='daily-imported-answer';box.value=o.label;box.dataset.dailyOption=o.label;
        box.addEventListener('change',()=>{answer=o.label;reset();});
        label.append(box,el('span','pr-option-letter',o.label),el('span','pr-option-copy',o.text));opts.append(label);
      }
    }else{
      const input=field(form,'你的作答',{id:'daily-bank-answer',type:q.kind==='written'?'textarea':'text'});input.maxLength=500;
      input.addEventListener('input',()=>{answer=input.value.trim();reset();});
    }
    const check=button(controls,q.kind==='written'?'记录作答':'核对本次作答',async()=>{
      if(!answer){verdict.hidden=false;verdict.textContent='请先作答。';return;}
      if(busy)return;
      if(checkEvent&&checkEvent.answer!==answer){verdict.hidden=false;verdict.textContent='上一次回执待确认，请恢复原作答并重试。';return;}
      checkEvent??={event_id:crypto.randomUUID(),answer};busy=true;reveal.disabled=true;
      try{
        const reply=await api('/daily-bank/check',{id,...checkEvent});if(!still())return;checkEvent=null;progress=reply.progress||progress;verdict.hidden=false;
        const result=reply.correct===true?'correct':reply.correct===false?'incorrect':null;
        verdict.textContent=result==='correct'?'答对了。':result==='incorrect'?(progress.consecutive_wrong>=2?'连续答错，可以继续重试或查看参考答案。':'答错了，可以重新作答。'):'已记录本次作答，请对照参考答案或原资料自核。';
        if(result){verdict.dataset.verdict=result;card.dataset.attemptMotion=result;const opt=[...form.querySelectorAll('[data-daily-option]')].find(n=>n.value===answer);if(opt)opt.closest('label').dataset.verdict=result;}
        insight.replaceChildren();if(result==='incorrect'&&progress.assessment_event_id)dailyAssessment(insight,progress.assessment_event_id,t,v,id);
      }catch(e){if(!still()||e.stale)return;if(e.status>=400&&e.status<500)checkEvent=null;verdict.hidden=false;verdict.textContent='核对尚未完成：'+e.message;}
      finally{if(still()){busy=false;reveal.disabled=false;}}
    },'daily-bank-check','primary');
    const reveal=button(controls,'显示参考答案',async()=>{
      if(busy)return;busy=true;check.disabled=true;revealEvent??=crypto.randomUUID();
      try{
        const reply=await api('/daily-bank/reveal',{id,event_id:revealEvent});if(!still())return;
        revealEvent=null;progress=reply.progress||progress;reference.hidden=false;reference.dataset.revealing='';insight.replaceChildren();
        function revealRow(tag,text){const row=el('div','pr-reveal-row');row.append(el(tag,'pr-rich',text));return row;}
        reference.replaceChildren(revealRow('strong','参考答案'),revealRow('p',reply.answer||'本题未录入可核对的参考答案。请对照原资料。'));
        math(reference);
      }catch(e){if(!still()||e.stale)return;if(e.status>=400&&e.status<500)revealEvent=null;verdict.hidden=false;verdict.textContent='暂未读到参考答案：'+e.message;}
      finally{if(still()){busy=false;check.disabled=false;}}
    },'daily-bank-reveal');
    card.append(form,controls,verdict,insight,reference);math(card);
    if(progress.assessment_event_id)dailyAssessment(insight,progress.assessment_event_id,t,v,id);
  }
  async function loadBankItems(filters=bankQuery){
    const t=token(),v=state.view;
    const data=await api('/library/questions?'+new URLSearchParams(filters));ensure(t);
    if(v===state.view)state.bank=data.items||data.questions||[];
    return data;
  }
  async function bankList(){
    const v=body(),t=token();state.mode='bank';
    state.body.append(el('h3','pr-panel-title','自由题库'));
    const form=el('form','pr-toolbar pr-form'),term=field(form,'题目关键词',{id:'practice-search'});term.value=bankQuery.q;
    const grade=field(form,'年级',{id:'practice-grade',options:{'':'全部年级','7':'七年级','8':'八年级','9':'九年级','10':'高一','11':'高二','12':'高三'}});grade.value=bankQuery.grade;
    const type=field(form,'题型',{id:'practice-type',options:{'':'全部题型',choice:'单选',multiple_choice:'多选',judgment:'判断',fill:'填空',written:'解答'}});type.value=bankQuery.type;
    const submit=button(form,'搜索',()=>load('1'),'practice-search-submit');form.onsubmit=e=>{e.preventDefault();run(()=>load('1'));};
    const list=el('div'),count=el('p','pr-muted'),pager=el('nav','pr-bank-pager');pager.setAttribute('aria-label','题库分页');count.setAttribute('role','status');state.body.append(form,count,list,pager);
    let latest=0;
    async function load(page){
      const request=++latest,filters=filterBank(new URLSearchParams({q:term.value,grade:grade.value,type:type.value,page:String(page)}));
      submit.disabled=true;
      try{
        const data=await api('/library/questions?'+new URLSearchParams(filters));ensure(t);if(v!==state.view||request!==latest)return;
        bankQuery=filters;studentRoute('bank',bankParams(),'replace');state.bank=data.items||data.questions||[];list.replaceChildren();pager.replaceChildren();
        const last=Math.max(1,Math.ceil((data.total??state.bank.length)/(data.page_size||12)));count.textContent='共 '+(data.total??state.bank.length)+' 道题';
        if(!state.bank.length)list.append(el('p','pr-empty','没找到符合条件的题，请调整搜索。'));
        const names={choice:'单选',multiple_choice:'多选',judgment:'判断',fill:'填空',written:'解答'};
        for(const q of state.bank){const row=el('article','pr-item'),txt=el('div');txt.append(el('strong','',displayMatrix(q.stem||q.id)),el('div','pr-muted',names[q.question_type]||'练习题'));const b=button(row,'开始这题',()=>openBank(q.id));b.dataset.practiceQuestion=q.id;row.prepend(txt);list.append(row);}math(list,true);
        const prev=button(pager,'上一页',()=>load(Math.max(1,+filters.page-1)),'practice-bank-prev-page');prev.disabled=+filters.page<=1;
        pager.append(el('span','pr-muted','第 '+filters.page+' / '+last+' 页'));
        const next=button(pager,'下一页',()=>load(+filters.page+1),'practice-bank-next-page');next.disabled=+filters.page>=last;
      }finally{if(v===state.view&&request===latest)submit.disabled=false;}
    }
    await load(bankQuery.page);
  }
  async function moveOldQuestion(direction,t,v){
    const card=document.getElementById('practice-question');
    if(direction&&card&&document.documentElement.dataset.xzMotion!=='reduce'&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
      const displacement=direction==='next'?-42:42;
      const motion=card.animate([{transform:'translateX(0)',opacity:1},{transform:'translateX('+displacement+'px)',opacity:.12}],
        {duration:185,easing:'cubic-bezier(.4,0,.65,1)',fill:'forwards'});
      try{await motion.finished;}catch{/* The route can change during the transition. */}
      finally{motion.cancel();}
    }
    return alive(t)&&v===state.view;
  }
  async function openBank(id,{resume=false,routeMode='push',direction=''}={}){const t=token(),v=++state.view;if(resume){await syncAll();ensure(t);if(v!==state.view)return;}const q=await api('/library/question?id='+encodeURIComponent(id));ensure(t);if(v!==state.view)return;let context=null,sharingState='private_unqualified';const cid=selectedClass();
    if(resume){const last=state.cache.last?.source==='library'&&state.cache.last.id===id?state.cache.last:null;if(last?.source_ref&&canon(last.source_ref)!==canon(q.source_ref))throw Error('上次题面版本已变化；原待传记录保留，请从题库明确开始新版练习。');
      const status=await api('/courses/library-contexts/lookup',{source_ref:q.source_ref});ensure(t);if(v!==state.view)return;if(canon(status.authenticated_identity)!==canon(state.home.authenticated_identity))throw stale();
      if(last?.sharing_choice!=='private'){const saved=last?(last.context_ref||state.cache.contexts[canon(q.source_ref)]?.class_context_ref):null;
        if(saved){context=status.contexts.find(c=>canon(c.class_context_ref)===canon(saved))||null;sharingState=context?.current_state||'unavailable_context';}
        else if(last&&status.contexts.length===1&&!status.has_more){context=status.contexts[0];sharingState=context.current_state;}
        else if(status.contexts.length||status.has_more)sharingState='ambiguous_context';
      }
    }else if(cid){context=await command('/courses/library-contexts',{class_id:cid,source_ref:q.source_ref});ensure(t);if(v!==state.view||cid!==selectedClass())return;sharingState=context.current_state;}
    if(context)state.cache.contexts[canon(q.source_ref)]=context;
    const pending=await pendingBank(q);ensure(t);if(v!==state.view)return;const last=pending.at(-1);
    const c={source:'library',q,context,sharingState,index:state.bank?.findIndex(x=>x.id===id)??-1,chosen:last?.intent.answer??q.progress?.answer??'',pendingAnswer:!!last,checked:!last&&typeof q.progress?.correct==='boolean',paperDone:!!q.progress?.paper_attempted||!!state.cache.drafts[canon(q.source_ref)]?.paperDone};
    if(!await moveOldQuestion(direction,t,v))return;
    state.current=c;state.cache.last={source:'library',id,source_ref:q.source_ref,sharing_choice:context?'context':sharingState==='private_unqualified'?'private':'unconfirmed',context_ref:context?.class_context_ref||null};saveCache();studentRoute('answer',{source:'library',id,...bankParams()},routeMode);await renderQuestion({direction});ensure(t);if(resume&&state.current===c&&state.mode==='question')await continueLibrarySelf(c);
  }
  async function openCore(index,{resume=false,routeMode='push',direction=''}={}){const t=token(),v=++state.view,item=state.items[index];if(!item)return;let s=item.session?await api('/learning/session?id='+encodeURIComponent(item.session.id)):await api('/learning/sessions',{request_id:'ui-item-'+item.id,item_id:item.id});ensure(t);if(v!==state.view)return;
    s=await api('/learning/session?id='+encodeURIComponent(s.id));ensure(t);if(v!==state.view)return;
    const status=await api('/courses/source-context',{source_kind:'learning_session',source_id:s.id});ensure(t);if(v!==state.view)return;item.session=s;const context=coreContext(status);
    const [pending,selectionPending,selection]=await Promise.all([pendingCore(s),state.selections.list(s),s.state==='open'&&isObjective(s.question)?selectionHistory(s):null]);ensure(t);if(v!==state.view)return;
    const draft=state.cache.drafts[s.id+':'+s.question_ref.content_hash],latest=selection?.items.at(-1),serverDraft=latest&&(!s.progress?.has_attempt||latest.legacy_client_seq_at_receipt>=s.last_client_seq)?latest.input?.answer:undefined;
    const chosen=s.state==='open'?(selectionPending.at(-1)?.intent.answer??draft?.answer??pending.at(-1)?.event.payload.answer??serverDraft??s.progress?.user_answer??''):s.progress?.user_answer??'';
    const c={source:'core',s,context,sharingState:context?.current_state||unresolvedCoreContext(status),index,chosen,selectionSeq:selection?.next_client_seq,pendingAnswer:!!pending.length,checked:!!s.progress?.has_attempt&&!pending.length,paperDone:!!s.progress?.has_attempt||!!pending.length||!!draft?.paperDone};if(!await moveOldQuestion(direction,t,v))return;state.current=c;state.cache.last={source:'core',id:s.id,item_id:item.id,round_id:state.cache.roundId,question_ref:s.question_ref};saveCache();studentRoute('answer',{source:'core',id:item.id,round:state.cache.roundId},routeMode);await renderQuestion({direction});ensure(t);if(resume&&state.current===c&&state.mode==='question')await continueCoreSelf(c);}
  async function answerContent(c){if(c.source==='library')return c.q.progress?.revealed?{answer:c.q.answer,explanation:c.q.explanation,media:c.q.media}:null;
    if(!c.s.progress?.revealed)return null;return LearningOffline.grantedContent(owner(),c.s,'answer');}
  function dailyAssessment(panel,eventId,t,v,bankId=null){
    if(!eventId)return;const status=el('p','pr-daily-diagnosis');status.setAttribute('role','status');panel.append(status);
    function draw(data){
      if(!alive(t)||state.view!==v)return;
      const skills=Array.isArray(data?.suggestions)?data.suggestions.map(row=>row.label||row.skill_id).filter(Boolean):[];
      status.textContent=data?.state==='ready'&&skills.length?'AI 建议复习：'+skills.join('、')+'。这是练习线索，不是掌握结论。':['ready','insufficient_evidence'].includes(data?.state)?'AI 暂无足够证据定位薄弱知识点。':data?'错题已记录，暂未取得 AI 分析。':'已记录连续答错，正在分析可能的薄弱知识点…';
    }
    draw(null);
    const key=(bankId||'core')+':'+eventId;
    if(!dailyAssessments.has(key)){
      const request=bankId?api('/daily-bank/assessment',{id:bankId,event_id:eventId}):api('/learning/daily-assessment',{event_id:eventId});
      dailyAssessments.set(key,request.catch(()=>({state:'unavailable'})));
    }
    void dailyAssessments.get(key).then(draw);
  }
  async function renderQuestion({direction='',reveal:animateReveal=false,feedbackMotion=false}={}){const c=state.current;if(!c)return;state.mode='question';const t=token(),v=body(),q=c.source==='library'?c.q:c.s.question,ref=c.source==='library'?c.q.source_ref:c.s.question_ref;
    const daily=c.source==='core'&&(c.s.daily_practice===true||!!c.s.daily_retry),dailySurface=daily||c.source==='core'&&state.coreRoundStage==='daily';
    const card=el('article','pr-question');card.id='practice-question';card.dataset.questionId=ref.question_id;card.dataset.source=c.source;
    if(direction||!c.presented)card.dataset.questionMotion=direction||'enter';c.presented=true;state.body.append(card);
    const topline=el('header','pr-answer-topline'),greeting=el('p','pr-source',(c.source==='library'?'自由题库':'每日练习')+' · 题面版本 '+ref.content_hash.slice(0,10));
    topline.append(greeting);button(topline,c.source==='library'?'返回题库':'返回每日练习',()=>goStudent(c.source==='library'?'bank':'group'),'practice-return');card.append(topline);
    const frame=el('div','pr-answer-layout'),reading=el('section','pr-reading'),interact=el('section','pr-interact');
    reading.setAttribute('aria-label','题干');interact.setAttribute('aria-label','作答区');frame.append(reading,interact);card.append(frame);
    reading.append(el('h3','pr-math-stem',displayMatrix(q.stem,true)));
    media(reading,c,(q.media||[]).filter(m=>c.source==='library'?m.role==='question':m.owner==='stem'));
    const cid=c.context?.class_id,sharing=el('p','pr-muted');sharing.id='practice-sharing-state';sharing.dataset.state=c.sharingState||c.context?.current_state||'private_unqualified';
    const coreUnknown='当前无法确认每日练习的共享范围；后端仍按本次练习的原始授权核验，不会改写原关联。';
    const sharingLabels={active:'本次原关联：'+selectedName(cid)+'；后续记录按原授权共享，批改和知识点仍待教师复核。',revoked:'自动共享已撤回；新的操作继续作为个人练习，原待传记录不改写。',inactive_binding:'原关联：'+selectedName(cid)+'；当前师生关系已失效，不向原教师新增共享。',source_unavailable:'原关联：'+selectedName(cid)+'；来源依据暂不可核验，不宣称教师已收到。',unverified:'当前共享状态待联网核验；待传记录保留原始选择。',ambiguous_context:c.source==='core'?coreUnknown:'原关联存在多项，尚未重新确认；新的操作暂不自动共享。',unavailable_context:c.source==='core'?coreUnknown:'原共享依据暂不可核验；新的操作暂不自动共享。'};sharing.textContent=sharingLabels[sharing.dataset.state]||'个人练习；不会因后来选择班级而追溯自动共享。';reading.append(sharing);
    const sync=el('p','pr-sync');sync.id='practice-sync';sync.dataset.pending='0';sync.setAttribute('role','status');sync.hidden=true;reading.append(sync);
    const compactAnswer=value=>Array.isArray(value)?value.join(''):value??'';
    const objective=isObjective(q);const terminal=c.source==='core'&&c.s.state!=='open';const coreDraftChanged=c.source==='core'&&objective&&compactAnswer(c.chosen)!==compactAnswer(c.s.progress?.user_answer);if(c.source==='core'&&objective)c.checked=!!c.s.progress?.has_attempt&&!c.pendingAnswer&&!coreDraftChanged;
    const result=c.pendingAnswer||coreDraftChanged?null:c.source==='library'?c.q.progress?.correct:c.s.feedback?.correct;
    if(feedbackMotion&&typeof result==='boolean')card.dataset.attemptMotion=result?'correct':'incorrect';
    if(objective){const options=el('fieldset','pr-form pr-options');options.append(el('legend','','选择你的答案'));options.disabled=terminal||c.pendingAnswer||(c.checked&&(!daily||result===true));for(const option of q.options||[]){const l=el('label','pr-option'),input=el('input');input.type=q.question_type==='multiple_choice'?'checkbox':'radio';input.name='practice-answer';input.value=option.id;input.dataset.practiceOption=option.id;input.checked=Array.isArray(c.chosen)?c.chosen.includes(option.id):String(c.chosen).includes(option.id);input.disabled=terminal;
      if(input.checked&&typeof result==='boolean')l.dataset.verdict=result?'correct':'incorrect';
      input.onchange=()=>{c.chosen=[...options.querySelectorAll('input:checked')].map(n=>n.value).join('');const chosen=copy(c.chosen);c.checked=false;
        delete card.dataset.attemptMotion;for(const o of options.querySelectorAll('[data-verdict]')){delete o.dataset.verdict;o.querySelector('.pr-option-mark')?.remove();}
        state.cache.drafts[sourceKey(c)]={answer:chosen};try{saveCache();}catch(e){message('本机选择暂未保存，请检查存储后重试。',true);}
        const next=card.querySelector('#practice-next'),verdict=card.querySelector('#practice-verdict'),submit=card.querySelector('#practice-check');
        if(next)next.disabled=true;if(submit)submit.disabled=terminal||c.pendingAnswer||!chosen.length;
        if(verdict){delete verdict.dataset.verdict;verdict.textContent='';verdict.hidden=true;}
        if(c.source==='library')run(()=>schedule(()=>bankEvent(c,'draft',{answer:chosen})));else run(()=>schedule(()=>selectCore(c,chosen)));};const label=el('span','pr-option-letter',option.id),optionText=el('span','pr-option-copy',option.text);
      l.append(input,label,optionText);if(c.source==='core')media(optionText,c,(q.media||[]).filter(m=>m.owner==='option:'+option.id));
      if(l.dataset.verdict){const mark=el('span','pr-option-mark',l.dataset.verdict==='correct'?'✓':'×');mark.setAttribute('aria-hidden','true');l.append(mark);}
      options.append(l);}interact.append(options);}
    else interact.append(el('p','pr-note','请在纸上完成本题。显示答案与四档自评只记录练习过程，不代表教师判分或独立掌握。'));
    const controls=el('div','pr-actions');interact.append(controls);const verdict=el('p','pr-verdict');verdict.id='practice-verdict';verdict.setAttribute('role','status');if(typeof result==='boolean')verdict.dataset.verdict=result?'correct':'incorrect';interact.append(verdict);
    const retry=c.s?.daily_retry;
    verdict.textContent=typeof result==='boolean'?(daily?(result?'答对了。':(retry?.consecutive_wrong>=2?'连续答错，可能还没理解这道题。可以继续重试或查看参考答案。':retry?.familiarity==='unfamiliar'?'这题还不熟悉，可以重新选择。':'答错了，可以重新选择。')):(result?'本次核对与参考答案一致。':'本次核对需核对、巩固；不是教师已发布评分。')):'';
    verdict.hidden=!verdict.textContent;
    if(daily&&result===false&&retry?.assessment_event_id)dailyAssessment(interact,retry.assessment_event_id,t,v);
    if(objective){const b=button(controls,c.source==='core'&&c.s.mode==='check'?'提交本题并核对':'核对本次作答',async()=>{const chosen=copy(c.chosen);if(!chosen?.length)throw Error('请先选择答案。');const options=card.querySelector('fieldset');options.disabled=true;
      try{
        const answer=c.source==='core'&&q.question_type==='multiple_choice'&&!Array.isArray(chosen)?Array.from(chosen):chosen;
        await schedule(()=>c.source==='library'?bankEvent(c,'check',{answer:chosen}):c.s.mode==='check'?coreCheck(c,answer):coreEvent(c,'attempt',{answer}));
        c.checked=!c.pendingAnswer&&(c.source==='library'?typeof c.q.progress?.correct==='boolean':!!c.s.progress?.has_attempt&&(c.s.mode!=='check'||c.s.state==='finished'));
        if(state.current!==c||state.view!==v)return;
        if(state.current===c&&state.view===v)await renderQuestion({feedbackMotion:true});
      }finally{if(state.current===c&&state.view===v)options.disabled=c.pendingAnswer||terminal||c.checked&&(!daily||c.s.feedback?.correct===true);}},'practice-check','primary');b.disabled=terminal||c.pendingAnswer||c.checked;}
    else{const done=button(controls,'我已在纸上作答',async()=>{await schedule(()=>c.source==='library'?bankEvent(c,'paper_attempt'):coreEvent(c,'attempt',{answer:''}));c.paperDone=true;state.cache.drafts[sourceKey(c)]={paperDone:true};saveCache();if(state.current===c&&state.view===v)await renderQuestion();},'practice-paper-done');done.disabled=c.paperDone||terminal;}
    const revealed=c.source==='core'?c.s.progress?.revealed:c.q.progress?.revealed;
    const reveal=button(controls,'显示参考答案',async()=>{
      if(!daily&&!objective&&!c.paperDone)throw Error('请先完成纸上作答。');
      const available=dailySurface&&await answerContent(c);
      if(!available)await schedule(()=>c.source==='library'?bankEvent(c,'reveal'):coreEvent(c,'reveal_request',{}));
      if(state.current===c&&state.view===v){c.showAnswer=true;await renderQuestion({reveal:true});}
    },'practice-reveal');
    reveal.disabled=!daily&&((c.source==='core'&&c.s.mode==='check'&&c.s.state==='open')||(!objective&&!c.paperDone));
    const content=(!dailySurface||c.showAnswer)?await answerContent(c):null;ensure(t);if(v!==state.view)return;
    reveal.hidden=dailySurface?!!content:!!revealed;
    if(dailySurface&&terminal&&!daily)button(controls,'重练本组',()=>restartDaily(c,v),'practice-repeat');
    if(content){const block=el('section','pr-answer');
      if(animateReveal)block.dataset.revealing='';
      const row=(tag,text)=>{const fold=el('div','pr-reveal-row');fold.append(el(tag,'',text));block.append(fold);};
      row('strong','参考答案（来源版本已保留）');
      row('p',Array.isArray(content.answer)?content.answer.join('、'):content.answer||'');
      if(content.explanation)row('p',content.explanation);
      media(block,c,(content.media||[]).filter(m=>c.source==='library'?m.role!=='question':true));interact.append(block);
      if(!objective&&c.paperDone){const pendingSelf=c.source==='core'?await coreContinuation(c):await libraryContinuation(c);ensure(t);if(v!==state.view)return;const choices=el('div','pr-ratings');for(const [level,label] of Object.entries(ratings)){const b=button(choices,label,async()=>{if(c.ratingBusy)return;c.ratingBusy=true;for(const n of choices.querySelectorAll('button'))n.disabled=true;
          try{await schedule(async()=>{if(c.source==='library')await bankEvent(c,'rate',{rating:level},{auto_continue:true});else{const key=owner(),session=copy(c.s);await persist(()=>LearningOffline.completeSelf(key,session,level));ensure(t);await syncAll();c.s=await api('/learning/session?id='+encodeURIComponent(c.s.id));ensure(t);}});
            if(c.source==='library'){if(state.current===c&&state.view===v){await renderQuestion();await continueLibrarySelf(c);}}
            else if(state.current===c&&state.view===v){await renderQuestion();await continueCoreSelf(c);}
          }finally{c.ratingBusy=false;}
        });b.dataset.practiceRating=level;b.disabled=!!pendingSelf||(c.source==='core'?!!c.s.progress?.has_self_report:!!c.q.progress?.rating);}interact.append(choices);if(pendingSelf&&!['accepted','confirmed'].includes(pendingSelf.state))interact.append(el('p','pr-note','自评和完成记录已保存在本机，待后端确认后继续；不是已批改或已掌握。'));}}
    const details=el('details');details.append(el('summary','','思路与解题过程'));const notes=el('p','pr-muted','可以先自己推理，再按需查看提示。提示使用会单独留痕。');details.append(notes);
    if(c.source==='core'){const hint=button(details,'查看第一步提示',async()=>{await schedule(()=>coreEvent(c,'hint_request',{level:1}));const granted=await LearningOffline.grantedContent(owner(),c.s,'hint',1);ensure(t);if(state.current!==c||v!==state.view)return;if(granted){showHint(granted);details.open=true;}else message('尚未获准显示提示；原记录已保留，请核对任务发布规则。');},'practice-hint');hint.disabled=c.s.mode==='check'&&c.s.state==='open';
      function showHint(granted){notes.id='practice-hint-content';notes.textContent=granted.text;media(details,c,granted.media);math(notes);}
      const granted=await LearningOffline.grantedContent(owner(),c.s,'hint',1);ensure(t);if(v!==state.view)return;if(granted)showHint(granted);else if(hint.disabled)notes.textContent='本次测验尚未提交，提交后才可按发布规则查看提示。';
    }else details.append(el('p','pr-muted','题库解析在显示答案后提供；尚未接入AI讲解。'));interact.append(details);
    const nav=el('div','pr-actions');button(nav,'上一题',()=>previous(c),'practice-previous').disabled=c.index<=0;const next=button(nav,'下一题',()=>nextQuestion(c,false),'practice-next');next.disabled=c.source==='core'?c.s.state==='open'&&(objective?!c.checked:true):objective?!c.checked:!c.q.progress?.rating;interact.append(nav);
    const numbers=el('nav','pr-numbers');numbers.setAttribute('aria-label','练习题号');const list=c.source==='library'?(state.bank||[]):state.items;list.forEach((item,i)=>{const direction=i>c.index?'next':'previous';const b=button(numbers,String(i+1),()=>i===c.index?null:c.source==='library'?openBank(item.id,{direction}):openCore(i,{direction}));b.setAttribute('aria-current',String(i===c.index));});reading.append(numbers);
    if(c.source==='library'&&c.context?.current_state==='active')button(reading,'停止本题自动共享',async()=>{const r=await command('/courses/library-contexts/revoke',{class_context_ref:c.context.class_context_ref,reason:'学生在练习界面主动停止本题后续自动班级共享。'});c.context={...c.context,current_state:r.current_state};c.sharingState=r.current_state;state.cache.contexts[canon(c.q.source_ref)]=c.context;saveCache();if(state.current===c&&state.view===v){await renderQuestion();message('自动共享已撤回，已保存的个人作答仍保留。');}},'practice-revoke-context');
    math(card);const n=(await pendingLists()).reduce((sum,items)=>sum+items.length,0);ensure(t);if(v===state.view)syncNode(n);
  }
  async function nextQuestion(c,auto){if(state.current!==c)return;const view=state.view,t=token(),box=state.box,continuation=c.source==='core'?await coreContinuation(c):await libraryContinuation(c);ensure(t);if(state.current!==c||state.view!==view)return;if(c.source==='core'&&!auto&&c.s.state==='open'){await coreEvent(c,'finish',{});if(state.current!==c||state.view!==view)return;if(c.s.state==='open'){message('完成记录已保存本机，联网确认后继续。');return;}}
    if(c.source==='library'){const list=state.bank||[],i=c.index<0?0:c.index+1,nextId=i<list.length?list[i].id:auto&&list.length>1?list[0].id:null;let moved=false;
      if(nextId){await openBank(nextId,{direction:'next'});moved=state.current!==c&&state.current?.source==='library'&&state.current.q.source_ref.question_id===nextId&&state.mode==='question';}
      else{body();state.mode='complete';state.body.append(el('p','pr-note','本轮已到最后一题。'));moved=true;}ensure(t);if(moved&&continuation?.state==='confirmed'&&c.q.progress?.rating)await persist(()=>box.continued(continuation));}
    else{let moved=false;if(c.index+1<state.items.length){await openCore(c.index+1,{direction:'next'});moved=state.current?.source==='core'&&state.current.index===c.index+1;}else{body();state.mode='complete';state.body.append(el('p','pr-note','本组已完成；这表示练习已提交，不代表整个章节已经掌握。'));const actions=el('div','pr-actions');state.body.append(actions);button(actions,'返回每日练习',()=>goStudent('group'));moved=true;}ensure(t);if(moved&&continuation?.state==='accepted'&&c.s.progress?.has_self_report)await persist(()=>LearningOffline.continued(continuation));}}
  async function previous(c){if(c.source==='library'){const list=state.bank||[];if(c.index>0)await openBank(list[c.index-1].id,{direction:'previous'});}else if(c.index>0)await openCore(c.index-1,{direction:'previous'});}
  function openMap(cid,sid,skill,onReturn){const cl=state.classes.find(c=>c.id===cid);if(!cl?.scope_id)throw Error('当前班级范围不可核验，没有切换到其他班级。');const selection={classId:cid,learnerId:sid,nodeId:'skill:'+cl.scope_id+':'+skill,onReturn};if(actor()?.role==='student')return showStudent('knowledge',new URLSearchParams(),'push',{focus:true,selection});mapRequest={token:token(),selection};document.getElementById('knowledge-nav')?.click();document.getElementById('workflow-root')?.scrollIntoView({block:'start'});}
  async function showFeedback(cid,observation_ref){if(actor()?.role==='student'&&document.documentElement.dataset.studentPractice!=='history')return showStudent('history',new URLSearchParams(),'push',{focus:true,feedback:[cid,observation_ref]});const v=body(),t=token(),result=await api('/assessments/feedback',{class_id:cid,observation_ref});ensure(t);if(v!==state.view)return;
    const area=el('section','pr-feedback');state.body.append(area);if(result.state!=='released')area.textContent='教师尚未发布复核反馈，不把待复核内容当作错误。';
    else{const mark=result.assessment,score=el('h3','',mark.score===null?'待复核':mark.score+' / '+mark.max_score);score.id='practice-feedback-score';area.append(score,el('p','',mark.teacher_comment||''),el('p','pr-muted','依据教师已发布反馈；本次并非独立掌握证据。'));
      const names=Object.fromEntries(state.meta.catalog.skills.map(s=>[s.id,s.title]));area.append(el('p','','教师确认的主要知识点：'+(names[mark.primary_skill]||mark.primary_skill)));
      for(const criterion of mark.rubric.criteria){const value=mark.criteria_scores?.find(s=>s.criterion_id===criterion.criterion_id)?.score;area.append(el('p','',criterion.description+'：'+(value??'待复核')+' / '+criterion.points));}
      if(result.current_evidence_eligible)button(area,'查看对应知识节点',()=>openMap(cid,actor().id,mark.primary_skill,()=>showFeedback(cid,observation_ref)),'practice-feedback-map');else area.append(el('p','pr-muted','这份历史反馈仍可查看；当前不计入班级导图和后续拟卷依据。'));
    }button(state.body,'返回作答记录',history,'practice-feedback-history');math(area);
  }
  async function openPracticeEvidence(e,cid,sid){if(!e.source_observation_ref)throw Error('缺少原练习依据，没有打开其他任务。');const t=token();
    if(actor()?.role==='teacher'){const detail=await api('/assessments/review',{class_id:cid,learner_id:sid,observation_ref:e.source_observation_ref});ensure(t);await review(cid,sid,detail.observation);}
    else{if(sid!==actor()?.id)throw stale();await showFeedback(cid,e.source_observation_ref);}state.root?.scrollIntoView({block:'start'});
  }
  async function history(){const v=body(),t=token();state.mode='history';
    const local=el('section','pr-local-recovery'),records=el('div');local.id='practice-local-recovery';local.hidden=true;
    state.body.append(el('h3','pr-panel-title','原始作答与教师反馈'),local,records);
    const recovery=pendingView(local).catch(e=>{
      if(alive(t)&&v===state.view&&!e.stale){local.hidden=false;local.replaceChildren(el('p','pr-note','暂时无法核对本机待传记录，原作答没有被清除。'));}
    });
    let data;
    try{data=await api('/evidence/records?limit=100');}catch(e){
      if(alive(t)&&v===state.view&&!e.stale)records.append(el('p','pr-note','暂时无法读取作答历史，联网后可重试。'));
      await recovery;return;
    }
    ensure(t);if(v!==state.view)return;
    if(!data.items.length)records.append(el('p','pr-empty','还没有练习记录。先完成一道题，再回来查看。'));
    for(const row of data.items){const item=el('article','pr-item'),text=el('div');text.append(el('strong','',kinds[row.source_event_kind]||row.source_event_kind),el('div','pr-muted',row.question_ref.question_id+' · '+row.source_kind));item.append(text);
      for(const shared of row.shared_classes||[]){const b=button(item,'查看 '+shared.class_name+' 的反馈',()=>showFeedback(shared.class_id,row.observation_ref));b.dataset.practiceFeedback=shared.class_id;}
      records.append(item);}await recovery;
  }
  async function pendingView(panel=null){const v=panel?state.view:body(),t=token(),student=actor()?.role==='student';if(!panel)state.mode='pending';
    const [core,bank,selections]=student?await pendingLists():[[],[],[]];ensure(t);if(v!==state.view)return;
    const commands=savedCommands(),check_pairs=student?coreCheckPairs().map(r=>r.pair):[];
    const root=panel||state.body,hasRecords=core.length+bank.length+selections.length+commands.length+check_pairs.length>0;
    if(panel){root.replaceChildren();root.hidden=!hasRecords;root.dataset.ready='true';}
    if(!hasRecords){if(!panel)root.append(el('p','pr-empty','当前身份没有待传记录。'));return;}
    root.append(el('h4','pr-panel-title',panel?'还有作答未同步':'待同步记录'),el('p','pr-muted','原编号、顺序、题面版本和共享选择会保留。请用原账号继续。'));
    if(bank.length&&!catalogBrowsing())root.append(el('p','pr-note','自由浏览已关闭。旧题库待传原文可下载，不再自动提交。'));
    const refresh=async fn=>{await fn();ensure(t);if(v===state.view)await pendingView(panel);};
    const actions=el('div','pr-actions');if(student)button(actions,'重试同步',()=>refresh(syncAll),'practice-retry');button(actions,'下载原始待传记录',()=>{const file=new Blob([JSON.stringify({schema_version:1,identity:state.identity||{account_id:actor().id},core,library:bank,selections,commands,check_pairs},null,2)],{type:'application/json'}),u=URL.createObjectURL(file);urls.add(u);const a=el('a');a.href=u;a.download='循知-原始待传记录.json';a.click();},'practice-export-pending');root.append(actions);
    for(const r of [...core,...bank,...selections]){const item=el('article','pr-item'),selection=!!r.intent?.session_id;item.dataset.practicePending=selection?'selection':'true';const details=el('details');details.append(el('summary','',(selection?'选项变更 · ':'')+(r.state==='attention'||r.state==='conflict'?'需要核对，原文保留':'等待后端确认')),el('pre','',JSON.stringify(r.event||r.intent,null,2)));item.append(details);if(r.failure?.code)item.append(el('p','pr-muted',r.failure.code));if(r.intent&&(selection||catalogBrowsing()))button(item,'核对后原样重试',()=>refresh(async()=>{if(selection){await state.selections.flush({id:r.intent.session_id,question_ref:r.intent.question_ref},{retryBlocked:true});ensure(t);await syncAll();}else await state.box.flush(r.intent.source_ref,{retryBlocked:true});}));root.append(item);}
    const commandLabels={'/courses/rounds':'创建班级关联练习','/courses/library-contexts':'关联班级题库练习','/courses/library-contexts/revoke':'撤回题库共享','/assessments/draft':'教师复核草稿','/assessments/release':'发布教师反馈'};
    for(const record of commands){const item=el('article','pr-item'),details=el('details'),note=el('p','pr-note');item.dataset.practicePending='command';details.append(el('summary','',commandLabels[record.path]+' · 原操作待核对'),el('pre','',JSON.stringify(record,null,2)));item.append(details,note);
      const b=button(item,'核对原操作',async()=>{try{await executeSaved(record,{checkFirst:true,recover:true});ensure(t);if(v===state.view){await pendingView(panel);message('已按当前权限核对原操作，没有新增编号。');}}
        catch(e){ensure(t);if(v===state.view)note.textContent=e.code==='command_superseded'?e.message:'原操作暂不能确认；请核对当前权限和版本，原文仍可下载。';}});b.dataset.practiceCommandReconcile='true';root.append(item);}
    if(check_pairs.length)root.append(el('p','pr-note','有 '+check_pairs.length+' 份原提交检查尚待写入本机队列，可重试或下载。'));
  }
  async function teacher(){const v=body(),t=token();state.mode='teacher';const cid=selectedClass();if(!cid){state.body.append(el('p','pr-empty','先创建或选择一个班级，再查看绑定学生的练习。'));return;}
    const members=await state.ctx.api('/classes/'+cid+'/members');ensure(t);if(v!==state.view)return;const tools=el('div','pr-toolbar pr-form'),student=field(tools,'选择本班学生',{id:'practice-student',options:{'':'请选择学生',...Object.fromEntries(members.items.map(s=>[s.student_id,s.display_name]))}});button(tools,'读取共享练习',load,'practice-load-records');state.body.append(tools);const list=el('div');state.body.append(list);
    async function load(){if(!student.value)throw Error('请选择当前绑定的学生。');const rows=await api('/evidence/teacher-records?'+new URLSearchParams({class_id:cid,learner_id:student.value,limit:'100'}));ensure(t);if(v!==state.view)return;list.replaceChildren();
      if(!rows.items.length)list.append(el('p','pr-empty','没有当前获授权的练习记录；未共享、已撤回或旧绑定记录不会出现在这里。'));
      for(const row of rows.items){const item=el('article','pr-item'),txt=el('div');txt.append(el('strong','',row.question.stem),el('p','pr-muted',kinds[row.source_event_kind]||row.source_event_kind));item.append(txt);
        if(['attempt','check','paper_attempt'].includes(row.source_event_kind)){const b=button(item,'复核这次作答',()=>review(cid,student.value,row));b.dataset.practiceReview=row.observation_ref.id;}list.append(item);}math(list);}
  }
  async function review(cid,sid,row){const v=body(),t=token();state.current={row};const target={class_id:cid,learner_id:sid,observation_ref:row.observation_ref};const [detail,session,taxonomy]=await Promise.all([api('/assessments/review',target),state.ctx.api('/session'),state.ctx.api('/workflow/knowledge/classes/'+cid+'/types')]);ensure(t);if(v!==state.view)return;state.csrf=session.csrf;
    if(!await currentTeacherReview(target,detail.grant_ref,t,v)||!alive(t)||v!==state.view)return;
    state.body.append(el('h3','pr-panel-title','核对原始作答，再发布反馈。'),el('div','pr-rich',detail.question.stem),el('p','pr-note','学生原始作答：'+(row.input?.answer||'纸上完成声明，尚未提交可评分的作答内容。')));
    if(row.source_kind==='learning_v1'&&row.source_session_id&&isObjective(detail.question)){
      const selections=el('details');selections.append(el('summary','','选项变更记录（不计分）'));state.body.append(selections);
      try{const records=await api('/selections/teacher-history?'+new URLSearchParams({...{class_id:cid,learner_id:sid},session_id:row.source_session_id}));ensure(t);if(v!==state.view)return;
        for(const item of records.items){const answer=item.input.answer,line=el('p','pr-muted','第 '+item.client_seq+' 次选择：'+(answer||'清空选项'));line.dataset.practiceCoreSelection=answer;selections.append(line);}if(!records.items.length)selections.append(el('p','pr-muted','没有可显示的选项变更记录。'));
      }catch(e){ensure(t);if(v!==state.view)return;selections.append(el('p','pr-muted','当前无法核验选项变更记录。'));}}
    const reference=el('details');reference.append(el('summary','','来源参考答案（冻结版本，仍需教师核对）'),el('p','pr-rich',Array.isArray(detail.reference.answer)?detail.reference.answer.join('、'):detail.reference.answer||''),el('p','pr-rich',detail.reference.explanation||''));state.body.append(reference);
    const images=detail.reference.media||[];await teacherMedia(state.body,target,detail.grant_ref,images.filter(m=>m.role==='question'||m.owner==='stem'||m.owner?.startsWith('option:')),t,v);ensure(t);if(v!==state.view)return;
    await teacherMedia(reference,target,detail.grant_ref,images.filter(m=>m.role==='solution'||m.owner&&!m.owner.startsWith('option:')&&m.owner!=='stem'),t,v);ensure(t);if(v!==state.view)return;
    let currentDraft=detail.draft_ref,published=detail.published_ref;const old=detail.draft?.observation_ref?.digest===row.observation_ref.digest?detail.draft:null;
    const form=el('form','pr-form');form.onsubmit=e=>e.preventDefault();const grid=el('div','pr-grid');form.append(grid);const skills=state.meta.catalog.skills;
    const primary=field(grid,'本次确认的主要知识点',{id:'practice-primary-skill',options:{'':'请选择已核对的知识点',...Object.fromEntries(skills.map(s=>[s.id,s.title]))},value:old?.primary_skill||''});
    const related=el('details');related.append(el('summary','','本题涉及的相关知识点（教师确认）'),el('p','pr-muted','相关知识点用于说明题目内容；本次成绩只归入主要知识点，不重复计算独立学习成果。'));const relatedChecks=skills.map(s=>{const n=check(related,s.title);n.dataset.practiceRelated=s.id;n.checked=(old?.related_skills||[primary.value]).includes(s.id);return n;});form.append(related);
    const questionType=field(grid,'数学题型（仅显示本班已确认关联）',{id:'practice-question-type',options:{'':'待确认'},value:''});
    function mappingOptions(selected){questionType.replaceChildren();const empty=el('option','','待确认（不是选择／填空等作答格式）');empty.value='';questionType.append(empty);for(const type of taxonomy.types.filter(t=>t.skill_ids.includes(primary.value))){const o=el('option','',type.title);o.value=type.id;questionType.append(o);}questionType.value=[...questionType.options].some(o=>o.value===selected)?selected:'';for(const c of relatedChecks){c.disabled=c.dataset.practiceRelated===primary.value;if(c.disabled)c.checked=true;}}
    mappingOptions(old?.question_type_id||'');primary.onchange=()=>mappingOptions(questionType.value);
    const maximum=field(grid,'本题总分',{id:'practice-grade-maximum',type:'number',value:old?.max_score??2}),family=field(grid,'已确认题族ID（不确定留空）',{id:'practice-family',value:old?.family_id||''});
    const criteria=el('div');form.append(criteria);let rows=[];
    function criterion(c,score){const line=el('div','pr-criteria');const description=field(line,'评分点说明',{type:'textarea',value:c.description}),points=field(line,'分值',{type:'number',value:c.points}),value=field(line,'本次得分',{id:'practice-grade-score-'+c.criterion_id,type:'number',value:score??''});value.min='0';value.step='any';rows.push({id:c.criterion_id,description,points,value});criteria.append(line);}
    for(const c of old&&detail.draft_rubric?.criteria||[{criterion_id:'final',description:'核对本题实际作答和必要过程，按符合程度给分。',points:Number(maximum.value)}])criterion(c,old?.criteria_scores?.find(s=>s.criterion_id===c.criterion_id)?.score);
    button(form,'添加评分点',()=>{let n=rows.length;while(rows.some(r=>r.id==='step-'+n))n++;criterion({criterion_id:'step-'+n,description:'',points:1},null);},'practice-add-criterion');
    const comment=field(form,'给学生的反馈',{id:'practice-teacher-comment',type:'textarea',value:old?.teacher_comment||''}),reason=field(form,'本次复核／修改依据（仅教师可见）',{id:'practice-review-reason',type:'textarea'});
    if(!row.input?.answer)for(const c of rows){c.value.disabled=true;c.value.placeholder='待提交作答';}
    const status=el('p','pr-note',published?'当前已有已发布反馈；新草稿不会覆盖它。':'尚未发布反馈');status.id='practice-release-state';form.append(status);
    button(form,'保存复核草稿',async()=>{if(!primary.value)throw Error('请先明确选择并核对本题的主要知识点；不默认推断映射。');const scores=rows.every(c=>c.value.value!=='')?rows.map(c=>({criterion_id:c.id,score:Number(c.value.value)})):null;
      const data={...target,expected_grant_ref:detail.grant_ref,expected_draft_ref:currentDraft,expected_release_ref:published,
        mapping:{skills:[primary.value,...relatedChecks.filter(c=>c.checked&&c.dataset.practiceRelated!==primary.value).map(c=>c.dataset.practiceRelated)],primary_skill:primary.value,question_type_id:questionType.value||null,family_id:family.value||null},
        rubric:{max_score:Number(maximum.value),criteria:rows.map(c=>({criterion_id:c.id,points:Number(c.points.value),description:c.description.value}))},criteria_scores:scores,
        teacher_comment:comment.value,review_reason:reason.value};const saved=await command('/assessments/draft',data,row.practice_instance_id);ensure(t);if(v!==state.view)return;currentDraft=saved.draft_ref;status.textContent='批改已保存，尚未发布';release.disabled=!confirm.checked;},'practice-save-review','primary');
    const confirm=check(form,'我已核对本题作答、知识点与评分依据，确认发布当前版本。','practice-release-confirm');
    const release=button(form,'发布当前反馈',async()=>{if(!confirm.checked||!currentDraft)throw Error('请先保存草稿并明确确认。');const r=await command('/assessments/release',{...target,expected_grant_ref:detail.grant_ref,expected_draft_ref:currentDraft,expected_release_ref:published,confirmed:true},row.practice_instance_id);ensure(t);if(v!==state.view)return;published=r.grading_ref;status.textContent='反馈已发布';confirm.checked=false;release.disabled=true;},'practice-publish','primary');release.disabled=true;confirm.onchange=()=>{release.disabled=!confirm.checked||!currentDraft;};state.body.append(form);
    const actions=el('div','pr-actions');button(actions,'前往错题巩固拟卷',async()=>{if(window.ICTWorkflow?.openPersonalRemedial)await ICTWorkflow.openPersonalRemedial();else [...document.querySelectorAll('#workflow-root .wf-nav button')].find(n=>n.textContent==='错题巩固')?.click();document.getElementById('workflow-root')?.scrollIntoView({block:'start'});},'practice-open-remedial');button(actions,'打开知识导图',()=>openMap(cid,sid,primary.value,()=>review(cid,sid,row)),'practice-open-map');state.body.append(actions);math(state.body);
  }
  window.addEventListener('online',()=>{if(state.identity?.ready)run(async()=>{const c=state.current,v=state.view;await syncAll();if(v!==state.view)return;
    if(c?.source&&state.current===c&&state.mode==='question')await refreshQuestion(c,{continueSelf:true});
    const local=state.body.querySelector('#practice-local-recovery');if(local&&state.mode==='history')await pendingView(local);
  });});
  window.addEventListener('offline',()=>{if(actor()?.role==='teacher'&&state.body)invalidateTeacherReview('当前无法核验共享授权，联网后请刷新。');});
  const knowledge=window.ICTKnowledge;
  if(knowledge)window.ICTKnowledge={...knowledge,mount:(host,ctx)=>{const request=mapRequest;mapRequest=null;return knowledge.mount(host,{...ctx,initialSelection:request&&alive(request.token)?request.selection:ctx.initialSelection,openPracticeEvidence});}};
  window.ICTWorkflow={...base,studentShell:true,mount:async ctx=>{await base.mount(ctx);if(ctx.actor()?.role==='student')await mount(ctx);},reset:()=>{wipe();return base.reset();},beforeLogout:async()=>{await state.persistTail.catch(()=>{});await base.beforeLogout?.();if(actor()?.role==='student'&&location.pathname.startsWith(studentRoot))window.history.replaceState(null,'','/ict');}};
})();
