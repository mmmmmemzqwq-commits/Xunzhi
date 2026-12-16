'use strict';
window.ICTDocumentExports=(()=>{
  const mounted=new Set(),hex32=/^[a-f0-9]{32}$/,hex64=/^[a-f0-9]{64}$/;
  const canonical=v=>Array.isArray(v)?v.map(canonical):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])])):v;
  const same=(a,b)=>JSON.stringify(canonical(a))===JSON.stringify(canonical(b));
  const closed=(v,keys)=>!!v&&typeof v==='object'&&!Array.isArray(v)&&Object.keys(v).sort().join(',')===[...keys].sort().join(',');
  const fail=()=>{throw new Error('document_receipt_invalid');};
  const ensure=(v)=>{if(!v)fail();};
  function displayFlags(v){ensure(closed(v,['version','knowledge_points','reasoning_goals','reference_time'])&&v.version==='student-display-v1'&&['knowledge_points','reasoning_goals','reference_time'].every(k=>typeof v[k]==='boolean'));return JSON.parse(JSON.stringify(v));}
  function ref(r,kind){ensure(closed(r,['kind','id','version','digest'])&&r.kind===kind&&hex32.test(r.id)&&Number.isSafeInteger(r.version)&&r.version>=1&&r.version<=999999999&&hex64.test(r.digest));return r;}
  function source(s){
    ensure(s&&typeof s==='object');
    const extra=Object.hasOwn(s,'display')?['display']:[];if(extra.length)displayFlags(s.display);
    if(s.kind==='bank'){
      ensure(closed(s,['kind','question_refs',...extra])&&Array.isArray(s.question_refs)&&s.question_refs.length>=1&&s.question_refs.length<=64);
      s.question_refs.forEach(r=>ref(r,'question'));ensure(new Set(s.question_refs.map(r=>r.id)).size===s.question_refs.length);
    }else{
      const whole=Object.hasOwn(s,'whole');ensure(['task','paper'].includes(s.kind)&&closed(s,['kind',s.kind+'_id',whole?'whole':'numbers',...extra])&&hex32.test(s[s.kind+'_id']));
      if(whole)ensure(s.whole===true);
      else ensure(Array.isArray(s.numbers)&&s.numbers.length>=1&&s.numbers.length<=64&&s.numbers.every(n=>typeof n==='string'&&/^[1-9][0-9]{0,3}$/.test(n))&&new Set(s.numbers).size===s.numbers.length);
    }
    return JSON.parse(JSON.stringify(s));
  }
  async function hash(v){const b=typeof v==='string'?new TextEncoder().encode(v):v;return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',b)),x=>x.toString(16).padStart(2,'0')).join('');}
  function metadata(m,r){
    const base=['job_id','job_ref','creation_ref','actor_id','command_id','source','variant','request_digest','context_digest','state','created_at','expires_at','attempts','error_code','cleanup_pending','delivery_state'];
    const ready=m?.delivery_state==='ready';ensure(closed(m,ready?[...base,'export_ref','sha256','size','filename']:base));
    ensure(hex32.test(m.job_id)&&m.actor_id===r.actor_id&&m.command_id===r.command_id&&same(source(m.source),r.source)&&m.variant===r.variant&&m.request_digest===r.request_digest&&hex64.test(m.context_digest));
    ref(m.job_ref,'run');ref(m.creation_ref,'run');ensure(m.job_ref.id===m.job_id&&m.creation_ref.id===m.job_id&&m.creation_ref.version===1);
    ensure(['queued','running','complete','failed','expired'].includes(m.state)&&['pending','ready','restricted','unavailable','failed','expired'].includes(m.delivery_state));
    ensure(Number.isFinite(m.created_at)&&m.created_at>0&&Number.isFinite(m.expires_at)&&m.expires_at>m.created_at&&m.expires_at-m.created_at<=3600);
    ensure(Number.isInteger(m.attempts)&&m.attempts>=0&&m.attempts<=3&&typeof m.cleanup_pending==='boolean'&&(m.error_code===null||typeof m.error_code==='string'));
    ensure(!ready||m.state==='complete');ensure(m.delivery_state!=='expired'||m.state==='expired');ensure(m.delivery_state!=='failed'||m.state==='failed');
    if(r.job_id)ensure(m.job_id===r.job_id&&same(m.creation_ref,r.meta.creation_ref)&&m.context_digest===r.meta.context_digest&&m.created_at===r.meta.created_at&&m.expires_at===r.meta.expires_at&&m.job_ref.version>=r.meta.job_ref.version);
    if(ready){ref(m.export_ref,'export');ensure(hex64.test(m.sha256)&&Number.isSafeInteger(m.size)&&m.size>=1000&&m.size<=32*1024*1024&&typeof m.filename==='string'&&m.filename.length<=160&&/\.pdf$/.test(m.filename)&&!/[\\/\x00-\x1f\x7f]/.test(m.filename));}
    return JSON.parse(JSON.stringify(m));
  }
  function record(raw,identity){
    ensure(closed(raw,['schema','actor_id','source','variant','command_id','request_digest','job_id','meta','handed_off'])&&raw.schema===1&&raw.actor_id===identity.actor_id&&same(source(raw.source),identity.source)&&raw.variant===identity.variant&&raw.request_digest===identity.request_digest);
    ensure(typeof raw.command_id==='string'&&/^[a-zA-Z0-9_-]{1,128}$/.test(raw.command_id)&&typeof raw.handed_off==='boolean');
    if(raw.job_id===null)ensure(raw.meta===null&&!raw.handed_off);else{ensure(hex32.test(raw.job_id)&&raw.meta?.job_id===raw.job_id);metadata(raw.meta,{...raw,job_id:null});}
    return raw;
  }
  function node(tag,cls,text){const n=document.createElement(tag);n.className=cls;if(text)n.textContent=text;return n;}
  function displayFields(parent,{id,initial=null,onChange=()=>{}}={}){
    const element=node('details','doc-display');if(id)element.id=id;element.append(node('summary','','学生版展示选项'));
    element.append(node('p','doc-status','只显示已确认的数据；任务的隐藏策略优先。未记录目标或时长会明确标注。学生实际收到知识点／目标提示后会留存帮助记录，不自动判分或增加掌握进度。'));
    const fields={};for(const [key,label] of [['knowledge_points','显示关联知识点'],['reasoning_goals','显示教师训练／推理目标'],['reference_time','显示参考时长']]){
      const wrap=node('label','doc-display-label'),n=node('input','doc-display-choice');n.type='checkbox';n.dataset.docDisplay=key;if(id)n.id=id+'-'+key;
      n.addEventListener('change',onChange);wrap.append(n,document.createTextNode(label));element.append(wrap);fields[key]=n;
    }
    function set(raw){const data=raw===null||raw===undefined?null:displayFlags(raw);for(const key of Object.keys(fields))fields[key].checked=data?.[key]===true;}
    function read(){const values=Object.fromEntries(Object.entries(fields).map(([k,n])=>[k,n.checked]));return Object.values(values).some(Boolean)?{version:'student-display-v1',...values}:null;}
    set(initial);parent.append(element);return {element,read,set,disable(v){for(const n of Object.values(fields))n.disabled=v;}};
  }
  function attach(parent,options){
    const owner=options.actor(),host=node('div','doc-controls');host.dataset.docKind=options.kind||'single';if(options.number)host.dataset.docNumber=options.number;
    const title=node('span','doc-label',options.title||'本题资料'),actions=node('div','doc-actions'),status=node('p','doc-status');status.setAttribute('role','status');status.setAttribute('aria-live','polite');status.setAttribute('aria-atomic','true');
    let variant=null;if((options.variants||[]).length>1){const l=node('label','doc-version-label','版本');variant=node('select','doc-variant');for(const [value,label] of options.variants){const o=node('option','',label);o.value=value;variant.append(o);}l.append(variant);actions.append(l);}
    const make=(cls,label,fn)=>{const b=node('button','secondary '+cls,label);b.type='button';b.addEventListener('click',fn);actions.append(b);return b;};
    const request=make('doc-request',options.label||'下载本题PDF',()=>act('request')),
      retry=make('doc-retry','沿用原请求重试',()=>act('retry')),
      download=make('doc-download','下载已生成PDF',()=>act('download'));
    retry.hidden=true;download.hidden=true;host.append(title,actions,status);parent.append(host);
    const display=options.allowDisplay?displayFields(host,{onChange:()=>refresh()}):null;
    let serial=0,dead=false,timer=null,busy=false,key=null,identity=null,stored=null;
    const alive=t=>!dead&&serial===t&&host.isConnected&&options.valid()&&options.actor()?.id===owner.id&&options.actor()?.epoch===owner.epoch;
    function paint(state,message){host.dataset.state=state;if(status.textContent!==message)status.textContent=message;}
    function regenerable(m){return !!m&&(['failed','expired'].includes(m.state)||m.state==='complete'&&['restricted','unavailable'].includes(m.delivery_state));}
    function controls(){const m=stored?.meta,renew=regenerable(m);request.hidden=!!stored&&!renew;request.textContent=renew?'按当前来源重新生成PDF':options.label||'下载本题PDF';retry.hidden=!stored||!!m&&m.delivery_state==='ready'||renew;download.hidden=m?.delivery_state!=='ready';for(const b of [request,retry,download])b.disabled=busy||!identity;if(variant)variant.disabled=busy;if(display){display.element.hidden=variant&&variant.value!=='student';display.disable(busy);}}
    function read(){const raw=localStorage.getItem(key);return raw===null?null:record(JSON.parse(raw),identity);}
    function save(next){const latest=read();if(latest&&latest.command_id!==next.command_id)throw new Error('document_intent_changed');localStorage.setItem(key,JSON.stringify(next));ensure(same(read(),next));stored=next;}
    function show(){
      controls();const m=stored?.meta;
      if(!stored){paint('idle',options.kind==='selection'?'勾选需要的题目后生成资料；不会创建或发布新试卷。':'下载不会自动判分或增加掌握进度；学生实际收到知识提示会留存帮助记录。');return;}
      if(!m){paint('error','原请求结果尚未确认，请沿用原编号重试。');return;}
      if(m.delivery_state==='restricted'){paint('restricted','当前身份、来源或反馈条件已变化，旧文件暂不提供。'+(regenerable(m)?'可按当前来源显式重新生成，后端会再次核验权限。':'原请求结果未终结，请沿用原编号重试核对。'));return;}
      if(m.delivery_state==='ready'){paint('ready',stored.handed_off?'已交给浏览器下载；可再次核验并下载。':'PDF已生成，可核验并下载。');return;}
      if(m.state==='failed'){paint('failed','生成失败，原作答保留。核对来源后可重新生成。'+(m.cleanup_pending?' 有私有临时文件待后台清理。':''));return;}
      if(m.state==='expired'){paint('expired','此文件已过期，可重新生成；已有下载副本不受影响。');return;}
      if(m.delivery_state==='unavailable'){paint('error','原文件暂不可用，未交付损坏内容。可按当前来源显式重新生成。');return;}
      paint(m.state,m.state==='running'?'正在生成PDF，可以继续作答。':'已排队，可以继续作答。');
    }
    function accept(m){const checked=metadata(m,stored),latest=read();ensure(latest&&latest.command_id===stored.command_id);const next={...stored,job_id:checked.job_id,meta:checked,handed_off:latest.handed_off};save(next);host.dataset.lastSync=String(Number(host.dataset.lastSync||0)+1);show();return checked;}
    async function get(t){const result=await options.api('/document-jobs/'+stored.job_id);if(!alive(t))return null;return accept(result);}
    function schedule(t,auto){clearTimeout(timer);if(alive(t)&&stored?.meta?.delivery_state==='pending'&&['queued','running'].includes(stored.meta.state))timer=setTimeout(()=>poll(t,auto),800);}
    async function poll(t,auto){
      if(!alive(t)||busy)return;busy=true;controls();try{const m=await get(t);if(!m)return;if(m.delivery_state==='ready'&&auto&&!stored.handed_off)await deliver(t);}
      catch(e){if(alive(t)){paint('error','状态读取未完成；请沿用原请求重试，当前作答不受影响。');}}
      finally{if(alive(t)){busy=false;controls();schedule(t,auto);}}
    }
    async function deliver(t){
      const m=await get(t);if(!m||m.delivery_state!=='ready')return;const r=m.export_ref;
      const response=await fetch('/api/ict/workflow/document-exports/'+r.id+'/'+r.version+'/'+r.digest+'.pdf',{credentials:'same-origin',cache:'no-store'});
      if(!alive(t))return;if(!response.ok){if(response.status===401)await options.reauth();if(response.status===403||response.status===404){await get(t);return;}throw new Error('document_binary_failed');}
      ensure(response.headers.get('Content-Type')?.split(';')[0].trim()==='application/pdf');const bytes=await response.arrayBuffer();if(!alive(t))return;
      ensure(bytes.byteLength===m.size&&new TextDecoder().decode(bytes.slice(0,5))==='%PDF-'&&new TextDecoder().decode(bytes.slice(-2048)).includes('%%EOF'));
      const digest=await hash(bytes);if(!alive(t))return;ensure(digest===m.sha256);
      // A file response can be delayed after the server read. Reauthorize once more
      // before handing any bytes to the browser, without trusting a cached blob.
      const fresh=await get(t);if(!fresh||fresh.delivery_state!=='ready')return;ensure(same(fresh.export_ref,r)&&fresh.sha256===digest&&fresh.size===bytes.byteLength);
      const latest=read();ensure(latest?.command_id===stored.command_id);save({...stored,handed_off:true});if(!alive(t))return;
      const url=URL.createObjectURL(new Blob([bytes],{type:'application/pdf'})),a=node('a','');a.href=url;a.download=fresh.filename;a.hidden=true;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);show();
    }
    async function act(kind){
      if(busy||!identity)return;const t=serial;busy=true;clearTimeout(timer);controls();
      try{
        stored=read();
        if(kind==='download'){ensure(stored?.job_id);await deliver(t);return;}
        if(!stored||kind==='request'&&regenerable(stored.meta)){
          const next={schema:1,...identity,command_id:crypto.randomUUID(),job_id:null,meta:null,handed_off:false};
          // Only an explicit action replaces a confirmed old outcome. Keep its
          // identity; a lost ACK/pending request must always reuse its own nonce.
          if(stored){const old=stored.command_id;ensure(read()?.command_id===old);const archive=key+':history:'+old,prior=localStorage.getItem(archive);ensure(prior===null||same(JSON.parse(prior),stored));localStorage.setItem(archive,JSON.stringify(stored));ensure(same(JSON.parse(localStorage.getItem(archive)),stored));localStorage.setItem(key,JSON.stringify(next));stored=record(JSON.parse(localStorage.getItem(key)),identity);ensure(stored.command_id===next.command_id);}else save(next);
        }
        if(!alive(t))return;show();paint('requesting','正在核对下载请求，可以继续作答。');const result=await options.api('/document-jobs',{source:stored.source,variant:stored.variant,command_id:stored.command_id});
        if(!alive(t))return;const m=accept(result);if(m.delivery_state==='ready'&&!stored.handed_off)await deliver(t);
      }catch(e){if(alive(t)){paint('error','下载请求尚未确认，原记录保留。请检查浏览器存储与连接，再沿用原请求重试。');}}
      finally{if(alive(t)){busy=false;controls();schedule(t,true);}}
    }
    async function refresh(){
      const t=++serial;clearTimeout(timer);busy=false;identity=null;stored=null;key=null;controls();
      try{
        const raw=options.source();if(!raw){paint('idle',options.emptyText||'请先选择题目（最多64道），再下载选题资料。');return;}
        const v=variant?variant.value:options.variants?.[0]?.[0]||'student',chosen=v==='student'?display?.read():null,s=source(chosen?{...raw,display:chosen}:raw);ensure(['student','teacher','feedback'].includes(v));
        const request_digest=await hash(JSON.stringify(canonical({source:s,variant:v})));if(!alive(t))return;
        identity={actor_id:owner.id,source:s,variant:v,request_digest};key='ict-document:'+owner.id+':'+request_digest;stored=read();show();
        if(stored?.job_id){busy=true;controls();try{await get(t);}finally{if(alive(t)){busy=false;controls();schedule(t,false);}}}
      }catch(e){if(alive(t)){identity=null;controls();paint('error','本机下载记录或所选来源暂不可读取；没有发送新请求。请核对存储与选题后重试。');}}
    }
    const controller={refresh,destroy(){dead=true;++serial;clearTimeout(timer);mounted.delete(controller);host.remove();}};mounted.add(controller);variant?.addEventListener('change',refresh);refresh();return controller;
  }
  return Object.freeze({capabilities:Object.freeze({background_pdf:true,display_options:true,whole_paper:true}),attach,displayFields,unmount(){for(const item of [...mounted])item.destroy();}});
})();
