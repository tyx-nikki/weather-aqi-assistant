const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=name=>fs.readFileSync(path.join(__dirname,'..',name),'utf8');
test('离线样本绘图、问答请求和来源展示',async()=>{
  const template=read('templates/lab.html');
  function node(){
    return {children:[],value:'',selectedOptions:[{text:'气温'}],setAttribute(k,v){this[k]=v;},
      replaceChildren(){this.children=[];},append(item){this.children.push(item);}};
  }
  const nodes={};
  function el(id){
    assert.ok(template.includes('id="'+id+'"'),id);
    return nodes[id]??=node();
  }
  const sample=JSON.parse(read('docs/examples/shanghai-demo.json')).weather.hourly;
  const series=sample.time.map((target,i)=>({target,temp:sample.temperature_2m[i],complete:1,fetched:'2026-12-05T14:00:00Z'}));
  el('field').value='temp';
  el('chart').clientWidth=320;
  const fetch=async(url,params)=>{
    let data={series,logs:[],history:[{id:1,fetched:series[0].fetched,good:120,total:120}],batch:1,quality:[{field:"temp",valid:120,invalid:0,missing:0}],experiment:{summary:{comparison:{unchanged:0,shifted:0,blocked:1}},cases:[{date:"2026-12-06",period:12,weather:"2026-12-06T12:00",fusion:null}]},revisions:[],stats:{jobs:1},news:[]};
    if(url==='/api/ask'){
      assert.equal(JSON.parse(params.body).query_id,3);
      data={answer:'分层穿衣',sources:[{source:'来源',text:'依据',url:''}]};
    }
    return {ok:true,json:async()=>data};
  };
  const context={fetch,URLSearchParams,location:{search:'?demo=1&query=3'},
    document:{createElementNS:node,createElement:node,getElementById:el}};
  vm.runInNewContext(read('static/lab.js'),context);
  await el('reload').onclick();
  assert.equal(el('hours').children[0].children[1].children.length,120);
  assert.equal(el('days').children[0].children[1].children.length,5);
  assert.ok(el('comparison').textContent.includes('新增无合格窗口 1 组'));
  assert.equal(el('batch').children.length,1);
  assert.equal(el('quality').children[0].children[1].children.length,1);
  assert.ok(el('chart').children[0].children.length>120);
  assert.equal(el('chart').children[0].viewBox,'0 0 320 240');
  el('question').value='早晚温差';
  await el('qa').onsubmit({preventDefault(){}});
  assert.equal(el('reply').textContent,'分层穿衣');
  assert.equal(el('refs').children.length,1);
});
test('独立问答页不依赖采集图表和监控接口',async()=>{
  const nodes={};
  function el(id){
    if(id==='dataset')return null;
    return nodes[id]??={value:'',replaceChildren(){}};
  }
  const requests=[];
  async function fetch(url,params){
    requests.push([url,JSON.parse(params.body)]);
    return {ok:true,json:async()=>({answer:'来自快照',sources:[],mode:'本地检索'})};
  }
  const context={fetch,URLSearchParams,location:{search:'?query=4'},document:{getElementById:el}};
  vm.runInNewContext(read('static/lab.js'),context);
  assert.equal(requests.length,0);
  el('question').value='为什么不推荐跑步';
  await el('qa').onsubmit({preventDefault(){}});
  assert.equal(requests[0][0],'/api/ask');
  assert.equal(requests[0][1].query_id,4);
  assert.equal(el('reply').textContent,'来自快照');
});
