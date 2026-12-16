'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const state = {user:null, csrf:null, epoch:0, mode:'login', classes:[], selected:null, invite:null, preview:null, refreshingInvite:false};
  const errors = {authentication_required:'登录已过期，请重新登录。',invalid_credentials:'账号或密码不正确。',
    invalid_registration:'请检查账号格式、账号类型及密码长度（至少15个字符）。',invalid_display_name:'昵称需为1—40个有效字符。',
    account_unavailable:'该账号已被使用，请换一个账号。',rate_limited:'尝试过于频繁，请稍后再试。',
    permission_denied:'当前账号没有这项操作权限。',not_found:'内容不存在，或当前账号没有访问权限。',
    invite_updated:'邀请码已更新或暂停，请向老师获取当前邀请码。',join_intent_expired:'预览已过期，请重新预览后确认。',
    join_intent_used:'这份加入意向已使用，请重新预览班级。',class_archived:'该班级已归档，不能重新开放加入。',
    csrf_failed:'操作凭证已失效，请刷新页面后重试。',storage_unavailable:'数据暂不可用，请稍后重试；未清空原有记录。',
    invalid_invite:'请输入老师分享的8位字母／数字邀请码。',invalid_class:'请填写有效班级名称。',
    class_not_accepting:'班级目前未开放加入。',command_conflict:'这次操作与原请求不一致，请刷新后重试。',
    invalid_answer_duration:'作答限时须为 1 到 1440 的整数分钟。',timed_task_not_started:'请先点击「开始作答」。',
    task_not_accepting_answers:'作答尚未开始、限时已结束，或作业已关闭。此前已保存的答案会保留。'};
  function el(tag,cls,text) { const n=document.createElement(tag); if(cls)n.className=cls; if(text!==undefined)n.textContent=text; return n; }
  function notice(text,error=false) {
    const n=$('notice');n.hidden=false;n.classList.toggle('error',error);n.textContent=text;
  }
  let detailRevision=0;
  function setTeacherSettings(open) {
    const html=document.documentElement;
    open=!!open&&state.user?.role==='teacher';
    if(html.hasAttribute('data-teacher-settings')===open)return;
    html.toggleAttribute('data-teacher-settings',open);
    $('notice').hidden=true;
    window.scrollTo(0,0);
    if(!open){detailRevision++;state.invite=null;$('class-detail').replaceChildren();}
  }
  function stale() {const e=new Error('过期响应已丢弃');e.stale=true;return e;}
  let sessionProbe=null;
  function verifySession() {
    if(!state.user)return Promise.resolve();
    const epoch=state.epoch,user=state.user;
    if(sessionProbe?.epoch===epoch)return sessionProbe.promise;
    const probe={epoch};
    probe.promise=(async()=>{
      const result=await api('/session');
      if(epoch!==state.epoch)throw stale();
      if(result.account?.id===user.id&&result.account?.role===user.role){state.csrf=result.csrf;return;}
      // Do not log out the other tab or use its identity. Persist this tab's
      // own local work before asking for an explicit login.
      await globalThis.ICTWorkflow?.beforeLogout();
      if(epoch!==state.epoch)throw stale();
      showAuth();notice('登录账号已切换。请重新登录；同时测试教师端和学生端时，请用不同的浏览器或 InPrivate 窗口。',true);
      throw stale();
    })().finally(()=>{if(sessionProbe===probe)sessionProbe=null;});
    sessionProbe=probe;
    return probe.promise;
  }
  async function api(path,data) {
    const epoch=state.epoch;
    if(data===undefined&&/^\/workflow\/(?:tasks|personal-papers)(?:\/|$)/.test(path))await verifySession();
    if(epoch!==state.epoch)throw stale();
    let response;
    try { response=await fetch('/api/ict'+path,{method:data===undefined?'GET':'POST',credentials:'same-origin',
      headers:data===undefined?{}:{'Content-Type':'application/json','X-CSRF-Token':state.csrf||''},
      body:data===undefined?undefined:JSON.stringify(data)}); }
    catch (_) { const e=new Error('连接暂时中断，请重试；待确认操作会沿用原编号。'); e.status=0; throw e; }
    if(epoch!==state.epoch)throw stale();
    let result; try {result=await response.json();} catch (_) {
      if(epoch!==state.epoch)throw stale();if(response.status===401&&state.user)showAuth();
      const e=new Error('服务端回执不完整，结果尚未确认；请沿用原操作重试，不要重新记一笔。');e.status=0;e.code='invalid_response';throw e;
    }
    if(epoch!==state.epoch)throw stale();
    if(!result||typeof result!=='object'||Array.isArray(result)){const e=new Error('服务端回执格式未知，结果尚未确认；原操作保留待重试。');e.status=0;e.code='invalid_response';throw e;}
    if(!response.ok) {
      if(response.status===401&&state.user)showAuth();
      const e=new Error(errors[result.error]||'操作未完成：'+result.error+'。请核对输入或刷新后重试。');e.status=response.status;e.code=result.error;if(Object.hasOwn(result,'related_thinking_receipt'))e.related_thinking_receipt=result.related_thinking_receipt;throw e;
    }
    return result;
  }
  function canonical(v) { if(Array.isArray(v))return v.map(canonical); if(v&&typeof v==='object')return Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])])); return v; }
  async function command(path,data={}) {
    const epoch=state.epoch,actor=state.user?.id;if(!actor)throw stale();
    const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(path+'\n'+JSON.stringify(canonical(data))));
    if(epoch!==state.epoch)throw stale();
    const fingerprint=Array.from(new Uint8Array(bytes),v=>v.toString(16).padStart(2,'0')).join('');
    const key='ict-pending:'+actor; let pending={};
    try {pending=JSON.parse(sessionStorage.getItem(key)||'{}');} catch (_) {}
    const id=pending[fingerprint]||crypto.randomUUID();pending[fingerprint]=id;
    try {sessionStorage.setItem(key,JSON.stringify(pending));} catch (_) {}
    try {
      const result=await api(path,{...data,command_id:id});delete pending[fingerprint];
      try {sessionStorage.setItem(key,JSON.stringify(pending));} catch (_) {}
      return result;
    } catch(e) {
      if(e.status>=400&&e.status<500&&![401,403,408,425,429].includes(e.status)) {delete pending[fingerprint];try{sessionStorage.setItem(key,JSON.stringify(pending));}catch(_) {}}
      throw e;
    }
  }
  async function busy(button,fn) {
    if(button?.disabled)return;if(button)button.disabled=true;
    const local=button?.closest('.student-join-dialog')?.querySelector('[data-join-message]');
    if(local){local.hidden=true;local.textContent='';}
    try {await fn();} catch(e) {if(!e.stale){
      if(local?.isConnected&&local.closest('dialog').open){local.hidden=false;local.textContent=e.message;}
      else notice(e.message,true);
    }} finally {if(button)button.disabled=false;}
  }
  function sameClassActor(epoch,cid){return epoch===state.epoch&&state.selected===cid&&!!state.user;}
  async function exitConsequences(cid,studentId){
    let p;try{p=await globalThis.ICTWorkflow?.previewExit?.(cid,studentId);}catch(e){if(e.stale)throw e;}
    const common='个人历史记录与已得积分保留；未确认积分候选、未批准兑换会取消；已批准承诺保留原价格和原截止时间；停止本次绑定的新自动积分。退出不需要账务结清或教师批准。';
    if(!p)return '账务明细未读取，不代表没有待处理事项。'+common;
    return '当前账本余额：'+(p.balance_status==='ok'?p.balance:'数值待核查')+'；将取消 '+p.pending_claims_cancelled+' 项未确认积分候选、'+p.pending_redemptions_cancelled+' 项待批兑换；保留 '+p.approved_commitments.length+' 项已批准承诺。'+common;
  }
  function setMode(mode) {
    state.mode=mode;const create=mode==='register';
    $('register-fields').hidden=!create;$('login-tab').setAttribute('aria-pressed',String(!create));$('register-tab').setAttribute('aria-pressed',String(create));
    $('auth-title').textContent=create?'开启一段新的学习路径':'欢迎回到循知';
    $('auth-description').textContent=create?'选择账号类型，建立独立的账户与班级关系。':'登录后，继续你的班级与学习记录。';
    $('auth-submit').textContent=create?'创建账号并登录':'登录学习空间';
    $('password').minLength=create?15:1;$('password').autocomplete=create?'new-password':'current-password';
  }
  function clearAccountUI() {
    globalThis.ICTWorkflow?.reset();
    state.classes=[];state.selected=null;state.invite=null;state.preview=null;
    $('class-list').replaceChildren();$('class-detail').replaceChildren();$('join-preview').replaceChildren();$('join-preview').hidden=true;
    $('class-count').textContent='';$('create-class-form').reset();$('join-form').reset();
  }
  function showAuth() {
    state.epoch++;
    setTeacherSettings(false);
    delete document.documentElement.dataset.teacherWorkspace;
    clearAccountUI();
    state.user=null;state.csrf=null;state.invite=null;state.preview=null;
    $('loading').hidden=true;$('workspace').hidden=true;$('auth-panel').hidden=false;$('account-bar').hidden=true;
    $('auth-form').reset();setMode('login');
  }
  async function showWorkspace(account,csrf) {
    state.epoch++;
    setTeacherSettings(false);
    clearAccountUI();const epoch=state.epoch;
    state.user=account;state.csrf=csrf;state.selected=null;state.invite=null;
    $('auth-panel').hidden=true;$('loading').hidden=false;$('workspace').hidden=true;$('account-bar').hidden=false;
    $('account-name').textContent=account.display_name;$('account-role').textContent=account.role==='teacher'?'教师端':'学生端';
    const teacher=account.role==='teacher';document.documentElement.toggleAttribute('data-teacher-workspace',teacher);
    $('teacher-tools').hidden=!teacher;$('student-tools').hidden=teacher;
    if(!teacher&&globalThis.ICTWorkflow?.studentShell===true)$('notice').hidden=true;
    $('workspace-title').textContent=teacher?'班级设置':'从一个班级开始。';
    $('workspace-copy').textContent=teacher?'创建班级、管理成员和邀请码。':'加入老师的班级。你的个人学习记录不会因此自动向老师全部开放。';
    $('auth-form').reset();let loaded=true;
    try {await refresh();} catch(e) {
      if(e.stale)throw e;loaded=false;renderClasses();notice(e.message,true);
      $('class-detail').replaceChildren(el('p','empty','班级读取未完成，请点击“刷新班级”重试。'));
    }
    if(epoch!==state.epoch)throw stale();$('loading').hidden=true;
    $('workspace').hidden=!teacher&&globalThis.ICTWorkflow?.studentShell===true;
    await globalThis.ICTWorkflow?.mount({api,command,notice,busy,verifySession,setTeacherSettings,refreshClasses:refresh,actor:()=>state.user?{...state.user,epoch:state.epoch}:null});
    if(epoch!==state.epoch)throw stale();
    if(teacher&&!document.querySelector('.wf-nav')){setTeacherSettings(true);await refresh();}
    return loaded;
  }
  async function refresh() {
    const epoch=state.epoch;const data=await api('/classes');if(epoch!==state.epoch)throw stale();state.classes=data.items;
    if(!state.classes.some(c=>c.id===state.selected))state.selected=state.classes[0]?.id||null;
    renderClasses();await renderDetail();
  }
  function renderClasses() {
    $('class-count').textContent=state.classes.length+'个班级';$('class-list').replaceChildren();
    if(!state.classes.length) { $('class-list').append(el('p','empty',state.user.role==='teacher'?'还没有班级。先为你的教学创建一个空间。':'还没有加入班级。请向老师获取邀请码。'));return; }
    for(const c of state.classes) {
      const card=el('article','class-card'+(state.selected===c.id?' selected':''));
      card.append(el('h3','',c.name),el('p','class-meta','七年级数学 · 一元一次方程'),el('p','class-meta','授课教师：'+c.teacher_name+' · 教材待确认'));
      const bottom=el('div','card-bottom');bottom.append(el('span','pill',c.status==='archived'?'已归档':c.member_count+'位学生'));
      const select=el('button','quiet',state.user.role==='teacher'?'管理班级':'查看班级');
      select.addEventListener('click',()=>busy(select,async()=>{state.selected=c.id;state.invite=null;renderClasses();await renderDetail();}));
      bottom.append(select);card.append(bottom);$('class-list').append(card);
    }
  }
  async function renderDetail() {
    if(state.user?.role==='teacher'&&!document.documentElement.hasAttribute('data-teacher-settings'))return;
    const revision=++detailRevision;
    const epoch=state.epoch;
    state.invite=null;const detail=$('class-detail');detail.replaceChildren();
    const c=state.classes.find(x=>x.id===state.selected);
    if(!c) {detail.append(el('p','empty','创建或加入班级后，这里会显示班级详情。'));return;}
    const cid=c.id;detail.append(el('h2','',c.name));
    if(c.status==='archived') {
      detail.append(el('p','muted','班级已归档，教学资料和成员列表已停止开放；历史记录仍保留。'));return;
    }
    if(state.user.role==='student') {
      detail.append(el('p','muted','授课教师：'+c.teacher_name),el('p','','你已加入这个班级。可用作业与反馈以当前工作台及后端授权为准；个人历史记录保留。'));
      const leave=el('button','danger','退出班级');leave.addEventListener('click',()=>busy(leave,async()=>{
        const consequences=await exitConsequences(cid);if(!sameClassActor(epoch,cid)||!leave.isConnected)return;
        if(!confirm('确认退出这个班级？教师将失去本次绑定下的教学记录访问权。'+consequences)||!sameClassActor(epoch,cid))return;
        const result=await command('/classes/'+cid+'/leave');if(!sameClassActor(epoch,cid))return;await refresh();notice(result.state==='active'?'原退出操作已处理；当前重新加入的绑定仍有效，未再次退出。':'已退出班级，历史记录未删除。');
      }));detail.append(leave);return;
    }
    detail.append(el('p','muted','邀请码每10分钟更新；到期和手动换码都会使未确认的加入意向失效。'));
    const [invite,members]=await Promise.all([api('/classes/'+cid+'/invite'),api('/classes/'+cid+'/members')]);
    if(revision!==detailRevision||epoch!==state.epoch||state.selected!==cid||!state.user)return;
    state.invite={...invite,received:performance.now(),cid,nextRefresh:0};
    const box=el('div','invite-box');box.append(el('div','invite-caption',invite.enabled?'班级邀请码 · 可供多名学生使用':'当前未开放加入'));
    const code=el('div','invite-code',invite.code||'已暂停');code.id='display-invite-code';code.setAttribute('aria-label','班级邀请码');box.append(code);
    const countdown=el('div','invite-caption');countdown.id='invite-countdown';box.append(countdown);detail.append(box);
    const actions=el('div','actions');
    if(invite.enabled) {
      const copy=el('button','secondary','复制邀请码');copy.addEventListener('click',()=>busy(copy,async()=>{
        try {await navigator.clipboard.writeText(invite.code);notice('邀请码已复制。');} catch (_) {notice('请选中页面中的邀请码手动复制。');}
      }));
      const rotate=el('button','secondary','立即换码');rotate.addEventListener('click',()=>busy(rotate,async()=>{
        if(!confirm('立即换码会撤销旧码和未确认的加入意向，是否继续？'))return;
        await command('/classes/'+cid+'/rotate');await renderDetail();notice('邀请码已更新。');
      }));actions.append(copy,rotate);
    }
    if(c.status!=='archived') {
      const toggle=el('button','quiet',invite.enabled?'暂停加入':'开放加入');toggle.addEventListener('click',()=>busy(toggle,async()=>{
        await command('/classes/'+cid+'/join-setting',{enabled:!invite.enabled});await refresh();notice(invite.enabled?'已暂停加入，旧码立即失效。':'已重新开放加入。');
      }));actions.append(toggle);
    }
    detail.append(actions);
    const archive=el('button','danger','归档班级');archive.id='archive-class';archive.addEventListener('click',()=>busy(archive,async()=>{
      if(!sameClassActor(epoch,cid)||!archive.isConnected)return;
      if(!confirm('确认归档班级？邀请码、成员教学访问及新任务活动将关闭；已得积分和原账本保留，未确认候选及待批兑换取消，已批准承诺保留原截止时间，仍可在班级积分处理旧账务。归档后不能重新开放加入。'))return;
      if(!sameClassActor(epoch,cid))return;await command('/classes/'+cid+'/archive');if(!sameClassActor(epoch,cid))return;await refresh();notice('班级已归档，历史与积分账务保留。');
    }));detail.append(archive);
    const heading=el('div','member-heading');heading.append(el('h3','','班级成员 · '+members.items.length));
    const reload=el('button','quiet','刷新成员');reload.addEventListener('click',()=>busy(reload,refresh));heading.append(reload);detail.append(heading);
    if(!members.items.length)detail.append(el('p','muted','学生确认加入后会出现在这里。'));
    const list=el('ul','member-list');
    for(const m of members.items) {
      const row=el('li');row.append(el('span','',m.display_name));
      const remove=el('button','quiet','移出');remove.setAttribute('aria-label','移出 '+m.display_name);
      remove.addEventListener('click',()=>busy(remove,async()=>{
        const consequences=await exitConsequences(cid,m.student_id);if(!sameClassActor(epoch,cid)||!remove.isConnected)return;
        if(!confirm('确认移出该学生？历史作答不会删除，教师将不能继续读取本次绑定的教学记录。'+consequences)||!sameClassActor(epoch,cid))return;
        const result=await command('/classes/'+cid+'/members/'+m.student_id+'/remove');if(!sameClassActor(epoch,cid))return;await refresh();notice(result.state==='active'?'原移出操作已处理；当前重新加入的绑定仍有效，未再次移出。':'成员已移出，历史数据保留。');
      }));row.append(remove);list.append(row);
    }
    detail.append(list);tickInvite();
  }
  function tickInvite() {
    const inv=state.invite;if(!inv||!inv.enabled||!state.user||inv.cid!==state.selected)return;
    const remaining=Math.max(0,Math.ceil(inv.expires_at-inv.server_time-(performance.now()-inv.received)/1000));
    const counter=$('invite-countdown');if(counter)counter.textContent=remaining?'有效期剩余 '+Math.floor(remaining/60)+':'+String(remaining%60).padStart(2,'0')+' · 以服务端时间为准':'邀请码已过期，正在获取新码…';
    if(!remaining) {
      const code=$('display-invite-code');if(code)code.textContent='已过期';
      if(!state.refreshingInvite&&performance.now()>=inv.nextRefresh) {
        state.refreshingInvite=true;inv.nextRefresh=performance.now()+5000;
        renderDetail().catch(e=>notice(e.message,true)).finally(()=>{state.refreshingInvite=false;});
      }
    }
  }
  $('login-tab').addEventListener('click',()=>setMode('login'));$('register-tab').addEventListener('click',()=>setMode('register'));
  $('auth-form').addEventListener('submit',event=>{event.preventDefault();busy($('auth-submit'),async()=>{
    const username=$('username').value.trim(),password=$('password').value;
    if(state.mode==='register')await api('/register',{username,password,role:$('account-type').value,display_name:$('display-name').value.trim()||username});
    const result=await api('/login',{username,password});
    if(await showWorkspace(result.account,result.csrf)&&result.account.role!=='teacher'&&!document.documentElement.dataset.studentPractice)
      notice('已登录，权限由后端核验。');
  });});
  $('logout').addEventListener('click',()=>busy($('logout'),async()=>{await verifySession();await globalThis.ICTWorkflow?.beforeLogout();await api('/logout',{});showAuth();notice('已退出登录，会话已撤销。');}));
  $('refresh-classes').addEventListener('click',()=>busy($('refresh-classes'),refresh));
  $('create-class-form').addEventListener('submit',event=>{event.preventDefault();const b=event.submitter;busy(b,async()=>{
    const result=await command('/classes',{name:$('class-name').value.trim()});state.selected=result.id;$('create-class-form').reset();await refresh();notice('班级已创建，可以邀请学生加入。');
  });});
  $('join-form').addEventListener('submit',event=>{event.preventDefault();busy(event.submitter,async()=>{
    state.preview=await api('/join/preview',{code:$('join-code').value.trim()});const p=state.preview;const panel=$('join-preview');panel.replaceChildren();panel.hidden=false;
    panel.append(el('h3','',p.classroom.name),el('p','muted','授课教师：'+p.classroom.teacher_name+' · 请确认这是你要加入的班级。'));
    const confirmButton=el('button','primary',p.already_joined?'确认当前班级':'确认加入');confirmButton.addEventListener('click',()=>busy(confirmButton,async()=>{
      const result=await command('/join/confirm',{intent_token:p.intent_token});panel.hidden=true;state.preview=null;$('join-form').reset();state.selected=result.class_id;
      await refresh();$('student-tools').closest('.student-join-dialog')?.close();
      notice(result.state==='active'?'已加入班级。':'这次操作已处理，目前已不在该班级。');
    }));panel.append(confirmButton);
  });});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)tickInvite();});
  setInterval(()=>{if(!document.hidden)tickInvite();},1000);
  (async()=>{try{const s=await api('/session');await showWorkspace(s.account,s.csrf);}catch(e){if(!e.stale)showAuth();}})();
})();
