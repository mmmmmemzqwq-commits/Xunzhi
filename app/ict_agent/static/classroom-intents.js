'use strict';
// Recovery records are client intentions, never evidence of a grade or award.
// The original backend command ID is persisted BEFORE any mutation is sent.
window.ICTClassroomIntents=(()=>{
  const UUID=/^[a-f0-9]{32}$/;
  const PATH=/^\/(?:classrooms(?:\/[a-f0-9]{32}\/(?:draft|start|pause|resume|close|settings|reopen|recipients|observations|students\/[a-f0-9]{32}\/(?:rules|confirm-rule-scores)|late\/late-[a-f0-9]{64}\/accept))?|tasks\/[a-f0-9]{32}\/students\/[a-f0-9]{32}\/release)$/;
  function copy(v){return JSON.parse(JSON.stringify(v));}
  function canonical(v){if(Array.isArray(v))return v.map(canonical);if(v&&typeof v==='object')return Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])]));return v;}
  function same(p,path,data){return p.path===path&&JSON.stringify(canonical(p.data))===JSON.stringify(canonical(data));}
  function ref(r,kind){return !!(r&&typeof r==='object'&&!Array.isArray(r)&&Object.keys(r).sort().join(',')==='digest,id,kind,version'&&r.kind===kind&&typeof r.id==='string'&&/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(r.id)&&Number.isSafeInteger(r.version)&&r.version>0&&/^[a-f0-9]{64}$/.test(r.digest));}
  function equalRef(x,y){return !!(x&&y&&['kind','id','version','digest'].every(k=>x[k]===y[k]));}
  function validAck(path,data,r,cid){
    if(!r||typeof r!=='object'||Array.isArray(r))return false;
    if(path.endsWith('/observations'))return ref(r.observation_ref,'review');
    const student=path.match(/\/students\/([a-f0-9]{32})\/(rules|confirm-rule-scores)$/);
    if(student){
      if(!ref(r.grading_ref,'grading')||!equalRef(r.submission_ref,data.expected_submission_ref)||!Array.isArray(r.items))return false;
      return student[2]==='rules'?r.type==='rule_suggestions'&&r.confirmed===false:
        r.type==='teacher_grading'&&r.learner_id===student[1]&&UUID.test(r.task_id)&&r.submission_ref.id===r.task_id+'-'+student[1];
    }
    if(path.endsWith('/release'))return ref(r.grading_ref,'grading')&&r.grading_ref.id===data.expected_grading_ref?.id&&r.grading_ref.version>data.expected_grading_ref.version&&Number.isSafeInteger(r.release_version)&&r.release_version>0;
    if(path.endsWith('/accept'))return ref(r.submission_ref,'submission')&&
      (r.status==='accepted'&&ref(r.acceptance_ref,'review')||r.status==='submitted_in_new_window'&&r.acceptance_ref===null)&&
      (r.event_ack===null||UUID.test(r.event_ack?.event_id)&&Number.isFinite(r.event_ack.recorded_at));
    const target=path.match(/^\/classrooms\/([a-f0-9]{32})\//),settings=r.settings;
    return UUID.test(r.id)&&r.class_id===cid&&ref(r.configuration_ref,'classroom_session')&&r.configuration_ref.id===r.id&&equalRef(r.session_ref,r.configuration_ref)&&
      (!target||r.id===target[1]||path.endsWith('/reopen')&&ref(r.origin_session_ref,'classroom_session')&&r.origin_session_ref.id===target[1])&&
      ['draft','open','paused','closed'].includes(r.state)&&Array.isArray(r.recipients)&&!!settings&&Number.isSafeInteger(settings.duration_seconds)&&settings.duration_seconds>0&&typeof settings.allow_changes==='boolean'&&
      ['before_answer','on_demand','after_submission','after_feedback'].includes(settings.knowledge_visibility)&&['after_close','after_submission'].includes(settings.feedback_policy);
  }
  function create({actor,send,onChange=()=>{}}){
    const active=new Map(),acknowledged=new Set();
    function who(){const a=actor();if(!a||a.role!=='teacher'||!UUID.test(a.id))throw new Error('请先核验教师账号，原恢复记录保留。');return a;}
    function key(id,cid){if(!UUID.test(cid))throw new Error('缺少明确班级，未发送操作。');return 'ict-classroom-intent:'+id+':'+cid;}
    function read(id,cid){let raw;try{raw=sessionStorage.getItem(key(id,cid));}catch(_){throw new Error('本机恢复记录暂不可读；未发送新操作，请恢复本机存储后重试。');}if(raw===null)return null;
      let p;try{if(raw.length>262144)throw new Error();p=JSON.parse(raw);if(p.schema!==1||p.actor_id!==id||p.class_id!==cid||!PATH.test(p.path)||typeof p.command_id!=='string'||!/^[a-f0-9-]{36}$/.test(p.command_id)||!p.data||typeof p.data!=='object'||Array.isArray(p.data)||Object.hasOwn(p.data,'command_id'))throw new Error();}catch(_){throw new Error('本机原操作恢复信息不完整，未重放请求；原记录保留待核对。');}return p;
    }
    function clear(id,cid,p){try{const old=read(id,cid);if(old?.command_id===p.command_id)sessionStorage.removeItem(key(id,cid));return read(id,cid)===null;}catch(_){return false;}}
    function emit(cid){try{onChange(cid);}catch(_){/* UI projection cannot invalidate an actual ACK. */}}
    function pending(cid){const a=who(),p=read(a.id,cid);return p?{...copy(p),acknowledged:acknowledged.has(p.command_id)}:null;}
    async function call(cid,path,data){
      const a=who();if(!PATH.test(path)||!data||typeof data!=='object'||Array.isArray(data)||Object.hasOwn(data,'command_id'))throw new Error('恢复操作的路径或字段不受支持，未发送。');
      const k=key(a.id,cid),old=read(a.id,cid);
      if(old&&!same(old,path,data))throw Object.assign(new Error('原操作尚未核实，请先重试原操作；新内容尚未发送，不会再记一次积分。'),{code:'classroom_pending_intent'});
      const p=old||{schema:1,actor_id:a.id,class_id:cid,path,data:copy(data),command_id:crypto.randomUUID()};
      if(!old){try{sessionStorage.setItem(k,JSON.stringify(p));const saved=read(a.id,cid);if(!saved||saved.command_id!==p.command_id)throw new Error();}catch(_){throw new Error('原操作恢复信息未可靠保存，本次未发送；请恢复本机存储后重试。');}}
      emit(cid);if(active.has(k))return active.get(k);
      const run=(async()=>{try{
        const result=await send(p.path,{...copy(p.data),command_id:p.command_id});
        if(!validAck(p.path,p.data,result,cid))throw Object.assign(new Error('服务端操作回执尚未核实；原编号和内容保留，请重试原操作。'),{status:0,code:'invalid_classroom_ack'});
        acknowledged.add(p.command_id);clear(a.id,cid,p);emit(cid);return result;
      }catch(e){
        // Unknown responses keep the same intent/ID. A definite rejection may
        // release it; authentication/rate/transient failures do not prove that
        // an earlier transmission did not commit.
        if(e.status>=400&&e.status<500&&![401,403,408,425,429].includes(e.status))clear(a.id,cid,p);
        emit(cid);throw e;
      }})();
      active.set(k,run);try{return await run;}finally{if(active.get(k)===run)active.delete(k);}
    }
    return {pending,call};
  }
  return {create};
})();
