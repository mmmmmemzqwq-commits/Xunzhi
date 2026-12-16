'use strict';
// Durable append-only answer commands. Neither scores nor cloud credentials live here.
window.ICTOutbox=(()=>{
  let database;
  function db(){
    if(!database)database=new Promise((resolve,reject)=>{
      if(!window.indexedDB){reject(new Error('本机存储不可用，作答尚未保存。'));return;}
      const r=indexedDB.open('ict-answer-outbox-v1',1);
      r.onupgradeneeded=()=>{const s=r.result.createObjectStore('events',{keyPath:'sequence',autoIncrement:true});s.createIndex('account_id','account_id');};
      r.onsuccess=()=>{r.result.onversionchange=()=>r.result.close();resolve(r.result);};
      r.onerror=()=>{database=null;reject(new Error('本机存储打开失败，作答尚未保存。'));};
      r.onblocked=()=>reject(new Error('本机存储被另一窗口占用，请关闭旧窗口后重试。'));
    });
    return database;
  }
  async function transact(mode,action){
    const d=await db();return new Promise((resolve,reject)=>{
      const tx=d.transaction('events',mode);let value;
      const r=action(tx.objectStore('events'));r.onsuccess=()=>{value=r.result;};
      tx.oncomplete=()=>resolve(value);
      tx.onabort=tx.onerror=()=>reject(new Error('本机保存未完成，请保留当前输入后重试。'));
    });
  }
  function create({actor,send,sendLate}){
    const active=new Map();
    function snapshot(){const a=actor();if(!a?.id)throw new Error('请先登录后保存作答。');return {id:a.id,epoch:a.epoch};}
    function same(a){const b=actor();return b?.id===a.id&&b?.epoch===a.epoch;}
    async function rows(a,task){
      const all=await transact('readonly',s=>s.index('account_id').getAll(a.id));
      if(!same(a))return [];
      return all.filter(e=>!task||e.task_id===task).sort((a,b)=>a.sequence-b.sequence);
    }
    async function stats(a,task,error=null){const all=await rows(a,task);return {pending:all.length,attention:all.filter(e=>e.state==='attention').length,error};}
    async function enqueue({task_id,item_id,answer,response_kind='answer',configuration_ref}){
      const a=snapshot();
      if(!/^[a-f0-9]{32}$/.test(task_id)||!/^\d{1,4}$/.test(item_id)||
        !(response_kind==='declared_unknown'?answer===null:response_kind==='answer'&&(typeof answer==='string'&&answer.length<=10000||Array.isArray(answer)&&answer.length<=8&&answer.every(x=>typeof x==='string'&&x.length<=240))))throw new Error('作答格式不正确。');
      const e={account_id:a.id,task_id,item_id,answer:JSON.parse(JSON.stringify(answer)),response_kind,event_id:crypto.randomUUID(),state:'pending',error:null,created:Date.now()};
      if(configuration_ref!==undefined){
        if(!configuration_ref||Object.keys(configuration_ref).sort().join(',')!=='digest,id,kind,version'||configuration_ref.kind!=='classroom_session'||!/^[a-f0-9]{32}$/.test(configuration_ref.id)||!Number.isSafeInteger(configuration_ref.version)||configuration_ref.version<1||!/^[a-f0-9]{64}$/.test(configuration_ref.digest))throw new Error('缺少有效的课堂配置版本，原输入仍需核对。');
        e.configuration_ref=JSON.parse(JSON.stringify(configuration_ref));
      }
      // The transaction commits before success is reported, even if the network is offline.
      const sequence=await transact('readwrite',s=>s.add(e));return {...e,sequence};
    }
    async function flush(task){
      const a=snapshot(),key=a.id+':'+a.epoch+':'+task;
      if(active.has(key))return active.get(key);
      const run=(async()=>{
        let sent=0;
        while(same(a)&&sent<1000){
          const all=await rows(a,task);
          // Never send later events past an unresolved terminal event.
          if(!all.length)return stats(a,task);
          const e=all[0];if(!same(a))break;
          // Older builds may have misclassified rotated CSRF as terminal. Only
          // this credential error can resume; real closed/revoked task records
          // remain blocked. rows/same keep recovery in the current account.
          if(e.state==='attention'){
            if(e.error!=='csrf_failed')return stats(a,task);
            e.state='pending';e.error=null;await transact('readwrite',s=>s.put(e));
            if(!same(a))break;
          }
          try{
            await send(e);sent++;
            if(!same(a))break;
            await transact('readwrite',s=>s.delete(e.sequence));
          }catch(error){
            if(!same(a))break;
            if(error.status>=400&&error.status<500&&![401,408,429].includes(error.status)&&error.code!=='csrf_failed'){
              e.state='attention';e.error=error.code||'submission_rejected';await transact('readwrite',s=>s.put(e));
            }
            return stats(a,task,error.code||'network_unavailable');
          }
        }
        return stats(a,task);
      })();
      active.set(key,run);
      try{return await run;}finally{if(active.get(key)===run)active.delete(key);}
    }
    async function submitLate(task,sequence){
      const a=snapshot(),key=a.id+':'+a.epoch+':'+task;
      // The normal sender and explicit late sender share one lane. A normal
      // rejection must never reinsert a row after the late ACK deleted it.
      if(active.has(key))await active.get(key);
      if(!same(a))return {pending:0,attention:0,stale:true};
      const run=(async()=>{
        const e=(await rows(a,task)).find(r=>r.sequence===sequence);
        if(!e)return {...await stats(a,task),local_record_absent:true};
        if(!e.configuration_ref||typeof sendLate!=='function')throw new Error('此原记录缺少可核验的课堂版本，保留待人工核对。');
        const result=await sendLate(JSON.parse(JSON.stringify(e)));
        if(!same(a))return {pending:0,attention:0,stale:true};
        const ref=r=>r&&typeof r==='object'&&Number.isSafeInteger(r.version)&&r.version>0&&typeof r.id==='string'&&/^[a-f0-9]{64}$/.test(r.digest);
        const sameRef=(x,y)=>!!(x&&y&&['kind','id','version','digest'].every(k=>x[k]===y[k]));
        const saved=result?.status==='already_saved'&&result.late_ref===null&&/^[a-f0-9]{32}$/.test(result.event_ack?.event_id)&&Number.isFinite(result.event_ack?.recorded_at)&&sameRef(result.event_ack?.configuration_ref,e.configuration_ref);
        const late=ref(result?.late_ref)&&result.late_ref.kind==='run'&&/^late-[a-f0-9]{64}$/.test(result.late_ref.id)&&result.session_id===e.configuration_ref.id&&result.task_id===task&&
          (result.status==='pending'&&result.submission_ref===null||result.status==='accepted'&&ref(result.submission_ref)&&result.submission_ref.kind==='submission'&&result.submission_ref.id===task+'-'+a.id);
        if(!saved&&!late)throw Object.assign(new Error('晚到接收回执尚未核实；原记录保留，请沿用原操作重试。'),{status:0,code:'invalid_late_ack'});
        if(same(a))await transact('readwrite',s=>s.delete(e.sequence));
        return {...await stats(a,task),late:result};
      })();
      active.set(key,run);try{return await run;}finally{if(active.get(key)===run)active.delete(key);}
    }
    async function list(task){return rows(snapshot(),task);}
    return {enqueue,flush,list,submitLate};
  }
  return {create,capabilities:{typed_unknown:true,classroom_configuration:true,classroom_late_intake:true}};
})();
