'use strict';
window.ICTKnowledgeCards=(()=>{
  const mounted=new Set(),policies={before_answer:'作答前提供',on_demand:'按需查看',after_submission:'提交后可查看',after_feedback:'教师发布反馈后可查看'};
  const hash=x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x);
  const ref=(x,kind)=>!!(x&&x.kind===kind&&typeof x.id==='string'&&/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(x.id)&&Number.isSafeInteger(x.version)&&x.version>0&&hash(x.digest));
  const sameRef=(a,b)=>!!(a&&b&&['kind','id','version','digest'].every(k=>a[k]===b[k]));
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function alive(m){return !m.stopped&&m.host.isConnected&&m.ctx.valid()&&m.ctx.actor()?.id===m.viewer;}
  function key(m){return 'ict-knowledge-card:'+m.viewer+':'+m.ctx.taskId+':'+(m.ctx.studentId||'self')+':'+m.ctx.number;}
  function read(m){
    let raw;try{raw=sessionStorage.getItem(key(m));}catch{throw new Error('本机恢复记录暂不可读，未发送新的知识提供操作。');}if(raw===null)return null;
    try{const p=JSON.parse(raw);if(raw.length>4096||p.schema!==1||p.actor_id!==m.viewer||p.path!==m.path||!hash(p.context_digest)||!ref(p.question_snapshot,'question')||typeof p.scope_id!=='string'||typeof p.command_id!=='string'||!/^[a-f0-9-]{36}$/.test(p.command_id))throw new Error();return p;}
    catch{throw new Error('原知识提供操作的恢复信息不完整，未发送新操作。请先核对本机记录。');}
  }
  function remember(m,p){try{sessionStorage.setItem(key(m),JSON.stringify(p));if(read(m)?.command_id!==p.command_id)throw new Error();}catch{throw new Error('原操作未能可靠保存，未发送知识提供请求；请恢复本机存储后重试。');}}
  function drop(m,p){try{if(read(m)?.command_id===p.command_id)sessionStorage.removeItem(key(m));return read(m)===null;}catch{return false;}}
  function validStatus(m,s){return !!(s&&s.task_id===m.ctx.taskId&&s.item_id===m.ctx.number&&typeof s.allowed==='boolean'&&Object.hasOwn(policies,s.policy)&&hash(s.context_digest)&&ref(s.question_snapshot,'question')&&s.course&&typeof s.course.scope_id==='string'&&!Object.hasOwn(s,'card'));}
  function validAck(m,p,r){
    if(r?.method==='knowledge_receipt_only')return Object.keys(r).length===5&&['context_digest','provided_at','delivery_ref','method','question_snapshot'].every(k=>Object.hasOwn(r,k))&&r.context_digest===p.context_digest&&sameRef(r.question_snapshot,p.question_snapshot)&&(m.role==='teacher'?r.delivery_ref===null&&(r.provided_at===null||Number.isFinite(r.provided_at)):r.delivery_ref===null?r.provided_at===null:ref(r.delivery_ref,'run')&&/^knowledge-help-[a-f0-9]{32}$/.test(r.delivery_ref.id)&&Number.isFinite(r.provided_at));
    const c=r?.card;if(!r||r.context_digest!==p.context_digest||!c||!sameRef(c.question_snapshot,p.question_snapshot)||!ref(c.mapping_ref,'skill_mapping')||!ref(c.catalog_ref,'scope')||c.course?.scope_id!==p.scope_id||!Array.isArray(c.skills)||c.skills.length>64||!Array.isArray(c.problem_types)||c.problem_types.length>128||!['confirmed','review_pending'].includes(c.mapping_status))return false;
    const ids=new Set();for(const s of c.skills){if(!s||typeof s.id!=='string'||ids.has(s.id)||typeof s.title!=='string'||typeof s.description!=='string'||s.node_id!=='skill:'+p.scope_id+':'+s.id)return false;ids.add(s.id);}
    if(c.primary_skill_id!==null&&!ids.has(c.primary_skill_id))return false;
    for(const t of c.problem_types)if(!t||typeof t.id!=='string'||typeof t.title!=='string'||typeof t.description!=='string'||t.confirmation!=='teacher_configured'||!Array.isArray(t.skill_ids)||!t.skill_ids.every(x=>ids.has(x)))return false;
    if(c.mapping_status==='review_pending')return r.method==='knowledge_mapping_pending'&&r.delivery_ref===null&&r.provided_at===null&&!c.skills.length&&!c.problem_types.length;
    if(!c.skills.length||!Number.isFinite(r.provided_at)||c.rule_description_source!=='reviewed_catalog')return false;
    return m.role==='teacher'?r.method==='teacher_preview'&&r.delivery_ref===null:r.method==='targeted_support_provided'&&ref(r.delivery_ref,'run')&&/^knowledge-help-[a-f0-9]{32}$/.test(r.delivery_ref.id);
  }
  function button(m,parent,text,attr,fn){const b=el('button','quiet',text);b.type='button';b.dataset.knowledgeCardControl='true';b.setAttribute(attr,'');b.addEventListener('click',()=>{const focused=document.activeElement===b;act(m,fn).finally(()=>{if(focused&&alive(m)&&document.activeElement===document.body)(m.content.querySelector('[data-knowledge-node]')||(b.isConnected?b:m.open)).focus({preventScroll:true});});});parent.append(b);return b;}
  function message(m,text,error=false){if(!alive(m))return;m.notice.textContent=text;m.notice.classList.toggle('error',error);}
  async function act(m,fn){if(!alive(m)||m.busy)return;m.busy=true;disabled(m);try{await fn();}catch(e){if(alive(m)&&!e.stale){m.error=e.message;m.result=null;draw(m);message(m,e.message,true);}}finally{m.busy=false;if(alive(m))disabled(m);}}
  function disabled(m){m.open.disabled=!!(m.busy||m.storageError||!m.status||(!m.status.allowed&&!m.pending));m.refreshButton.disabled=m.busy;for(const b of m.content.querySelectorAll('button'))b.disabled=m.busy;}
  function draw(m){
    if(!alive(m))return;m.content.replaceChildren();const s=m.status;
    m.host.dataset.state=m.error?'error':m.result?(m.result.method==='knowledge_mapping_pending'?'review_pending':'open'):s?(s.allowed?'ready':'restricted'):'loading';
    m.hint.textContent=s?policies[s.policy]:'核对本题的可见条件…';m.open.textContent=m.pending?'核对原提供操作':m.result?'重新查看本题知识点':'查看本题知识点';
    if(s&&!s.allowed&&!m.pending)m.hint.textContent=s.reason==='feedback_not_current'?'反馈正在修订，待教师发布当前结果。':policies[s.policy];
    if(m.result){const r=m.result,c=r.card;
      m.content.append(el('p','kc-source',r.method==='teacher_preview'?'教师预览 · 不记为学生帮助':r.method==='knowledge_mapping_pending'?'知识映射待复核，尚未提供针对性知识。':'已提供针对性知识帮助 · 不代表已经阅读或掌握。'));
      if(c.mapping_status==='confirmed'){
        const primary=c.skills.find(x=>x.id===c.primary_skill_id);m.content.append(el('h5','',primary?'主评知识点':'主评知识点待确认'));
        const render=s=>{const row=el('section','kc-point');row.append(el('strong','',s.title),el('p','',s.description));button(m,row,'在导图中查看「'+s.title+'」','data-knowledge-node',()=>m.ctx.onNode(s.node_id)).setAttribute('data-knowledge-node',s.node_id);m.content.append(row);};
        if(primary)render(primary);const others=c.skills.filter(x=>x.id!==c.primary_skill_id);if(others.length){m.content.append(el('h5','',primary?'关联知识点':'已确认关联知识点'));for(const s of others)render(s);}
        if(c.problem_types.length){m.content.append(el('h5','','细分题型'));for(const t of c.problem_types)m.content.append(el('p','',t.title+'：'+t.description));}else m.content.append(el('p','kc-source','细分题型待确认。'));
      }
      m.content.append(el('p','kc-source','数学 · '+c.course.grade+'年级示范范围 · '+(c.course.curriculum_id?'教材映射：'+c.course.curriculum_id:'教材与章节待确认')),
        el('p','kc-source',`题目 v${c.question_snapshot.version} · 映射 v${c.mapping_ref.version} · 目录说明，不是AI诊断或本题答案。`));
      button(m,m.content,'收起知识点','data-knowledge-close',()=>{m.result=null;m.error=null;draw(m);});m.ctx.math?.(m.content);
    }
    disabled(m);
  }
  async function refresh(m,{auto=true}={}){
    const serial=++m.serial;let pending;
    try{
    try{pending=read(m);m.storageError=false;}catch(e){m.storageError=true;m.error=e.message;if(alive(m)){draw(m);message(m,e.message,true);}return;}
    const s=await m.ctx.api(m.path);if(!alive(m)||serial!==m.serial)return;
    if(!validStatus(m,s))throw new Error('知识可见条件回执不完整，请重新核对。');
    const changed=!m.status||m.status.context_digest!==s.context_digest||m.pending?.command_id!==pending?.command_id||!!m.error;
    if(m.status&&m.status.context_digest!==s.context_digest){m.result=null;message(m,'本题依据或可见条件已变化，已收起旧内容。');}
    m.status=s;m.pending=pending;m.error=null;m.host.dataset.lastSync=String(Date.now());m.synced.textContent='上次核对：'+new Date().toLocaleTimeString();if(changed)draw(m);else disabled(m);
    if(auto&&!m.busy&&!m.pending&&s.allowed&&s.policy==='before_answer'&&m.autoContext!==s.context_digest){
      m.autoContext=s.context_digest;m.ctx.onAutomaticHelp?.(m.host);await act(m,()=>provide(m));
    }
    return s;
    }catch(e){if(serial!==m.serial||!alive(m))e.stale=true;throw e;}
  }
  async function provide(m){
    await refresh(m,{auto:false});if(!alive(m)||m.storageError)return;
    let p=read(m);if(!p){if(!m.status?.allowed)return;p={schema:1,actor_id:m.viewer,path:m.path,context_digest:m.status.context_digest,question_snapshot:m.status.question_snapshot,scope_id:m.status.course.scope_id,command_id:crypto.randomUUID()};remember(m,p);}
    m.pending=p;m.error=null;draw(m);m.serial++;
    let r;try{r=await m.ctx.api(p.path,{expected_context_digest:p.context_digest,command_id:p.command_id});}
    catch(e){if(e.status>=400&&e.status<500&&![401,403,408,425,429].includes(e.status))drop(m,p);if(alive(m))m.pending=read(m);throw e;}
    if(!validAck(m,p,r))throw new Error('知识提供回执尚未核实，原编号与上下文保留；请核对原提供操作。');
    if(!alive(m))return;
    // A saved receipt proves the original delivery, not current display rights.
    // Keep its intent recoverable if the current authorized read is unavailable.
    const current=await refresh(m,{auto:false});if(!alive(m)||!current)return;
    const cleared=drop(m,p);if(!alive(m))return;m.pending=cleared?null:p;
    if(r.method==='knowledge_receipt_only'){m.result=null;draw(m);message(m,'原提供操作已确认；当前依据已变化，未返回旧定向知识。允许时可重新查看当前知识点。');return;}
    if(!current.allowed||current.context_digest!==p.context_digest){m.result=null;draw(m);message(m,'原提供操作已核实；当前条件已改变，未把旧内容冒充最新卡片。');return;}
    m.result=r;m.error=null;draw(m);message(m,cleared?'本题知识已核对。':'原回执已核实，本机恢复记录尚未清除；重试仍沿用原编号。');
  }
  function mount(parent,ctx){
    const m={ctx,viewer:ctx.actor().id,role:ctx.actor().role,stopped:false,busy:false,serial:0,status:null,pending:null,result:null,error:null,autoContext:null};
    m.path='/tasks/'+ctx.taskId+(ctx.studentId?'/students/'+ctx.studentId:'')+'/knowledge/'+ctx.number;
    m.host=el('aside','kc-card');m.host.dataset.knowledgeCard=ctx.number;const head=el('div','kc-head');head.append(el('h4','','本题知识点'));m.hint=el('span','kc-condition');head.append(m.hint);m.host.append(head);
    const tools=el('div','kc-tools');m.open=button(m,tools,'查看本题知识点','data-knowledge-open',()=>provide(m));m.refreshButton=button(m,tools,'核对可见条件','data-knowledge-refresh',()=>refresh(m));m.host.append(tools);
    m.notice=el('p','kc-notice');m.notice.setAttribute('role','status');m.host.append(m.notice);m.content=el('div','kc-content');m.host.append(m.content);parent.append(m.host);mounted.add(m);draw(m);
    m.synced=el('p','kc-source');m.host.append(m.synced);
    refresh(m).catch(e=>{if(alive(m)&&!e.stale){m.error=e.message;draw(m);message(m,e.message,true);}});
    m.timer=setInterval(()=>{if(alive(m)&&!document.hidden&&!m.busy)refresh(m).catch(e=>{if(alive(m)&&!e.stale){m.result=null;m.error=e.message;draw(m);message(m,e.message,true);}});},5000);
    return {refresh:()=>refresh(m),unmount:()=>stop(m)};
  }
  function stop(m){m.stopped=true;clearInterval(m.timer);mounted.delete(m);m.host.remove();}
  function unmount(){for(const m of Array.from(mounted))stop(m);}
  return {mount,unmount,capabilities:{task_support:true}};
})();
