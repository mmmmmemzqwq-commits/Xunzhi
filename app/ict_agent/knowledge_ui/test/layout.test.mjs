import test from 'node:test';
import assert from 'node:assert/strict';
import {layoutGraph,fitViewport,ancestorIds} from '../src/layout.js';

const graph={focus_root_id:'range',nodes:[{id:'range',parent_id:'course',kind:'range',title:'范围'},
  {id:'s1',parent_id:'range',kind:'skill',skill_id:'S01',title:'运算'},
  {id:'s2',parent_id:'range',kind:'skill',skill_id:'S02',title:'括号'},
  {id:'t1',parent_id:'s1',kind:'problem_type',skill_id:'S01',title:'题型'}]};
test('collapsed branches do not lay out all hidden question types',()=>{
  assert.deepEqual(layoutGraph(graph,{}).nodes.map(n=>n.id),['range','s1','s2']);
  assert.deepEqual(layoutGraph(graph,{expanded:new Set(['s1'])}).nodes.map(n=>n.id).sort(),['range','s1','s2','t1']);
});
test('mobile focus uses only the selected branch, never squeezes every skill',()=>{
  const r=layoutGraph(graph,{mobile:true,focusedSkill:'S02',expanded:new Set(['s1'])});
  assert.deepEqual(r.nodes.map(n=>n.id),['range','s2']);assert.equal(r.links.length,1);
});
test('search ancestors come from actual graph parents and unknown IDs do not invent a path',()=>{
  assert.deepEqual(ancestorIds(graph,'t1'),['range','s1']);assert.deepEqual(ancestorIds(graph,'unknown'),[]);
});
test('curved links bind actual visible endpoints with finite geometry',()=>{
  const r=layoutGraph(graph,{expanded:new Set(['s1'])});
  for(const link of r.links){assert.ok(link.d.startsWith('M'));assert.ok(link.d.includes('C'));assert.ok(!/NaN|Infinity/.test(link.d));
    assert.ok(r.nodes.some(n=>n.id===link.source));assert.ok(r.nodes.some(n=>n.id===link.target));}
});
test('fit brings a moderate expanded graph into its actual viewport',()=>{
  const r=layoutGraph(graph,{expanded:new Set(['s1'])});const v=fitViewport(r);
  for(const n of r.nodes){assert.ok(n.x*v.zoom+v.x-n.width*v.zoom/2>=0);assert.ok(n.x*v.zoom+v.x+n.width*v.zoom/2<=r.width+1);
    assert.ok(n.y*v.zoom+v.y-n.height*v.zoom/2>=0);assert.ok(n.y*v.zoom+v.y+n.height*v.zoom/2<=r.height+1);}
});

for(const count of [2,3,8])test(`expanded ${count} type siblings on multiple branches never overlap another node`,()=>{
  const nodes=[{id:'range',kind:'range',parent_id:'course'}];
  for(let i=0;i<6;i++){nodes.push({id:'s'+i,parent_id:'range',kind:'skill',skill_id:'S0'+i});
    for(let j=0;j<count;j++)nodes.push({id:'t'+i+'-'+j,parent_id:'s'+i,kind:'problem_type',skill_id:'S0'+i});}
  const scene=layoutGraph({focus_root_id:'range',nodes},{expanded:new Set(Array.from({length:6},(_,i)=>'s'+i))});
  for(let i=0;i<scene.nodes.length;i++)for(let j=i+1;j<scene.nodes.length;j++){
    const a=scene.nodes[i],b=scene.nodes[j];
    assert.ok(Math.abs(a.x-b.x)>=(a.width+b.width)/2+4||Math.abs(a.y-b.y)>=(a.height+b.height)/2+4,`${a.id} overlaps ${b.id}`);
  }
});
