'use strict';
// Optional host capability; recovery never starts or grades a practice session.
(()=>{
  const base=window.ICTWorkflow;
  const allowed=512*1024+4096;
  const labels={original_already_received:'旧系统已接收，本次保留原回执',recovered_historical_only:'作为历史记录保留',original_rejected_retained:'保留旧系统的原拒绝结果'};
  let serial=0,panel=null;
  function node(tag,text,attrs={}){const n=document.createElement(tag);if(text)n.textContent=text;
    for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);return n;}
  function reset(){serial++;panel?.remove();panel=null;}
  function mount(ctx){
    reset();const actor=ctx.actor();if(actor?.role!=='student')return;
    const gen=serial,alive=()=>serial===gen&&ctx.actor()?.id===actor.id&&ctx.actor()?.epoch===actor.epoch;
    const host=document.getElementById('student-recovery-slot')||document.getElementById('workspace');if(!host)return;
    const heading=node('h2','找回旧练习记录',{id:'legacy-recovery-heading'}),box=node('section','',{id:'legacy-recovery-panel',class:'workflow','aria-labelledby':heading.id});
    const expand=node('button','恢复或查看旧记录',{type:'button',class:'secondary','aria-expanded':'false'});
    const detail=node('div','',{id:'legacy-recovery-content'});detail.hidden=true;expand.setAttribute('aria-controls',detail.id);
    const status=node('p','',{id:'legacy-import-status',role:'status','aria-live':'polite',class:'muted'});
    const form=node('form','',{id:'legacy-import-form',class:'inline-form',autocomplete:'off'});
    const file=node('input','',{id:'legacy-import-file',type:'file',accept:'.json,application/json',required:''});
    const code=node('input','',{id:'legacy-import-code',type:'password',autocomplete:'off',maxlength:'64',minlength:'64',pattern:'[a-f0-9]{64}',required:''});
    const submit=node('button','确认保留为历史记录',{id:'legacy-import-submit',type:'submit',class:'primary'});
    const history=node('div','',{id:'legacy-recovery-history'}),reload=node('button','刷新恢复历史',{type:'button',class:'secondary'});
    form.append(node('label','原始导出文件',{for:file.id}),file,node('label','一次性恢复码',{for:code.id}),code,submit);
    detail.append(node('p','请选择原始导出文件或由本机操作员核验的分批文件，并输入对应恢复码。选文件不会上传，确认后才发送到本机服务。'),
      node('p','恢复记录仅供本人查看，不计入成绩、积分或知识导图。不要删除原始导出文件，也不要把恢复码放进链接。',{class:'muted'}),form,status,reload,history);
    box.append(heading,expand,detail);host.prepend(box);panel=box;
    let busy=false,historyRequest=0;
    async function load(){const request=++historyRequest;try{
      const data=await ctx.api('/practice/recovery/history');if(!alive()||request!==historyRequest)return;
      if(data.schema!=='ict-legacy-recovery-history-v1'||!Array.isArray(data.items))throw Error();
      history.replaceChildren(node('h3','已保留的记录'));
      if(!data.items.length){history.append(node('p','尚无恢复记录。',{class:'muted'}));return;}
      for(const row of data.items){
        const list=node('details','',{'data-legacy-recovered-event':''});
        list.append(node('summary',row.event_id+' · '+(labels[row.status]||'原始记录')),
          node('p','来源：'+row.source_id+'；原始时间未经核实，不计入成绩。',{class:'muted'}),
          node('pre',JSON.stringify(row.payload,null,2)));
        history.append(list);
      }
    }catch(e){if(alive()&&request===historyRequest)history.replaceChildren(node('p','当前无法读取恢复历史，请稍后重试。'));}}
    function open(){detail.hidden=false;expand.setAttribute('aria-expanded','true');void load();}
    expand.onclick=()=>{if(detail.hidden)open();else{detail.hidden=true;expand.setAttribute('aria-expanded','false');}};
    reload.onclick=()=>void load();
    form.onsubmit=async event=>{event.preventDefault();if(busy||!alive())return;
      const chosen=file.files?.[0],claim=code.value;
      if(!chosen||chosen.size<1||chosen.size>allowed||!(/^[a-f0-9]{64}$/.test(claim))){status.textContent='请检查原始 JSON 文件和有效恢复码。';return;}
      busy=true;submit.disabled=true;status.textContent='正在核对原始导出和恢复授权…';
      try{
        const text=await chosen.text();if(!alive())return;
        const parsed=JSON.parse(text);
        if(parsed?.schema!=='ict-legacy-outbox-export-v1'){status.textContent='所选文件不是循知原始导出。';return;}
        const result=await ctx.api('/practice/recovery/redeem',{code:claim,export:parsed});if(!alive())return;
        if(result.schema!=='ict-legacy-recovery-receipt-v1'||result.accepted_historical_only!==true||!Array.isArray(result.receipts))throw Error();
        form.reset();status.textContent='本次取得 '+result.receipts.length+' 条原始记录回执；仅作历史保留，不计入成绩。';await load();
      }catch(e){if(alive())status.textContent='未确认恢复。请核对原始文件、恢复码和当前学生账号；原文件没有被改写。';}
      finally{if(alive()){busy=false;submit.disabled=false;}}
    };
    open();
  }
  window.ICTWorkflow={...base,studentRecoveryAvailable:true,mountStudentRecovery:mount,unmountStudentRecovery:reset,
    async mount(ctx){const subject=ctx.actor();await base?.mount?.(ctx);
      // The full student workspace mounts this view only on its dedicated route. Smaller hosts still accept the operator's explicit handoff.
      if(!base?.studentShell&&location.pathname.replace(/\/$/,'')==='/ict'&&new URLSearchParams(location.search).get('recovery')==='legacy'
        &&subject?.id===ctx.actor()?.id&&subject?.epoch===ctx.actor()?.epoch)mount(ctx);},
    reset(){reset();return base?.reset?.();},beforeLogout(){reset();return base?.beforeLogout?.();}};
})();
