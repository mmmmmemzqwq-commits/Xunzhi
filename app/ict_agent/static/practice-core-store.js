/* Separate IndexedDB queue. Never upgrades or clears the old daily stores. */
var LearningOffline=(()=>{
  'use strict';
  const E='learning_events_v1',C='learning_counters_v1',G='learning_content_v1';
  const kinds=new Set(['attempt','self_report','finish','skip','hint_request','reveal_request']);
  let opening;
  const assert=(ok,msg)=>{if(!ok)throw Error(msg);};
  const copy=v=>structuredClone(v);
  function canonical(v){
    if(Array.isArray(v))return '['+v.map(canonical).join(',')+']';
    if(v&&typeof v==='object')return '{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}';
    const text=JSON.stringify(v);assert(text!==undefined,'不能保存不可序列化事件');return text;
  }
  const id=v=>typeof v==='string'&&v.trim().length>0&&v.length<=128;
  const size=v=>[...v].length;
  function validateEvent(event){
    const p=event.payload,k=event.kind,keys=Object.keys(p).sort().join(',');
    assert(Number.isInteger(event.client_seq)&&event.client_seq>=1&&event.client_seq<=2147483647,'会话序号超出范围');
    const stamp=event.occurred_at;
    const parts=typeof stamp==='string'&&stamp.match(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$/);
    assert(parts&&stamp.length<=64&&Number.isFinite(Date.parse(stamp)),'事件时间需为带时区的ISO时间');
    const day=new Date(0);day.setUTCFullYear(+parts[1],+parts[2]-1,+parts[3]);
    assert(day.getUTCFullYear()===+parts[1]&&day.getUTCMonth()===+parts[2]-1&&day.getUTCDate()===+parts[3]
      &&+parts[4]<24&&+parts[5]<60&&+parts[6]<60,'事件时间无效');
    if(k==='attempt'){
      assert(keys==='answer'||keys==='answer,steps','作答字段无效');
      assert(typeof p.answer==='string'&&size(p.answer)<=4000||Array.isArray(p.answer)&&p.answer.length<=26&&p.answer.every(v=>typeof v==='string'&&size(v)<=40),'答案过长或格式无效');
      assert(typeof(p.steps??'')==='string'&&size(p.steps??'')<=4000,'思路过长或格式无效');
      assert(!('steps' in p)||typeof p.steps==='string','思路格式无效');
    }else if(k==='self_report')assert(keys==='level'&&['all_correct','method_correct','partial','cannot'].includes(p.level),'自评值无效');
    else if(k==='hint_request')assert(keys==='level'&&Number.isInteger(p.level)&&p.level>=1&&p.level<=3,'提示等级无效');
    else if(k==='skip')assert(keys==='reason'&&typeof p.reason==='string'&&p.reason.trim()&&size(p.reason)<=1000,'跳过原因无效');
    else assert(keys==='','该事件不接受额外字段');
    assert(new TextEncoder().encode(canonical(event)).length<=18000,'事件超过18000字节，尚未保存，请缩短输入');
  }
  function scope(learner,session){
    const hash=session?.question_ref?.content_hash;
    assert(id(learner)&&id(session?.id)&&typeof hash==='string'&&/^[a-f0-9]{64}$/.test(hash),'学习者、会话或版本无效');
    return {key:JSON.stringify([learner,session.id,hash]),learner,session_id:session.id,content_hash:hash};
  }
  function db(){
    if(!opening)opening=new Promise((resolve,reject)=>{
      const r=indexedDB.open('xunzhi-learning-v1',1);
      r.onupgradeneeded=()=>{
        const d=r.result,s=d.createObjectStore(E,{keyPath:'key'});
        s.createIndex('event',['learner','event_id'],{unique:true});s.createIndex('learner','learner');s.createIndex('scope','scope');
        d.createObjectStore(C,{keyPath:'key'});d.createObjectStore(G,{keyPath:'key'});
      };
      r.onsuccess=()=>{const d=r.result;d.onversionchange=()=>{d.close();opening=null;};resolve(d);};
      r.onerror=()=>{opening=null;reject(r.error||Error('浏览器存储不可用'));};
      r.onblocked=()=>{opening=null;reject(Error('请关闭旧版页面后重试存储升级'));};
    });return opening;
  }
  async function tx(names,mode,fn){
    const d=await db();return new Promise((resolve,reject)=>{
      const t=d.transaction(names,mode),stores=Object.fromEntries(names.map(n=>[n,t.objectStore(n)]));let value,failure;
      const fail=e=>{failure=e;try{t.abort();}catch{}};
      t.oncomplete=()=>resolve(value);t.onabort=()=>reject(failure||t.error||Error('本地保存失败'));t.onerror=()=>{};
      try{fn(stores,v=>value=v,fail);}catch(e){fail(e);}
    });
  }
  const records=learner=>{assert(id(learner),'学习者无效');return tx([E],'readonly',(s,done)=>{
    const r=s[E].index('learner').getAll(learner);r.onsuccess=()=>done(r.result);
  });};
  const pending=async learner=>(await records(learner)).filter(r=>!['accepted','rejected'].includes(r.state))
    .sort((a,b)=>a.scope.localeCompare(b.scope)||a.event.client_seq-b.event.client_seq);
  async function enqueue(learner,session,input){
    const identity=scope(learner,session);
    assert(input&&typeof input==='object'&&Object.keys(input).every(k=>['event_id','kind','payload','occurred_at'].includes(k)),'事件字段无效');
    assert(kinds.has(input.kind)&&input.payload&&typeof input.payload==='object'&&!Array.isArray(input.payload),'事件类型或内容无效');
    const eventId=input.event_id||crypto.randomUUID();assert(id(eventId),'事件ID无效');
    const payload=copy(input.payload),body=canonical({kind:input.kind,payload});assert(body.length<=16000,'事件过长');
    const baseline=session.last_client_seq??0;assert(Number.isSafeInteger(baseline)&&baseline>=0,'会话序号无效');
    return tx([E,C],'readwrite',(stores,done,fail)=>{
      const events=stores[E],counters=stores[C],r=events.index('event').get([learner,eventId]);
      r.onsuccess=()=>{try{
        if(r.result){const old=r.result;assert(old.scope===identity.key&&old.body===body&&(!input.occurred_at||input.occurred_at===old.event.occurred_at),'事件ID冲突，原始作答已保留');done(old);return;}
        const q=events.index('scope').getAll(identity.key);
        q.onsuccess=()=>{try{
          const terminal=q.result.find(row=>row.event.kind===input.kind&&['finish','skip'].includes(input.kind)&&row.state!=='rejected');
          if(terminal){done(terminal);return;}
          const read=counters.get(identity.key);
          read.onsuccess=()=>{try{
            const seq=Math.max(read.result?.last_seq||0,baseline)+1;
            const event={event_id:eventId,session_id:session.id,client_seq:seq,kind:input.kind,payload,occurred_at:input.occurred_at||new Date().toISOString()};
            validateEvent(event); // aborts both event and counter writes on failure
            const row={key:JSON.stringify([learner,session.id,identity.content_hash,seq]),scope:identity.key,learner,
              session_id:session.id,content_hash:identity.content_hash,event_id:eventId,event,body,state:'pending',error:null,receipt:null};
            events.add(row);counters.put({key:identity.key,last_seq:seq});done(row);
          }catch(e){fail(e);}};
        }catch(e){fail(e);}};
      }catch(e){fail(e);}};
    });
  }
  // One transaction commits both events: refresh and double clicks cannot leave a half-finished self report.
  async function completeSelf(learner,session,level){
    const identity=scope(learner,session);
    return tx([E,C],'readwrite',(stores,done,fail)=>{
      const events=stores[E],counters=stores[C],read=events.index('scope').getAll(identity.key);
      read.onsuccess=()=>{const rows=read.result,terminal=rows.find(r=>r.event.kind==='finish'&&r.state!=='rejected');
        if(terminal){done(terminal);return;}
        const counter=counters.get(identity.key);counter.onsuccess=()=>{try{
          let seq=Math.max(counter.result?.last_seq||0,session.last_client_seq||0);
          const report=rows.find(r=>r.event.kind==='self_report'&&r.state!=='rejected');
          let finish;
          for(const input of [...(report||session.progress?.has_self_report?[]:[{kind:'self_report',payload:{level}}]),{kind:'finish',payload:{}}]){
            const event={event_id:crypto.randomUUID(),session_id:session.id,client_seq:++seq,...input,occurred_at:new Date().toISOString()};validateEvent(event);
            const row={key:JSON.stringify([learner,session.id,identity.content_hash,seq]),scope:identity.key,learner,session_id:session.id,content_hash:identity.content_hash,event_id:event.event_id,event,body:canonical(input),state:'pending',error:null,receipt:null};
            if(input.kind==='finish'){row.auto_continue=true;row.continued=false;finish=row;}events.add(row);
          }
          counters.put({key:identity.key,last_seq:seq});done(finish);
        }catch(e){fail(e);}};
      };
    });
  }
  async function continuation(learner,session){return (await records(learner)).find(r=>r.session_id===session.id&&r.auto_continue&&!r.continued&&r.state!=='rejected');}
  async function continued(row){return tx([E],'readwrite',(s,done)=>{const read=s[E].get(row.key);read.onsuccess=()=>{if(read.result)s[E].put({...read.result,continued:true});done(true);};});}
  const scalar=(target,source,keys)=>{for(const k of keys)if(['string','number','boolean'].includes(typeof source?.[k])||source?.[k]===null)target[k]=source[k];return target;};
  const safeReceipt=r=>({...scalar({},r,['event_id','status','outcome','sequence_consumed','next_client_seq','expected_client_seq']),
    data:scalar({},r.data,['saved','correct','granted','kind','level','terminal_event_id','finished','skipped','already_finished','error'])});
  async function update(row,state,error,receipt){
    return tx([E],'readwrite',(s,done,fail)=>{
      const r=s[E].get(row.key);r.onsuccess=()=>{try{
        assert(r.result&&canonical(r.result.event)===canonical(row.event),'事件记录冲突，停止同步');
        const current=r.result;if(['accepted','rejected'].includes(current.state)&&!receipt){done(current);return;}
        const next={...current,state,error,receipt:receipt?safeReceipt(receipt):current.receipt};s[E].put(next);done(next);
      }catch(e){fail(e);}};
    });
  }
  async function deliver(row,send){
    let r;try{r=await send(copy(row.event),{learner:row.learner,session_id:row.session_id,content_hash:row.content_hash});}
    catch(e){r=e.receipt;if(!r){await update(row,'pending',e.message||'未收到确认');return {pause:'network'};}}
    if(!r||r.event_id!==row.event_id||!Number.isInteger(r.status)||typeof r.sequence_consumed!=='boolean'){
      await update(row,'conflict','服务器确认格式无效');return {pause:'protocol'};
    }
    if(r.sequence_consumed){
      const accepted=r.outcome==='accepted'&&r.status>=200&&r.status<300,rejected=r.outcome==='rejected'&&r.status>=400&&r.status<500;
      if((!accepted&&!rejected)||r.next_client_seq!==row.event.client_seq+1){await update(row,'conflict','服务器序号确认不一致');return {pause:'protocol'};}
      await update(row,accepted?'accepted':'rejected',null,r);return {consumed:true,rejected};
    }
    await update(row,r.status===409||r.status===400?'conflict':'pending',r.data?.error||'等待同步');
    return {pause:r.status===401||r.status===403?'identity':r.status===409?'sequence':r.status===503?'unavailable':r.status===400?'invalid':'rejected',expected:r.expected_client_seq};
  }
  async function drainNow(learner,send){
    const result={accepted:0,rejected:0,paused:null};
    for(const row of await pending(learner)){
      let outcome=await deliver(row,send);
      if(outcome.pause==='sequence'&&Number.isInteger(outcome.expected)&&outcome.expected<row.event.client_seq){
        const prefix=(await records(learner)).filter(r=>r.scope===row.scope&&r.event.client_seq>=outcome.expected&&r.event.client_seq<row.event.client_seq).sort((a,b)=>a.event.client_seq-b.event.client_seq);
        if(prefix.length===row.event.client_seq-outcome.expected){
          let repaired=true;for(const prior of prefix){if(!(await deliver(prior,send)).consumed){repaired=false;break;}}
          if(repaired)outcome=await deliver(row,send);
        }
      }
      if(!outcome.consumed){result.paused=outcome.pause;break;}
      result[outcome.rejected?'rejected':'accepted']++;
    }return result;
  }
  async function drain(learner,send){
    assert(id(learner)&&typeof send==='function','同步参数无效');
    if(navigator.locks)return navigator.locks.request('xunzhi-learning-drain:'+learner,()=>drainNow(learner,send));
    // Without Web Locks, concurrent sends keep the same id/body for server idempotency.
    return drainNow(learner,send);
  }
  const media=(items,allowed)=>(Array.isArray(items)?items:[]).filter(m=>allowed(m?.owner)).map(m=>scalar({},m,['owner','path','sha256','order']));
  function publicQuestion(q){
    const r=scalar({},q,['schema_version','release_id','stem','question_type','grade','unit_id','primary_skill','difficulty','plan_reason','plan_purpose','plan_source']);
    if(q?.ref)r.ref=scalar({},q.ref,['namespace','question_id','content_hash']);
    r.options=(Array.isArray(q?.options)?q.options:[]).map(o=>scalar({},o,['id','text']));
    r.media=media(q?.media,o=>o==='stem'||typeof o==='string'&&o.startsWith('option:'));return r;
  }
  function publicSession(s){
    const r=scalar({},s,['id','mode','assessment_mode','content_state','state','last_client_seq','assigned_day','finished_day']);
    if(s.progress)r.progress=scalar({},s.progress,['has_attempt','has_self_report','revealed']);
    if(s?.question_ref)r.question_ref=scalar({},s.question_ref,['namespace','question_id','content_hash']);
    if(s?.question)r.question=publicQuestion(s.question);return r;
  }
  function snapshot(state){
    const r=scalar({},state,['learner','day','connected']);if(state?.session)r.session=publicSession(state.session);
    if(state?.round){r.round=scalar({},state.round,['id','day','stage','state','scope_id','release_id','generation','restarted_from']);
      r.round.items=(state.round.items||[]).map(i=>({...scalar({},i,['id','position','mode','state']),
        ...(i.question?{question:publicQuestion(i.question)}:{}),...(i.session?{session:publicSession(i.session)}:{})}));}
    return r;
  }
  async function storeGrantedContent(learner,session,receipt,content){
    const identity=scope(learner,session);
    return tx([E,G],'readwrite',(s,done,fail)=>{
      const r=s[E].index('event').get([learner,receipt?.event_id]);r.onsuccess=()=>{try{
        const row=r.result;
        assert(row&&row.scope===identity.key&&row.state==='accepted'&&row.receipt?.data?.granted===true&&canonical(row.receipt)===canonical(safeReceipt(receipt)),'尚未收到该内容的有效授权确认');
        const kind=row.event.kind==='hint_request'?'hint':row.event.kind==='reveal_request'?'answer':null;
        assert(kind,'该事件不是内容授权');const level=kind==='hint'?row.event.payload.level:null;let value;
        if(kind==='hint'){assert(typeof content?.text==='string','提示正文无效');value={text:content.text,media:media(content.media,o=>o==='hint:'+level)};}
        else{assert(typeof content?.answer==='string'||Array.isArray(content?.answer)&&content.answer.every(v=>typeof v==='string'),'答案格式无效');assert(typeof content.explanation==='string','解析格式无效');
          value={answer:copy(content.answer),explanation:content.explanation,media:media(content.media,o=>o==='explanation')};}
        s[G].put({key:JSON.stringify([identity.key,kind,level]),event_id:row.event_id,value});done(value);
      }catch(e){fail(e);}};
    });
  }
  async function grantedContent(learner,session,kind,level=null){
    const identity=scope(learner,session);return tx([G],'readonly',(s,done)=>{const r=s[G].get(JSON.stringify([identity.key,kind,level]));r.onsuccess=()=>done(r.result?.value);});
  }
  return {enqueue,completeSelf,continuation,continued,pending,drain,storeGrantedContent,grantedContent,snapshot};
})();
