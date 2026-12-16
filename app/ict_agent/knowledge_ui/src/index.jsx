import React,{useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Player} from '@remotion/player';
import {layoutGraph,fitViewport,ancestorIds,PLAYER_CLASS} from './layout.js';
import {GraphScene,GraphDrawing} from './GraphScene.jsx';
import {AtlasSky} from './AtlasSky.jsx';
window.ICTAtlasSky=AtlasSky;

function seenMode(graph,viewerId,reduced){
  try{
    const key='ict-knowledge-seen:'+viewerId+':'+graph.class_id+':'+graph.learner_id+':'+graph.membership_version;
    const token=graph.snapshot_ref.id+':'+graph.snapshot_ref.version+':'+graph.snapshot_ref.digest;
    const before=localStorage.getItem(key);const enabled=localStorage.getItem('ict-knowledge-motion:'+viewerId)!=='off';
    localStorage.setItem(key,token);
    return {mode:reduced?'reduced':!enabled||before===token||!graph.changes.length?'static':'animated',enabled};
  }catch{return {mode:'storage_unavailable',enabled:false};}
}
function GraphApp({graph,viewerId,onSelect,focusNodeId,focusRequest}){
  const media=useMemo(()=>matchMedia('(max-width:720px)'),[]),reduceMedia=useMemo(()=>matchMedia('(prefers-reduced-motion:reduce)'),[]);
  const [mobile,setMobile]=useState(()=>media.matches),[reduced,setReduced]=useState(()=>reduceMedia.matches);
  const [focusedSkill,setFocusedSkill]=useState(graph.nodes.find(n=>n.kind==='skill')?.skill_id);
  const [expanded,setExpanded]=useState(new Set()),[limits,setLimits]=useState({}),[query,setQuery]=useState('');
  const [selected,setSelected]=useState(null),[viewport,setViewport]=useState({zoom:1,x:0,y:0});
  const [mode,setMode]=useState('static'),[enabled,setEnabled]=useState(true),[playing,setPlaying]=useState(false),[animationIds,setAnimationIds]=useState([]),[playKey,setPlayKey]=useState(0);
  const canvas=useRef(null),player=useRef(null),drag=useRef(null);
  const layout=useMemo(()=>layoutGraph(graph,{mobile,focusedSkill,expanded,limits}),[graph,mobile,focusedSkill,expanded,limits]);
  const token=graph.snapshot_ref.id+':'+graph.snapshot_ref.version+':'+graph.snapshot_ref.digest;
  useEffect(()=>{const a=e=>{setMobile(e.matches);setViewport({zoom:1,x:0,y:0});},b=e=>setReduced(e.matches);
    media.addEventListener('change',a);reduceMedia.addEventListener('change',b);return()=>{media.removeEventListener('change',a);reduceMedia.removeEventListener('change',b);};},[media,reduceMedia]);
  useEffect(()=>{const v=seenMode(graph,viewerId,reduced);setMode(v.mode);setEnabled(v.enabled);
    setPlaying(v.mode==='animated');setAnimationIds(layout.nodes.map(n=>n.id));setPlayKey(k=>k+1);
    // Snapshot identity, never node clicks, controls first-light deduplication.
  },[token,viewerId,reduced]);
  useLayoutEffect(()=>{if(!playing||!player.current)return;const p=player.current,done=()=>setPlaying(false);
    p.addEventListener('ended',done);p.addEventListener('error',done);return()=>{p.removeEventListener('ended',done);p.removeEventListener('error',done);};},[playing,playKey]);
  function choose(id){setSelected(id);onSelect(id);}
  function expand(id){const next=new Set(expanded),opening=!next.has(id);if(opening)next.add(id);else next.delete(id);setExpanded(next);
    if(!mobile){const scene=layoutGraph(graph,{mobile,focusedSkill,expanded:next,limits});
      const branch=scene.nodes.filter(n=>n.id===id||n.parent_id===id);
      setViewport(fitViewport(opening?{...scene,nodes:branch}:scene));}
    if(enabled&&!reduced&&mode!=='storage_unavailable'){setAnimationIds(graph.nodes.filter(n=>n.parent_id===id).map(n=>n.id));setPlaying(true);setPlayKey(k=>k+1);}}
  function locate(n){const next=new Set([...expanded,...ancestorIds(graph,n.id)]),focus=n.skill_id||focusedSkill,nextLimits={...limits};
    if(n.parent_id){const siblings=graph.nodes.filter(k=>k.parent_id===n.parent_id),index=siblings.findIndex(k=>k.id===n.id);nextLimits[n.parent_id]=Math.max(nextLimits[n.parent_id]||8,index+1);}
    setExpanded(next);setFocusedSkill(focus);setLimits(nextLimits);const scene=layoutGraph(graph,{mobile,focusedSkill:focus,expanded:next,limits:nextLimits}),target=scene.nodes.find(k=>k.id===n.id);
    setQuery('');setViewport(target?{zoom:1,x:scene.width/2-target.x,y:scene.height/2-target.y}:{zoom:1,x:0,y:0});choose(n.id);}
  useEffect(()=>{if(!focusRequest||!focusNodeId)return;const n=graph.nodes.find(n=>n.id===focusNodeId);if(n)locate(n);},[focusRequest,graph.class_id,graph.learner_id]);
  function key(e,n){if(['Enter',' '].includes(e.key)){e.preventDefault();choose(n.id);}
    else if(e.key==='ArrowRight'){e.preventDefault();if(n.childCount&&!expanded.has(n.id))expand(n.id);else{const next=layout.nodes.find(k=>k.parent_id===n.id);if(next)choose(next.id);}}
    else if(e.key==='ArrowLeft'){e.preventDefault();if(expanded.has(n.id))expand(n.id);else if(n.parent_id)choose(n.parent_id);}
    else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();const at=layout.nodes.findIndex(k=>k.id===n.id),next=layout.nodes[(at+(e.key==='ArrowDown'?1:-1)+layout.nodes.length)%layout.nodes.length];choose(next.id);}
  }
  useEffect(()=>{if(selected){const node=canvas.current?.querySelector('[data-node-id="'+CSS.escape(selected)+'"]');node?.focus({preventScroll:true});}},[selected]);
  const props={graph,layout,viewport,selected,onSelect:choose,onExpand:expand,onKey:key,animatedIds:animationIds,changes:graph.changes};
  function panStart(e){if(e.button!==0)return;drag.current={id:e.pointerId,x:e.clientX,y:e.clientY,start:{...viewport}};e.currentTarget.setPointerCapture(e.pointerId);}
  function panMove(e){const d=drag.current;if(!d||d.id!==e.pointerId)return;const rect=e.currentTarget.getBoundingClientRect();
    setViewport({...d.start,x:d.start.x+(e.clientX-d.x)*layout.width/rect.width,y:d.start.y+(e.clientY-d.y)*layout.height/rect.height});}
  function panEnd(e){if(drag.current?.id===e.pointerId){drag.current=null;if(e.currentTarget.hasPointerCapture(e.pointerId))e.currentTarget.releasePointerCapture(e.pointerId);}}
  function motion(value){setEnabled(value);setPlaying(false);try{localStorage.setItem('ict-knowledge-motion:'+viewerId,value?'on':'off');setMode(reduced?'reduced':'static');}catch{setMode('storage_unavailable');}}
  const results=query.trim()?graph.nodes.filter(n=>n.title.includes(query.trim())).slice(0,20):[];
  return <div className="km-map-module">
    <div className="km-map-controls"><label>搜索知识点或题型<input id="knowledge-search" type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索有理数、去括号…"/></label>
      {mobile&&<label>聚焦分支<select id="knowledge-mobile-branch" value={focusedSkill} onChange={e=>{setFocusedSkill(e.target.value);setViewport({zoom:1,x:0,y:0});}}>
        {graph.nodes.filter(n=>n.kind==='skill').map(n=><option key={n.id} value={n.skill_id}>{n.title}</option>)}</select></label>}
    </div>
    {!!results.length&&<div className="km-search-results">{results.map(n=><button key={n.id} type="button" data-search-node={n.id} onClick={()=>locate(n)}>{n.title}</button>)}</div>}
    {query&&!results.length&&<p>没有找到。当前目录只展示已定义范围，不猜测其他知识点。</p>}
    <div className="km-map-toolbar"><button id="knowledge-zoom-out" type="button" onClick={()=>setViewport(v=>({...v,zoom:Math.max(.25,v.zoom/1.2)}))}>缩小</button>
      <button id="knowledge-zoom-in" type="button" onClick={()=>setViewport(v=>({...v,zoom:Math.min(3,v.zoom*1.2)}))}>放大</button>
      <button id="knowledge-fit" type="button" onClick={()=>setViewport(fitViewport(layout))}>适应屏幕</button>
      <button id="knowledge-home" type="button" onClick={()=>setViewport({zoom:1,x:0,y:0})}>回到中心</button>
      <label className="km-motion"><input id="knowledge-animation-control" type="checkbox" checked={enabled&&!reduced&&mode!=='storage_unavailable'} disabled={reduced||mode==='storage_unavailable'} onChange={e=>motion(e.target.checked)}/>动画</label></div>
    <div ref={canvas} id="knowledge-canvas" className="km-canvas" data-zoom={viewport.zoom} data-pan-x={viewport.x}
      data-motion-mode={reduced?'reduced':mode==='storage_unavailable'?'storage_unavailable':playing?'animated':'static'}
      data-renderer={playing?'remotion-player':'static-scene'} onPointerDown={panStart} onPointerMove={panMove} onPointerUp={panEnd} onPointerCancel={panEnd}>
      {playing&&!reduced?<Player key={playKey} ref={player} component={GraphScene} inputProps={props} durationInFrames={45} fps={30}
        compositionWidth={layout.width} compositionHeight={layout.height} autoPlay controls={false} loop={false} clickToPlay={false}
        allowFullscreen={false} doubleClickToFullscreen={false} spaceKeyToPlayOrPause={false} showVolumeControls={false} moveToBeginningWhenEnded={false} numberOfSharedAudioTags={0}
        overrideInternalClassName={PLAYER_CLASS} style={{width:'100%',aspectRatio:`${layout.width}/${layout.height}`}}
        errorFallback={()=><GraphDrawing {...props} frame={45}/>}/>:<GraphDrawing {...props} frame={45}/>}
    </div>
    {layout.nodes.filter(n=>n.childCount>(limits[n.id]||8)&&expanded.has(n.id)).map(n=><button type="button" key={n.id} onClick={()=>setLimits(old=>({...old,[n.id]:(old[n.id]||8)+8}))}>展开更多「{n.title}」题型</button>)}
    <p className="km-map-help">拖动空白处平移；Tab选择节点，方向键展开与移动，Enter查看证据。暗淡表示证据不足，不表示不会。</p>
    {reduced&&<p className="km-map-help">已遵循系统“减少动态效果”，静态导图保留全部交互。</p>}
    {mode==='storage_unavailable'&&<p className="km-map-help">动画偏好存储不可用，本次静态展示，不重复播放首次点亮。</p>}
  </div>;
}
window.ICTKnowledgeGraph={mount(container,props){const root=createRoot(container);root.render(<GraphApp {...props}/>);
  return {update(next){root.render(<GraphApp {...next}/>);},unmount(){root.unmount();}};}};
