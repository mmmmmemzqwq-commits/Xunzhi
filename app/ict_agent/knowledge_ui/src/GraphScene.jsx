import React from 'react';
import {useCurrentFrame,interpolate,interpolateColors} from 'remotion';

const branchColors=['#397BD3','#087F85','#7870B8','#4D8D69','#BD8040','#4B92A4'];
const fills={unexplored:'#EDF2F7',practicing:'#DCEBF9',independent:'#CDEFE8',stable_retest:'#A7DED0',needs_practice:'#FFF0D5',overview:'#15324F'};
const labels={unexplored:'尚未探索',practicing:'正在练习',independent:'初步独立完成',stable_retest:'复测表现稳定',needs_practice:'需要巩固',overview:'教材、章节待确认'};
function lines(text,max){const chars=Array.from(text);return [chars.slice(0,max).join(''),chars.length>max?chars.slice(max,max*2).join('')+(chars.length>max*2?'…':''):''].filter(Boolean);}
export function GraphDrawing({graph,layout,viewport,selected,onSelect,onExpand,onKey,frame=45,animatedIds=[],changes=[]}){
  const active=new Set(animatedIds),changed=new Map(changes.map(c=>[c.node_id,c]));
  return <svg viewBox={`0 0 ${layout.width} ${layout.height}`} className="km-svg" aria-label="可交互知识分支" data-remotion-frame={frame}>
    <g transform={`translate(${viewport.x} ${viewport.y}) scale(${viewport.zoom})`}>
      {layout.links.map(l=>{const grow=active.has(l.target)?interpolate(frame,[0,30],[0,1],{extrapolateLeft:'clamp',extrapolateRight:'clamp'}):1;
        return <path key={l.target} d={l.d} fill="none" stroke={branchColors[l.branchIndex%branchColors.length]} strokeWidth="4"
          pathLength="1" strokeDasharray="1" strokeDashoffset={1-grow} opacity=".72"/>;})}
      {layout.nodes.map(n=>{const t=active.has(n.id)?interpolate(frame,[5,32],[0,1],{extrapolateLeft:'clamp',extrapolateRight:'clamp'}):1;
        const c=changed.get(n.id),base=fills[n.state]||fills.unexplored;
        const fill=c&&active.has(n.id)?interpolateColors(frame,[0,32],[fills[c.from_state]||fills.unexplored,base]):base;
        const central=n.kind==='range'||n.kind==='course',title=lines(n.title,central?10:9),color=central?'#fff':'#15324F';
        return <g key={n.id} transform={`translate(${n.x} ${n.y})`} opacity={central?1:t}>
          <g role="button" tabIndex="0" className="km-svg-node" data-node-id={n.id} aria-label={`${n.title}，${labels[n.state]||'范围'}`}
            aria-pressed={selected===n.id} aria-expanded={n.childCount?!!n.expanded:undefined}
            onPointerDown={e=>e.stopPropagation()} onClick={()=>onSelect(n.id)} onKeyDown={e=>onKey(e,n)}>
            <title>{n.title+'；'+(labels[n.state]||'范围')}</title>
            <rect x={-n.width/2} y={-n.height/2} width={n.width} height={n.height} rx={central?20:13} fill={fill}
              stroke={selected===n.id?'#15324F':n.state==='needs_practice'?'#B27016':branchColors[(n.branchIndex||0)%branchColors.length]}
              strokeWidth={selected===n.id?4:2}/>
            {title.map((line,i)=><text key={i} x="0" y={title.length===1?-5:-15+i*23} fill={color} fontSize={central?21:21} textAnchor="middle" fontWeight="600">{line}</text>)}
            <text x="0" y="28" fill={central?'#D3E8F2':'#476175'} fontSize={central?15:17} textAnchor="middle">{labels[n.state]||'范围'}</text>
            {n.milestone==='independent'&&n.state==='needs_practice'&&<circle cx={n.width/2-12} cy={-n.height/2+12} r="5" fill="#087F85"/>}
          </g>
          {n.childCount>0&&<g role="button" tabIndex="0" className="km-expand" aria-label={(n.expanded?'收起':'展开')+n.title+'题型'}
            transform={`translate(${n.width/2-6} ${-n.height/2+3})`} onPointerDown={e=>e.stopPropagation()}
            onClick={()=>onExpand(n.id)} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();onExpand(n.id);}}}>
            <circle r="14" fill="#fff" stroke="#637E91"/><text y="5" textAnchor="middle" fontSize="20" fill="#15324F">{n.expanded?'−':'+'}</text>
          </g>}
        </g>;})}
    </g>
  </svg>;
}
export function GraphScene(props){const frame=useCurrentFrame();return <GraphDrawing {...props} frame={frame}/>;}
