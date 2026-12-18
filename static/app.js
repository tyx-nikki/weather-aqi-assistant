const $ = id => document.getElementById(id);
let viewVersion = 0;
let relativeDays = 0;

function updateCityDates(city, now = new Date()) {
  const today = new Intl.DateTimeFormat('en-CA', {timeZone: city.timezone,
    year: 'numeric', month: '2-digit', day: '2-digit'}).format(now);
  function dateAfter(days) {
    const date = new Date(today + 'T00:00:00Z');
    date.setUTCDate(date.getUTCDate() + days);
    return date.toISOString().slice(0, 10);
  }
  const input = $('date');
  input.min = today;
  input.max = dateAfter(4);
  if (relativeDays !== null) input.value = dateAfter(relativeDays);
  $('local-date-note').textContent = `按${city.name}当地日期，明天为 ${dateAfter(1)}。`;
}
updateCityDates({name: '上海', timezone: 'Asia/Shanghai'});
$('date').oninput = () => { relativeDays = null; };
$('mode').onchange = () => {
  const trip = $('mode').value === 'trip';
  for (const id of ['depart-label','return-label']) $(id).hidden = !trip;
  for (const id of ['period','duration']) $(id).closest('label').hidden = trip;
};
const payload = () => ({city:$('city').value.trim(),date:$('date').value,period:$('period').value,activity:$('activity').value,duration_hours:Number($('duration').value),...($('mode').value === 'trip' ? {period:'全天', duration_hours:1, departure_hour:$('departure').value === '' ? null : Number($('departure').value), return_hour:$('return').value === '' ? null : Number($('return').value)} : {}),refresh:$('refresh').checked,preference:$('preference').value.trim()});
async function post(path, body) {
  const response = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data = await response.json(); return {response,data};
}
async function parse(method) {
  $('parse-status').textContent = '正在解析…'; const buttons=[$('parse-auto'),$('parse-rule'),$('parse-model')];const disabled=buttons.map(x=>x.disabled);buttons.forEach(x=>x.disabled=true);
  const sentence = $('sentence').value;
  try { const {response,data} = await post('/api/parse',{text:sentence,method});
    if (!response.ok) throw Error(data.error);
    for (const [id,key] of [['city','city'],['date','date'],['period','period'],['activity','activity']]) $(id).value=data[key];
    const relative = sentence.match(/今天|明天|后天/);
    relativeDays = relative && !/\d{4}-\d{2}-\d{2}/.test(sentence)
      ? {今天: 0, 明天: 1, 后天: 2}[relative[0]] : null;
    $('local-date-note').textContent = '确认地点后按当地日期查询。';
    $('mode').value = data.mode || 'window';
    $('mode').onchange();
    $('pending-return').hidden = !data.return_required || data.return_hour != null;
    if (data.mode === 'trip') {
      $('departure').value = data.departure_hour ?? '';
      $('return').value = data.return_hour ?? (data.return_required ? 'pending' : '');
    } else {
      $('return').value = '';
    }
    $('parse-status').textContent = data.clarification || `${data.method==='model'?'AI':'规则'}解析完成，请核对字段后查询。`;
  } catch(e) {$('parse-status').textContent=e.message;} finally {buttons.forEach((x,i)=>x.disabled=disabled[i]);}
}
$('parse-auto').onclick=()=>parse('auto'); $('sentence').onkeydown=e=>{if(e.key==='Enter'&&!$('parse-auto').disabled)parse('auto');}; $('parse-rule').onclick=()=>parse('rule'); $('parse-model').onclick=()=>parse('model');
$('search').onclick=()=>search();
async function search(selected_city=null) {
  const query = payload();
  if(!query.city||!query.date){$('status').textContent='请填写城市和日期。';return;}
  if ($('mode').value === 'trip' && (query.departure_hour === null || $('return').value === 'pending' ||
      (query.return_hour !== null && query.return_hour <= query.departure_hour))) {
    $('status').textContent = '请选择出门整点。如需返程，请选择晚于出门的当日整点。';
    return;
  }
  const view = ++viewVersion;
  const start = performance.now();
  $('search').disabled=true;$('status').textContent='正在查询…'; $('city-choice').hidden=true; $('results').hidden=true;
  try { const {response,data}=await post('/api/forecast',{...query,selected_city});
    if (view !== viewVersion) return;
    if(response.status===409 && data.needs_selection){
      const box=$('city-choice');box.replaceChildren();
      const label=document.createElement('strong');label.textContent='请选择准确的城市：';box.append(label);
      for(const city of data.candidates){const button=document.createElement('button');
        button.textContent=[city.name,city.admin1,city.country].filter(Boolean).join(' · ');
        button.onclick=()=>{updateCityDates(city); search(city.id);};box.append(button);}box.hidden=false;
      $('status').textContent='请确认地点后查询。';return;
    }
    if(!response.ok) throw Error(data.error||'查询失败');
    render(data);
    $('status').textContent='预报已显示。';
    // Give the browser a paint before measuring the first phase and requesting the model.
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (view !== viewVersion) return;
      const visible = performance.now();
      const label = `预报可见 ${Math.round(visible - start)} ms（确认地点后）`;
      $('timings').textContent = label;
      $('timings').hidden = false;
      if (data.recommendation === null && data.recommendation_available) {
        requestRecommendation(data, view, visible, label);
      }
    }));
    loadHistory();
  } catch(e){if (view === viewVersion) $('status').textContent=e.message;} finally {$('search').disabled=false;}
}
function line(parent, label, value) {
  const item = document.createElement('p');
  const title = document.createElement('strong');
  title.textContent = label + ' ';
  item.append(title, document.createTextNode(value));
  parent.append(item);
}

function renderTrip(data) {
  $('trip-basis').hidden = false;
  const legs = data.trip_evidence?.legs || data.rows.map((row, index) => ({...row, label: index ? '返程' : '去程'}));
  $('trip-legs').replaceChildren();
  for (const leg of legs) {
    const item = document.createElement('li');
    const metrics = [
      ['气温', 'temperature_2m', '°C'], ['体感', 'apparent_temperature', '°C'],
      ['风速', 'wind_speed_10m', ' km/h'], ['降水概率', 'precipitation_probability', '%'],
      ['PM2.5', 'pm2_5', ' µg/m³'], ['European AQI', 'european_aqi', '']
    ].map(([label, key, unit]) => label + ' ' + (leg[key] == null ? '暂无' : leg[key] + unit));
    line(item, leg.label + ' ' + leg.time.replace('T', ' '), metrics.join(' · '));
    line(item, leg.advice.level, leg.advice.reasons.join('；'));
    $('trip-legs').append(item);
  }
  const drop = data.trip_evidence?.apparent_temperature_change ??
    (legs.length === 2 && legs.every(leg => leg.apparent_temperature != null)
      ? Math.round((legs[1].apparent_temperature - legs[0].apparent_temperature) * 100) / 100 : null);
  $('temperature-change').textContent = legs.length < 2 ? '' : drop == null ? '体感温差暂无'
    : drop === 0 ? '去返程体感温度相同' : `返程体感较去程${drop < 0 ? '低' : '高'} ${Math.abs(drop)}°C`;
}

function windowDetails(value) {
  const wind = value.max_wind == null ? '' : `，最高风速 ${value.max_wind} km/h`;
  return `${value.start.replace('T',' ')} 至 ${value.end.replace('T',' ')} · ${value.level}。最高降水概率 ${value.max_rain}%${wind}，最高 European AQI ${value.max_aqi}。`;
}

function renderRecommendation(data) {
  const trip = data.query.departure_hour != null;
  const content = $('ai-content');
  $('ai-title').textContent = trip ? 'AI 穿搭建议' : '按偏好推荐时段';
  $('retry-ai').hidden = true;
  content.replaceChildren();
  const ai = data.recommendation;
  $('ai-panel').hidden = (trip && data.rule_outfit && !ai && (data.snapshot || !data.recommendation_available)) || !trip && !ai && !('recommendation' in data) && !data.query.preference;
  if (ai) {
    if (ai.kind === 'outfit') {
      line(content, '出门穿什么', ai.advice.departure);
      line(content, '随身带什么', ai.advice.carry);
      if (ai.advice.return_adjustment) line(content, '返程怎么调整', ai.advice.return_adjustment);
    } else {
      line(content, ai.method === 'rule' ? '偏好规则选择' : 'AI 选择', windowDetails(ai.window));
      line(content, '选择理由', ai.reason);
    }
    line(content, '生成方式', ai.method === 'rule' ? '程序规则' : `AI · ${ai.model}`);
  } else if (data.snapshot) {
    if (data.outfit) {
      $('ai-title').textContent = '历史穿搭建议';
      line(content, '历史建议来源', '规则穿搭');
      for (const leg of data.outfit) line(content, leg.label + ' ' + leg.time.slice(11), leg.notes.join('。'));
    } else if (trip || 'recommendation' in data) {
      content.textContent = '无可回放结果。';
    } else if (data.query.preference) {
      content.textContent = data.activity_candidates?.length === 1 ? '只有一个合格窗口，已显示程序推荐。' : '没有合格窗口。';
    }
  } else if (data.recommendation === null) {
    content.textContent = data.recommendation_available
      ? (trip ? '正在结合行程天气生成建议…' : '正在根据偏好挑选时段…')
      : '未配置模型，AI 建议暂不可用。';
  } else if (data.query.preference && !trip) {
    content.textContent = data.activity_candidates?.length === 1 ? '只有一个合格窗口，已显示程序推荐。' : '没有合格窗口。';
  }
}

async function requestRecommendation(data, view, visible, timingLabel) {
  renderRecommendation(data);
  try {
    const {response, data: ai} = await post(`/api/history/${data.query_id}/recommendation`, {});
    if (view !== viewVersion) return;
    if (!response.ok) throw Error(ai.error || '生成失败');
    data.recommendation = ai;
    renderRecommendation(data);
    $('timings').textContent = timingLabel + ` · 预报可见至 AI 建议 ${Math.round(performance.now() - visible)} ms`;
    loadHistory();
  } catch (error) {
    if (view !== viewVersion) return;
    $('ai-content').textContent = error.message;
    $('retry-ai').hidden = false;
    $('retry-ai').onclick = () => requestRecommendation(data, view, visible, timingLabel);
  }
}
function renderWeatherAlerts(data) {
  const panel = $('weather-alerts'), status = $('weather-alert-status');
  const list = $('weather-alert-list'), credits = $('weather-alert-attribution');
  const info = data.weather_alerts;
  list.replaceChildren();
  credits.replaceChildren();
  panel.hidden = false;
  const labels = {
    active: '数据源返回了该点位的预警，请查看公告详情。',
    empty: '查询成功，该点位未返回有效预警。这不代表全市、路线或未来时段无预警。',
    unconfigured: '未配置预警数据源，当前状态未核实。',
    configuration_error: '预警数据源配置不完整或格式错误，当前状态未核实。',
    unavailable: '预警查询未成功，当前状态未核实。',
  };
  const seen = info?.checked_at ? '查询时间：' + new Date(info.checked_at).toLocaleString(
    'zh-CN', {timeZone: data.city.timezone}) : '';
  status.textContent = [data.snapshot ? '历史快照，不代表当前状态' : '', seen,
    info ? (labels[info.status] || '预警状态未核实。') : '该记录未保存天气预警。'
  ].filter(Boolean).join(' · ');
  const colorLabel = {blue:'蓝色', yellow:'黄色', orange:'橙色', red:'红色'};
  const severityLabel = {minor:'轻微', moderate:'中等', severe:'严重', extreme:'极端'};
  const add = (parent, tag, value) => {
    if (!value) return;
    const node = document.createElement(tag);
    node.textContent = value;
    parent.append(node);
  };
  const displayTime = (value) => value.replace('T', ' ');
  for (const alert of info?.alerts || []) {
    const item = document.createElement('li');
    add(item, 'h4', alert.headline);
    add(item, 'p', [alert.sender || '发布机构未标注', colorLabel[alert.color] || severityLabel[alert.severity],
      alert.message_type === 'update' ? '更新' : '', alert.issued_at ? '发布 ' + displayTime(alert.issued_at) : '',
      alert.effective_at ? '生效 ' + displayTime(alert.effective_at) : '',
      alert.expires_at ? '失效 ' + displayTime(alert.expires_at) : '结束时间未标注'
    ].filter(Boolean).join(' · '));
    add(item, 'p', alert.description);
    add(item, 'p', alert.instruction ? '防御指南：' + alert.instruction : '');
    list.append(item);
  }
  if (info?.status === 'active' || info?.status === 'empty') {
    const source = document.createElement('a');
    source.href = 'https://dev.qweather.com/docs/api/warning/weather-alert/';
    source.textContent = '数据来源：和风天气转发的官方预警';
    source.target = '_blank';
    source.rel = 'noopener';
    credits.append(source);
    for (const value of info.attributions || []) {
      try {
        const url = new URL(value);
        if (url.protocol !== 'https:') continue;
        const link = document.createElement('a');
        link.href = url.href;
        link.textContent = '来源说明';
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        credits.append(' · ', link);
      } catch {
        credits.append(' · ', value);
      }
    }
  }
}

function render(data){
  $('results').hidden=false;
  const trip = data.query.departure_hour != null;
  $('timings').hidden = true;
  const sourceLabels = {cache:'15分钟内缓存',stale:'接口暂不可用，显示缓存预报',live:'实时获取'};
  const source = data.snapshot ? ['历史快照', sourceLabels[data.original_source_mode]] : [sourceLabels[data.source_mode]];
  $('meta').textContent = [...source, data.fallback_reason, data.city.name, data.city.admin1, data.city.timezone,
    '获取时间 ' + new Date(data.fetched_at).toLocaleString('zh-CN', {timeZone: data.city.timezone}),
    '数据来源 Open-Meteo'].filter(Boolean).join(' · ');
  $('result-title').textContent = trip ? '出行结论' : '逐小时预报';
  renderWeatherAlerts(data);
  $('trip-basis').hidden = !trip;
  $('forecast-table').hidden = trip;
  $('summary').hidden = trip;
  if (trip) renderTrip(data);
  const rules = $('rules');
  rules.replaceChildren();
  rules.hidden = !data.rule_outfit;
  for (const leg of data.rule_outfit || []) line(rules, '规则穿搭 · ' + leg.label, leg.notes.join('。'));
  if (data.activity_window?.contributions) {
    rules.hidden = false;
    line(rules, '平均扣分项（越低越优）', Object.entries(data.activity_window.contributions).map(([k,v])=> k+' '+v).join(' · '));
  }
  $('consult').href='/lab?query='+data.query_id+'#ask';
  for(const kind of ['csv','json'])$('export-'+kind).href=`/api/history/${data.query_id}/export.${kind}`; const best=data.best_hour;$('best-hour').textContent=best?`相对优选小时：${best.time.slice(11,16)} · ${best.level}（${best.method}）`:'当前时段没有完整指标，请选择其他时段。';
  const windowResult = data.activity_window;
  if (windowResult) {
    const label = '程序推荐 · ' + (data.query.duration_hours || 1) + ' 小时活动';
    const details = windowResult.start
      ? windowDetails(windowResult)
      : windowResult.message;
    $('best-hour').textContent = [label, details, ...windowResult.reasons].join(' · ');
  }
  $('best-hour').hidden = trip;
  renderRecommendation(data);
  const counts={};for(const row of data.rows)counts[row.advice.level]=(counts[row.advice.level]||0)+1;
  $('summary').textContent=`共 ${data.rows.length} 个小时；较适合 ${counts['较适合']||0}，需留意 ${counts['需留意']||0}，暂不推荐 ${counts['暂不推荐']||0}，数据不完整 ${counts['数据不完整']||0}。`;
  const tbody=$('rows');tbody.replaceChildren();
  for(const row of data.rows){const tr=document.createElement('tr');
    for(const key of ['time','temperature_2m','apparent_temperature','precipitation_probability','wind_speed_10m','pm2_5','european_aqi']){
    const td=document.createElement('td');td.textContent=key==='time'?row.time.replace('T',' '):(row[key]??'暂无');tr.append(td);}
    const td=document.createElement('td');const badge=document.createElement('span');badge.className='badge '+(row.advice.level==='暂不推荐'?'bad':row.advice.level==='需留意'?'warn':'');badge.textContent=row.advice.level;td.append(badge);
    const reason=document.createElement('div');reason.textContent=row.advice.reasons.join('；');td.append(reason);tr.append(td);tbody.append(tr);}
  $('chart').parentElement.hidden = trip;
  if (!trip) draw(data.rows);
}
function draw(rows){const canvas=$('chart'),ctx=canvas.getContext('2d');const w=canvas.width,h=canvas.height;
  ctx.clearRect(0,0,w,h);ctx.fillStyle='#fff';ctx.fillRect(0,0,w,h);
  const series=[{key:'temperature_2m',label:'气温 °C',color:'#147d87'},{key:'pm2_5',label:'PM2.5 µg/m³',color:'#d46a32'}];
  series.forEach((s,index)=>{const values=rows.map(r=>r[s.key]).filter(v=>Number.isFinite(v));if(!values.length)return;
    const min=Math.min(...values),max=Math.max(...values),spread=max-min||1;const top=25+index*115;
    ctx.fillStyle=s.color;ctx.font='15px sans-serif';ctx.fillText(`${s.label}  ${min}–${max}`,20,top);
    ctx.strokeStyle=s.color;ctx.lineWidth=3;ctx.beginPath();let started=false;
    rows.forEach((r,i)=>{const value=r[s.key];if(!Number.isFinite(value)){started=false;return;}
      const x=30+i*(w-60)/Math.max(rows.length-1,1),y=top+78-(value-min)/spread*55;
      if(started)ctx.lineTo(x,y);else ctx.moveTo(x,y);started=true;});ctx.stroke();});
  ctx.fillStyle='#607380';ctx.font='12px sans-serif';rows.forEach((r,i)=>{if(i%Math.max(1,Math.ceil(rows.length/9))===0)ctx.fillText(r.time.slice(11,16),30+i*(w-60)/Math.max(rows.length-1,1)-12,h-8);});
}

async function loadHistory(){
  try {const response=await fetch('/api/history');if(!response.ok)throw Error('无法加载历史记录');
    const data=await response.json();const select=$('history');const selected=select.value;select.replaceChildren();
    const alertLabels = {active:'有预警', empty:'无有效预警', unavailable:'预警未核实',
      unconfigured:'未配置预警', configuration_error:'预警配置异常'};
    for(const item of data.items){const option=document.createElement('option');option.value=item.id;
      option.textContent=`${item.city} · ${item.query.date} ${item.query.period} · ${item.query.activity} ${item.query.departure_hour == null ? (item.query.duration_hours || 1) + ' 小时' : item.query.departure_hour + '时出门' + (item.query.return_hour == null ? '' : ' / ' + item.query.return_hour + '时返程')} · 采集于 ${new Date(item.fetched_at).toLocaleString('zh-CN')}`;option.textContent += ` · ${alertLabels[item.alert_status] || '未保存预警'} · #${item.id}`;select.append(option);}
    if (data.items.some(item => String(item.id) === selected)) select.value = selected;
    $('replay').disabled=!data.items.length;
    $('history-status').textContent = data.items.length ? '' : '暂无查询记录。';
  }catch(e){$('history-status').textContent=e.message;}
}
$('refresh-history').onclick=loadHistory;
$('replay').onclick=async()=>{
  const view = ++viewVersion;
  $('results').hidden = true;
  $('city-choice').hidden = true;
  try {
    const response = await fetch(`/api/history/${$('history').value}`);
    const data = await response.json();
    if (view !== viewVersion) return;
    if (!response.ok) throw Error(data.error);
    render(data);
    $('status').textContent='已显示该次查询记录。';
  } catch(e) { if (view === viewVersion) $('status').textContent=e.message; }
};
loadHistory();
