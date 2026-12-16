'use strict';
// Immutable library intents only. No grades, mastery or cloud credentials are decided here.
window.ICTPracticeOutbox=(()=>{
  let opening;
  const copy=v=>structuredClone(v),hex32=v=>typeof v==='string'&&/^[a-f0-9]{32}$/.test(v);
  const canonical=v=>Array.isArray(v)?'['+v.map(canonical).join(',')+']':v&&typeof v==='object'?'{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+canonical(v[k])).join(',')+'}':JSON.stringify(v);
  const error=code=>Object.assign(new Error({identity_required:'请先确认当前登录身份。',identity_changed:'身份已变化，原身份的待传记录仍保留。',storage_unavailable:'本机存储不可用，尚未确认保存。'}[code]||'待传记录需要核对，原文仍保留。'),{code});
  function owner(v){
    if(!v||![v.account_id,v.learner_id,v.practice_instance_id].every(hex32))throw error('identity_required');
    return JSON.stringify([v.account_id,v.learner_id,v.practice_instance_id]);
  }
  function ref(v){
    if(!v||Object.keys(v).sort().join(',')!=='content_hash,namespace,question_id'||v.namespace!=='collected'||
      typeof v.question_id!=='string'||typeof v.content_hash!=='string'||
      !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(v.question_id)||!/^[a-f0-9]{64}$/.test(v.content_hash))throw error('invalid_source');
    return copy(v);
  }
  const scope=(a,r)=>a.owner+':'+canonical(r);
  function classContext(value,a,source){
    if(value===undefined||value===null)return null;
    try{
      const r=value.class_context_ref;
      if(value.context_protocol!=='ict-library-class-context-v1'||value.current_state!=='active'||
        owner(value.authenticated_identity)!==a.owner||canonical(ref(value.source_ref))!==canonical(source)||!hex32(value.class_id)||
        !Number.isSafeInteger(value.next_client_seq)||value.next_client_seq<1||value.next_client_seq>2147483647||
        !r||Object.keys(r).sort().join(',')!=='digest,id,kind,version'||r.kind!=='run'||r.version!==1||
        typeof r.id!=='string'||!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(r.id)||!/^[a-f0-9]{64}$/.test(r.digest))throw Error();
      return {ref:copy(r),minimum:value.next_client_seq};
    }catch{throw error('invalid_class_context');}
  }
  async function expectedId(a,eventId){
    const raw=new TextEncoder().encode(canonical({account:a.account_id,instance:a.practice_instance_id,event_id:eventId}));
    const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',raw));
    return 'practice-lib-event-'+[...bytes].map(x=>x.toString(16).padStart(2,'0')).join('');
  }
  function db(){
    if(!opening)opening=new Promise((resolve,reject)=>{
      if(!window.indexedDB){reject(error('storage_unavailable'));return;}
      let settled=false;const request=indexedDB.open('ict-practice-intents-v1',1);
      const fail=()=>{if(!settled){settled=true;opening=null;reject(error('storage_unavailable'));}};
      request.onupgradeneeded=e=>{
        if(e.oldVersion!==0){request.transaction.abort();return;}
        for(const name of ['events','receipts']){const s=request.result.createObjectStore(name,{keyPath:'key'});s.createIndex('owner','owner');s.createIndex('scope','scope');}
        request.result.createObjectStore('counters',{keyPath:'key'});
      };
      request.onerror=request.onblocked=fail;
      request.onsuccess=()=>{
        const d=request.result;
        if(settled){d.close();return;}
        if([...d.objectStoreNames].sort().join(',')!=='counters,events,receipts'){d.close();fail();return;}
        settled=true;d.onversionchange=()=>{d.close();opening=null;};resolve(d);
      };
    });
    return opening;
  }
  async function transaction(names,mode,work,open=db){
    const d=await open();return new Promise((resolve,reject)=>{
      let value,reason;const tx=d.transaction(names,mode);
      const fail=e=>{reason=e;try{tx.abort();}catch{reject(reason);}};
      tx.oncomplete=()=>resolve(value);tx.onerror=tx.onabort=()=>reject(reason||error('storage_unavailable'));
      try{work(tx,v=>{value=v;},fail);}catch(e){fail(e);}
    });
  }
  function create({identity,send}){
    const active=new Map();
    function snapshot(){
      const a=identity();if(a?.ready!==true||!Number.isSafeInteger(a.epoch)||a.epoch<1)throw error('identity_required');
      return {...copy(a),owner:owner(a)};
    }
    function same(a){try{const b=snapshot();return a.owner===b.owner&&a.epoch===b.epoch;}catch{return false;}}
    async function rows(a,source=null,store='events'){
      if(!same(a))return [];
      const all=await transaction([store],'readonly',(tx,set)=>{
        const request=tx.objectStore(store).index(source?'scope':'owner').getAll(source?scope(a,source):a.owner);
        request.onsuccess=()=>set(request.result);
      });
      if(!same(a))return [];
      if(store==='events')for(const r of all){
        if(r.owner!==a.owner||r.key!==a.owner+':'+r.intent?.event_id||r.scope!==scope(a,ref(r.intent?.source_ref))||r.canonical!==canonical(r.intent))throw error('invalid_local_record');
        if(r.auto_continue!==undefined&&(r.auto_continue!==true||r.intent.action!=='rate'||r.continued!==false))throw error('invalid_local_record');
      }
      return all.sort((x,y)=>x.scope.localeCompare(y.scope)||x.client_seq-y.client_seq||x.intent?.client_seq-y.intent?.client_seq);
    }
    async function enqueue(question,input,options={}){
      const a=snapshot(),source=ref(question?.source_ref),raw=copy(input),next=question?.next_client_seq;
      if(!options||typeof options!=='object'||Array.isArray(options)||Object.keys(options).some(k=>!['class_context','auto_continue'].includes(k)))throw error('invalid_class_context');
      if(options.auto_continue!==undefined&&typeof options.auto_continue!=='boolean'||options.auto_continue===true&&raw?.action!=='rate')throw error('invalid_auto_continue');
      const auto=options.auto_continue===true;
      const context=classContext(options.class_context,a,source);
      if(owner(question?.authenticated_identity)!==a.owner||question?.intent_protocol!=='ict-library-intent-v1')throw error('identity_changed');
      if(!Number.isSafeInteger(next)||next<1||next>2147483647)throw error('invalid_sequence');
      const fields={check:'action,answer',draft:'action,answer',reveal:'action',rate:'action,rating',paper_attempt:'action'};
      if(!raw||!fields[raw.action]||Object.keys(raw).sort().join(',')!==fields[raw.action])throw error('invalid_intent');
      if(['check','draft'].includes(raw.action)&&(typeof raw.answer!=='string'||raw.answer.length>30))throw error('invalid_intent');
      if(raw.action==='rate'&&!['all_correct','method_correct','partial','cannot'].includes(raw.rating))throw error('invalid_intent');
      const eventId=crypto.randomUUID(),occurred_at=new Date().toISOString(),expected=await expectedId(a,eventId);
      if(!same(a))throw error('identity_changed');
      const key=scope(a,source);
      const saved=await transaction(['events','counters',...(auto?['receipts']:[])],'readwrite',(tx,set,fail)=>{
        function write(){const request=tx.objectStore('counters').get(key);
        request.onsuccess=()=>{try{
          if(!same(a))throw error('identity_changed');
          const previous=request.result;
          if(previous&&(!Number.isSafeInteger(previous.next_seq)||previous.next_seq<1))throw error('invalid_local_counter');
          const seq=Math.max(next,previous?.next_seq||1);if(seq>2147483647)throw error('invalid_sequence');
          if(context&&seq<context.minimum)throw error('invalid_class_context_sequence');
          const intent={event_id:eventId,source_ref:source,client_seq:seq,occurred_at,...raw};
          if(context)intent.class_context_ref=copy(context.ref);
          const row={key:a.owner+':'+eventId,owner:a.owner,scope:key,intent,canonical:canonical(intent),expected_event_id:expected,state:'pending',failure:null};
          if(auto){row.auto_continue=true;row.continued=false;}
          tx.objectStore('events').add(row);tx.objectStore('counters').put({key,owner:a.owner,next_seq:seq+1});set(row);
        }catch(e){fail(e);}};
        }
        if(!auto){write();return;}
        const events=tx.objectStore('events').index('scope').getAll(key);events.onsuccess=()=>{const receipts=tx.objectStore('receipts').index('scope').getAll(key);receipts.onsuccess=()=>{try{
          if(!same(a))throw error('identity_changed');const prior=[...events.result,...receipts.result].filter(r=>r.auto_continue===true).sort((x,y)=>(x.intent?.client_seq??x.client_seq)-(y.intent?.client_seq??y.client_seq))[0];
          if(prior){if(prior.owner!==a.owner||prior.scope!==key)throw error('invalid_local_record');set(prior);return;}
          if(question.progress?.rating)throw error('already_completed');write();
        }catch(e){fail(e);}};};
      });
      if(!same(a))throw error('identity_changed');return copy(saved);
    }
    function validAck(a,row,data){
      try{return data?.schema_version===1&&data.acknowledged===true&&data.sequence_consumed===true&&
        data.event_id===row.intent.event_id&&data.client_seq===row.intent.client_seq&&data.next_client_seq===data.client_seq+1&&
        canonical(ref(data.source_ref))===canonical(row.intent.source_ref)&&owner(data.authenticated_identity)===a.owner&&
        canonical(data.class_context_ref)===canonical(row.intent.class_context_ref)&&
        ['available','unavailable'].includes(data.delivery_state)&&data.event_ref?.kind==='run'&&data.event_ref.version===1&&
        data.event_ref.id===row.expected_event_id&&/^[a-f0-9]{64}$/.test(data.event_ref.digest);}catch{return false;}
    }
    async function confirm(a,row,data){
      await transaction(['events','receipts'],'readwrite',(tx,set,fail)=>{
        const r=tx.objectStore('events').get(row.key);
        r.onsuccess=()=>{try{
          if(!same(a))throw error('identity_changed');
          if(r.result&&r.result.canonical!==row.canonical)throw error('invalid_local_record');
          const previous=tx.objectStore('receipts').get(row.key);previous.onsuccess=()=>{try{
            if(!same(a))throw error('identity_changed');const old=previous.result;
            if(old&&(old.owner!==a.owner||old.scope!==row.scope||old.event_id!==data.event_id||old.client_seq!==data.client_seq||canonical(old.event_ref)!==canonical(data.event_ref)))throw error('invalid_local_record');
            // Content-free confirmation and navigation marker, never a grade or answer cache.
            const receipt={key:row.key,owner:a.owner,scope:row.scope,event_id:data.event_id,client_seq:data.client_seq,
              event_ref:copy(data.event_ref),delivery_state:old?.delivery_state==='unavailable'?'unavailable':data.delivery_state,confirmed_at:old?.confirmed_at??Date.now()};
            if(row.intent.class_context_ref)receipt.class_context_ref=copy(row.intent.class_context_ref);
            if(row.auto_continue||old?.auto_continue){receipt.auto_continue=true;receipt.continued=old?.continued===true;}
            tx.objectStore('receipts').put(receipt);if(r.result)tx.objectStore('events').delete(row.key);set(true);
          }catch(e){fail(e);}};
        }catch(e){fail(e);}};
      });
    }
    async function attention(a,row,failure){
      await transaction(['events'],'readwrite',(tx,set,fail)=>{
        const r=tx.objectStore('events').get(row.key);
        r.onsuccess=()=>{try{
          if(!same(a))throw error('identity_changed');
          if(r.result){if(r.result.canonical!==row.canonical)throw error('invalid_local_record');tx.objectStore('events').put({...r.result,state:'attention',failure});}
          set(true);
        }catch(e){fail(e);}};
      });
    }
    async function flush(sourceRef,{retryBlocked=false}={}){
      let a;try{a=snapshot();}catch{return {stale:true,pending:null,paused:'identity'};}
      const source=ref(sourceRef),lane=scope(a,source)+':'+a.epoch;
      if(active.has(lane))return active.get(lane);
      const stale=()=>({stale:true,pending:null,paused:'identity'});
      const run=(async()=>{
        let sent=0;
        while(sent<1000){
          if(!same(a))return stale();
          let pending;try{pending=await rows(a,source);}catch(e){return {pending:null,paused:'storage',error:e.code||'storage_unavailable'};}
          if(!same(a))return stale();
          if(!pending.length)return {pending:0,sent,paused:null};
          const row=pending[0];
          if(row.state==='attention'&&!retryBlocked)return {pending:pending.length,sent,paused:row.failure?.kind||'attention'};
          let response;
          try{response=await send(copy(row.intent));}catch{
            if(!same(a))return stale();return {pending:pending.length,sent,paused:'network',error:'network_unavailable'};
          }
          if(!same(a))return stale();
          if(response?.status>=200&&response.status<300&&validAck(a,row,response.data)){
            try{await confirm(a,row,response.data);}catch(e){if(!same(a))return stale();return {pending:pending.length,sent,paused:'storage',error:e.code};}
            sent++;continue;
          }
          const code=typeof response?.data?.error==='string'?response.data.error.slice(0,120):'invalid_ack';
          if(response?.status===401||code==='csrf_failed')return {pending:pending.length,sent,paused:'identity',error:code};
          if(response?.status>=500||[408,429].includes(response?.status))return {pending:pending.length,sent,paused:'network',error:code};
          const kind=code==='practice_sequence_conflict'?'conflict':code.includes('source')?'source':code==='invalid_ack'?'invalid':'rejected';
          const failure={kind,code};
          if(Number.isSafeInteger(response?.data?.expected_client_seq))failure.expected_client_seq=response.data.expected_client_seq;
          try{await attention(a,row,failure);}catch(e){if(!same(a))return stale();return {pending:pending.length,sent,paused:'storage',error:e.code};}
          return {pending:pending.length,sent,paused:kind,error:code};
        }
        const remaining=await rows(a,source);return same(a)?{pending:remaining.length,sent,paused:'batch_limit'}:stale();
      })();
      active.set(lane,run);try{return await run;}finally{if(active.get(lane)===run)active.delete(lane);}
    }
    async function list(sourceRef=null){const a=snapshot();return copy(await rows(a,sourceRef?ref(sourceRef):null));}
    async function receipts(sourceRef=null){const a=snapshot();return copy(await rows(a,sourceRef?ref(sourceRef):null,'receipts'));}
    async function continuation(sourceRef){const a=snapshot(),source=ref(sourceRef),lane=scope(a,source),[pending,confirmed]=await Promise.all([rows(a,source),rows(a,source,'receipts')]);if(!same(a))throw error('identity_changed');
      const row=[...pending,...confirmed].filter(r=>r.auto_continue===true&&!r.continued).sort((x,y)=>(x.intent?.client_seq??x.client_seq)-(y.intent?.client_seq??y.client_seq))[0];if(!row)return null;
      const id=row.intent?.event_id||row.event_id,seq=row.intent?.client_seq??row.client_seq;
      if(row.owner!==a.owner||row.scope!==lane||row.key!==a.owner+':'+id||!Number.isSafeInteger(seq)||seq<1)throw error('invalid_local_record');
      return {protocol:'ict-library-continuation-v1',key:row.key,owner:a.owner,scope:lane,source_ref:source,event_id:id,client_seq:seq,
        state:row.intent?'pending':row.delivery_state==='available'?'confirmed':'unavailable',...(row.event_ref?{event_ref:copy(row.event_ref)}:{})};
    }
    async function continued(marker){const a=snapshot();let source;
      try{source=ref(marker.source_ref);if(marker.owner!==a.owner||marker.scope!==scope(a,source)||marker.key!==a.owner+':'+marker.event_id||marker.protocol!=='ict-library-continuation-v1')throw Error();}
      catch{throw error('invalid_continuation');}
      if(marker.state!=='confirmed')throw error('continuation_unconfirmed');
      return transaction(['receipts'],'readwrite',(tx,set,fail)=>{const request=tx.objectStore('receipts').get(marker.key);request.onsuccess=()=>{try{if(!same(a))throw error('identity_changed');const row=request.result;
        if(!row||row.auto_continue!==true||row.owner!==a.owner||row.scope!==marker.scope||row.event_id!==marker.event_id||row.client_seq!==marker.client_seq||canonical(row.event_ref)!==canonical(marker.event_ref))throw error('invalid_continuation');
        if(row.delivery_state!=='available')throw error('continuation_unconfirmed');tx.objectStore('receipts').put({...row,continued:true});set(true);
      }catch(e){fail(e);}};});
    }
    return {enqueue,flush,list,receipts,continuation,continued};
  }
  let selectionOpening;
  const selectionProtocol='ict-core-selection-v1', positive=n=>Number.isSafeInteger(n)&&n>=1&&n<=2147483647;
  function selectionDB(){
    if(!selectionOpening)selectionOpening=new Promise((resolve,reject)=>{
      const r=indexedDB.open('ict-practice-core-selections-v1',1);let failed=false;
      const fail=()=>{failed=true;reject(error('storage_unavailable'));};
      r.onerror=r.onblocked=fail;
      r.onupgradeneeded=e=>{if(e.oldVersion!==0){r.transaction.abort();return;}const q=r.result.createObjectStore('pending',{keyPath:'key'});q.createIndex('owner','owner');r.result.createObjectStore('counters',{keyPath:'key'});};
      r.onsuccess=()=>{const d=r.result;if(failed||[...d.objectStoreNames].sort().join(',')!=='counters,pending'){d.close();fail();return;}d.onversionchange=()=>{d.close();selectionOpening=null;};resolve(d);};
    }).catch(e=>{selectionOpening=null;throw e;});
    return selectionOpening;
  }
  const selectionTx=(stores,mode,work)=>transaction(stores,mode,work,selectionDB);
  function coreSource(s){const q=s?.question_ref;if(typeof s?.id!=='string'||!/^[a-f0-9]{32}$/.test(s.id)||!q||Object.keys(q).sort().join(',')!=='content_hash,namespace,question_id'||q.namespace!=='core'||!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,239}$/.test(q.question_id||'')||!/^[a-f0-9]{64}$/.test(q.content_hash||''))throw error('invalid_source');return copy(q);}
  const coreLane=(a,s)=>canonical([a.owner,s.id,coreSource(s)]);
  function createSelections({identity,send}){
    const active=new Map();
    function actor(){const a=identity();if(a?.ready!==true||!positive(a.epoch))throw error('identity_required');return {...copy(a),owner:owner(a)};}
    function verify(a){const b=actor();if(b.owner!==a.owner||b.epoch!==a.epoch)throw error('identity_changed');}
    async function rows(a){const list=await selectionTx(['pending'],'readonly',(tx,set)=>{const r=tx.objectStore('pending').index('owner').getAll(a.owner);r.onsuccess=()=>set(r.result);});verify(a);
      for(const r of list){const i=r.intent;if(r.owner!==a.owner||r.lane!==coreLane(a,{id:i?.session_id,question_ref:i?.question_ref})||r.key!==canonical([a.owner,i.event_id])||r.canonical!==canonical(i)||!positive(i.client_seq))throw error('invalid_local_record');}
      return list.sort((x,y)=>x.lane.localeCompare(y.lane)||x.intent.client_seq-y.intent.client_seq);}
    async function enqueue(session,answer,next){const a=actor(),ref=coreSource(session),lane=coreLane(a,session);
      if(typeof answer!=='string'||answer.length>26||!positive(next))throw error('invalid_intent');
      const event_id=crypto.randomUUID(),occurred_at=new Date().toISOString();
      const result=await selectionTx(['pending','counters'],'readwrite',(tx,set,fail)=>{const r=tx.objectStore('counters').get(lane);r.onsuccess=()=>{try{verify(a);
        if(r.result&&(!positive(r.result.last_seq)||r.result.owner!==a.owner))throw error('invalid_local_counter');
        const client_seq=Math.max(next,(r.result?.last_seq||0)+1);if(!positive(client_seq))throw error('invalid_sequence');
        const intent={event_id,session_id:session.id,question_ref:ref,client_seq,answer,occurred_at},key=canonical([a.owner,event_id]);
        const row={key,owner:a.owner,lane,intent,canonical:canonical(intent),state:'pending',failure:null};
        tx.objectStore('pending').add(row);tx.objectStore('counters').put({key:lane,owner:a.owner,last_seq:client_seq});set(row);
      }catch(e){fail(e);}};});verify(a);return copy(result);}
    async function update(a,row,failure){await selectionTx(['pending'],'readwrite',(tx,set,fail)=>{const s=tx.objectStore('pending'),r=s.get(row.key);r.onsuccess=()=>{try{verify(a);if(r.result){if(r.result.owner!==a.owner||r.result.canonical!==row.canonical)throw error('invalid_local_record');if(failure)s.put({...r.result,state:'attention',failure});else s.delete(row.key);}set(true);}catch(e){fail(e);}};});}
    async function accepts(a,r,data){try{const i=r.intent,digest=await expectedId(a,i.event_id),ref=data.event_ref;
      return data.schema_version===1&&data.protocol===selectionProtocol&&data.selection_only===true&&data.sequence_consumed===true&&owner(data.authenticated_identity)===a.owner&&data.session_id===i.session_id&&canonical(data.question_ref)===canonical(i.question_ref)&&data.event_id===i.event_id&&data.client_seq===i.client_seq&&data.next_client_seq===i.client_seq+1&&ref.kind==='run'&&ref.version===1&&ref.id===digest.replace('practice-lib-event-','practice-core-selection-')&&/^[a-f0-9]{64}$/.test(ref.digest);
    }catch{return false;}}
    async function laneFlush(a,lane,retry){if(active.has(lane))return active.get(lane);
      const job=(async()=>{for(const r of (await rows(a)).filter(x=>x.lane===lane)){if(r.state==='attention'&&!retry)return;let result;try{result=await send(copy(r.intent));}catch{verify(a);return;}verify(a);
        if(result?.status>=200&&result.status<300&&await accepts(a,r,result.data)){await update(a,r,null);continue;}
        if(result?.status>=500||[401,408,429].includes(result?.status))return;
        const code=typeof result?.data?.error==='string'?result.data.error.slice(0,120):'invalid_ack',seq=result?.data?.expected_client_seq;
        await update(a,r,{code,...(positive(seq)?{expected_client_seq:seq}:{})});return;
      }})();active.set(lane,job);try{await job;}finally{if(active.get(lane)===job)active.delete(lane);}}
    async function flush(session=null,{retryBlocked=false}={}){const a=actor();const lanes=session?[coreLane(a,session)]:[...new Set((await rows(a)).map(r=>r.lane))];for(const lane of lanes){await laneFlush(a,lane,retryBlocked);verify(a);}return copy(await rows(a));}
    async function list(session=null){const a=actor(),items=await rows(a);return copy(session?items.filter(r=>r.lane===coreLane(a,session)):items);}
    return {enqueue,flush,list};
  }
  return {create,createSelections,protocol:'ict-library-intent-v1',selectionProtocol};
})();
