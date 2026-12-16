'use strict';
window.ICTStudentAtlas=(()=>{
  const scope='g7-equations-demo-v1';
  const node=(id,title,children=[],detail={})=>({id,title,children,...detail});
  const type=(id,title,prompt,work,answer)=>node(id,title,[],{prompt,work,answer});
  const concept=(id,title,description,types,skill=null)=>node(id,title,types,{description,skill});
  const sample=(id,chapter,section,point,description,kind,prompt,work,answer)=>
    node(id,chapter,[node(id+'-section',section,[concept(id+'-point',point,description,
      [type(id+'-type',kind,prompt,work,answer)])])]);
  // 固定、非教材版次的示例目录。例题是独立编写的展示素材，不引用学生题库。
  let catalog=node('junior','初中数学',[
    node('g7a','七年级上册',[
      node('rational','有理数',[node('rational-operations','有理数的运算',[
        concept('signed','有理数运算','先处理括号和乘除，再计算加减；留意负号。',[
          type('signed-order','带负号的混合运算','计算：−3 + 2×(−4)。','先算乘法：2×(−4)=−8，再把 −3 和 −8 相加。','−11')
        ],'S01')
      ])]),
      node('linear','一元一次方程',[
        node('linear-meaning','方程与等式的性质',[
          concept('balance','等式两边同加减','等式两边加或减同一个数，等式仍成立。',[
            type('balance-isolate','两边减去同一项','解方程：x+5=12。','等式两边同时减去 5，得到 x=12−5。','x=7')
          ],'S04')
        ]),
        node('linear-steps','解一元一次方程',[
          concept('unbracket','去括号','括号外的因数乘括号内的每一项，尤其要检查负号。',[
            type('distribute','含括号的一元一次方程','解方程：2(x−3)=8。','展开得 2x−6=8。两边加 6 得 2x=14，再同时除以 2。','x=7'),
            type('negative-distribute','括号前是负系数','解方程：−(x−4)=9。','去括号得 −x+4=9。两边减去 4，得到 −x=5。','x=−5')
          ],'S02'),
          concept('like-terms','合并同类项','同类项相加减时只合并系数，字母与指数不变。',[
            type('combine-x','合并未知数项','解方程：4x−x=15。','合并左边的同类项得 3x=15，再同时除以 3。','x=5')
          ],'S03'),
          concept('unit-coefficient','系数化为 1','将等式两边同时除以未知数的非零系数。',[
            type('divide-negative','未知数系数为负','解方程：−4x=12。','两边同时除以 −4。','x=−3')
          ],'S05')
        ]),
        node('linear-checking','验证方程的解',[
          concept('substitution','代入检验','分别计算左右两边。代入负数时，留意括号和符号。',[
            type('check-root','代入验证候选值','检验 x=−2 是否满足 3x+1=−5。','左边为 3×(−2)+1=−5，右边也等于 −5。','满足，x=−2 是此方程的解。')
          ],'S06')
        ])
      ])
    ]),
    node('g7b','七年级下册',[
      sample('coordinates','平面直角坐标系','用坐标表示位置','点的坐标与象限','横坐标看左右，纵坐标看上下。','用符号判断象限','点 P(−2,3) 在第几象限？','横坐标为负，纵坐标为正，对应左上区域。','第二象限。'),
      sample('systems','二元一次方程组','消元法','加减消元','适当相加或相减两个方程，消掉一个未知数。','加减消元求解','解方程组：x+y=7，x−y=1。','两式相加得 2x=8，代回 x+y=7。','x=4，y=3。')
    ]),
    node('g8a','八年级上册',[
      sample('triangles','三角形','三角形的内角','三角形内角和','同一三角形的三个内角之和为 180°。','已知两个角求第三角','三角形的两个内角分别是 45° 和 65°，求第三个内角。','用 180° 减去 45° 和 65°。','70°。'),
      sample('factorization','因式分解','公式法','平方差公式','两个式子的平方差可改写为它们的和与差的乘积。','识别平方差结构','分解因式：9a²−16。','将 9a² 写成 (3a)²，将 16 写成 4²。','(3a−4)(3a+4)。')
    ]),
    node('g8b','八年级下册',[
      sample('pythagorean','勾股定理','直角三角形的边','勾股关系','在直角三角形中，两条直角边的平方和等于斜边的平方。','已知两条直角边求斜边','两条直角边长 6 和 8，求斜边长。','斜边的平方为 6²+8²=100；边长取正值。','10。'),
      sample('linear-function','一次函数','函数的图象','一次函数的截距','图象与纵轴的交点满足 x=0。','求图象与纵轴的交点','求 y=2x−3 的图象与纵轴的交点。','令 x=0，得到 y=−3。','(0,−3)。')
    ]),
    node('g9a','九年级上册',[
      sample('quadratic','一元二次方程','因式分解法','零积性质','两个因式的乘积等于零时，至少有一个因式等于零。','因式分解求根','解方程：x²−5x+6=0。','将左边写成 (x−2)(x−3)，分别令两个因式为零。','x=2 或 x=3。'),
      sample('probability','概率初步','简单随机事件的概率','等可能结果的概率','结果等可能时，用符合条件的结果数除以总结果数。','用列举法求概率','掷一枚均匀六面骰子，点数大于 4 的概率是多少？','六个等可能结果中，符合条件的有 5 和 6 两个。','2/6=1/3。')
    ]),
    node('g9b','九年级下册',[
      sample('similarity','相似三角形','相似三角形的性质','对应边成比例','先确认对应关系，再使用同一个比例。','用相似比求边长','两个相似三角形有一组对应边，小三角形该边长 4，大三角形该边长 6。小三角形另一条边长 8，求大三角形对应边长。','放大倍数为 6/4，因此对应边长为 8×6/4。','12。'),
      sample('trigonometry','锐角三角函数','正切','锐角的正切','在直角三角形中，锐角的正切等于该角对边长除以邻边长。','已知两条直角边求正切','某锐角的对边长是 3，邻边长是 4，求这个角的正切。','用对边长 3 除以邻边长 4。','3/4。')
    ])
  ]);
  // 教育部课标用来核对四领域主题广度；分册顺序是本产品的通用编排，不是教材版次。
  const supplements=[
    [
      sample('algebraic-expressions','代数式','代数式的值','代入求值','先代入给定值，再按运算顺序计算。','负数代入求值','当 a=−2 时，求 a²−3a 的值。','负数加括号代入，得到 (−2)²−3×(−2)=4+6。','10。'),
      sample('geometry-basics','几何图形初步','线段','线段中点','中点把一条线段分成两条长度相等的线段。','已知中点求长度','M 是 AB 的中点，AB 长 14 cm，求 AM。','中点平分线段，因此用 14 除以 2。','7 cm。'),
      sample('angle-measure','角的度量','余角与补角','互为补角','角度和为 180° 的两个角互为补角。','求已知角的补角','求 72° 的补角。','用 180° 减去 72°。','108°。')
    ],[
      sample('parallel-lines','相交线与平行线','平行线的性质','同位角相等','两条平行线被第三条直线所截，同位角相等。','利用平行线求角','两条平行线被一条直线截成的一对同位角中，一个角是 55°，另一个是多少？','已知两条线平行，可直接用同位角相等。','55°。'),
      sample('real-numbers','实数','平方根','算术平方根','非负数的算术平方根是它的非负平方根。','区分两种平方根','分别写出 49 的平方根和算术平方根。','7²=49，(−7)²也为 49；算术平方根只取非负值。','平方根为 ±7，算术平方根为 7。'),
      sample('inequalities','不等式与不等式组','一元一次不等式','不等式的基本性质','不等式两边同除以负数时，不等号反向。','解含负系数的不等式','解不等式：−3x<12。','两边同时除以 −3，不等号从 < 变为 >。','x>−4。'),
      sample('data-survey','数据的收集与整理','调查方式','抽样调查','抽样调查从总体中抽取部分个体作调查。','选择调查范围','想估计一批灯泡的平均寿命，测试后灯泡无法出售。宜普查还是抽样？','检测会消耗灯泡，全测不可取。应随机抽取有代表性的样本。','抽样调查。')
    ],[
      sample('congruence','全等三角形','判定方法','边角边','两边及其夹角分别对应相等，可以判定两个三角形全等。','识别夹角条件','两个三角形各有两边长为 4 和 6，且这两边夹角都是 50°。能否判定全等？','相等的角位于两条已知边之间，符合边角边。','能，由边角边判定。'),
      sample('reflection','轴对称','图形的轴对称','对应点与对称轴','对称轴垂直平分一对不在轴上的对应点的连线。','求坐标轴对称点','点 P(3,−2) 关于 y 轴的对称点是什么？','关于 y 轴对称时，横坐标变号，纵坐标不变。','(−3,−2)。'),
      sample('polynomial-multiplication','整式的乘法','乘法公式','完全平方公式','两项和或差的平方含有两项乘积的两倍。','展开完全平方','展开：(x−4)²。','用 (a−b)²=a²−2ab+b²，注意中间项为 −8x。','x²−8x+16。'),
      sample('fractions','分式','约分','分式有意义的条件','化简后仍需保留原式分母不为零的限制。','约分并保留定义域','化简 (x²−4)/(x−2)，并说明 x 的取值限制。','分子分解成 (x−2)(x+2)。原分母非零，因此 x≠2 后才能约分。','x+2，且 x≠2。')
    ],[
      sample('radicals','二次根式','二次根式的运算','最简二次根式','可将被开方数中的非零完全平方因数开方提出。','化简二次根式','化简 √72。','72=36×2，把 √36 化为 6。','6√2。'),
      sample('parallelograms','平行四边形','平行四边形的性质','对角线互相平分','平行四边形的两条对角线交于各自的中点。','用对角线求长度','平行四边形对角线 AC 长 18，与 BD 交于 O，求 AO。','O 是 AC 的中点，因此 AO=AC÷2。','9。'),
      sample('data-analysis','数据分析','数据的波动','方差','方差衡量一组数据相对平均数的波动程度。','比较两组数据的稳定性','甲三次成绩为 6、8、10，乙为 8、8、8。两组均值相同，谁更稳定？','两组均值都是 8；乙的三次都等于均值，方差为 0。','乙更稳定。')
    ],[
      sample('quadratic-function','二次函数','二次函数的图象','顶点式','形如 y=a(x−h)²+k（a≠0）的抛物线顶点为 (h,k)。','由顶点式读坐标','求 y=2(x−3)²−1 的顶点。','与顶点式比较，h=3、k=−1。','(3,−1)。'),
      sample('rotation','图形的旋转','中心对称','中心对称点','绕对称中心旋转 180°，对应点与中心的连线被中心平分。','关于原点的中心对称','点 P(−4,2) 关于原点的对称点是什么？','关于原点中心对称时，两个坐标同时变号。','(4,−2)。'),
      sample('circles','圆','圆周角','圆周角定理','同一条弧所对圆周角是对应圆心角的一半。','同弧圆心角与圆周角换算','某弧对应的圆心角是 100°，求同弧所对的圆周角。','由圆周角定理，取圆心角的一半。','50°。')
    ],[
      sample('inverse-function','反比例函数','反比例函数的性质','比例系数','反比例关系 y=k/x（k≠0）中的 xy 是定值。','由一点确定解析式','已知反比例函数图象经过 (2,−3)，求函数解析式。','代入 xy=k 得 k=−6。','y=−6/x（x≠0）。'),
      sample('projections','投影与视图','三视图','俯视图','俯视图表示从物体正上方观察的结果。','辨认几何体的俯视图','圆柱的两个圆形底面水平放置，从正上方看到的轮廓是什么？','从正上方沿圆柱轴线看，轮廓和上底面相同。','圆。'),
      sample('math-project','综合与实践','校园节水调查','用样本估计总量','用代表性样本估计总体时，结论应注明是假设下的估计。','校园用水项目估算','若每个同类龙头每天平均漏水 0.8 L，学校有 25 个同类龙头。按这个假设，每周估计漏水多少？','估计每日总量为 25×0.8=20 L，再乘 7 天。实际项目还要检查样本是否有代表性。','估计 140 L。')
    ]
  ];
  catalog.children.forEach((volume,i)=>volume.children.push(...supplements[i]));
  // Preserve authored examples and the six existing evidence IDs as we change the outline.
  const previousNodes=new Map();
  function remember(n){previousNodes.set(n.id,n);for(const child of n.children)remember(child);}
  remember(catalog);
  const adopted={
    '2.2':['signed'],'3.2':['algebraic-expressions-point'],'5.1':['balance'],
    '5.2':['unbracket','like-terms','unit-coefficient','substitution'],
    '6.2':['geometry-basics-point'],'6.3':['angle-measure-point'],'7.2':['parallel-lines-point'],
    '8.1':['real-numbers-point'],'9.1':['coordinates-point'],'10.2':['systems-point'],
    '11.2':['inequalities-point'],'12.1':['data-survey-point','math-project-point'],'13.3':['triangles-point'],
    '14.2':['congruence-point'],'15.2':['reflection-point'],'16.3':['polynomial-multiplication-point'],
    '17.2':['factorization-point'],'18.1':['fractions-point'],'19.2':['radicals-point'],
    '20.1':['pythagorean-point'],'21.2':['parallelograms-point'],'23.2':['linear-function-point'],
    '24.2':['data-analysis-point'],'25.2':['quadratic-point'],'26.2':['quadratic-function-point'],
    '27.1':['inverse-function-point'],'28.2':['rotation-point'],'29.2':['circles-point'],
    '31.2':['similarity-point'],'32.1':['trigonometry-point'],'33.2':['projections-point'],'34.2':['probability-point']
  };
  const sectionAliases={'2.2':'rational-operations','5.1':'linear-meaning','5.2':'linear-steps'};
  const examples={
    '1.1':type('signed-temperature','用正负数记温度','以 0 ℃ 为界，记录零上 8 ℃和零下 3 ℃。',
      '零上取正，零下取负；方向由符号表示。','+8 ℃、−3 ℃。'),
    '4.2':type('polynomial-subtraction','去括号化简整式','化简 (3x²−2x)−(x²+5x−1)。',
      '减去整个括号，相当于给每一项变号；再合并同类项。','2x²−7x+1。'),
    '11.3':type('inequality-intersection','取两个解集的交集','求 x>1 和 x≤4 的公共解。',
      '标出两段范围，只留同时满足两条不等式的部分。1 不取，4 可取。','1<x≤4。'),
    '22.1':type('function-unique-example','用唯一性判断函数','关系 y²=x，允许 y 取正负，能否把 y 当作 x 的函数？',
      '取 x=4，y 可以为 2 或 −2，一个输入有两个输出。','不能，违反唯一对应。'),
    '30.1':type('circle-distance-example','比较圆心距与半径','圆的半径为 5 cm，圆心到一条直线的距离也是 5 cm，判断位置关系。',
      '距离等于半径，圆心到直线的垂足恰好在圆上。','相切。'),
    '31.4':type('dilation-example','以原点作放大','以原点为位似中心，同侧位似比为 2，点 (−1,3) 变到哪一点？',
      '保持射线方向，离原点的距离变为两倍，因此两坐标都乘 2。','(−2,6)。'),
    '34.3':type('frequency-example','由重复试验估计概率','转盘在相同条件下转了 200 次，80 次落在红区。用频率估计落在红区的概率。',
      '频率为 80÷200=0.4。这是基于该样本的估计，不是精确概率。','约 0.4。')
  };
  const course=window.ICTAtlasTextbook;
  function assembleCourse(source){
    const chapters=[];let current=null;
    for(const line of source.outline.split(/\r?\n/)){
      const [key,title,...fields]=line.split('|');
      if(key[0]==='@'){
        current=node(title,fields[0],[],{chapter:Number(key.slice(1))});chapters.push(current);continue;
      }
      const keyId='sec-'+key.replace('.','-');
      const ideas=fields.map((field,i)=>{
        const eq=field.indexOf('=');
        if(eq<1||!field.slice(eq+1).trim())throw Error('Invalid atlas concept outline: '+key);
        return concept(keyId+'-topic-'+(i+1),field.slice(0,eq),field.slice(eq+1),i===0&&examples[key]?[examples[key]]:[]);
      });
      for(const id of adopted[key]||[]){
        if(!previousNodes.has(id))throw Error('Unknown authored atlas node: '+id);
        ideas.push(previousNodes.get(id));
      }
      current.children.push(node(sectionAliases[key]||keyId,title,ideas,{section:key}));
    }
    if(chapters.length!==34||chapters.some((ch,i)=>ch.chapter!==i+1||!ch.children.length))throw Error('Invalid textbook outline');
    return node('junior','初中数学',source.volumes.map(([id,title,edition,[from,to],url])=>
      node(id,title,chapters.filter(ch=>ch.chapter>=from&&ch.chapter<=to),{edition,url,provisional:id==='g9b'})));
  }
  if(course)catalog=assembleCourse(course);
  const index=new Map();
  function indexNode(n,ancestors){
    if(index.has(n.id))throw Error('Duplicate atlas node');
    const path=[...ancestors,n];index.set(n.id,path);
    n.children.forEach(child=>indexNode(child,path));
  }
  indexNode(catalog,[]);
  const knownSkills=new Set([...index.values()].map(path=>path.at(-1).skill).filter(Boolean));
  const states={practicing:'正在练习',independent:'初步独立完成',stable_retest:'复测表现稳定',needs_practice:'需要巩固'};
  const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
  const ns='http://www.w3.org/2000/svg',atlasPath='/ict/student/knowledge';
  const svg=(tag,attrs={})=>{const n=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));return n;};
  const levels=[0,310,526,758,999,1240];
  const countLeaves=n=>n.children.length?n.children.reduce((sum,c)=>sum+countLeaves(c),0):1;
  const leafWeights=new Map([...index.values()].map(path=>[path.at(-1).id,countLeaves(path.at(-1))]));
  const starRadii=[21,15,9,6.3,6.3,8];
  const maxCore=[12,9,6.5,5,4.7,5.5];
  const clamp=(low,n,high)=>Math.max(low,Math.min(high,n));
  function jitter(id,salt){
    let hash=salt;for(const ch of id)hash=Math.imul(hash^ch.charCodeAt(0),16777619);
    return (hash>>>0)%1009/504-1;
  }
  // Reserve genuine gaps between chapter fans. Jitter stays inside the allotted
  // sector, so nearby sections from different chapters cannot drift into one another.
  function getSpace(){
    const nodes=new Map([[catalog.id,{n:catalog,x:0,y:0,depth:0,volume:-1}]]);
    function place(n,lo,hi,depth,parent,volume){
      const angle=(lo+hi)/2+Math.min(.084,(hi-lo)*.16)*jitter(n.id,37);
      const r=levels[depth]+jitter(n.id,79)*[0,15,31,38,46,43][depth];
      const point={n,depth,parent,volume,x:Math.cos(angle)*r,y:Math.sin(angle)*r};nodes.set(n.id,point);
      if(!n.children.length)return;
      const k=n.children.length,span=hi-lo;
      const gap=k>1?Math.min([0,.062,.030,.017,.012][depth],span*.18/(k-1)):0;
      const room=span-gap*(k-1),weight=n.children.reduce((total,c)=>total+leafWeights.get(c.id),0);
      const even=depth===1?.20:.12;
      let next=lo;
      for(const child of n.children){
        const width=room*(even/k+(1-even)*leafWeights.get(child.id)/weight);
        place(child,next,next+width,depth+1,point,volume);
        next+=width+gap;
      }
    }
    const weights=catalog.children.map(n=>Math.sqrt(leafWeights.get(n.id)));
    const sum=weights.reduce((a,b)=>a+b,0);
    let angle=-2.5;
    catalog.children.forEach((n,i)=>{
      const width=Math.PI*2*(.62/6+.38*weights[i]/sum);
      place(n,angle+.055,angle+width-.055,1,nodes.get(catalog.id),i);angle+=width;
    });
    return {nodes,width:2*Math.max(...[...nodes.values()].map(n=>Math.abs(n.x)))+184,
      height:2*Math.max(...[...nodes.values()].map(n=>Math.abs(n.y)))+156};
  }
  const space=getSpace();
  function projected(m,p){
    if(!m.portrait)return {x:p.x*m.stretch,y:p.y*.89};
    // Give the root and six volume labels room at phone widths.
    const radiusScale=p.depth===1?1.4:1;
    return {x:-p.y*radiusScale,y:p.x*radiusScale};
  }
  const viewportSize=m=>m.portrait?{width:space.height,height:space.width}:{width:space.width*m.stretch,height:space.height*.89};
  const minZoom=m=>Math.max(.03,Math.min((m.w-16)/viewportSize(m).width,(m.h-24)/viewportSize(m).height,1));
  let active=null;
  function alive(m){const actor=m.ctx.actor();return active===m&&m.ctx.valid()&&m.host.isConnected&&actor?.id===m.actorId&&actor.epoch===m.epoch;}
  function unmount(){
    if(!active)return;
    const m=active;active=null;clearInterval(m.timer);cancelAnimationFrame(m.labelFrame||0);cancelAnimationFrame(m.pinchFrame||0);m.resize?.disconnect();m.stopMotion?.();m.sky?.unmount();m.host.replaceChildren();
  }
  function button(parent,text,fn,id,cls='secondary'){
    const b=el('button',cls,text);b.type='button';if(id)b.id=id;b.addEventListener('click',fn);parent.append(b);return b;
  }
  function statusOf(m,n){
    if(!n.skill)return ['unmapped','暂无证据映射'];
    const state=m.lights.get(n.skill);
    return state?[state,states[state]]:m.root.dataset.overlay==='ready'?['unexplored','尚未点亮']:['unexplored','未显示个人证据'];
  }
  function updateMarks(m){
    const evidence=[];
    let bright=0,review=0;
    for(const star of m.world.querySelectorAll('[data-atlas-mark]')){
      const n=index.get(star.dataset.atlasMark).at(-1),[state,text]=statusOf(m,n);
      const tone=state==='needs_practice'?'review':Object.hasOwn(states,state)?'lit':'dim';
      star.dataset.state=state;star.dataset.light=tone;
      if(tone!=='dim'){evidence.push(n.id);if(tone==='review')review++;else bright++;}
      const title=n.title+'，'+text+'，在全景图中定位';
      star.setAttribute('aria-label',title);star.querySelector('title').textContent=title;
    }
    m.lightIds=evidence;
    if(m.nextLight)m.nextLight.hidden=evidence.length===0;
    const message='已点亮 '+bright+' · 需巩固 '+review+(m.root.dataset.overlay==='ready'?'':' · 当前未叠加有效学习证据');
    if(m.lightSummary.textContent!==message)m.lightSummary.textContent=message;
  }
  function nextLight(m){
    if(!m.lightIds.length)return;
    const i=m.lightIds.indexOf(m.galaxy),target=m.lightIds[(i+1)%m.lightIds.length];
    if(target===m.galaxy)aimAt(m,target);
    else pickGalaxy(m,target);
  }
  function labelGrid(){
    const cells=new Map(),size=32;
    function keys(box,visit){
      for(let i=Math.floor(box.l/size);i<=Math.floor(box.r/size);i++)
        for(let j=Math.floor(box.t/size);j<=Math.floor(box.b/size);j++)if(visit(i+':'+j))return true;
      return false;
    }
    return {
      blocked(box){return keys(box,k=>cells.get(k)?.some(b=>box.l<b.r&&box.r>b.l&&box.t<b.b&&box.b>b.t));},
      put(box){keys(box,k=>{if(!cells.has(k))cells.set(k,[]);cells.get(k).push(box);return false;});}
    };
  }
  // A segment crosses a label if the portion inside its x bounds also meets its y bounds.
  function crosses(box,line){
    const {ax,ay,bx,by}=line;
    if(Math.max(ax,bx)<=box.l||Math.min(ax,bx)>=box.r||Math.max(ay,by)<=box.t||Math.min(ay,by)>=box.b)return false;
    if(ax===bx)return true;
    const lo=clamp(0,(box.l-ax)/(bx-ax),1),hi=clamp(0,(box.r-ax)/(bx-ax),1);
    const y1=ay+(by-ay)*lo,y2=ay+(by-ay)*hi;
    return Math.max(y1,y2)>box.t&&Math.min(y1,y2)<box.b;
  }
  function placeLabels(m){
    const grid=labelGrid(),quietDots=labelGrid(),depthLimit={overview:1,chapters:2,detail:5}[m.chart.dataset.labels]??1;
    // Lay out the atlas in scaled world coordinates, never in the moving viewport.
    const positions=m.labelNodes.map(entry=>({...entry,sx:entry.x*m.k,sy:entry.y*m.k}));
    const selected=positions.find(n=>n.id===m.galaxy&&n.depth>0);
    const px=selected?.sx??0,py=selected?.sy??0;
    for(const star of positions){
      const glyph=m.glyphs[star.depth],quiet=depthLimit===1&&star.depth>1;
      const r=(quiet?glyph.core:glyph.halo)+1.5;
      (quiet?quietDots:grid).put({l:star.sx-r,r:star.sx+r,t:star.sy-r,b:star.sy+r});
    }
    const lines=(m.edges||[]).filter(e=>e.tone!=='context'&&(depthLimit>1||e.child.depth===1))
      .map(e=>({ax:e.ax*m.k,ay:e.ay*m.k,bx:e.bx*m.k,by:e.by*m.k}));
    const focusPath=index.get(m.branchFocus),tier=focusPath?.[2]?2:1,focusGroup=focusPath?.[tier];
    const inFocus=n=>focusGroup&&index.get(n.id)[tier]?.id===focusGroup.id;
    const explicit=m.galaxy!==catalog.id;
    const eligible=positions.filter(n=>n.text.textContent
      &&(n.id===m.galaxy||n.id===m.keyboardStar||n.depth<=depthLimit
        &&(!explicit||!focusGroup||n.depth<=2||inFocus(n))));
    const priority=n=>n.id===m.galaxy?-4:n.id===m.keyboardStar?-3:n.depth-(inFocus(n)?.15:0);
    eligible.sort((a,b)=>priority(a)-priority(b)||Math.hypot(a.sx-px,a.sy-py)-Math.hypot(b.sx-px,b.sy-py));
    // Batch SVG text measurements before changing any placement.
    const measured=eligible.map(n=>{
      const rect=n.text.getBBox(),x=Number(n.text.getAttribute('x')||0),y=Number(n.text.getAttribute('y')||0);
      return {...n,offsetX:(rect.x+rect.width/2-x)*m.k,offsetY:(rect.y+rect.height/2-y)*m.k,
        hw:rect.width*m.k/2+4,hh:rect.height*m.k/2+3};
    });
    const placements=new Map(),clearances=[];
    for(const n of measured){
      if(n.hw<=4||n.hh<=3)continue;
      const g=m.glyphs[n.depth].halo+5,w=n.hw,h=n.hh,up=g+h,across=g+w;
      const candidates=n.depth===0?[[0,-up],[0,up],[-across,0],[across,0]]:
        [[0,up],[0,-up],[across,0],[-across,0],[across,-h],[-across,-h],[across,h],[-across,h]];
      // If a nearby position is blocked, try farther along the same direction before giving up.
      for(const offset of n.depth<=1?[9,18,29,40]:[8,16,25]){
        candidates.push([0,up+offset],[0,-up-offset],[across+offset,0],[-across-offset,0],
          [offset,up+7],[-offset,up+7],[offset,-up-7],[-offset,-up-7]);
      }
      const rx=across+w+40,ry=up+h+40;
      const nearbyLines=lines.filter(line=>crosses({l:n.sx-rx,r:n.sx+rx,t:n.sy-ry,b:n.sy+ry},line));
      let best=null;
      for(const [dx,dy] of candidates){
        const sx=n.sx+dx,sy=n.sy+dy,box={l:sx-w,r:sx+w,t:sy-h,b:sy+h};
        if(grid.blocked(box))continue;
        const lineCount=nearbyLines.reduce((sum,line)=>sum+(crosses(box,line)?1:0),0);
        const score=dx*dx*.8+dy*dy+lineCount*(n.depth===0?25:1200)+(n.depth>0&&quietDots.blocked(box)?250:0);
        if(!best||score<best.score)best={dx,dy,box,score};
      }
      if(best){
        grid.put(best.box);
        clearances.push(best.box);
        placements.set(n.id,[(best.dx-n.offsetX)/m.k,(best.dy-n.offsetY)/m.k]);
      }
    }
    for(const n of m.labelNodes){
      const point=placements.get(n.id);
      if(point){
        n.text.setAttribute('x',point[0]);n.text.setAttribute('y',point[1]);n.text.setAttribute('data-label-visible','');
      }else n.text.removeAttribute('data-label-visible');
    }
    // Leave a tiny break in any lines that still run behind a label. The paths
    // and the atlas topology remain intact; only this layer is masked.
    const worldRect=(l,t,w,h)=>({x:l/m.k,y:t/m.k,width:w/m.k,height:h/m.k});
    const {width,height}=viewportSize(m);
    m.labelMask.replaceChildren(svg('rect',{x:-width/2,y:-height/2,width,height,fill:'white'}),...clearances.map(b=>
      svg('rect',{...worldRect(b.l+2,b.t+1,b.r-b.l-4,b.b-b.t-2),fill:'black',rx:2/m.k})));
    m.chart.dataset.labelLayout='ready';
  }
  function scheduleLabels(m){
    m.chart.dataset.labelLayout='pending';
    if(m.labelFrame)return;
    m.labelFrame=requestAnimationFrame(()=>{
      m.labelFrame=0;
      if(alive(m)&&m.labelNodes?.length&&!m.stage.hidden&&m.w&&m.h)placeLabels(m);
    });
  }
  function syncSky(m){
    m.sky?.update({width:m.w||2,height:m.h||2,running:m.motion&&document.documentElement.dataset.xzMotion!=='reduce',visible:!m.currentExample});
  }
  function syncEdgeGeometry(m){
    for(const e of m.edges||[]){
      const from=(m.glyphs[e.parent.depth].core+1)/m.k/e.distance;
      const to=(m.glyphs[e.child.depth].core+2)/m.k/e.distance;
      e.ax=e.x+from*e.dx;e.ay=e.y+from*e.dy;
      e.bx=e.x+(1-to)*e.dx;e.by=e.y+(1-to)*e.dy;
      e.line.setAttribute('d','M '+e.ax+' '+e.ay+' L '+e.bx+' '+e.by);
    }
  }
  function syncGlyphs(m){
    m.glyphs=starRadii.map((r,depth)=>{
      const core=clamp(depth<2?2.4:.64,r*m.k,maxCore[depth]);
      const halo=core*(1+5/r);
      const hit=clamp(depth<2?3.2:2.1,core+clamp(1.15,8*m.k,9),20);
      m.world.style.setProperty('--atlas-glyph-'+depth,String(core/(r*m.k)));
      m.world.style.setProperty('--atlas-hit-'+depth,hit/m.k+'px');
      return {core,halo};
    });
    syncEdgeGeometry(m);
  }
  function syncViewIndicator(m){
    const partial=m.k>m.minimum*1.16||Math.hypot(m.x,m.y)>28;
    const explicit=m.galaxy!==catalog.id?index.get(m.galaxy):null;
    let nearest=null;
    if(partial&&!explicit){
      let best=Infinity;
      for(const point of space.nodes.values()){
        if(!point.depth)continue;
        const p=projected(m,point),d=Math.hypot(p.x*m.k+m.x,p.y*m.k+m.y);
        if(d<best){best=d;nearest=index.get(point.n.id);}
      }
      if(best>Math.min(m.w,m.h)*.45)nearest=null;
      // Near the root this is just a closer overview, not a particular volume.
      if(Math.hypot(m.x,m.y)<levels[1]*m.k*.6)nearest=null;
    }
    const browse=nearest?.[1]?.title,local=partial&&!explicit;
    m.localOption.hidden=!local;
    if(local){
      const text=browse?'局部视图 · '+browse:'局部视图';
      if(m.localOption.textContent!==text)m.localOption.textContent=text;
    }
    const value=explicit?.[1]?.id??(local?'@local':'');
    if(m.volumePick.value!==value)m.volumePick.value=value;
  }
  function focusBranch(m){
    const path=index.get(m.galaxy);
    const id=(path[2]||path[1])?.id??'';
    if(m.branchFocus!==id){m.branchFocus=id;paintBranches(m);}
  }
  function paintBranches(m){
    const path=index.get(m.branchFocus),tier=path?.length-1;
    for(const e of m.edges||[]){
      const ancestry=index.get(e.child.n.id);
      e.tone=path?(ancestry[tier]?.id===m.branchFocus||path.includes(e.child.n)?'focus':'context'):
        e.child.depth<=2?'main':'fine';
      e.line.dataset.tone=e.tone;
    }
  }
  function translateMap(m){
    const originX=m.w/2+m.x,originY=m.h/2+m.y;
    m.world.setAttribute('transform','translate('+originX+' '+originY+') scale('+m.k+')');
    m.chart.dataset.panX=String(Math.round(m.x));m.chart.dataset.panY=String(Math.round(m.y));
    // Change only the paint window; the mask holes are anchored to their world labels.
    m.labelMask.setAttribute('x',(-originX-4)/m.k);m.labelMask.setAttribute('y',(-originY-4)/m.k);
  }
  function pan(m,dx,dy){
    if(!dx&&!dy)return;
    m.x+=dx;m.y+=dy;translateMap(m);
    if(!m.panning)syncViewIndicator(m);
  }
  function transform(m){
    translateMap(m);m.chart.dataset.zoom=m.k.toFixed(3);
    m.labelMask.setAttribute('width',(m.w+8)/m.k);m.labelMask.setAttribute('height',(m.h+8)/m.k);
    const focused=m.chart.dataset.cameraScope!=='all';
    const chapterFocus=focused&&index.get(m.galaxy).length>=3&&m.k>m.minimum*1.3;
    m.chart.dataset.labels=chapterFocus?'detail':m.k<(focused?.24:.40)?'overview':m.k<(focused?.51:.66)?'chapters':'detail';
    // Set the size in screen pixels first, then cancel the SVG's world scale.
    const zoomSteps=Math.max(0,Math.log2(m.k/m.minimum));
    const size=(overview,floor)=>(floor+(overview-floor)/(1+.55*zoomSteps))/m.k+'px';
    const compact=m.w<580;
    m.world.style.setProperty('--atlas-core',size(compact?14:16,compact?11:12));
    m.world.style.setProperty('--atlas-major',size(compact?11:13,compact?9.5:10.5));
    m.world.style.setProperty('--atlas-chapter',size(compact?11.5:12,9.5));
    m.world.style.setProperty('--atlas-detail',size(compact?10.8:11.5,9.2));
    m.world.style.setProperty('--atlas-label-outline',1.8/m.k+'px');
    if(m.glyphZoom!==m.k){m.glyphZoom=m.k;syncGlyphs(m);}
    focusBranch(m);if(!m.panning)syncViewIndicator(m);scheduleLabels(m);
  }
  function fit(m){
    m.k=m.minimum=minZoom(m);
    m.x=0;m.y=0;m.chart.dataset.cameraScope=m.galaxy===catalog.id?'all':m.galaxy;
    transform(m);
  }
  function atlasUrl(galaxy,example=null){
    const p=new URLSearchParams();
    if(galaxy!==catalog.id)p.set('galaxy',galaxy);
    if(example)p.set('example',example);
    return atlasPath+(p.size?'?'+p.toString():'');
  }
  function pickGalaxy(m,id){
    const dest=index.get(id)?.at(-1);
    if(!alive(m)||id===m.galaxy||!dest||dest.prompt)return;
    if(m.teacherView){switchGalaxy(m,id);returnToMap(m);}
    else{history.pushState({ictAtlasGalaxy:id},'',atlasUrl(id));restoreLocation(new URLSearchParams(location.search));}
    m.world.querySelector('[data-atlas-open="'+id+'"]')?.focus({preventScroll:true});
  }
  function galaxyTrail(m){
    const path=index.get(m.galaxy);
    m.crumbs.replaceChildren();
    for(const n of path.slice(0,-1)){
      const link=button(m.crumbs,n.title,()=>pickGalaxy(m,n.id),null,'atlas-crumb');
      link.dataset.atlasBreadcrumb=n.id;
    }
    const label=el('span','atlas-current-galaxy',path.at(-1).title);label.setAttribute('aria-current','location');
    m.crumbs.append(label);m.crumbs.hidden=m.galaxy===catalog.id;
    const volume=path[1],current=path.at(-1);
    m.note.replaceChildren();m.note.hidden=!volume;
    if(volume){
      m.note.append(el('p','atlas-note-line',volume.title+' · '+(volume.edition||'通用目录')));
      if(current.description)m.note.append(el('p','atlas-node-explanation',current.description));
      if(!current.children.length&&!current.prompt)m.note.append(el('p','atlas-copy','此知识点已列入图鉴，尚未编配例题。'));
      if(volume.url){
        const link=el('a','atlas-source-link','核对教材目录来源');link.href=volume.url;link.target='_blank';link.rel='noopener noreferrer';m.note.append(link);
      }
    }
  }
  function markFocus(m){
    for(const old of m.world.querySelectorAll('[data-atlas-focus]')){
      old.removeAttribute('data-atlas-focus');old.removeAttribute('aria-current');
    }
    if(m.galaxy===catalog.id)return;
    const star=m.world.querySelector('[data-atlas-open="'+m.galaxy+'"]');
    if(star){star.dataset.atlasFocus='';star.setAttribute('aria-current','location');}
  }
  function aimAt(m,id){
    m.minimum=minZoom(m);
    if(id===catalog.id){fit(m);return;}
    const locus=space.nodes.get(id),anchor=projected(m,locus);
    const nearby=[...space.nodes.values()].filter(p=>p.depth<=locus.depth+2&&p.depth>locus.depth
      &&index.get(p.n.id)[locus.depth]?.id===id).map(p=>projected(m,p));
    const horizontal=Math.max(52,...nearby.map(p=>Math.abs(p.x-anchor.x)));
    const vertical=Math.max(47,...nearby.map(p=>Math.abs(p.y-anchor.y)));
    m.k=Math.max(m.minimum,Math.min(1.6,m.w/(2*horizontal+180),m.h/(2*vertical+155)));
    m.x=-anchor.x*m.k;m.y=-anchor.y*m.k;transform(m);
  }
  function switchGalaxy(m,id){
    if(m.galaxy===id)return;
    if(m.w)m.cameras.set(m.galaxy,{k:m.k,x:m.x,y:m.y,portrait:m.portrait,stretch:m.stretch});
    m.galaxy=id;m.chart.dataset.cameraScope=id===catalog.id?'all':id;
    const saved=m.cameras.get(id);
    if(saved&&saved.portrait===m.portrait){
      m.minimum=minZoom(m);m.k=Math.max(m.minimum,saved.k);m.x=saved.x*m.stretch/saved.stretch;m.y=saved.y;transform(m);
    }else aimAt(m,id);
    galaxyTrail(m);m.mapStatus.textContent=id===catalog.id?'':'已定位 · '+index.get(id).at(-1).title;
    markFocus(m);
  }
  function wholeMap(m){
    if(m.galaxy!==catalog.id){
      pickGalaxy(m,catalog.id);
      m.cameras.delete(catalog.id);
    }
    fit(m);
  }
  function zoom(m,factor,x=0,y=0){
    const before=m.k,next=Math.max(m.minimum,Math.min(2.8,before*factor)),ratio=next/before;
    if(Math.abs(next-before)<1e-9){translateMap(m);return;}
    m.x=x-(x-m.x)*ratio;m.y=y-(y-m.y)*ratio;m.k=next;transform(m);
  }
  function showExample(m,id){
    const path=index.get(id),n=path?.at(-1);if(!n?.prompt||!alive(m))return false;
    m.currentExample=id;m.note.hidden=m.crumbs.hidden=m.controls.hidden=m.stage.hidden=m.help.hidden=m.legend.hidden=true;
    m.example.hidden=false;m.example.replaceChildren();
    const crumbs=el('p','atlas-example-path',path.slice(0,-1).map(item=>item.title).join(' › '));
    button(m.example,'返回星图',()=>closeExample(m),'atlas-example-back');
    const heading=el('h3','atlas-example-title',n.title);heading.tabIndex=-1;
    const panel=el('section','atlas-example-content');panel.id='student-atlas-example-content';
    panel.append(el('p','atlas-level','自编例题'),el('p','atlas-example-prompt',n.prompt));
    const solution=el('details','atlas-solution');solution.id='student-atlas-example';
    solution.append(el('summary','','查看解法与答案'),el('p','',n.work),el('p','atlas-answer','答案：'+n.answer));
    panel.append(solution);m.example.append(crumbs,heading,panel);
    heading.focus({preventScroll:true});syncSky(m);return true;
  }
  function returnToMap(m){
    const old=m.currentExample;
    m.currentExample=null;m.example.hidden=true;m.example.replaceChildren();
    m.controls.hidden=m.stage.hidden=m.help.hidden=m.legend.hidden=false;m.note.hidden=m.crumbs.hidden=m.galaxy===catalog.id;syncSky(m);
    scheduleLabels(m);
    if(old)m.world.querySelector('[data-atlas-open="'+old+'"]')?.focus({preventScroll:true});
  }
  function closeExample(m){
    if(m.teacherView)returnToMap(m);
    else if(history.state?.ictAtlasExample===m.currentExample)history.back();
    else{history.replaceState(null,'',atlasUrl(m.galaxy));returnToMap(m);}
  }
  function restoreLocation(params){
    const m=active;
    if(!m||m.teacherView||!alive(m)||location.pathname!==atlasPath)return false;
    const requested=params.get('galaxy')||catalog.id;
    const target=index.get(requested)?.at(-1),valid=!!target&&!target.prompt;
    switchGalaxy(m,valid?requested:catalog.id);
    const id=params.get('example');
    if(id&&showExample(m,id))return true;
    if(!valid||id)history.replaceState(null,'',atlasUrl(m.galaxy));
    returnToMap(m);return true;
  }
  function activate(m,point){
    const {n}=point;
    if(n.prompt){
      if(!m.teacherView)history.pushState({ictAtlasExample:n.id},'',atlasUrl(m.galaxy,n.id));
      showExample(m,n.id);return;
    }
    if(n.id===catalog.id)wholeMap(m);
    else pickGalaxy(m,n.id);
  }
  function draw(m){
    const links=svg('g',{class:'atlas-links','aria-hidden':'true',mask:'url(#atlas-label-clearance)'}),items=svg('g',{class:'atlas-nodes'}),labelNodes=[],edges=[];
    function visit(point){
      const {n,depth,parent,volume}=point,{x,y}=projected(m,point);
      if(parent){
        const {x:px,y:py}=projected(m,parent),dx=x-px,dy=y-py,distance=Math.hypot(dx,dy)||1;
        const line=svg('path',{'data-cluster':volume});
        edges.push({line,child:point,parent,x:px,y:py,dx,dy,distance});
        links.append(line);
      }
      const role=n.prompt?'进入例题':depth!==0?'在全景图中定位':'适应全图';
      const star=svg('g',{class:'atlas-star','data-atlas-open':n.id,'data-depth':depth,transform:'translate('+x+' '+y+')',
        role:'button',tabindex:'0','data-light':'dim','aria-label':n.title+'，'+(n.children.length?n.children.length+' 个下级节点，':'')+role});
      if(index.get(n.id).length===2){
        star.dataset.atlasVolume=String(volume+1);star.dataset.chapterCount=String(n.children.length);
      }
      if(n.skill)star.dataset.atlasMark=n.id;
      if(n.prompt)star.dataset.atlasExample=n.id;
      if(n.chapter)star.dataset.chapterNumber=String(n.chapter);
      if(n.section)star.dataset.sectionNumber=n.section;
      const tooltip=svg('title');tooltip.textContent=star.getAttribute('aria-label');star.append(tooltip);
      const radius=starRadii[depth];
      const glyph=svg('g',{class:'atlas-glyph','aria-hidden':'true'});
      star.append(svg('circle',{r:radius+11,class:'atlas-hit'}),glyph);
      glyph.append(svg('circle',{r:radius+5,class:'atlas-halo'}));
      const light=n.prompt?svg('path',{d:'M 0 -8 L 6 0 L 0 8 L -6 0 Z',class:'atlas-star-light'}):
        svg('circle',{r:radius,class:'atlas-star-light'});
      glyph.append(light);
      const hitLabel=svg('text',{x:0,y:depth===0?-36:radius+15,'text-anchor':'middle',
        class:'atlas-star-name'+(depth<2?' atlas-major':'')});
      if(depth===0)hitLabel.dataset.atlasRoot='';
      const chars=Array.from(n.title);
      const title=m.portrait&&depth===1&&index.get(n.id).length===2?n.title[0]+n.title[3]:depth>1&&chars.length>9?chars.slice(0,8).join('')+'…':n.title;
      hitLabel.textContent=(depth>0&&n.chapter?n.chapter+' ':depth>0&&n.section?n.section+' ':'')+title+
        (depth>0&&n.children.length&&depth<3?' ·'+n.children.length:'');
      star.append(hitLabel);labelNodes.push({id:n.id,x,y,depth,text:hitLabel});
      star.addEventListener('click',()=>activate(m,point));
      star.addEventListener('keydown',e=>{
        if(e.key==='Enter'||e.key===' '){e.preventDefault();e.stopPropagation();activate(m,point);}
      });
      star.addEventListener('focus',e=>{
        if(!e.target.matches(':focus-visible'))return;
        m.keyboardStar=n.id;scheduleLabels(m);
        const px=x*m.k+m.x,py=y*m.k+m.y;
        if(Math.abs(px)>m.w*.43||Math.abs(py)>m.h*.43){m.x=-x*m.k;m.y=-y*m.k;transform(m);}
      });
      star.addEventListener('blur',()=>{if(m.keyboardStar===n.id){m.keyboardStar=null;scheduleLabels(m);}});
      items.append(star);
      for(const child of n.children)visit(space.nodes.get(child.id));
    }
    visit(space.nodes.get(catalog.id));m.world.replaceChildren(links,items);
    Object.assign(m,{labelNodes,edges});syncEdgeGeometry(m);paintBranches(m);markFocus(m);updateMarks(m);scheduleLabels(m);
  }
  function createMap(m){
    const controls=el('div','atlas-controls');controls.setAttribute('aria-label','星图视角');
    const crumbs=el('nav','atlas-galaxy-trail');crumbs.setAttribute('aria-label','定位路径');crumbs.hidden=true;
    const note=el('div','atlas-galaxy-note');note.id='atlas-galaxy-note';note.hidden=true;
    const stage=el('div','atlas-stage'),sky=el('div','atlas-sky');sky.setAttribute('aria-hidden','true');sky.inert=true;
    const chart=svg('svg',{class:'atlas-chart',tabindex:'0',role:'group','aria-label':'初中数学星图','aria-describedby':'atlas-map-help'});
    const world=svg('g',{class:'atlas-world'}),defs=svg('defs'),arrow=svg('marker',{
      id:'atlas-branch-tip',viewBox:'0 0 6 8',refX:5,refY:4,markerWidth:4,markerHeight:4,orient:'auto-start-reverse'});
    arrow.append(svg('path',{d:'M0 0 L6 4 L0 8 Z',fill:'#b9cee8',opacity:'.63'}));
    const labelMask=svg('mask',{id:'atlas-label-clearance',maskUnits:'userSpaceOnUse',maskContentUnits:'userSpaceOnUse'});
    defs.append(arrow,labelMask);chart.append(defs,world);stage.append(sky,chart);
    const legend=el('div','atlas-legend'),mapStatus=el('span','atlas-map-status');
    mapStatus.setAttribute('role','status');
    legend.append(el('span','atlas-key-star','未点亮'),el('span','atlas-key-evidence','有学习证据'),el('span','atlas-key-review','需巩固'),
      el('span','atlas-key-example','例题'),mapStatus);
    const help=el('p','atlas-map-help','拖动平移整张图，滚轮或双指缩放。点星点定位并突出分支，点菱形看例题。');help.id='atlas-map-help';
    const example=el('article','atlas-example-page');example.hidden=true;
    Object.assign(m,{controls,crumbs,note,stage,chart,world,help,example,legend,mapStatus,labelMask});
    const volume=el('label','atlas-focus-picker'),volumePick=el('select');volumePick.id='atlas-volume-focus';
    volume.append(el('span','','视角'),volumePick);
    const localOption=new Option('局部视图','@local');localOption.hidden=true;localOption.disabled=true;
    volumePick.append(new Option('初中全景',''),...catalog.children.map(n=>new Option(n.title,n.id)),localOption);
    volumePick.addEventListener('change',()=>volumePick.value?pickGalaxy(m,volumePick.value):wholeMap(m));
    controls.append(volume);Object.assign(m,{volumePick,localOption});
    const zoomOut=button(controls,'−',()=>zoom(m,1/1.3),'atlas-zoom-out');zoomOut.setAttribute('aria-label','缩小星图');
    const zoomIn=button(controls,'＋',()=>zoom(m,1.3),'atlas-zoom-in');zoomIn.setAttribute('aria-label','放大星图');
    button(controls,'适应全图',()=>wholeMap(m),'atlas-fit');
    button(controls,'回到中心',()=>{m.x=0;m.y=0;transform(m);},'atlas-center');
    m.nextLight=button(controls,'定位证据星',()=>nextLight(m),'atlas-next-light');m.nextLight.hidden=true;
    const motion=button(controls,'暂停星空',()=>{m.motion=!m.motion;motion.textContent=m.motion?'暂停星空':'播放星空';
      motion.setAttribute('aria-pressed',String(!m.motion));syncSky(m);},'atlas-motion');
    motion.setAttribute('aria-pressed','false');
    const preference=matchMedia('(prefers-reduced-motion: reduce)');
    const syncPreference=()=>{const reduced=preference.matches||document.documentElement.dataset.xzMotion==='reduce';motion.disabled=reduced;motion.setAttribute('aria-pressed',String(reduced||!m.motion));syncSky(m);motion.textContent=reduced?'静态星空':m.motion?'暂停星空':'播放星空';};
    syncPreference();preference.addEventListener('change',syncPreference);
    window.addEventListener('xz:motion-change',syncPreference);
    m.stopMotion=()=>{preference.removeEventListener('change',syncPreference);window.removeEventListener('xz:motion-change',syncPreference);};
    m.view.append(crumbs,note,controls,stage,legend,help,example);
    m.sky=window.ICTAtlasSky?.mount(sky);
    const resize=()=>{
      const w=stage.clientWidth,h=stage.clientHeight;if(w<2||h<2)return;
      const nextPortrait=w<580,rotated=m.portrait!==nextPortrait;
      const stretch=nextPortrait?1:clamp(1,Math.round(w/h*12)/20,1.52);
      const old=m.minimum,wasFit=rotated||!m.w||(m.k===old&&m.x===0&&m.y===0);
      const reproject=rotated||m.stretch!==stretch;
      if(!wasFit&&reproject)m.x*=stretch/m.stretch;
      m.w=w;m.h=h;m.portrait=nextPortrait;m.stretch=stretch;chart.setAttribute('viewBox','0 0 '+w+' '+h);
      if(wasFit)aimAt(m,m.galaxy);else{m.minimum=minZoom(m);m.k=Math.max(m.k,m.minimum);transform(m);}
      if(reproject)draw(m);
      syncSky(m);
    };
    resize();m.resize=new ResizeObserver(resize);m.resize.observe(stage);
    const pointers=new Map();let pinch=null;
    function span(){
      const [a,b]=pointers.values(),r=chart.getBoundingClientRect();
      return {distance:Math.hypot(a.x-b.x,a.y-b.y),x:(a.x+b.x)/2-r.left-m.w/2,y:(a.y+b.y)/2-r.top-m.h/2};
    }
    function applyPinch(){
      m.pinchFrame=0;if(!pinch||pointers.size!==2)return;
      const next=span(),dx=next.x-pinch.x,dy=next.y-pinch.y;
      if(pinch.distance<=4||next.distance<=4||Math.abs(next.distance-pinch.distance)<.1)pan(m,dx,dy);
      else{m.x+=dx;m.y+=dy;zoom(m,next.distance/pinch.distance,next.x,next.y);}
      pinch=next;
    }
    chart.addEventListener('pointerdown',e=>{
      if(e.button!==0||e.target.closest('[data-atlas-open]'))return;
      if(pointers.size>=2)return;
      pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});chart.setPointerCapture(e.pointerId);
      if(pointers.size===2)pinch=span();
      m.panning=true;stage.classList.add('atlas-dragging');e.preventDefault();
    });
    chart.addEventListener('pointermove',e=>{
      const prev=pointers.get(e.pointerId);if(!prev)return;
      pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
      if(pinch&&pointers.size===2){
        // The two pointer events for one touch movement must be read together.
        if(!m.pinchFrame)m.pinchFrame=requestAnimationFrame(applyPinch);
      }else pan(m,e.clientX-prev.x,e.clientY-prev.y);
    });
    const stop=e=>{
      if(!pointers.has(e.pointerId))return;
      if(m.pinchFrame){cancelAnimationFrame(m.pinchFrame);applyPinch();}
      pointers.delete(e.pointerId);pinch=null;
      if(!pointers.size){
        m.panning=false;stage.classList.remove('atlas-dragging');syncViewIndicator(m);
      }
      if(chart.hasPointerCapture(e.pointerId))chart.releasePointerCapture(e.pointerId);
    };
    for(const event of ['pointerup','pointercancel','lostpointercapture'])chart.addEventListener(event,stop);
    chart.addEventListener('wheel',e=>{
      e.preventDefault();const r=chart.getBoundingClientRect();
      zoom(m,e.deltaY<0?1.15:1/1.15,e.clientX-r.left-m.w/2,e.clientY-r.top-m.h/2);
    },{passive:false});
    chart.addEventListener('keydown',e=>{
      if(e.target!==chart)return;
      const dx={ArrowLeft:40,ArrowRight:-40}[e.key],dy={ArrowUp:40,ArrowDown:-40}[e.key];
      if(dx||dy){e.preventDefault();pan(m,dx||0,dy||0);}
      if(e.key==='+'||e.key==='=')zoom(m,1.3);
      if(e.key==='-')zoom(m,1/1.3);
    });
    if(!m.teacherView)restoreLocation(new URLSearchParams(location.search));
  }
  function report(m,status,message){
    m.root.dataset.overlay=status;if(m.status.textContent!==message)m.status.textContent=message;updateMarks(m);
  }
  async function overlay(m,{quiet=false}={}){
    const request=++m.request;
    const current=()=>alive(m)&&request===m.request;
    if(!quiet){m.lights.clear();report(m,'loading','正在核对学习证据。');}
    try{
      let value=m.teacherView?.classId;
      const learnerId=m.teacherView?.studentId??m.actorId;
      if(!m.teacherView){
        const classes=await m.ctx.listClasses();if(!current())return;
        const available=classes.filter(c=>c.scope_id===scope);
        const stillAvailable=available.some(c=>c.id===m.selected);
        if(m.selected&&!stillAvailable)m.explicitNone=true;
        value=stillAvailable?m.selected:available.length===1&&!m.explicitNone?available[0].id:'';
        const options=[['','不叠加班级证据'],...available.map(c=>[c.id,c.name])];
        if(JSON.stringify(options)!==m.options){
          m.select.replaceChildren(...options.map(([id,name])=>new Option(name,id)));m.options=JSON.stringify(options);
        }
        m.select.value=m.selected=value;
        m.selectLabel.hidden=available.length===0;
        if(!value){
          m.lights.clear();
          if(!classes.length)report(m,'no-class','未加入班级，仍可浏览全部图鉴。');
          else if(!available.length)report(m,'not-mapped','当前班级尚未关联图鉴中的知识点。');
          else report(m,'choose','选择一个班级即可叠加本人的学习证据。');
          return;
        }
      }
      if(!quiet||value!==m.appliedClass){m.lights.clear();report(m,'loading','正在核对该班的学习证据。');}
      const data=await m.ctx.api('/knowledge/classes/'+encodeURIComponent(value)+'/students/'+encodeURIComponent(learnerId));
      if(!current()||value!==(m.teacherView?.classId??m.selected))return;
      if(data.class_id!==value||data.learner_id!==learnerId||data.scope_id!==scope||!Array.isArray(data.nodes))throw Error('Invalid atlas evidence context');
      const lights=new Map();
      for(const n of data.nodes){
        if(n.kind==='skill'&&knownSkills.has(n.skill_id)&&n.id==='skill:'+scope+':'+n.skill_id&&Object.hasOwn(states,n.state))lights.set(n.skill_id,n.state);
      }
      m.lights=lights;m.appliedClass=value;
      report(m,'ready',m.lights.size?'已点亮 '+m.lights.size+' 个有依据的知识点，不代表整章掌握。':'当前班级没有可用于点亮的学习证据。');
    }catch(e){
      if(current()){m.lights.clear();report(m,'unavailable','暂时无法核对个人证据，未继续显示旧点亮。');}
    }
  }
  function mount(host,ctx){
    unmount();const who=ctx.actor(),teacherView=who?.role==='teacher'?ctx.teacherView:null;
    if(who?.role!=='student'&&!(teacherView?.classId&&teacherView?.studentId))return;
    const root=el('section','student-atlas');root.id='student-atlas';root.setAttribute('aria-label','初中数学知识图鉴');
    const header=el('header','atlas-head'),intro=el('div');
    const chapters=catalog.children.flatMap(v=>v.children),sections=chapters.flatMap(ch=>ch.children);
    const total=[...index.values()].filter(path=>path.at(-1).prompt).length;
    root.dataset.curriculum=course?'pep-63':'general';
    root.dataset.chapters=String(chapters.length);root.dataset.sections=String(sections.length);root.dataset.examples=String(total);root.dataset.nodes=String(space.nodes.size);
    intro.append(el('p','atlas-level',course?'初中数学星图 · 人教版六三制':'初中数学星图'),
      el('p','atlas-copy','六册 · '+chapters.length+' 章 · '+sections.length+' 节 · '+total+' 道自编例题。'+
        (course?' 九下目录待出版社复核。':' 现为通用目录。')));
    const lightSummary=el('p','atlas-light-summary');lightSummary.id='atlas-light-summary';lightSummary.setAttribute('role','status');
    intro.append(lightSummary);
    header.append(intro);button(header,teacherView?'查看该学生学习证据':'查看班级学习证据',()=>void ctx.busy(null,ctx.openEvidence),'student-atlas-evidence');
    const view=el('div','atlas-view'),footer=el('section','atlas-evidence'),status=el('p','atlas-overlay-status');
    status.id='atlas-overlay-status';status.setAttribute('role','status');
    const label=el('label','atlas-class'),select=el('select');select.id='atlas-evidence-class';label.hidden=true;
    label.append(el('span','','点亮依据'),select);footer.append(label);
    const m={host,ctx,teacherView,actorId:who.id,epoch:who.epoch,root,view,status,lightSummary,select,selectLabel:label,lights:new Map(),options:'',k:1,x:0,y:0,motion:true,currentExample:null,galaxy:catalog.id,cameras:new Map(),
      selected:'',explicitNone:false,appliedClass:'',request:0,timer:null};
    button(footer,'刷新点亮',e=>void ctx.busy(e.currentTarget,()=>overlay(m)),'atlas-overlay-refresh');
    footer.append(status);root.append(header,view,footer);host.append(root);active=m;
    select.addEventListener('change',()=>{m.selected=select.value;m.explicitNone=!m.selected;void overlay(m);});
    createMap(m);void overlay(m);
    m.timer=setInterval(()=>{if(!document.hidden&&alive(m))void overlay(m,{quiet:true});},30000);
  }
  return {mount,unmount,restoreLocation};
})();
