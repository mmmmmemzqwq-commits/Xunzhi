import React,{useEffect,useRef,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Player} from '@remotion/player';
import {useCurrentFrame,useVideoConfig} from 'remotion';
import {PLAYER_CLASS} from './layout.js';

const FPS=30, SECONDS=12;
const random=(i,s)=>(((Math.imul(i+37,1597334677) ^ Math.imul(s+13,3812015801)) >>> 0)%10007)/10007;
const stars=Array.from({length:140},(_,i)=>({
  cx:random(i,1)*1200,cy:random(i,2)*720,r:.45+random(i,3)**3*1.65,
  phase:random(i,4)*Math.PI*2,opacity:.12+random(i,5)*.56
}));
const colors=['#dcecfd','#fff','#bfbff6'];
function CosmosDrawing({frame=0,fps=FPS,renderer='static'}){
  const progress=frame/(fps*SECONDS)*Math.PI*2;
  return <svg className="atlas-cosmos-drawing" viewBox="0 0 1200 720" preserveAspectRatio="none"
    aria-hidden="true" data-cosmos-frame={frame} data-cosmos-renderer={renderer}>
    <defs>
      <radialGradient id="atlas-nebula-ice"><stop stopColor="#365c9e" stopOpacity=".57"/><stop offset=".52" stopColor="#23366b" stopOpacity=".29"/><stop offset="1" stopColor="#101938" stopOpacity="0"/></radialGradient>
      <radialGradient id="atlas-nebula-violet"><stop stopColor="#544985" stopOpacity=".48"/><stop offset=".56" stopColor="#33275c" stopOpacity=".26"/><stop offset="1" stopColor="#191733" stopOpacity="0"/></radialGradient>
    </defs>
    <rect fill="#070d21" width="1200" height="720"/>
    <ellipse cx="760" cy="408" rx="639" ry="216" transform="rotate(-22 760 408)" fill="url(#atlas-nebula-ice)"/>
    <ellipse cx="355" cy="374" rx="502" ry="199" transform="rotate(25 355 374)" fill="url(#atlas-nebula-violet)"/>
    <ellipse cx="555" cy="391" rx="456" ry="190" transform="rotate(-20 555 391)" fill="none" stroke="#8195c9" strokeOpacity=".10"/>
    {stars.map((s,i)=><circle key={i} cx={s.cx} cy={s.cy} r={s.r} fill={colors[i%3]}
      opacity={s.opacity*(.81+.19*Math.sin(progress*(i%2+1)+s.phase))}/>)}
  </svg>;
}
export function AtlasSkyScene(){
  return <CosmosDrawing frame={useCurrentFrame()} fps={useVideoConfig().fps} renderer="remotion"/>;
}
function Sky({width,height,running,visible}){
  const [reduced,setReduced]=useState(()=>matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [pageVisible,setPageVisible]=useState(()=>!document.hidden);
  const player=useRef(null);
  useEffect(()=>{
    const m=matchMedia('(prefers-reduced-motion: reduce)');
    const change=()=>setReduced(m.matches),visibility=()=>setPageVisible(!document.hidden);
    m.addEventListener('change',change);document.addEventListener('visibilitychange',visibility);
    return ()=>{m.removeEventListener('change',change);document.removeEventListener('visibilitychange',visibility);};
  },[]);
  useEffect(()=>{
    if(!player.current)return;
    if(running&&visible&&pageVisible)player.current.play();else player.current.pause();
  },[reduced,running,visible,pageVisible]);
  if(reduced)return <CosmosDrawing/>;
  return <Player ref={player} component={AtlasSkyScene} compositionWidth={Math.max(2,width)}
    compositionHeight={Math.max(2,height)} fps={FPS} durationInFrames={FPS*SECONDS}
    loop controls={false} autoPlay={running&&visible&&pageVisible} initiallyMuted clickToPlay={false} allowFullscreen={false}
    doubleClickToFullscreen={false} spaceKeyToPlayOrPause={false} showVolumeControls={false}
    numberOfSharedAudioTags={0} overrideInternalClassName={PLAYER_CLASS}
    errorFallback={()=><CosmosDrawing/>} style={{width:'100%',height:'100%'}}/>;
}
export const AtlasSky={mount(host){
  const root=createRoot(host);
  return {update(props){root.render(<Sky {...props}/>);},unmount(){root.unmount();}};
}};
