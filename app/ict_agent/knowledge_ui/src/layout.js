export const PLAYER_CLASS='ict-knowledge-player';
export function ancestorIds(graph,id){
  const byId=new Map(graph.nodes.map(n=>[n.id,n]));if(!byId.has(id))return [];
  const found=[],seen=new Set();let p=byId.get(id).parent_id;
  while(p&&byId.has(p)&&!seen.has(p)){seen.add(p);found.unshift(p);p=byId.get(p).parent_id;}
  return found;
}
export function layoutGraph(graph,{mobile=false,focusedSkill=null,expanded=new Set(),limits={}}={}){
  const width=mobile?440:1000,height=mobile?540:780;
  const root=graph.nodes.find(n=>n.id===graph.focus_root_id);
  if(!root)return {nodes:[],links:[],width,height};
  const nodes=[{...root,x:width/2,y:mobile?85:height/2,width:mobile?220:240,height:78}];
  const skills=graph.nodes.filter(n=>n.parent_id===root.id&&n.kind==='skill');
  const visible=mobile?skills.filter(n=>n.skill_id===(focusedSkill||skills[0]?.skill_id)):skills;
  visible.forEach((n,i)=>{
    const angle=(-90+i*360/Math.max(visible.length,1))*Math.PI/180;
    const x=mobile?220:width/2+Math.cos(angle)*335,y=mobile?245:height/2+Math.sin(angle)*250;
    const children=graph.nodes.filter(k=>k.parent_id===n.id);
    nodes.push({...n,x,y,width:mobile?205:195,height:76,branchIndex:i,childCount:children.length,expanded:expanded.has(n.id)});
  });
  // Reserve every skill before placing leaves. Angular steps alone overlap wide
  // text cards; use bounding-box spacing and move a whole branch out if needed.
  const skillsLaidOut=nodes.slice(1),overlaps=(a,b)=>Math.abs(a.x-b.x)<(a.width+b.width)/2+18&&Math.abs(a.y-b.y)<(a.height+b.height)/2+18;
  skillsLaidOut.forEach((n,i)=>{
    if(!expanded.has(n.id))return;
    const children=graph.nodes.filter(k=>k.parent_id===n.id).slice(0,limits[n.id]||8);
    if(mobile){children.forEach((child,j)=>nodes.push({...child,x:220,y:385+j*110,width:200,height:82,branchIndex:i}));return;}
    const angle=(-90+i*360/Math.max(visible.length,1))*Math.PI/180,dx=Math.cos(angle),dy=Math.sin(angle),tx=-dy,ty=dx;
    const spacing=Math.min(Math.abs(tx)>.001?212/Math.abs(tx):Infinity,Math.abs(ty)>.001?104/Math.abs(ty):Infinity);
    let radius=260,branch;
    do{
      branch=children.map((child,j)=>({...child,x:n.x+dx*radius+tx*(j-(children.length-1)/2)*spacing,
        y:n.y+dy*radius+ty*(j-(children.length-1)/2)*spacing,width:190,height:82,branchIndex:i}));
      radius+=140;
    }while(branch.some(child=>nodes.some(other=>overlaps(child,other))));
    nodes.push(...branch);
  });
  const byId=new Map(nodes.map(n=>[n.id,n]));
  const links=nodes.filter(n=>byId.has(n.parent_id)).map(n=>{
    const p=byId.get(n.parent_id),dx=n.x-p.x,dy=n.y-p.y;
    return {source:p.id,target:n.id,branchIndex:n.branchIndex||0,
      d:`M ${p.x} ${p.y} C ${p.x+dx*.45} ${p.y+dy*.05}, ${p.x+dx*.55} ${p.y+dy*.95}, ${n.x} ${n.y}`};
  });
  return {nodes,links,width,height};
}
export function fitViewport(layout){
  if(!layout.nodes.length)return {zoom:1,x:0,y:0};
  const minX=Math.min(...layout.nodes.map(n=>n.x-n.width/2)),maxX=Math.max(...layout.nodes.map(n=>n.x+n.width/2));
  const minY=Math.min(...layout.nodes.map(n=>n.y-n.height/2)),maxY=Math.max(...layout.nodes.map(n=>n.y+n.height/2));
  const zoom=Math.min(1.35,(layout.width-50)/(maxX-minX),(layout.height-50)/(maxY-minY));
  return {zoom,x:layout.width/2-(minX+maxX)*zoom/2,y:layout.height/2-(minY+maxY)*zoom/2};
}
