const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=name=>fs.readFileSync(path.join(__dirname,'..',name),'utf8');
test('离线样本绘图、问答请求和来源展示',async()=>{
  const template=read('templates/lab.html');
  function node(){
    return {children:[],value:'',selectedOptions:[{text:'气温'}],setAttribute(){},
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
  const fetch=async(url,params)=>{
    let data={series,logs:[],history:[],revisions:[],stats:{jobs:1},news:[]};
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
  assert.ok(el('chart').children[0].children.length>120);
  el('question').value='早晚温差';
  await el('qa').onsubmit({preventDefault(){}});
  assert.equal(el('reply').textContent,'分层穿衣');
  assert.equal(el('refs').children.length,1);
});