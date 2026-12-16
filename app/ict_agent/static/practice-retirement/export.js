'use strict';
(()=>{
  const state=document.getElementById('legacy-state'),scope=document.getElementById('legacy-scope');
  const download=document.getElementById('legacy-export'),refresh=document.getElementById('legacy-refresh');
  const validLearner=x=>typeof x==='string'&&/^[a-f0-9]{32}$/.test(x);
  const notice=(name,text)=>{state.dataset.state=name;state.textContent=text;};
  let inventory=new Map(),busy=false;

  function rawStores(database,storeNames){return new Promise((resolve,reject)=>{
    // Open without a version. Abort creation of an absent database; never run schema upgrades.
    const request=indexedDB.open(database);let absent=false;
    request.onupgradeneeded=e=>{absent=e.oldVersion===0;request.transaction.abort();};
    request.onerror=()=>absent?resolve({}):reject(request.error||Error('旧存储不可访问'));
    request.onblocked=()=>reject(Error('请关闭其他打开的旧页面后重试'));
    request.onsuccess=()=>{
      const db=request.result,names=storeNames.filter(n=>db.objectStoreNames.contains(n));
      if(!names.length){db.close();return resolve({});}
      const tx=db.transaction(names,'readonly'),reads={};
      try{for(const name of names)reads[name]=tx.objectStore(name).getAll();}
      catch(e){db.close();reject(e);return;}
      tx.oncomplete=()=>{db.close();resolve(Object.fromEntries(names.map(n=>[n,reads[n].result])));};
      tx.onabort=()=>{db.close();reject(tx.error||Error('旧存储读取中断'));};
    };
  });}

  async function readInventory(){
    const [daily,learning]=await Promise.all([rawStores('xunzhi-daily-v1',['outbox','ratings']),rawStores('xunzhi-learning-v1',['learning_events_v1'])]);
    const groups=new Map(),queue=(kind,rows,hasPending)=>{
      for(const row of rows||[])if(row&&validLearner(row.learner)&&hasPending(row)){
        if(!groups.has(row.learner))groups.set(row.learner,{daily_attempts:[],daily_ratings:[],learning_events:[]});
        groups.get(row.learner)[kind].push(row);
      }
    };
    queue('daily_attempts',daily.outbox,row=>row.synced!==true);
    queue('daily_ratings',daily.ratings,row=>row.synced!==true);
    // Unconfirmed or rejected original events remain available for review/export, not marked successful.
    queue('learning_events',learning.learning_events_v1,row=>row.state!=='accepted');
    return groups;
  }

  function controls(){scope.disabled=busy||inventory.size===0;refresh.disabled=busy;download.disabled=busy||!inventory.has(scope.value);}
  async function inspect(){if(busy)return;busy=true;controls();notice('checking','正在检查此设备…');
    try{
      const old=scope.value;inventory=await readInventory();scope.replaceChildren(new Option('请选择',''));
      for(const [id,rows] of inventory){
        const count=Object.values(rows).reduce((n,values)=>n+values.length,0);
        scope.add(new Option('旧记录 …'+id.slice(-8)+'（'+count+' 条待确认）',id));
      }
      if(inventory.has(old))scope.value=old;
      notice(inventory.size?'ready':'empty',inventory.size?'发现本机未同步或未确认的记录。选择自己的记录后下载。':'此浏览器地址未发现待确认的旧记录；其他设备或浏览器未核验。');
    }catch(e){inventory=new Map();scope.replaceChildren(new Option('请选择',''));notice('unavailable','没有完成本机存储检查；未更改任何记录，请在原浏览器重试。');}
    finally{busy=false;controls();}
  }

  async function exportOriginal(){const id=scope.value;if(busy||!inventory.has(id))return;busy=true;controls();
    try{
      const records=(await readInventory()).get(id);if(!records){notice('unavailable','本次没有读到选中记录；请重新检查。');return;}
      const doc={schema:'ict-legacy-outbox-export-v1',origin:location.origin,legacy_learner_id:id,exported_at:new Date().toISOString(),records};
      const url=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)],{type:'application/json'}));
      const a=document.createElement('a');a.href=url;a.download='xunzhi-old-outbox-'+id.slice(-8)+'.json';a.hidden=true;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
      notice('ready','已生成下载；未同步、未删除或更改任何原始记录。');
    }catch(e){notice('unavailable','未能生成下载；本机记录未被更改。');}
    finally{busy=false;controls();}
  }

  scope.addEventListener('change',controls);download.addEventListener('click',exportOriginal);refresh.addEventListener('click',inspect);
  if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js',{scope:'/',updateViaCache:'none'})
    .then(()=>navigator.serviceWorker.ready).then(reg=>reg.active?.postMessage('ict-retire-old-shell-v1')).catch(()=>{});
  void inspect();
})();
