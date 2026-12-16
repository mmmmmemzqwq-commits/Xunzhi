'use strict';
// Presentation only. No API client, storage, upload capability or document-wide event handlers.
(() => {
  const ns = 'http://www.w3.org/2000/svg';
  const create = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  };
  const paths = {
    photo:'M3 8h4l2-3h6l2 3h4v12H3z M16 13.5a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    sheet:'M6 3h10l3 3v15H6z M15 3v5h4 M9 12h7 M9 16h5',
    layers:'m12 3 9 5-9 5-9-5 9-5z M3 12l9 5 9-5 M3 16l9 5 9-5',
    knowledge:'M10 3h4v4h-4z M12 7v5 M5 17v-5h14v5 M3 17h4v4H3z M17 17h4v4h-4z',
    arrow:'M4 12h15 M14 6l6 6-6 6', back:'M20 12H5 M10 6l-6 6 6 6',
    chevron:'m9 5 7 7-7 7', prev:'m15 5-7 7 7 7', check:'m4 13 5 5L20 6',
    eye:'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
    zoom:'M9 4H4v5 M15 4h5v5 M4 15v5h5 M20 15v5h-5',
    close:'m6 6 12 12 M18 6 6 18', lock:'M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3 M12 14v3',
    scan:'M3 9V4h5 M16 4h5v5 M3 15v5h5 M16 20h5v-5 M6 12h12',
    pencil:'m4 16 12-12 4 4-12 12-5 1 1-5z M13 7l4 4',
    folder:'M3 6h6l2 2h10v12H3z',
    calendar:'M4 6h16v15H4z M8 3v6 M16 3v6 M4 11h16 M8 15h3',
  };
  function icon(name) {
    const svg=document.createElementNS(ns,'svg'), p=document.createElementNS(ns,'path');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.setAttribute('focusable','false');svg.setAttribute('class','xz-icon');
    p.setAttribute('d', paths[name] || paths.sheet);svg.append(p);return svg;
  }
  const image=(src,alt,cls) => {const img=create('img',cls); img.alt=alt;img.src=src;return img;};
  function action(label,cls,onClick,symbol) {
    const b=create('button',cls);b.type='button';if(symbol)b.append(icon(symbol));
    b.append(create('span','',label));b.addEventListener('click',onClick);return b;
  }
  const art=()=>image('/ict/xz-paper-cover.svg','','xz-cover-art');
  const sampleSource='/ict/xz-sample-equation.png';
  // Manual transcription of the bundled, labelled synthetic worksheet, not model output.
  // It is never substituted into the upload, recognition or generation path.
  const sampleRows=[
    {page:1,number:'1',kind:'equation',expression:'2x + 3 = 11',student_value:'3',computed_value:'4',status:'possible_error'},
    {page:1,number:'2',kind:'equation',expression:'x + 7 = 10',student_value:'3',computed_value:'3',status:'appears_correct'},
    {page:1,number:'3',kind:'equation',expression:'3x − 2 = 13',student_value:'5',computed_value:'5',status:'appears_correct'},
  ];
  const verdicts={
    possible_error:['疑似错题','照片里的作答与计算值不同，可对照原卷再看一遍。'],
    appears_correct:['作答一致','照片里的最终作答与计算值一致。'],
    needs_confirmation:['未计入','题目或作答不够清楚，不会被当作错题。'],
  };
  const format=value=>String(value ?? '未识别').replaceAll('*',' × ').replaceAll('-','−');
  const pad=n=>String(n).padStart(2,'0');

  function home(host,{button,go,startDaily,started,allowPhoto,links}) {
    const layout=create('section','xz-home');
    const spread=create('div','xz-spread'), cover=create('section','xz-cover'), copy=create('div','xz-cover-copy');
    const tag=create('span','xz-tag','原卷复盘');tag.prepend(icon('scan'));
    const title=create('h3','','拍照组卷');
    copy.append(tag,title,create('p','','把做过的数学卷变成练习材料。看原卷、对答案，再练一道同类题。'));
    const enter=button(copy,'进入拍照组卷',()=>go('photo'),'xz-home-photo','xz-button xz-button-light');
    enter.append(icon('arrow'));cover.append(copy,art());
    const daily=create('section','xz-daily pr-student-hero');
    const today=new Date();
    const head=create('div','xz-daily-head');head.append(icon('calendar'),create('span','','每日练习'),
      create('time','xz-date',new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric'}).format(today)));
    const running=create('span','xz-pencil-line');running.setAttribute('aria-hidden','true');
    daily.append(head,create('h3','','七年级一元一次方程'),create('p','',started?'从上次停下的题目继续。':'今天的练习，按题依次完成。'),running);
    const begin=button(daily,started?'继续每日练习':'去练习',startDaily,'practice-start-group','xz-text-action');begin.append(icon('arrow'));
    if(allowPhoto)spread.append(cover);else spread.classList.add('xz-no-photo');
    spread.append(daily);layout.append(spread);
    const tools=create('section','xz-tools');const groupTitle=create('h3','','学习入口');tools.append(groupTitle);
    const list=create('div','xz-tool-list');
    for(const [key,label,description] of links){
      const b=button(list,'',()=>go(key),null,'xz-tool');
      const tile=create('span','xz-tool-icon');tile.append(icon(key==='assignments'?'sheet':key==='knowledge'?'knowledge':'layers'));
      const words=create('span','xz-tool-copy');words.append(create('strong','',label),create('small','',description));
      b.append(tile,words,icon('chevron'));
    }
    tools.append(list);layout.append(tools);host.append(layout);
  }

  function reviewDesk({rows,sources,sample,onExit,generate,details,limit}) {
    const root=create('section','xz-review');root.dataset.mode=sample?'sample':'live';
    root.setAttribute('aria-label',sample?'示例卷逐题核对':'原卷逐题核对');
    const top=create('div','xz-review-lead'), lead=create('div','xz-lead-copy');
    const meta=create('span','xz-tag',sample?'内置示例卷':'我的试卷');meta.prepend(icon(sample?'sheet':'lock'));
    const title=create('h3','','逐题核对');title.tabIndex=-1;
    lead.append(meta,title,create('p','',sample?'这是人工整理的示例，不是本次识别结果。不会上传，也不计入学习记录。':'对照照片核验每道题。已看标记只在本页显示，不改变组卷依据。'));
    const exit=action(sample?'退出示例':'返回选照片','xz-subtle xz-exit',onExit,'back');
    top.append(lead,exit);root.append(top);
    const spread=create('div','xz-review-grid');
    const figure=create('figure','xz-source');
    const sourceHead=create('figcaption','xz-source-head');const sourceTitle=create('strong','','原卷');
    const pageLabel=create('span','xz-page-indicator');sourceHead.append(sourceTitle,pageLabel);
    const tray=create('div','xz-source-bed'),frame=create('div','xz-paper-frame'),img=create('img','xz-paper-image');
    img.decoding='async';frame.append(img);tray.append(frame);
    const noImage=create('p','xz-image-missing','这页原卷暂时无法显示，仍可继续逐题核对。');noImage.hidden=true;tray.append(noImage);
    const sourceFoot=create('div','xz-source-foot');sourceFoot.append(create('span','',sample?'七年级数学 · 一元一次方程':'本人的私有原件'));
    const dialog=create('dialog','xz-lightbox');dialog.setAttribute('aria-label','查看原卷大图');
    const lightHead=create('div','xz-lightbox-head'),lightTitle=create('strong','','原卷大图');
    function dismiss(){
      if(!dialog.open||dialog.dataset.closing)return;
      if(!dialog.animate||document.documentElement.dataset.xzMotion==='reduce'||matchMedia('(prefers-reduced-motion: reduce)').matches){dialog.close();return;}
      dialog.dataset.closing='true';
      const anim=dialog.animate([{opacity:1,transform:'translateY(0) scale(1)'},{opacity:0,transform:'translateY(5px) scale(.99)'}],{duration:125,easing:'ease-in'});
      const finish=()=>{if(dialog.open)dialog.close();};anim.finished.then(finish,finish);
    }
    dialog.addEventListener('cancel',e=>{e.preventDefault();dismiss();});
    const close=action('关闭','xz-subtle xz-lightbox-close',dismiss,'close');lightHead.append(lightTitle,close);
    const big=create('img','xz-lightbox-image');dialog.append(lightHead,big);
    const zoom=action('放大原卷','xz-subtle xz-zoom',()=>{
      if(!img.getAttribute('src'))return;
      big.src=img.src;big.alt=img.alt;lightTitle.textContent=img.alt;dialog.showModal();close.focus();
    },'zoom');
    dialog.addEventListener('close',()=>{delete dialog.dataset.closing;big.removeAttribute('src');if(zoom.isConnected)zoom.focus({preventScroll:true});});
    dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dismiss();}});
    sourceFoot.append(zoom);
    figure.append(sourceHead,tray,sourceFoot);
    const inspector=create('section','xz-inspector');inspector.setAttribute('aria-label','单题核对');
    const navigator=create('div','xz-review-index'), jumpLabel=create('strong','','题目');
    navigator.append(jumpLabel);const indexBox=create('div','xz-index-buttons');navigator.append(indexBox);
    const reading=create('div','xz-reading');
    const position=create('div','xz-q-meta'), place=create('span','xz-q-position'), verdict=create('span','xz-verdict');position.append(place,verdict);
    const formula=create('h4','xz-equation');const comparison=create('dl','xz-comparison');
    function metric(label){const unit=create('div');const dd=create('dd');unit.append(create('dt','',label),dd);comparison.append(unit);return dd;}
    const answer=metric('照片作答'), computed=metric('计算值');
    const reason=create('p','xz-reason');reading.append(position,formula,comparison,reason);
    const seen=new Set();let current=0, drawn=false, pageOnScreen=0;
    const progress=create('span','xz-progress');const seenBtn=action('标记已看','xz-seen xz-subtle',()=>{
      if(!rows.length)return;
      if(seen.has(current))seen.delete(current);else seen.add(current);update(false);
    },'check');
    const foot=create('div','xz-review-log');foot.append(seenBtn,progress);
    const move=create('div','xz-move');const prev=action('上一题','xz-prev xz-subtle',()=>select(current-1),'prev');
    const next=action('下一题','xz-next xz-button',()=>select(current+1));next.append(icon('chevron'));move.append(prev,next);
    const live=create('span','sr-only');live.setAttribute('role','status');
    inspector.append(navigator,reading,foot,move,live);
    spread.append(figure,inspector);root.append(spread,dialog);
    const jumps=[];let selectBox;
    if(rows.length>6){
      selectBox=create('select','xz-jump');selectBox.setAttribute('aria-label','跳转题目');
      rows.forEach((r,i)=>{const option=create('option','','第 '+r.page+' 页 · 题号 '+r.number);option.value=String(i);selectBox.append(option);});
      selectBox.onchange=()=>select(Number(selectBox.value));indexBox.append(selectBox);
    } else rows.forEach((r,i)=>{
      const j=action(pad(i+1),'xz-index',()=>select(i));j.setAttribute('aria-label','查看第 '+(i+1)+' 题');indexBox.append(j);jumps.push(j);
    });
    img.onerror=()=>{img.hidden=true;frame.hidden=true;noImage.hidden=false;zoom.disabled=true;};
    img.onload=()=>{img.hidden=false;frame.hidden=false;noImage.hidden=true;zoom.disabled=false;};
    function select(index){if(index<0||index>=rows.length||index===current)return;current=index;update(true);}
    function update(switched){
      const row=rows[current];const status=row?.status||'needs_confirmation';const [label,note]=verdicts[status]||verdicts.needs_confirmation;
      const page=row?.page||1;const value=row?.expression??row?.equation;
      place.textContent=row?'第 '+page+' 页 / 题号 '+row.number:'没有可核对的题目';
      verdict.textContent=row?label:'未识别';verdict.dataset.state=status;
      formula.textContent=value?format(value):'题目待确认';
      const val=x=>x!=null && x!==''?((row?.kind==='equation'?'x = ':'')+format(x)):'未识别';
      answer.textContent=val(row?.student_value??row?.student_x);computed.textContent=val(row?.computed_value??row?.computed_x);
      reason.textContent=row?note:'可以返回并选择更清晰的照片。';
      pageLabel.textContent='第 '+page+' / '+Math.max(sources.length,page)+' 页';
      if(!drawn||page!==pageOnScreen){
        const src=sources[page-1];pageOnScreen=page;
        img.alt=(sample?'示例卷':'原卷')+'第 '+page+' 页';frame.hidden=!src;img.hidden=!src;noImage.hidden=!!src;zoom.disabled=!src;
        if(src)img.src=src;else img.removeAttribute('src');
      }
      // Only the printed sample has known row locations. Never invent regions for a real scan.
      if(sample)frame.dataset.sampleRow=String(current+1);
      if(selectBox)selectBox.value=String(current);
      for(const [i,j] of jumps.entries()){
        j.setAttribute('aria-pressed',String(i===current));j.dataset.seen=String(seen.has(i));
      }
      prev.disabled=current===0;next.disabled=current>=rows.length-1;seenBtn.disabled=!row;
      seenBtn.setAttribute('aria-pressed',String(seen.has(current)));
      seenBtn.lastElementChild.textContent=seen.has(current)?'已看过':'标记已看';
      progress.textContent='已看 '+seen.size+' / '+rows.length+' 题';
      live.textContent=rows.length?(place.textContent+'，'+label+'。'+progress.textContent):'没有可核对的题目。';
      if(switched&&reading.animate&&document.documentElement.dataset.xzMotion!=='reduce'&&!matchMedia('(prefers-reduced-motion: reduce)').matches){
        reading.getAnimations().forEach(a=>a.cancel());
        reading.animate([{opacity:.48,transform:'translateY(4px)'},{opacity:1,transform:'translateY(0)'}],{duration:165,easing:'cubic-bezier(.2,.7,.2,1)'});
      }
      drawn=true;
    }
    update(false);
    if(!sample && generate){
      const resultBar=create('div','xz-result-bar'),note=create('div');
      const eligible=rows.filter(r=>r.status==='possible_error').length;
      note.append(create('strong','',eligible?'可根据 '+Math.min(eligible,limit||eligible)+' 道疑似错题组卷':'暂没有可用于组卷的错题'),
        create('small','','是否生成由你决定，只保存在自己的学习空间。'));
      resultBar.append(note,generate);root.append(resultBar);if(details)root.append(details);
    }
    return {root,focus:()=>title.focus({preventScroll:true}),setBusy:v=>{exit.disabled=v;}};
  }

  function attachPhoto({panel,choose,input,choosePhoto,submit,reset,checkVision,help,photos,status,result,recent,intakes}) {
    const steps=create('ol','xz-steps');steps.setAttribute('aria-label','拍照组卷步骤');
    const stepNodes=['选择试卷','逐题核对'].map((name,i)=>{const s=create('li');s.append(create('span','xz-step-number',pad(i+1)),create('span','',name));steps.append(s);return s;});
    const intake=create('div','xz-intake'), formArea=create('div','xz-intake-grid');
    const intro=create('div','xz-intake-copy');const glyph=create('span','xz-file-symbol');glyph.append(icon('scan'));
    intro.append(glyph,create('h3','','导入自己的试卷'),create('p','','支持一元一次方程和有理数计算。拍清题目、作答和批改痕迹；照片先在本机预览，点「上传并分析」才会提交。'));
    const picker=create('div','xz-pick-inline');picker.append(choosePhoto,help);
    const controls=create('div','xz-intake-actions');controls.append(submit,reset);
    const runtimeNote=create('div','xz-runtime-note');
    const vision=create('span','xz-vision','正在检查本机识卷');vision.setAttribute('role','status');
    runtimeNote.append(vision,checkVision);
    choose.replaceChildren(intro,input,picker,photos,controls,runtimeNote,status);
    choose.classList.add('xz-upload');
    const example=create('aside','xz-example');const exampleTag=create('span','xz-tag','内置示例');exampleTag.prepend(icon('pencil'));
    const sampleButton=action('体验示例卷','xz-text-action',()=>showSample());sampleButton.id='xz-sample';sampleButton.append(icon('arrow'));
    example.append(exampleTag,create('h3','','先用一张样卷试试'),create('p','','一页，三道方程。对照原卷翻题，看看计算值与纸上答案有什么不同。'),sampleButton);
    const tiny=create('p','xz-sample-note','不需要模型 · 不写入学习记录');example.append(tiny);
    formArea.append(choose,example);intake.append(formArea);
    const resume=action('继续逐题核对','xz-subtle',()=>{if(liveDesk)show('live',liveDesk);},'eye');resume.hidden=true;
    controls.append(resume);
    const archive=create('div','xz-archive');archive.append(recent,intakes);intake.append(archive);
    const demoHost=create('section','xz-demo-host');result.classList.add('xz-live-host');
    panel.replaceChildren(steps,intake,result,demoHost);
    let liveDesk=null;
    function show(mode,desk){
      if(mode==='live'&&desk)desk.root.querySelector('.xz-result-bar')?.after(status);
      else if(mode==='intake')choose.append(status);
      panel.dataset.xzStage=mode;intake.hidden=mode!=='intake';demoHost.hidden=mode!=='sample';result.hidden=mode!=='live';
      stepNodes.forEach((el,i)=>{if(i===(mode==='intake'?0:1))el.setAttribute('aria-current','step');else el.removeAttribute('aria-current');});
      if(desk){desk.focus();panel.scrollIntoView({block:'start',behavior:'instant'});}
    }
    function exit(button){
      show('intake');demoHost.replaceChildren();button.focus({preventScroll:true});panel.scrollIntoView({block:'start',behavior:'instant'});
    }
    function showSample(){
      const d=reviewDesk({rows:sampleRows,sources:[sampleSource],sample:true,onExit:()=>exit(sampleButton)});
      demoHost.replaceChildren(d.root);show('sample',d);
    }
    show('intake');
    return {
      setBusy(v){sampleButton.disabled=v;resume.disabled=v;liveDesk?.setBusy(v);},
      setVision(state){
        vision.dataset.state=state;vision.textContent=({ready:'本机识卷已就绪',notready:'本机模型未就绪',off:'未配置本机识卷',unknown:'暂时无法检查识卷状态'})[state];
      },
      clear(){liveDesk=null;resume.hidden=true;demoHost.replaceChildren();result.replaceChildren();show('intake');},
      showLive(analysis,sources,generate,details){
        liveDesk=reviewDesk({rows:analysis.items,sources,sample:false,generate,details,limit:analysis.question_limit,onExit:()=>exit(resume)});
        // Preserve existing backend-specific empty / no-result copy as well as its generation gate.
        const notes=[...result.children].filter(n=>n!==generate && n!==details);
        result.replaceChildren(liveDesk.root,...notes);resume.hidden=false;show('live',liveDesk);
      },
    };
  }
  window.ICTXunZhiStudio=Object.freeze({home,attachPhoto});
})();

