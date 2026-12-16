/* Real local class points. Accounting stays on the server, never in this view. */
(() => {
  'use strict';
  let host=null,ctx=null,root=null,content=null,message=null,classSelect=null;
  let epoch=0,view=0,loadSerial=0,readSerial=0,cid='',tab='overview',actorId='',teacher=false;
  let members=[],subjects=[],classes=[],rules=[],policy=null,lastAdjustment=null,intents={};
  let extensions=false,billingOnly=false,manualOnly=false,serverTime=null,clockReceived=0,historySerial=0;
  const limits={max_awards_per_student:'每人累计次数',per_day_count:'每日次数',per_week_count:'每周次数',daily_positive:'每日正分额度',weekly_positive:'每周正分额度',daily_negative:'每日扣分额度',weekly_negative:'每周扣分额度'};
  const triggers={manual:'教师手工执行',task_submitted:'作业提交',unit_completed:'完整学习单元',feedback_released:'反馈公开',classroom_participation:'教师观察课堂参与',reflection_confirmed:'复盘确认（真实来源待接通）',weekly_review_confirmed:'周回顾确认（真实来源待接通）'};
  const states={pending:'待教师确认',blocked:'等待配置额度',observing:'证据待齐',group_pending:'同组证据待齐',not_selected:'同组未选中',not_eligible:'不符合规则',ready:'待结算',settled:'已入账',rejected:'已拒绝',cancelled:'已取消',approved:'已批准，待兑现',funds_review_required:'积分不足，待教师处理',fulfilled:'已兑现',refunded:'已退款',expired:'已到期释放'};
  const manualConflicts={points_insufficient_available:'可用积分不足，未提交兑换。',points_reward_stock_exhausted:'奖励名额已用完，未提交兑换。',points_reward_personal_limit:'已达到该奖励的每人限兑次数。',points_reward_unavailable:'该奖励目前不可兑换。',points_insufficient_commitment:'积分尚未补足，请补足后再确认，或取消这笔兑换。'};
  const boolFields=['full_unit','teacher_confirmed','feedback_public','has_learning_refs','linked_completed_unit'];
  const factNames={full_unit:'完整学习单元',teacher_confirmed:'教师已确认',feedback_public:'反馈已公开',has_learning_refs:'具有学习依据',linked_completed_unit:'关联已完成单元',correct_count:'公开答对题数',graded_count:'公开批改题数',score_ratio:'公开得分比例'};
  function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=String(text);return n;}
  function text(parent,value,cls=''){const n=el('p',cls,value);parent.append(n);return n;}
  function capture(){return {epoch,view,cid,actorId};}
  function valid(s){return !!ctx&&s.epoch===epoch&&s.view===view&&s.cid===cid&&s.actorId===actorId&&ctx.actor()?.id===actorId&&ctx.valid();}
  function stale(){const e=new Error('视图已切换');e.stale=true;return e;}
  function tell(s,value,error=false){if(valid(s)){message.textContent=value;message.classList.toggle('is-error',error);}}
  function integer(value,{optional=false,min=-9007199254740991}={}){
    const t=String(value).trim();if(optional&&!t)return null;
    if(!/^[+-]?\d+$/.test(t))throw new Error('请输入整数，不使用小数或科学计数法。');
    const n=BigInt(t);if(n<BigInt(min)||n>9007199254740991n)throw new Error('整数超出可精确表示范围。');return Number(n);
  }
  function timeInput(value){if(!value)return null;const n=new Date(value).getTime()/1000;if(!Number.isFinite(n)||n<0)throw new Error('请核对日期。');return n;}
  function inputTime(value){if(value===null||value===undefined)return '';const d=new Date(value*1000);return new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);}
  function date(value){return value===null||value===undefined?'未设置':new Date(value*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+'（北京时间）';}
  function signed(n){return n>0?'+'+n:String(n);}
  function claimState(c){
    if(c.status!=='blocked')return states[c.status]||c.status;
    if(c.reason_codes?.some(x=>['balance_representation_limit','contribution_representation_limit'].includes(x)))return '数值精度边界，待人工核查；未截断或入账';
    return c.reason_codes?.includes('configured_quota_blocked')?'等待配置额度':'结算受阻，待核查原因';
  }
  function label(parent,title,{id,type='text',value='',options,required=false,rows=2}={}){
    const wrap=el('label','pt-field');if(id)wrap.htmlFor=id;wrap.append(el('span','',title));
    const n=el(options?'select':type==='textarea'?'textarea':'input');if(id)n.id=id;
    if(options)for(const [v,t] of options)n.append(new Option(t,v));else if(type==='textarea')n.rows=rows;else n.type=type;
    n.value=options&&value===''&&!options.some(o=>o[0]==='')?(options[0]?.[0]??''):(value??'');n.required=required;if(type==='text')n.maxLength=2000;wrap.append(n);parent.append(wrap);return n;
  }
  function check(parent,title,{id,checked=false,attribute,value}={}){const l=el('label','pt-check'),n=el('input');n.type='checkbox';if(id)n.id=id;n.checked=checked;if(attribute)n.setAttribute(attribute,value);l.append(n,document.createTextNode(title));parent.append(l);return n;}
  function section(parent,title,copy){const n=el('section','pt-section');n.append(el('h3','',title));if(copy)text(n,copy,'muted');parent.append(n);return n;}
  function form(parent,id){const n=el('form','pt-form');n.id=id;parent.append(n);return n;}
  function button(parent,title,{id,attr,value,cls='secondary'}={}){const n=el('button',cls,title);n.type='button';if(id)n.id=id;if(attr)n.setAttribute(attr,value);parent.append(n);return n;}
  function person(sid){return subjects.find(m=>m.student_id===sid)?.display_name||members.find(m=>m.student_id===sid)?.display_name||(sid===actorId?'我':sid);}
  function path(s,tail=''){return '/points/classes/'+s.cid+tail;}
  async function get(s,tail){if(!valid(s))throw stale();const r=await ctx.api(path(s,tail));if(!valid(s))throw stale();return r;}
  async function processing(s,sid){
    if(!extensions)return;const serial=readSerial,box=root.querySelector('#points-processing');
    let r;try{r=await get(s,sid?'/students/'+sid+'/processing':'/processing');}catch(e){if(!valid(s)||serial!==readSerial)throw stale();throw e;}
    if(!valid(s)||serial!==readSerial||!box?.isConnected)return;box.dataset.processingState=r.status;
    box.textContent=r.status==='pending'?'作答记录已保存；部分积分处理待确认（'+r.pending_count+'项）。以已入账记录为准。':r.status==='closed'?'已停止本次绑定的新自动积分；已得积分和已批准的原期限承诺保留。':'来源已处理，不表示每项候选均已获积分。以账本和规则记录为准。';
  }
  function registryKey(id){return 'ict-points-intents:'+id;}
  function records(id){const value=JSON.parse(sessionStorage.getItem(registryKey(id))||'{}');return value&&typeof value==='object'&&!Array.isArray(value)?value:{};}
  function saveIntent(id,key,record){const all=records(id);all[key]=record;sessionStorage.setItem(registryKey(id),JSON.stringify(all));}
  function clearIntent(id,key,record){const all=records(id);if(all[key]?.id===record?.id)delete all[key];sessionStorage.setItem(registryKey(id),JSON.stringify(all));}
  function verifiedReceipt(record,result){
    const p=record.path;let key,kind;
    if(p.includes('/adjustments'))[key,kind]=['adjustment_ref','point_adjustment'];
    else if(p.endsWith('/policy'))[key,kind]=['policy_ref','point_policy'];
    else if(p.includes('/rules'))[key,kind]=['rule_ref','point_rule'];
    else if(p.includes('/redemptions')||/\/rewards\/[^/]+\/request$/.test(p))[key,kind]=['redemption_ref','point_redemption'];
    else if(p.includes('/rewards'))[key,kind]=['reward_ref','point_reward'];
    else if(p.includes('/claims'))[key,kind]=['claim_ref','point_claim'];
    else if(p.endsWith('/observations'))[key,kind]=['observation_ref','point_observation'];
    else if(p.includes('/backfill/'))[key,kind]=['preview_ref','point_evaluation'];
    const ref=result?.[key];return !!(ref&&ref.kind===kind&&typeof ref.id==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(ref.id)&&Number.isSafeInteger(ref.version)&&ref.version>0&&typeof ref.digest==='string'&&/^[a-f0-9]{64}$/.test(ref.digest));
  }
  function bind(b,key,build,after,success,{form:owner,allowNew=true}={}){
    const s=capture(),logical=s.cid+'/'+(manualOnly?'manual-v1/':'')+key,original=b.textContent;let running=false;
    const pending=()=>{try{return records(s.actorId)[logical];}catch(_){return null;}};
    const paint=()=>{const record=pending();b.textContent=record?'重试待确认操作':original;b.disabled=running||(!allowNew&&!record);};paint();
    const run=async event=>{
      event?.preventDefault();if(running||!valid(s)||!b.isConnected||!allowNew&&!pending())return;
      if(owner&&!pending()&&!owner.reportValidity())return;
      running=true;b.disabled=true;if(manualOnly)tell(s,'');let record=null;const selectedStatementAtStart=readSerial;
      try{
        record=pending();
        if(!record){const data=build();record={id:crypto.randomUUID(),path:path(s,data.tail),data:data.body};
          try{saveIntent(s.actorId,logical,record);}catch(_){throw new Error('浏览器未能保存操作编号，尚未发送。请允许会话存储后重试。');}}
        const result=await ctx.api(record.path,{...record.data,command_id:record.id});
        if(!verifiedReceipt(record,result))throw new Error('未收到可核验的对应账务回执；结果尚未确认，原操作保留待重试。');
        // The durable envelope owns its ID. Even if cleanup fails, replaying a
        // leftover envelope cannot turn a successful command into a second one.
        try{clearIntent(s.actorId,logical,record);}catch(_){}
        if(!valid(s))return;await after?.(result,s,{readSerial:selectedStatementAtStart});tell(s,success||'已保存。');
      }catch(e){
        if(e.status>=400&&e.status<500&&![401,403,408,425,429].includes(e.status)){try{clearIntent(s.actorId,logical,record);}catch(_){}}
        if(valid(s)&&!e.stale){
          if(e.status===409){await load(s);tell(s,(manualOnly?manualConflicts[e.code]:null)||'资料版本或状态已变化，已刷新。请核对后再次确认；未自动改价或重做操作。',true);}
          else tell(s,(pending()?'操作待确认。重试将沿用原编号和原内容；修改输入不会改变这次待确认操作。 ':'')+e.message,true);
        }
      }finally{running=false;if(valid(s)&&b.isConnected){b.disabled=false;paint();}}
    };
    if(owner){b.type='submit';b.formNoValidate=true;owner.addEventListener('submit',run);}else b.addEventListener('click',run);
  }
  function action(parent,title,key,build,after,success,opts={}){const b=button(parent,title,opts);bind(b,key,build,after,success,opts);return b;}
  async function board(s,container){
    let data;try{data=await get(s,'/leaderboard');}catch(e){if(e.status===403&&valid(s)){container.replaceChildren(el('p','muted','本班积分榜暂未公开。'));return;}throw e;}
    if(!valid(s))return;container.replaceChildren();if(!manualOnly)text(container,'贡献榜按班级积分规则与教师加扣计算，兑换和退款不改变贡献。不是成绩或掌握率。','muted');
    const list=el('ol','pt-board');for(const r of data.items){const li=el('li');li.dataset.pointsRank=r.student_id;li.append(el('span','pt-rank',r.rank),el('span','',r.display_name),el('strong','pt-number',manualOnly?r.balance:signed(r.contribution)));list.append(li);}container.append(list);
    if(!data.items.length)text(container,'本班暂无当前学生。');
  }
  function walletView(container,w){container.replaceChildren();const dl=el('dl','pt-wallet');for(const [id,title,key] of [['balance','账本余额','balance'],['frozen','未完成兑换冻结','frozen'],['available','可用兑换积分','available']]){const wrap=el('div');wrap.append(el('dt','',title));const d=el('dd','pt-number',w[key]);d.id='points-'+id;wrap.append(d);dl.append(wrap);}container.append(dl);text(container,'积分是本班的虚拟学习激励，不是现金、考试分数或知识掌握判断。','muted');}
  function ledgerRows(container,items){for(const row of items){if(container.querySelector('[data-entry-sequence="'+row.sequence+'"]'))continue;const n=el('article','pt-ledger-row');n.dataset.entrySequence=row.sequence;n.append(el('strong','pt-number',signed(row.signed_delta)),el('span','',row.reason));text(n,date(row.occurred_at)+' · 贡献变化 '+signed(row.contribution_delta),'muted');container.append(n);}}
  async function statement(s,sid){
    const order=++readSerial;if(!valid(s))return;const wallet=content.querySelector('#points-wallet'),ledger=content.querySelector('#points-ledger'),more=content.querySelector('#points-ledger-more');if(!wallet||!ledger||!more)return;
    wallet.replaceChildren(el('p','muted','正在读取所选学生账本。'));ledger.replaceChildren();more.hidden=true;more.disabled=true;more.onclick=null;
    let w,l;try{[w,l]=await Promise.all([get(s,'/students/'+sid+'/wallet'),get(s,'/students/'+sid+'/ledger')]);}catch(e){if(!valid(s)||order!==readSerial)throw stale();throw e;}
    if(!valid(s)||order!==readSerial)return;
    walletView(wallet,w);ledger.replaceChildren();ledgerRows(ledger,l.items);let cursor=l.next_before;more.hidden=!cursor;more.disabled=false;
    if(extensions&&!manualOnly)await processing(s,sid);
    more.onclick=async()=>{if(!valid(s)||order!==readSerial)return;more.disabled=true;try{const page=await get(s,'/students/'+sid+'/ledger/before/'+cursor);if(!valid(s)||order!==readSerial)return;ledgerRows(ledger,page.items);cursor=page.next_before;more.hidden=!cursor;}catch(e){if(valid(s)&&order===readSerial&&!e.stale)tell(s,e.message,true);}finally{if(valid(s)&&order===readSerial)more.disabled=false;}};
  }
  async function overviewRefresh(s){if(!valid(s))return;const sid=teacher?content.querySelector('#points-statement-student')?.value:actorId;const jobs=[];if(!billingOnly)jobs.push(board(s,content.querySelector('#points-board')));if(sid)jobs.push(statement(s,sid));else if(extensions)jobs.push(processing(s));await Promise.all(jobs);if(valid(s))receipt(s);}
  function receipt(s){const box=content.querySelector('#points-receipt');if(!box)return;box.replaceChildren();if(!lastAdjustment)return;
    text(box,'已记录批次 '+lastAdjustment.adjustment_ref.id+'；原分录保留，撤销会追加反向记录。');
    const reason=label(box,'撤销原因',{id:'points-reverse-reason',required:true});
    action(box,'撤销这一批次','reverse/'+lastAdjustment.adjustment_ref.id,()=>({tail:'/adjustments/'+lastAdjustment.adjustment_ref.id+'/reverse',body:{expected_ref:lastAdjustment.adjustment_ref,reason:reason.value}}),async(_,scope)=>{lastAdjustment=null;await overviewRefresh(scope);},'已追加撤销记录。',{id:'points-reverse'});
  }
  async function overview(s){
    if(teacher){
      const manual=section(content,billingOnly?'原账户账务更正':'教师加扣分',billingOnly?'仅处理已有账务范围，不恢复原班级教学访问或产生新学业评价。':'按实际情况记录。可单人或多人，不受自动规则额度限制。');const f=form(manual,'points-manual-form');
      const eligible=subjects.filter(m=>m.can_adjust!==false);
      const roster=el('fieldset','pt-roster');roster.append(el('legend','','本次学生'));f.append(roster);
      if(eligible.length){
        const count=el('p','pt-roster-status');count.setAttribute('role','status');
        const update=()=>{count.textContent='已选 '+roster.querySelectorAll('[data-points-student]:checked').length+' / '+eligible.length+' 人（加扣分不默认全班）';};
        roster.append(count);
        const grid=el('div','pt-roster-students');roster.append(grid);
        for(const m of eligible)check(grid,m.display_name+(m.billing_only?'（旧账务）':''),{attribute:'data-points-student',value:m.student_id});
        roster.addEventListener('change',update);update();
      }else{
        const empty=el('p','pt-roster-status',billingOnly?'没有可调整的旧账务账户。':'本班暂无可加扣分的学生，请先在「班级设置」确认学生已入班，再刷新名单。');
        empty.id='points-empty-roster';roster.append(empty);
        const reload=button(roster,'刷新学生名单',{id:'points-refresh-roster'});
        reload.addEventListener('click',()=>load(s));
      }
      const delta=label(f,'加扣积分（有符号整数）',{id:'points-delta',required:true});delta.inputMode='text';const reason=label(f,'原因',{id:'points-reason',type:'textarea',required:true});
      const rule=label(f,'关联规则（可不选，仍是教师手工打分）',{id:'points-manual-rule',options:[['','不关联规则'],...rules.map(r=>[r.id,r.rule.name])]});
      const when=label(f,'归属计分时间（可留空，采用现在；输入为本机时间）',{id:'points-period',type:'datetime-local'});
      action(f,'记录加扣分','manual',()=>{const student_ids=Array.from(f.querySelectorAll('[data-points-student]:checked')).map(n=>n.getAttribute('data-points-student'));if(!student_ids.length)throw new Error('请选择至少一位本班学生。');const r=rules.find(r=>r.id===rule.value);return {tail:'/adjustments',body:{student_ids,signed_delta:integer(delta.value),reason:reason.value,period_at:timeInput(when.value),...(r?{rule_ref:r.rule_ref}:{})}};},async(r,scope,started)=>{lastAdjustment=r;const pick=content.querySelector('#points-statement-student');if(pick&&readSerial===started.readSerial&&!r.entries.some(e=>e.student_id===pick.value))pick.value=r.entries[0]?.student_id||'';await overviewRefresh(scope);},'已记录教师加扣分。',{id:'points-adjust',form:f,cls:'primary',allowNew:!!eligible.length});
      const rec=el('div','pt-receipt');rec.id='points-receipt';manual.append(rec);
    }
    const own=section(content,teacher?'学生账本':'我的积分账本');
    if(teacher){const pick=label(own,'查看学生（仅本班及允许的账务范围）',{id:'points-statement-student',options:subjects.map(m=>[m.student_id,m.display_name+(m.billing_only?'（旧账务）':'')])});pick.onchange=()=>statement(s,pick.value).catch(e=>{if(!e.stale)tell(s,e.message,true);});}
    const wallet=el('div');wallet.id='points-wallet';own.append(wallet);const ledger=el('div','pt-ledger');ledger.id='points-ledger';own.append(ledger);button(own,'更早的记录',{id:'points-ledger-more'}).hidden=true;
    if(teacher&&!subjects.length)text(own,'暂无可查看的当前成员或旧账务账户。');
    if(!billingOnly){const ranking=section(content,'本班贡献榜');const rows=el('div');rows.id='points-board';ranking.append(rows);}
    else text(content,'这里只保留旧账务；历史贡献可在“历史榜单”查看，不恢复班级教学权限。','pt-warning');
    if(teacher&&!billingOnly)policyForm(s);await overviewRefresh(s);
  }
  function policyForm(s){
    const box=section(content,'榜单周期与展示','周期切换只改变榜单统计，不清空学生账本余额。自然周、自然月按北京时间计算。');const f=form(box,'points-policy-form'),p=policy.settings;
    const period=label(f,'统计周期',{id:'points-policy-period',value:p.period,options:[['week','自然周'],['month','自然月'],['all','累计'],['fixed','教师指定时间段']]});
    const start=label(f,'指定开始（本机时间，仅指定时间段时使用）',{id:'points-policy-start',type:'datetime-local',value:inputTime(p.starts_at)}),end=label(f,'指定结束（不包含该时刻）',{id:'points-policy-end',type:'datetime-local',value:inputTime(p.ends_at)});
    const visible=check(f,'向当前学生公开本班榜',{id:'points-policy-visible',checked:p.show_to_students});const reason=label(f,'修改原因',{id:'points-policy-reason',required:true});
    action(f,'保存榜单周期','policy',()=>({tail:'/policy',body:{expected_ref:policy.policy_ref,settings:{period:period.value,starts_at:period.value==='fixed'?timeInput(start.value):null,ends_at:period.value==='fixed'?timeInput(end.value):null,show_to_students:visible.checked},reason:reason.value}}),async(r,scope)=>{policy=r;await overviewRefresh(scope);},'榜单周期已保存，余额未清零。',{id:'points-policy-save',form:f});
  }
  function defaultRule(){return {name:'',description:'',mode:'manual',trigger:'manual',signed_delta:0,enabled:true,starts_at:null,ends_at:null,student_ids:[],task_ids:[],conditions:[],requires_confirmation:false,limits:Object.fromEntries(Object.keys(limits).map(k=>[k,null])),stack_group:null,priority:0};}
  async function rulePanel(s){
    const list=section(content,'本班积分规则','教师可以删除全部模板、自由制定规则并手工加扣。自动执行仅使用已验证业务事实，不由AI自行奖惩。');
    if(!rules.length)text(list,'本班尚未启用积分规则。手工加扣仍然可用。');
    const editor=el('section','pt-section');editor.id='points-rule-editor';
    for(const row of rules){const n=el('article','pt-rule');n.dataset.ruleId=row.id;n.append(el('h4','',row.rule.name),el('strong','pt-number',signed(row.rule.signed_delta)));text(n,row.rule.description);text(n,(row.rule.mode==='manual'?'教师手工执行':triggers[row.rule.trigger])+'；'+(row.rule.enabled?'已启用':'已停用')+'；'+(row.rule.requires_confirmation?'须教师确认':'按规则执行'),'muted');
      const details=el('details');details.append(el('summary','','查看条件与可选限制'));for(const c of row.rule.conditions)text(details,(factNames[c.field]||c.field)+' '+c.op+' '+c.value);for(const [key,title] of Object.entries(limits))if(row.rule.limits[key]!==null)text(details,title+'：'+row.rule.limits[key]);text(details,'互斥组：'+(row.rule.stack_group||'无')+'；优先级：'+row.rule.priority);text(details,'生效：'+date(row.rule.starts_at)+'；结束：'+date(row.rule.ends_at));n.append(details);
      if(teacher){const edit=button(n,'编辑这条规则',{attr:'data-edit-rule',value:row.id});edit.onclick=()=>{if(valid(s))ruleForm(s,editor,row);};const reason=label(n,'删除原因');reason.setAttribute('data-delete-rule-reason',row.id);
        action(n,'删除规则','rule-delete/'+row.id,()=>({tail:'/rules/'+row.id+'/delete',body:{expected_ref:row.rule_ref,reason:reason.value}}),(_,scope)=>load(scope),'规则已删除，历史账目保留。',{attr:'data-delete-rule',value:row.id});}
      list.append(n);
    }
    if(!teacher)return;
    const templates=section(content,'可选示例，不是基础限制','每次导入都是明确操作；导入后仍可修改或删除，不会自动恢复。');
    for(const [id,title] of [['unit','导入完整单元示例 +4'],['reflection','导入复盘示例 +2'],['weekly','导入周回顾示例 +4']])action(templates,title,'template/'+id,()=>({tail:'/rules/import-template',body:{template_id:id}}),(_,scope)=>load(scope),'可选示例已导入。',{attr:'data-points-template',value:id});
    content.append(editor);await ruleForm(s,editor,null);
  }
  async function ruleForm(s,container,row){
    if(!valid(s))return;container.replaceChildren(el('h3','',row?'编辑积分规则':'制定新规则'));const r=row?.rule||defaultRule(),f=form(container,'points-rule-form');let tasksReady=false;
    const name=label(f,'规则名称',{id:'points-rule-name',value:r.name,required:true}),description=label(f,'规则说明',{id:'points-rule-description',type:'textarea',value:r.description});name.maxLength=200;
    const mode=label(f,'执行方式',{id:'points-rule-mode',value:r.mode,options:[['manual','教师手工执行'],['automatic','依据可信业务事实自动执行']]}),trigger=label(f,'触发来源',{id:'points-rule-trigger',value:r.trigger,options:Object.entries(triggers)});
    mode.onchange=()=>{if(mode.value==='manual')trigger.value='manual';else if(trigger.value==='manual')trigger.value='unit_completed';};
    const delta=label(f,'规则加扣积分',{id:'points-rule-delta',value:r.signed_delta,required:true}),enabled=check(f,'启用规则',{id:'points-rule-enabled',checked:r.enabled}),confirm=check(f,'自动候选需要教师逐次确认',{id:'points-rule-confirm',checked:r.requires_confirmation});
    const starts=label(f,'开始（可空，本机时间）',{id:'points-rule-start',type:'datetime-local',value:inputTime(r.starts_at)}),ends=label(f,'结束（可空，不含该时刻）',{id:'points-rule-end',type:'datetime-local',value:inputTime(r.ends_at)});
    const roster=el('fieldset','pt-roster');roster.append(el('legend','','适用学生（不选表示本班全部当前学生）'));for(const m of members)check(roster,m.display_name,{checked:r.student_ids.includes(m.student_id),attribute:'data-rule-student',value:m.student_id});
    for(const id of r.student_ids.filter(id=>!members.some(m=>m.student_id===id)))check(roster,'原范围 '+id+'（不在当前名单；明确取消勾选才移除）',{checked:true,attribute:'data-rule-student',value:id});f.append(roster);
    const tasks=el('fieldset','pt-roster');tasks.append(el('legend','','适用已有任务（不选表示不限任务）'));f.append(tasks);
    const cond=el('fieldset','pt-conditions');cond.append(el('legend','','声明式条件（没有条件表示不额外限制）'));f.append(cond);
    function addCondition(c={field:'full_unit',op:'eq',value:true}){
      const n=el('div','pt-condition');n.dataset.condRow='';const field=label(n,'证据字段',{options:Object.entries(factNames),value:c.field});field.dataset.condField='';const op=label(n,'比较方式',{options:[['eq','等于'],['ne','不等于'],['gt','大于'],['gte','不小于'],['lt','小于'],['lte','不大于']],value:c.op});op.dataset.condOp='';const value=label(n,'值（布尔填写 true / false）',{value:String(c.value)});value.dataset.condValue='';const remove=button(n,'移除条件');remove.onclick=()=>n.remove();cond.append(n);
    }
    for(const c of r.conditions)addCondition(c);const add=button(cond,'增加一个条件',{id:'points-condition-add'});add.onclick=()=>{if(cond.querySelectorAll('[data-cond-row]').length<16)addCondition();};
    const quotas=el('fieldset','pt-grid');quotas.append(el('legend','','可选额度（留空为不限制；仅限制自动规则）'));const inputs={};for(const [key,title] of Object.entries(limits))inputs[key]=label(quotas,title,{id:'points-limit-'+key,value:r.limits[key]??''});f.append(quotas);
    const stack=label(f,'互斥组（可留空）',{id:'points-rule-stack',value:r.stack_group||''}),priority=label(f,'同组优先级（有符号整数）',{id:'points-rule-priority',value:r.priority});
    const gather=()=>{
      if(!tasksReady)throw new Error('任务范围尚未完整读取，未保存。请刷新后核对范围再保存。');
      const conditions=Array.from(cond.querySelectorAll('[data-cond-row]')).map(n=>{const field=n.querySelector('[data-cond-field]').value,raw=n.querySelector('[data-cond-value]').value.trim();let value;if(boolFields.includes(field)){if(!['true','false'].includes(raw))throw new Error('布尔条件仅填写 true 或 false。');value=raw==='true';}else if(field==='score_ratio'){if(!/^(?:0(?:\.\d+)?|1(?:\.0+)?)$/.test(raw))throw new Error('得分比例应在0至1之间。');value=Number(raw);}else value=integer(raw);return {field,op:n.querySelector('[data-cond-op]').value,value};});
      return {name:name.value,description:description.value,mode:mode.value,trigger:trigger.value,signed_delta:integer(delta.value),enabled:enabled.checked,starts_at:timeInput(starts.value),ends_at:timeInput(ends.value),student_ids:Array.from(roster.querySelectorAll(':checked')).map(n=>n.getAttribute('data-rule-student')),task_ids:Array.from(tasks.querySelectorAll(':checked')).map(n=>n.getAttribute('data-rule-task')),conditions,requires_confirmation:confirm.checked,limits:Object.fromEntries(Object.entries(inputs).map(([k,n])=>[k,integer(n.value,{optional:true,min:0})])),stack_group:stack.value.trim()||null,priority:integer(priority.value)};
    };
    action(f,'保存积分规则','rule-save/'+(row?.id||'new'),()=>({tail:'/rules'+(row?'/'+row.id:''),body:{rule:gather(),...(row?{expected_ref:row.rule_ref}:{})}}),(_,scope)=>load(scope),'积分规则已保存。',{id:'points-rule-save',form:f,cls:'primary'});
    if(row){const clear=button(f,'改为制定新规则');clear.onclick=()=>ruleForm(s,container,null);}
    try{const all=await ctx.api('/tasks');if(!valid(s)||!f.isConnected)return;const current=all.items.filter(t=>t.class_id===s.cid);for(const t of current)check(tasks,t.title||t.id,{checked:r.task_ids.includes(t.id),attribute:'data-rule-task',value:t.id});for(const id of r.task_ids.filter(id=>!current.some(t=>t.id===id)))check(tasks,'原任务范围 '+id+'（当前列表未提供；明确取消勾选才移除）',{checked:true,attribute:'data-rule-task',value:id});tasksReady=true;}catch(e){if(valid(s)&&!e.stale)text(tasks,'任务范围暂未读取，不能将未知范围当作全部任务。请刷新后再保存。','muted');}
  }
  function naturalPeriod(kind){
    if(!Number.isFinite(serverTime))throw new Error('服务端时间未读取，请重新打开积分；未按本机时钟猜测自然周期。');
    const now=serverTime+(performance.now()-clockReceived)/1000,d=new Date((now+28800)*1000);
    let start,end;
    if(kind==='week'){start=Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),d.getUTCDate()-((d.getUTCDay()+6)%7))/1000-28800;end=start+604800;}
    else {start=Date.UTC(d.getUTCFullYear(),d.getUTCMonth(),1)/1000-28800;end=Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+1,1)/1000-28800;}
    return {kind,starts_at:start,ends_at:end};
  }
  async function historyPanel(s){
    const panel=section(content,'历史贡献榜','记录本班积分贡献，不是成绩或掌握率。历史版本按当前权限展示，离班同学对同伴匿名。');
    const kind=label(panel,'统计周期',{id:'points-history-kind',options:[['all','累计'],['week','当前自然周（北京时间）'],['month','当前自然月（北京时间）'],['fixed','指定时间段']]});
    const range=el('div','pt-grid');panel.append(range);range.hidden=true;
    const start=label(range,'开始（本机时间）',{id:'points-history-start',type:'datetime-local'}),end=label(range,'结束（不含，本机时间）',{id:'points-history-end',type:'datetime-local'});
    const versions=label(panel,'保存的历史版本',{id:'points-history-version',options:[['','生成／读取最新保存版本']]});
    const loadButton=button(panel,'读取历史榜单',{id:'points-history-load'});
    const scope=text(panel,'');scope.id='points-history-scope';const coverage=text(panel,'','muted');coverage.id='points-history-coverage';const stamp=text(panel,'','muted');stamp.id='points-history-asof';
    const rows=el('div');rows.id='points-history-rows';panel.append(rows);
    function clear(){historySerial++;rows.replaceChildren(el('p','muted','周期已变更，请读取；尚未显示该范围数据。'));rows.dataset.state='idle';scope.textContent=coverage.textContent=stamp.textContent='';versions.replaceChildren(new Option('生成／读取最新保存版本',''));}
    kind.onchange=()=>{range.hidden=kind.value!=='fixed';clear();};start.onchange=end.onchange=clear;
    async function read(){
      if(!valid(s)||!rows.isConnected)return;const order=++historySerial,wanted=versions.value;
      rows.replaceChildren(el('p','muted','正在读取历史记录。'));rows.dataset.state='loading';scope.textContent=coverage.textContent=stamp.textContent='';
      try{
        const period=kind.value==='all'?{kind:'all',starts_at:0,ends_at:null}:kind.value==='fixed'?{kind:'fixed',starts_at:timeInput(start.value),ends_at:timeInput(end.value)}:naturalPeriod(kind.value);
        if(period.kind==='fixed'&&(period.starts_at===null||period.ends_at===null))throw new Error('请填写完整开始和结束时间。');
        const data=await ctx.api(path(s,'/history'),{period,...(wanted?{version:integer(wanted,{min:1})}:{})});
        if(!valid(s)||order!==historySerial||!rows.isConnected)return;
        versions.replaceChildren(new Option('生成／读取最新保存版本',''));for(const v of data.versions)versions.append(new Option('版本 '+v.version+' · '+date(v.recorded_at),String(v.version)));versions.value=wanted;
        scope.dataset.ownOnly=String(data.own_only);scope.textContent=data.own_only?'当前权限仅展示本人历史贡献，不展示其他学员。':'展示本范围已知参与记录；同分并列，下一名顺延。';
        coverage.textContent=data.coverage.complete?'此范围绑定与计分证据覆盖完整。':'此范围历史证据不完整／不足，名次暂不确定；不把缺失记录算成零或学习落后。';
        stamp.textContent='已保存版本 '+data.board_ref.version+'，记录于 '+date(data.updated_at)+'。'+(data.is_latest?'这是当前最新保存版本，不保证之后没有新记录。':'这是旧保存版本，并非当前实时结果。');
        rows.replaceChildren();const list=el('ol','pt-board');
        for(const r of data.items){const n=el('li');if(r.student_id)n.dataset.historyStudent=r.student_id;else n.dataset.historyRow=r.row_key;n.append(el('span','pt-rank',r.rank===null?'待定':r.rank),el('span','',r.display_name+(r.participated?'':'（本范围无参与证据）')),el('strong','pt-number',signed(r.contribution)));list.append(n);}rows.append(list);if(!data.items.length)text(rows,'本范围没有已知参与记录。');rows.dataset.state='ready';
      }catch(e){if(valid(s)&&order===historySerial&&rows.isConnected&&!e.stale){rows.replaceChildren(el('p','pt-warning',e.message));rows.dataset.state='error';}}
    }
    versions.onchange=read;loadButton.onclick=read;await read();
  }
  async function claimPanel(s){
    const data=await get(s,'/claims');if(!valid(s))return;const list=section(content,teacher?'积分候选与复核':'我的规则记录','积分结算与学业评价相互独立；待确认或证据未齐不等于答错。');
    if(!data.items.length)text(list,'还没有规则候选。');
    for(const c of data.items){const n=el('article','pt-rule');n.dataset.claimId=c.id;text(n,person(c.student_id)+' · '+signed(c.signed_delta)+' · '+claimState(c));text(n,'规则 '+(rules.find(r=>r.id===c.rule_ref.id)?.rule.name||c.rule_ref.id),'muted');if(c.source_review_required)text(n,'原依据已有修订，请教师核对并明确更正；系统未删除既往账目。','pt-warning');
      if(teacher&&extensions&&c.source_review_required){
        text(n,'只处理原积分，不覆盖作答、批改、错题或导图。原入账 '+signed(c.signed_delta)+'。');
        const choice=label(n,'本次账务决定',{options:[['','请选择明确决定'],['keep','保留原积分'],['reverse','追加原积分反向记录'],['adjust','另行追加有符号更正']]});choice.setAttribute('data-source-review-choice',c.id);
        const delta=label(n,'另行追加加扣（仅另行更正使用）');delta.setAttribute('data-source-review-delta',c.id);
        const reason=label(n,'账务复核原因',{type:'textarea'});reason.setAttribute('data-source-review-reason',c.id);
        action(n,'确认账务复核','source-resolve/'+c.id,()=>{if(!choice.value)throw new Error('请明确选择账务决定。');if(!reason.value.trim())throw new Error('请填写账务复核原因。');return {tail:'/claims/'+c.id+'/resolve',body:{expected_ref:c.claim_ref,expected_source_ref:c.checked_source_ref,decision:choice.value,reason:reason.value,...(choice.value==='adjust'?{signed_delta:integer(delta.value)}:{})}};},(_,scope)=>load(scope),'已收到本次账务复核回执。若依据又有新修订，请核对新的待复核记录。',{attr:'data-resolve-source-review',value:c.id});
      }
      if(teacher&&!billingOnly&&c.status==='pending'){const reason=label(n,'拒绝原因');reason.setAttribute('data-claim-reason',c.id);action(n,'确认入账','claim-confirm/'+c.id,()=>({tail:'/claims/'+c.id+'/confirm',body:{expected_ref:c.claim_ref}}),(_,scope)=>load(scope),'候选已确认入账。',{attr:'data-confirm-claim',value:c.id});action(n,'拒绝候选','claim-reject/'+c.id,()=>({tail:'/claims/'+c.id+'/reject',body:{expected_ref:c.claim_ref,reason:reason.value}}),(_,scope)=>load(scope),'已拒绝并释放预占。',{attr:'data-reject-claim',value:c.id});}list.append(n);
    }
    if(!teacher||billingOnly)return;
    const observation=section(content,'教师人工观察','仅记录教师明确观察；不是AI自动判定。');const f=form(observation,'points-observation-form'),sid=label(f,'学生',{id:'points-observation-student',options:members.map(m=>[m.student_id,m.display_name])}),statement=label(f,'观察内容',{id:'points-observation-text',type:'textarea',required:true});
    action(f,'记录人工观察','observation',()=>({tail:'/observations',body:{student_id:sid.value,statement:statement.value}}),(_,scope)=>load(scope),'教师人工观察已记录。',{id:'points-observation-save',form:f});
    const sources=await get(s,'/backfill-sources');if(!valid(s))return;const box=section(content,'显式补算','先选择真实来源并预览，再明确确认；不静默套用新规则。');const selected=el('fieldset','pt-source-list');selected.append(el('legend','','选择来源'));for(const r of sources.items)check(selected,person(r.student_id)+' / '+(triggers[r.source_type]||r.source_type)+' / '+date(r.occurred_at),{attribute:'data-backfill-source',value:r.source_id});box.append(selected);
    const reason=label(box,'补算原因',{id:'points-backfill-reason',type:'textarea',required:true}),previewBox=el('div','pt-preview');box.append(previewBox);
    action(box,'预览补算候选','backfill-preview',()=>({tail:'/backfill/preview',body:{source_ids:Array.from(selected.querySelectorAll(':checked')).map(n=>n.getAttribute('data-backfill-source')),reason:reason.value}}),(r,scope)=>{
      previewBox.replaceChildren();text(previewBox,'以下是候选范围，并非保证发放金额；仍按互斥、已结算防重和配置额度执行。');for(const item of r.items)for(const c of item.candidates)text(previewBox,item.source_id+' / '+c.rule_ref.id+' / '+signed(c.signed_delta)+' / '+c.condition);
      const confirm=check(previewBox,'确认按此版本和来源执行补算',{id:'points-backfill-confirm'});action(previewBox,'确认本次补算','backfill-apply/'+r.preview_ref.id,()=>{if(!confirm.checked)throw new Error('请先确认本次补算范围。');return {tail:'/backfill/'+r.preview_ref.id+'/apply',body:{expected_ref:r.preview_ref,confirmed:true}};},(_,next)=>load(next),'补算已处理，未重复发放既往积分。',{id:'points-backfill-apply'});
    },'补算候选已预览，请核对后确认。',{id:'points-backfill-preview'});
  }
  async function rewardPanel(s){
    const [catalog,requests,wallet]=await Promise.all([billingOnly?Promise.resolve({items:[]}):get(s,'/rewards'),get(s,'/redemptions'),teacher?Promise.resolve(null):get(s,'/students/'+actorId+'/wallet')]);if(!valid(s))return;
    if(wallet){const box=section(content,'我的兑换额度');walletView(box,wallet);}
    const list=section(content,billingOnly?'原兑换约定':'本班奖励用途',billingOnly?'新申请已关闭；原批准的约定仍按原价格和原期限处理。':'由教师规定用途。申请冻结名额与积分，兑现才扣除；不涉及充值、现金或交易。');
    const editor=el('section','pt-section');editor.id='points-reward-editor';
    if(!catalog.items.length&&!billingOnly)text(list,'老师还没有设置可兑换用途。');
    for(const row of catalog.items){const r=row.reward,n=el('article','pt-reward');n.dataset.rewardId=row.id;n.append(el('h4','',r.name),el('strong','pt-number',r.cost+' 积分'));text(n,r.description);text(n,'可用名额：'+(row.available_stock===null?'不限制':row.available_stock)+'；每人次数：'+(r.per_student_limit===null?'不限制':r.per_student_limit)+'；'+(r.requires_approval?'需教师批准':'申请后批准，仍须教师兑现'),'muted');text(n,'接受申请：'+date(r.starts_at)+' 至 '+date(r.ends_at),'muted');text(n,'履约说明：'+r.fulfillment_instructions);
      if(teacher){const edit=button(n,'编辑用途',{attr:'data-edit-reward',value:row.id});edit.onclick=()=>{if(valid(s))rewardForm(s,editor,row);};const reason=label(n,'删除原因');reason.setAttribute('data-delete-reward-reason',row.id);action(n,'删除用途','reward-delete/'+row.id,()=>({tail:'/rewards/'+row.id+'/delete',body:{expected_ref:row.reward_ref,reason:reason.value}}),(_,scope)=>load(scope),'用途已删除，已批准承诺仍按原期限处理。',{attr:'data-delete-reward',value:row.id});}
      else action(n,'申请这个用途','request/'+row.id,()=>({tail:'/rewards/'+row.id+'/request',body:{expected_ref:row.reward_ref}}),(_,scope)=>load(scope),'申请已保存，请查看真实处理状态。',{attr:'data-request-reward',value:row.id});list.append(n);
    }
    if(teacher&&!billingOnly){content.append(editor);rewardForm(s,editor,null);}
    const pending=section(content,teacher?'兑换处理':'我的兑换','申请时的价格、说明和原期限保留。积分不足不自动延长期限；学生可以取消自己尚未兑现的申请。');
    if(!requests.items.length)text(pending,'暂无兑换申请。');
    for(const r of requests.items){const n=el('article','pt-redemption');n.dataset.redemptionId=r.id;n.dataset.redemptionStatus=r.status;n.append(el('h4','',r.reward_name),el('strong','pt-state',states[r.status]||r.status));text(n,(teacher?person(r.student_id)+' · ':'')+'原价 '+r.cost+' 积分；原截止 '+date(r.expires_at));text(n,r.fulfillment_instructions,'muted');
      if(['pending','approved','funds_review_required'].includes(r.status)){
        const reason=label(n,'处理原因');reason.setAttribute('data-redemption-reason',r.id);
        action(n,'取消并释放','cancel/'+r.id,()=>({tail:'/redemptions/'+r.id+'/cancel',body:{expected_ref:r.redemption_ref,reason:reason.value}}),(_,scope)=>load(scope),'兑换已取消，冻结已释放。',{attr:'data-cancel-redemption',value:r.id});
        if(teacher){
          if(r.status==='pending'||r.status==='funds_review_required')action(n,r.status==='pending'?'批准申请':'足额后重新确认','approve/'+r.id,()=>({tail:'/redemptions/'+r.id+'/approve',body:{expected_ref:r.redemption_ref}}),(_,scope)=>load(scope),'申请已批准；争议后的确认未延长原期限。',{attr:'data-approve-redemption',value:r.id});
          if(r.status==='pending')action(n,'拒绝申请','reject/'+r.id,()=>({tail:'/redemptions/'+r.id+'/cancel',body:{expected_ref:r.redemption_ref,reason:reason.value,reject:true}}),(_,scope)=>load(scope),'申请已拒绝，冻结已释放。',{attr:'data-reject-redemption',value:r.id});
          else {const negative=check(n,'另行确认：即使积分不足，也按本次原因兑现；可能形成负积分余额。',{attribute:'data-negative-redemption',value:r.id});
            action(n,'确认已经兑现','fulfill/'+r.id,()=>{if(r.status==='funds_review_required'&&!negative.checked)throw new Error('积分不足。请取消、补足后重新确认，或另行明确选择不足额仍履约。');return {tail:'/redemptions/'+r.id+'/fulfill',body:{expected_ref:r.redemption_ref,reason:reason.value,allow_negative:negative.checked}};},(_,scope)=>load(scope),'兑现已记账，贡献榜未因兑换扣减。',{attr:'data-fulfill-redemption',value:r.id});}
        }
      }else if(teacher&&r.status==='fulfilled'){
        const reason=label(n,'退款原因');reason.setAttribute('data-redemption-reason',r.id);const stock=label(n,'是否恢复库存',{options:[['','请选择是否恢复库存'],['yes','恢复库存（名额确已归还）'],['no','不恢复库存']]});stock.setAttribute('data-restock',r.id);
        action(n,'追加积分退款','refund/'+r.id,()=>{if(!stock.value)throw new Error('请明确选择是否恢复库存。');return {tail:'/redemptions/'+r.id+'/refund',body:{expected_ref:r.redemption_ref,reason:reason.value,restock:stock.value==='yes'}};},(_,scope)=>load(scope),'已追加独立退款记录，原兑现保留。',{attr:'data-refund-redemption',value:r.id});
      }
      pending.append(n);
    }
  }
  function rewardForm(s,container,row){
    if(!valid(s))return;container.replaceChildren(el('h3','',row?'编辑奖励用途':'设置新的积分用途'));const r=row?.reward||{name:'',description:'',cost:0,stock:null,per_student_limit:null,starts_at:null,ends_at:null,requires_approval:true,request_ttl_seconds:86400,fulfillment_ttl_seconds:1209600,fulfillment_instructions:''},f=form(container,'points-reward-form');
    const name=label(f,'用途名称',{id:'points-reward-name',value:r.name,required:true}),description=label(f,'用途说明',{id:'points-reward-description',type:'textarea',value:r.description}),cost=label(f,'所需积分（非负整数，可为0）',{id:'points-reward-cost',value:r.cost,required:true});name.maxLength=200;
    const stock=label(f,'总名额（留空不限，不是剩余数）',{id:'points-reward-stock',value:r.stock??''}),limit=label(f,'每人次数（留空不限，已兑现后退款仍计次数）',{id:'points-reward-limit',value:r.per_student_limit??''});
    const start=label(f,'开始接受申请（可空，本机时间）',{id:'points-reward-start',type:'datetime-local',value:inputTime(r.starts_at)}),end=label(f,'结束接受申请（可空，不含该时刻）',{id:'points-reward-end',type:'datetime-local',value:inputTime(r.ends_at)}),approval=check(f,'申请须教师批准',{id:'points-reward-approval',checked:r.requires_approval});
    const requestTTL=label(f,'待批有效秒数',{id:'points-reward-request-ttl',value:r.request_ttl_seconds,required:true}),fulfillTTL=label(f,'批准后履约有效秒数',{id:'points-reward-fulfill-ttl',value:r.fulfillment_ttl_seconds,required:true}),instructions=label(f,'履约方式与说明',{id:'points-reward-instructions',type:'textarea',value:r.fulfillment_instructions});
    action(f,'保存奖励用途','reward-save/'+(row?.id||'new'),()=>({tail:'/rewards'+(row?'/'+row.id:''),body:{reward:{name:name.value,description:description.value,cost:integer(cost.value,{min:0}),stock:integer(stock.value,{optional:true,min:0}),per_student_limit:integer(limit.value,{optional:true,min:0}),starts_at:timeInput(start.value),ends_at:timeInput(end.value),requires_approval:approval.checked,request_ttl_seconds:integer(requestTTL.value,{min:1}),fulfillment_ttl_seconds:integer(fulfillTTL.value,{min:1}),fulfillment_instructions:instructions.value},...(row?{expected_ref:row.reward_ref}:{})}}),(_,scope)=>load(scope),'奖励用途已保存，既有申请不被改价。',{id:'points-reward-save',form:f,cls:'primary'});
    if(row){const clear=button(f,'改为设置新用途');clear.onclick=()=>rewardForm(s,container,null);}
  }
  function manualAdjustment(s,panel){
    const box=section(panel,'给学生加扣分');
    if(!members.length){text(box,billingOnly?'班级已停用，不能新增加扣分。':'本班暂时没有可加扣分的学生。','muted');return;}
    const f=form(box,'points-manual-form');
    const student=label(f,'学生',{id:'points-student',options:[['','请选择学生'],...members.map(m=>[m.student_id,m.display_name])],required:true});
    const delta=label(f,'加扣分值',{id:'points-delta',required:true});delta.placeholder='例如 +5 或 -3';
    const note=label(f,'备注（选填）',{id:'points-note',type:'textarea'});note.maxLength=2000;
    action(f,'保存加扣分','manual',()=>{
      const signed_delta=integer(delta.value);if(!signed_delta)throw new Error('请输入非零的加扣分值。');
      return {tail:'/adjustments',body:{student_id:student.value,signed_delta,...(note.value.trim()?{note:note.value}:{})}};
    },(_,scope)=>load(scope),'已记录加扣分。',{id:'points-adjust',form:f,cls:'primary'});
  }
  function manualRewardForm(s,box,row){
    if(!valid(s))return;box.replaceChildren(el('h3','',row?'编辑奖励':'设置奖励'));
    const r=row?.reward||{},f=form(box,'points-reward-form'),grid=el('div','pt-simple-grid');f.append(grid);
    const name=label(grid,'奖励名称',{id:'points-reward-name',value:r.name??'',required:true});name.maxLength=200;
    const cost=label(grid,'所需积分',{id:'points-reward-cost',value:r.cost??'',required:true});cost.inputMode='numeric';
    const stock=label(grid,'奖励数量',{id:'points-reward-stock',value:r.stock??''});stock.placeholder='留空表示不限';stock.inputMode='numeric';
    const limit=label(grid,'每人限兑次数',{id:'points-reward-limit',value:r.per_student_limit??''});limit.placeholder='留空表示不限';limit.inputMode='numeric';
    action(f,'保存奖励','reward-save/'+(row?.id||'new'),()=>({tail:'/rewards'+(row?'/'+row.id:''),body:{reward:{name:name.value,
      cost:integer(cost.value,{min:0}),stock:integer(stock.value,{optional:true,min:0}),per_student_limit:integer(limit.value,{optional:true,min:0})},
      ...(row?{expected_ref:row.reward_ref}:{})}}),(_,scope)=>load(scope),'奖励已保存。',{id:'points-reward-save',form:f,cls:'primary'});
    if(row){const cancel=button(f,'取消编辑');cancel.onclick=()=>manualRewardForm(s,box,null);name.focus();}
  }
  async function manualRewards(s,panel){
    const [catalog,orders,wallet]=await Promise.all([billingOnly?{items:[]}:get(s,'/rewards'),get(s,'/redemptions'),teacher?null:get(s,'/students/'+actorId+'/wallet')]);
    if(!valid(s)||!panel.isConnected)return;
    if(wallet){const box=section(panel,'我的兑换积分');walletView(box,wallet);}
    if(!billingOnly){
      const editor=teacher?section(panel,'设置奖励'):null;if(editor){editor.id='points-reward-editor';manualRewardForm(s,editor,null);}
      const list=section(panel,teacher?'已有奖励':'可兑换奖励');if(!catalog.items.length)text(list,'暂无奖励。','muted');
      for(const row of catalog.items){
        const r=row.reward,n=el('article','pt-reward pt-simple-reward'),details=el('div'),commands=el('div','pt-row-actions');
        n.dataset.rewardId=row.id;details.append(el('h4','',r.name),el('strong','pt-number',r.cost+' 积分'));
        text(details,(teacher?'数量 '+(r.stock??'不限')+'，':'')+'剩余 '+(row.available_stock??'不限')+'，每人限兑 '+(r.per_student_limit??'不限'),'muted');
        if(!teacher&&r.fulfillment_instructions)text(details,r.fulfillment_instructions,'muted');
        if(teacher){
          const edit=button(commands,'编辑奖励',{attr:'data-edit-reward',value:row.id});edit.onclick=()=>manualRewardForm(s,editor,row);
          action(commands,'删除奖励','reward-delete/'+row.id,()=>({tail:'/rewards/'+row.id+'/delete',body:{expected_ref:row.reward_ref}}),(_,scope)=>load(scope),'奖励已删除，原兑换记录保留。',{attr:'data-delete-reward',value:row.id});
        }else action(commands,'申请兑换','request/'+row.id,()=>({tail:'/rewards/'+row.id+'/request',body:{expected_ref:row.reward_ref}}),(_,scope)=>load(scope),'兑换申请已提交。',{attr:'data-request-reward',value:row.id});
        n.append(details,commands);list.append(n);
      }
    }
    const active=new Set(['pending','approved','funds_review_required']);
    const items=teacher?orders.items.filter(r=>active.has(r.status)):orders.items;
    if(teacher&&!items.length)return;
    const pending=section(panel,teacher?'待处理兑换':'我的兑换');
    if(!items.length)text(pending,'暂无兑换记录。','muted');
    for(const r of items){
      const n=el('article','pt-redemption pt-simple-reward'),details=el('div'),commands=el('div','pt-row-actions');
      n.dataset.redemptionId=r.id;n.dataset.redemptionStatus=r.status;
      details.append(el('h4','',r.reward_name),el('strong','pt-state',states[r.status]||r.status));
      text(details,(teacher?person(r.student_id)+'，':'')+r.cost+' 积分，截止 '+date(r.expires_at),'muted');
      if(active.has(r.status)){
        const op=(name,kind,success)=>action(commands,name,kind+'/'+r.id,()=>({tail:'/redemptions/'+r.id+'/'+kind,body:{expected_ref:r.redemption_ref}}),(_,scope)=>load(scope),success,{attr:'data-'+kind+'-redemption',value:r.id});
        if(teacher){
          if(r.status==='approved')op('确认已兑换','fulfill','已确认兑换。');
          else op(r.status==='pending'?'批准兑换':'足额后重新确认','approve','兑换已确认，等待兑现。');
        }
        op('取消兑换','cancel','兑换已取消。');
      }
      n.append(details,commands);pending.append(n);
    }
  }
  async function manualLog(s,panel){
    const box=section(panel,'加扣分日志');
    const student=subjects.length?label(box,'学生',{id:'points-log-student',options:[['','全部学生'],...subjects.map(m=>[m.student_id,m.display_name])] }):null;
    const list=el('div','pt-adjustment-log');box.append(list);const more=button(box,'更早的记录',{id:'points-adjustment-more'});more.hidden=true;
    let serial=0,cursor=null;
    async function page(append=false){
      const order=++serial;const tail='/adjustment-log'+(student?.value?'/students/'+student.value:'')+(append?'/before/'+cursor:'');
      if(!append){list.replaceChildren();cursor=null;more.hidden=true;}more.disabled=true;
      try{
        const response=await get(s,tail);if(order!==serial||!panel.isConnected)return;
        for(const r of response.items){
          const row=el('article','pt-adjustment-row'),score=el('strong','pt-number '+(r.signed_delta<0?'pt-negative':'pt-positive'),signed(r.signed_delta));
          row.dataset.adjustmentSequence=r.sequence;score.setAttribute('aria-label',(r.signed_delta<0?'扣':'加')+Math.abs(r.signed_delta)+'分');
          row.append(el('strong','',r.display_name),score,el('span','muted',date(r.occurred_at)));if(r.note)text(row,r.note,'pt-adjustment-note');list.append(row);
        }
        if(!append&&!response.items.length)text(list,'暂无加扣分记录。','muted');
        cursor=response.next_before;more.hidden=!cursor;
      } catch(e){if(order===serial&&!e.stale)tell(s,e.message,true);}
      finally{if(order===serial)more.disabled=false;}
    }
    if(student)student.onchange=()=>page();more.onclick=()=>page(true);await page();
  }
  async function manualPanel(s,panel){
    if(tab==='adjust')manualAdjustment(s,panel);
    else if(tab==='rewards')await manualRewards(s,panel);
    else if(tab==='log')await manualLog(s,panel);
    else if(tab==='ranking'){
      const box=section(panel,'班级积分余额',billingOnly?'该班级已停止当前积分排名。':'按当前积分余额排名，余额相同并列。');
      if(!billingOnly)await board(s,box.appendChild(el('div')));
    }else if(tab==='wallet'){
      const box=section(panel,'我的积分账本'),wallet=el('div'),ledger=el('div','pt-ledger');wallet.id='points-wallet';ledger.id='points-ledger';box.append(wallet,ledger);
      button(box,'更早的记录',{id:'points-ledger-more'}).hidden=true;await statement(s,actorId);
    }
  }
  async function load(s=capture()){
    if(!valid(s))return;const order=++loadSerial;root.dataset.state='loading';content.replaceChildren();historySerial++;
    try{
      if(extensions){const listing=await ctx.api('/points/classes');if(!valid(s)||order!==loadSerial)return;
        classes=listing.items;serverTime=listing.server_time??null;clockReceived=performance.now();
        classSelect.replaceChildren(...classes.map(c=>new Option(c.name+(c.billing_only?'（旧账务）':''),c.id)));classSelect.value=s.cid;
        if(!classes.some(c=>c.id===s.cid))throw new Error('当前账号已无此班级账务权限，请重新打开积分。');
      }
      billingOnly=extensions&&classes.find(c=>c.id===s.cid)?.billing_only===true;root.dataset.billingOnly=String(billingOnly);
      if(manualOnly){
        if(teacher&&['adjust','rewards','log'].includes(tab)){
          const roster=await get(s,'/accounts');
          if(!valid(s)||order!==loadSerial)return;
          subjects=roster.items;members=roster.items.filter(m=>m.current_member&&m.can_adjust);
        }
        const panel=el('div','pt-manual-panel');content.append(panel);await manualPanel(s,panel);
        if(valid(s)&&order===loadSerial)root.dataset.state='ready';return;
      }
      const ruleTab=root.querySelector('[data-points-tab=rules]');ruleTab.hidden=billingOnly;if(billingOnly&&tab==='rules')tab='overview';root.dataset.tab=tab;
      if(teacher){const [m,a,r,p]=await Promise.all([billingOnly?{items:[]}:ctx.listMembers(s.cid),extensions?get(s,'/accounts'):null,billingOnly?{items:[]}:get(s,'/rules'),billingOnly?null:get(s,'/policy')]);if(!valid(s)||order!==loadSerial)return;members=m.items;subjects=a?a.items:members;rules=r.items;policy=p;}
      else {const r=billingOnly?{items:[]}:await get(s,'/rules');if(!valid(s)||order!==loadSerial)return;members=[];subjects=[];rules=r.items;policy=null;}
      if(!valid(s)||order!==loadSerial)return;
      if(tab==='overview')await overview(s);else if(tab==='rules')await rulePanel(s);else if(tab==='rewards')await rewardPanel(s);else if(tab==='history')await historyPanel(s);else await claimPanel(s);
      if(extensions&&tab!=='overview')await processing(s);
      if(valid(s)&&order===loadSerial)root.dataset.state='ready';
    }catch(e){if(valid(s)&&order===loadSerial&&!e.stale){root.dataset.state='error';tell(s,e.message,true);}}
  }
  function unmount(){epoch++;view++;loadSerial++;readSerial++;historySerial++;host?.replaceChildren();host=ctx=root=content=message=classSelect=null;cid=actorId='';members=[];subjects=[];classes=[];rules=[];policy=lastAdjustment=null;intents={};extensions=billingOnly=manualOnly=false;serverTime=null;}
  async function mount(target,context){
    unmount();host=target;ctx=context;actorId=ctx.actor().id;teacher=ctx.actor().role==='teacher';manualOnly=ctx.pointsMode==='manual_only_v1';tab=manualOnly?(teacher?'adjust':'wallet'):'overview';extensions=ctx.pointsExtensions==='lifecycle_history_billing_v1';const start=epoch;
    try{intents=JSON.parse(sessionStorage.getItem(registryKey(actorId))||'{}');if(!intents||typeof intents!=='object'||Array.isArray(intents))intents={};}catch(_){intents={};}
    root=el('section','points-app');root.id='points-app';if(manualOnly)root.dataset.pointsMode='manual_only_v1';host.append(root);const top=el('div','pt-toolbar');root.append(top);
    classSelect=label(top,manualOnly?'班级':'积分归属班级',{id:'points-class',options:[]});const refresh=button(top,manualOnly?'刷新':'刷新积分与待办',{id:'points-refresh'});
    message=el('p','pt-message');message.id='points-message';message.setAttribute('role','status');message.setAttribute('aria-live','polite');root.append(message);
    if(extensions&&!manualOnly){const p=text(root,'正在读取积分处理状态。','muted');p.id='points-processing';p.setAttribute('role','status');}
    const nav=el('nav','pt-tabs');nav.setAttribute('aria-label','班级积分');root.append(nav);
    const tabs=manualOnly?(teacher?[['adjust','加扣分'],['rewards','奖励和兑换'],['ranking','积分榜单'],['log','加扣分日志']]:[['wallet','我的积分'],['rewards','奖励和兑换'],['ranking','积分榜单']]):[['overview',teacher?'加扣分与账本':'我的账本'],['rules','积分规则'],['rewards','奖励与兑换'],['claims',teacher?'确认与补算':'我的规则记录'],...(extensions?[['history','历史榜单']]:[])];
    for(const [name,title] of tabs){const b=button(nav,title,{attr:'data-points-tab',value:name});b.onclick=()=>{if(!ctx?.valid()||!cid)return;view++;tab=name;root.dataset.tab=tab;message.textContent='';for(const n of nav.children)n.setAttribute('aria-pressed',String(n===b));load();};b.setAttribute('aria-pressed',String(name===tab));}
    content=el('div','pt-content');content.id='points-content';root.append(content);root.dataset.state='loading';
    try{
      const listing=extensions?await ctx.api('/points/classes'):null,available=listing?listing.items:await ctx.listClasses();if(!ctx||start!==epoch||!ctx.valid())return;classes=available;serverTime=listing?.server_time??null;clockReceived=performance.now();
      for(const c of classes)classSelect.append(new Option(c.name+(c.billing_only?'（旧账务）':''),c.id));
      if(!classes.length){text(content,'尚无可用班级。请先创建班级或加入老师的班级。');root.dataset.state='ready';return;}
      cid=classSelect.value;root.dataset.classId=cid;root.dataset.tab=tab;
      classSelect.onchange=()=>{view++;cid=classSelect.value;lastAdjustment=null;message.textContent='';root.dataset.classId=cid;readSerial++;load();};refresh.onclick=()=>{view++;readSerial++;load();};await load();
    }catch(e){if(ctx&&start===epoch&&ctx.valid())tell(capture(),e.message,true);}
  }
  window.ICTPoints=Object.freeze({mount,unmount,integer,capabilities:Object.freeze({lifecycle_history_billing:true})});
})();
