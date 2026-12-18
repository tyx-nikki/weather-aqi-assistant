'use strict';
const el = id => document.getElementById(id);
function add(parent,tag,text=''){
  const node=document.createElement(tag);
  node.textContent=text;
  parent.append(node);
  return node;
}
const stamp=s=>new Date(s).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});
function table(id,head,rows){
  const box=el(id);
  box.replaceChildren();
  if(!rows.length){add(box,'p','暂无记录');return;}
  const t=add(box,'table'), tr=add(add(t,'thead'),'tr'), body=add(t,'tbody');
  head.forEach(h=>add(tr,'th',h));
  for(const row of rows){
    const line=add(body,'tr');
    row.forEach(v=>add(line,'td',v??'—'));
  }
}
function source(parent,title,url,text){
  const card=add(parent,'article');
  if(/^https:\/\//.test(url)){
    const a=add(card,'a',title);
    a.href=url;a.target='_blank';a.rel='noopener noreferrer';
  }else add(card,'strong',title);
  if(text)add(card,'div',text);
}
let rows=[], version=0;
function plot(){
  const field=el('field').value, box=el('chart');
  box.replaceChildren();
  if(!rows.length)return;
  const values=rows.map(r=>r[field]).filter(Number.isFinite);
  if(!values.length){box.textContent='本批次缺少此项指标';return;}
  const lo=Math.min(...values), hi=Math.max(...values);
  const ns='http://www.w3.org/2000/svg';
  function svg(parent,name,attrs,text=''){
    const node=document.createElementNS(ns,name);
    for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
    node.textContent=text;parent.append(node);return node;
  }
  const root=svg(box,'svg',{viewBox:'0 0 930 240',role:'img','aria-label':el('field').selectedOptions[0].text+'预报趋势'});
  for(let i=0;i<=4;i++){
    const y=22+i*44;
    svg(root,'line',{x1:65,x2:890,y1:y,y2:y,stroke:'#dce9e9'});
    svg(root,'text',{x:0,y:y+5,fill:'#516879'},(hi-(hi-lo)*i/4).toFixed(1));
    if(hi===lo)break;
  }
  let path='', prev=null;
  const base=Date.parse(rows[0].target+'Z'), span=Date.parse(rows.at(-1).target+'Z')-base||1;
  rows.forEach(r=>{
    const time=Date.parse(r.target+'Z'),x=65+825*(time-base)/span;
    if(r.target.endsWith('T00:00'))svg(root,'text',{x,y:228,fill:'#516879'},r.target.slice(5,10));
    if(r[field]==null){prev=null;return;}
    const y=22+176*(hi-r[field])/(hi-lo||1);
    path+=(time-prev===3600000?'L':'M')+x+' '+y+' ';
    prev=time;
    svg(svg(root,'circle',{cx:x,cy:y,r:2,fill:'#117b80'}),'title',{},r.target+' · '+r[field]);
  });
  svg(root,'path',{d:path,fill:'none',stroke:'#117b80','stroke-width':2,'pointer-events':'none'});
}
async function load(){
  const id=++version, demo=el('dataset').value==='1';
  el('city').disabled=demo;
  const city=demo?'上海':el('city').value;
  el('note').textContent='正在读取…';
  try{
    const res=await fetch('/api/monitor?city='+encodeURIComponent(city)+'&demo='+Number(demo));
    const data=await res.json();
    if(id!==version)return;
    if(!res.ok)throw Error(data.error);
    rows=data.series;
    el('headline').textContent=city+' · '+(demo?'离线历史预报':'最近有数据的预报批次');
    el('note').textContent=rows.length?'采集于 '+stamp(rows[0].fetched)+' · 完整率按气温、降水、风速、PM2.5、EAQI 五项计算':
      '尚无有效数据。运行 python pipeline.py 采集，或切换到上海离线样本。';
    el('metrics').replaceChildren();
    const good=rows.filter(r=>r.complete).length;
    for(const [k,v] of [['累计批次',data.stats.jobs],['失败批次',data.stats.errors||0],['本批完整小时',good+'/'+rows.length],['本批完整率',rows.length?(100*good/rows.length).toFixed(1)+'%':'—']]){
      const card=add(el('metrics'),'div',k);card.className='metric';add(card,'b',v);
    }
    plot();
    const days=[...new Set(rows.map(r=>r.target.slice(0,10)))];
    table('days',['日期','气温范围 °C','最高降水概率 %','平均 PM2.5 µg/m³','完整小时'],days.map(day=>{
      const group=rows.filter(r=>r.target.startsWith(day));
      const vals=k=>group.map(r=>r[k]).filter(Number.isFinite);
      const t=vals('temp'),p=vals('pm'),rain=vals('rain');
      return [day,t.length?Math.min(...t)+' ～ '+Math.max(...t):null,rain.length?Math.max(...rain):null,
        p.length?(p.reduce((a,b)=>a+b,0)/p.length).toFixed(1):null,group.filter(r=>r.complete).length];
    }));
    table('hours',['时间','气温 °C','体感 °C','降水 %','风速 km/h','PM2.5 µg/m³','EAQI'],rows.map(r=>[r.target.replace('T',' '),r.temp,r.feels,r.rain,r.wind,r.pm,r.aqi]));
    table('changes',['预报时刻','前次 °C','本次 °C','气温变化 °C','PM2.5 变化 µg/m³'],data.revisions.map(r=>[r.target,r.previous,r.latest,r.delta,r.pm_change]));
    table('history',['采集时间','完整小时','体感缺测','用时 ms'],data.history.map(r=>[stamp(r.fetched),r.good+'/'+r.total,r.missing_feels,r.ms]));
    table('logs',['任务','北京时间','状态','说明','耗时 ms'],data.logs.map(r=>[r.city,stamp(r.fetched),r.status,r.note,r.ms]));
    el('news').replaceChildren();
    if(!data.news.length)add(el('news'),'p','尚无归档报道。');
    for(const n of data.news)source(el('news'),n.published+' · '+n.title,n.url,n.events.map(e=>e.kind+e.level+'（'+(e.method||'规则')+' · '+e.action+'） · '+e.quote).join(' / ')||'未提取到带颜色等级的信号');
  }catch(err){
    if(id!==version)return;
    rows=[];for(const k of ['chart','metrics','days','hours','changes','history','news','logs'])el(k).replaceChildren();
    el('note').textContent='读取失败，请核对数据库和服务状态。';
  }
}
if(new URLSearchParams(location.search).get('demo')==='1')el('dataset').value='1';
const key=Number(new URLSearchParams(location.search).get('query'))||null;
function scope(){
  el('scope').textContent=el('method').value==='agent'?'按问题重新采集，不使用历史快照。':
    key?'结合首页查询 #'+key+'，与上方统计独立。':'使用知识卡片和本机归档。要结合预报，请从首页查询结果进入。';
}
el('method').onchange=scope;
el('qa').onsubmit=async event=>{
  event.preventDefault();
  el('send').disabled=true;
  el('mode').textContent='正在查找依据…';
  for(const k of ['refs','reply','context'])el(k).replaceChildren();
  try{
    const res=await fetch('/api/ask',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({question:el('question').value,query_id:key,agent:el('method').value==='agent'})});
    const data=await res.json();
    if(!res.ok)throw Error(data.error);
    el('mode').textContent=data.mode;
    el('context').textContent=data.context||'';
    el('reply').textContent=data.answer;
    data.sources.forEach((s,i)=>source(el('refs'),(i+1)+' · '+s.source,s.url,s.text));
  }catch(e){el('mode').textContent=e.message;}
  finally{el('send').disabled=false;}
};
el('reload').onclick=el('city').onchange=el('dataset').onchange=load;
el('field').onchange=plot;
scope();load();
