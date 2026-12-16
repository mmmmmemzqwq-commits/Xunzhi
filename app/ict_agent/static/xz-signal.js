/* Local presentation preferences. No account, service, form or submission access. */
;(() => {
  const bar=document.querySelector('header.topbar'),html=document.documentElement;
  if(!bar || document.getElementById('xz-settings-open'))return;
  const designKey='xunzhi.appearance.v1',prefsKey='xunzhi.preferences.v1';
  const fields={
    design:[['signal','信号台'],['paper','经典蓝白']],
    color:[['system','跟随系统'],['light','浅色'],['dark','深色']],
    size:[['small','小'],['normal','标准'],['large','大'],['xl','特大']],
    spacing:[['normal','标准'],['relaxed','宽松']],
    motion:[['system','跟随系统'],['reduce','减少动效']]
  };
  const defaults={design:'signal',color:'system',size:'normal',spacing:'normal',motion:'system'};
  const valid=(k,v)=>fields[k].some(([key])=>v===key);
  let persistent=true;
  function load(){
    let data={},design=null;persistent=true;
    try{design=localStorage.getItem(designKey);const raw=localStorage.getItem(prefsKey);
      if(raw){try{data=JSON.parse(raw)||{};}catch{data={};}}
    }catch{persistent=false;}
    const out={...defaults};
    for(const k of Object.keys(out)){const v=k==='design'?design:data[k];if(valid(k,v))out[k]=v;}
    return out;
  }
  let prefs=load();
  function persist(key){
    try{if(key==='design'||key==='all')localStorage.setItem(designKey,prefs.design);
      if(key!=='design'){const {design,...rest}=prefs;localStorage.setItem(prefsKey,JSON.stringify(rest));}
      persistent=true;
    }catch{persistent=false;}
  }
  function el(tag,cls,txt){const n=document.createElement(tag);if(cls)n.className=cls;if(txt!==undefined)n.textContent=txt;return n;}
  function btn(id,label){const b=el('button');b.type='button';b.id=id;b.setAttribute('aria-label',label);return b;}
  function icon(path){
    const ns='http://www.w3.org/2000/svg',s=document.createElementNS(ns,'svg'),p=document.createElementNS(ns,'path');
    s.setAttribute('viewBox','0 0 24 24');s.setAttribute('aria-hidden','true');p.setAttribute('d',path);s.append(p);return s;
  }
  const quick=btn('xz-appearance','科技外观'),glyph=el('span','xz-style-icon'),caption=el('span','xz-style-caption');
  glyph.setAttribute('aria-hidden','true');quick.append(glyph,caption);
  const trigger=btn('xz-settings-open','通用设置');trigger.title='通用设置';trigger.setAttribute('aria-haspopup','dialog');
  trigger.setAttribute('aria-controls','xz-settings');trigger.setAttribute('aria-expanded','false');
  trigger.append(icon('M4 6h5m5 0h6M4 12h9m5 0h2M4 18h2m5 0h9 M9 3v6h5V3zM13 9v6h5V9zM6 15v6h5v-6z'),el('span','xz-settings-caption','设置'));
  bar.querySelector('.brand')?.after(quick,trigger);
  const dlg=el('dialog');dlg.id='xz-settings';dlg.setAttribute('aria-labelledby','xz-settings-title');
  const head=el('header','xp-head'),titles=el('div');
  const eyebrow=el('span','xp-eyebrow','循知  /  工作台偏好');const title=el('h2','','通用设置');title.id='xz-settings-title';
  const close=btn('xz-settings-close','关闭设置');close.title='关闭';close.autofocus=true;close.append(icon('m6 6 12 12M18 6 6 18'));
  titles.append(eyebrow,title);head.append(titles,close);
  const body=el('div','xp-body');
  const radios={};
  function section(title){
    const box=el('section','xp-section');box.append(el('h3','',title));body.append(box);return box;
  }
  function choice(box,k,title,hint){
    const group=el('fieldset','xp-group'),legend=el('legend','',title),options=el('div','xp-segments');
    group.append(legend,options);
    for(const [v,txt] of fields[k]){
      const label=el('label'),r=el('input'),face=el('span','',txt);r.type='radio';r.name='xz-pref-'+k;r.value=v;r.id='xz-pref-'+k+'-'+v;
      if(k==='size')r.setAttribute('aria-label',txt+'字号');
      label.append(r,face);options.append(label);(radios[k]??=[]).push(r);
      r.addEventListener('change',()=>{if(r.checked)choose(k,v);});
    }
    if(hint){const desc=el('p','xp-hint',hint);desc.id='xz-hint-'+k;group.append(desc);group.setAttribute('aria-describedby',desc.id);}
    box.append(group);
  }
  const appearance=section('外观');choice(appearance,'color','明暗模式');choice(appearance,'design','界面风格');
  const reading=section('阅读');choice(reading,'size','字体大小');choice(reading,'spacing','正文行距');
  const preview=el('div','xp-preview');preview.append(el('span','xp-preview-label','阅读预览'),el('p','','先读题，再列式。每一步推导，都为下一步留下依据。'));reading.append(preview);
  const actions=section('辅助功能');choice(actions,'motion','界面动效','减少切题、弹层和星图背景动画，不影响作答。');
  const foot=el('footer','xp-foot'),note=el('p','xp-save-note'),status=el('span','xp-sr');
  status.setAttribute('role','status');const reset=btn('xz-settings-reset','恢复默认设置');reset.textContent='恢复默认';
  const done=btn('xz-settings-done','完成设置');done.textContent='完成';const buttons=el('div','xp-actions');buttons.append(reset,done);
  foot.append(note,buttons,status);dlg.append(head,body,foot);document.body.append(dlg);
  const dark=window.matchMedia('(prefers-color-scheme: dark)');
  function paint(){
    const oldMotion=html.dataset.xzMotion;
    html.dataset.xzDesign=prefs.design;html.dataset.xzColor=prefs.color;html.dataset.xzSize=prefs.size;
    html.dataset.xzSpacing=prefs.spacing;html.dataset.xzMotion=prefs.motion;
    if(oldMotion!==prefs.motion)window.dispatchEvent(new Event('xz:motion-change'));
    const tech=prefs.design==='signal';quick.setAttribute('aria-pressed',String(tech));
    quick.title=tech?'切换至经典蓝白外观':'切换至信号台科技外观';caption.textContent=tech?'信号台':'经典蓝白';
    for(const [k,inputs] of Object.entries(radios))for(const r of inputs)r.checked=r.value===prefs[k];
    note.textContent=persistent?'自动保存在此浏览器，不更改账号或学习记录。':'此浏览器无法保存偏好，本次调整仍然生效。';
    reset.disabled=Object.keys(defaults).every(k=>prefs[k]===defaults[k]);
    const effective=prefs.color==='system'?(dark.matches?'深色':'浅色'):(prefs.color==='dark'?'深色':'浅色');
    eyebrow.textContent='循知  /  '+effective+'工作台';
  }
  function choose(k,v){if(!valid(k,v)||prefs[k]===v)return;prefs={...prefs,[k]:v};persist(k);paint();}
  quick.addEventListener('click',()=>choose('design',prefs.design==='paper'?'signal':'paper'));
  reset.addEventListener('click',()=>{prefs={...defaults};persist('all');paint();done.focus();status.textContent='已恢复默认外观和阅读设置。';});
  trigger.addEventListener('click',()=>{if(!dlg.open){dlg.showModal();trigger.setAttribute('aria-expanded','true');status.textContent='';body.scrollTop=0;}});
  close.addEventListener('click',()=>dlg.close());done.addEventListener('click',()=>dlg.close());
  dlg.addEventListener('close',()=>{trigger.setAttribute('aria-expanded','false');trigger.focus({preventScroll:true});});
  dlg.addEventListener('click',e=>{if(e.target!==dlg)return;const r=dlg.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dlg.close();});
  window.addEventListener('storage',e=>{if(e.key===null||e.key===prefsKey||e.key===designKey){prefs=load();paint();}});
  dark.addEventListener('change',paint);paint();
})();
