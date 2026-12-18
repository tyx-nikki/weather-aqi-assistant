const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
const instant = Date.parse('2026-12-06T08:00:00+08:00');
class FixedDate extends Date {
  constructor(...args) { super(...(args.length ? args : [instant])); }
}

async function chooseCity(city, sentence, parsedDate, manualDate) {
  const elements = new Map();
  function element() {
    return { value: '', children: [], closest() { return this; },
      append(child) { this.children.push(child); }, replaceChildren() { this.children = []; } };
  }
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    createElement: element,
  };
  const requests = [];
  async function fetch(url, options) {
    const request = options && JSON.parse(options.body);
    let status = 200;
    let data = {items: []};
    if (url === '/api/parse') {
      data = {city: city.name, date: parsedDate, activity: '跑步', period: '下午', method: 'rule'};
    } else if (url === '/api/forecast') {
      requests.push(request);
      status = request.selected_city ? 404 : 409;
      data = {needs_selection: true, candidates: [city]};
    }
    return {status, ok: status === 200, json: async () => data};
  }
  const context = vm.createContext({Date: FixedDate, document, fetch, Intl, performance});
  vm.runInContext(source, context);
  const get = id => document.getElementById(id);
  get('sentence').value = sentence;
  await get('parse-rule').onclick();
  if (manualDate) {
    get('date').value = manualDate;
    get('date').oninput();
  }
  await get('search').onclick();
  get('city-choice').children.at(-1).onclick();
  assert.equal(requests.at(-1).selected_city, city.id);
  return {date: requests.at(-1).date, min: get('date').min, max: get('date').max,
    note: get('local-date-note').textContent};
}

test('确认城市后按当地日历提交明天，更新日期范围', async () => {
  for (const [name, timezone, today, tomorrow, last] of [
    ['纽约', 'America/New_York', '2026-12-05', '2026-12-06', '2026-12-09'],
    ['上海', 'Asia/Shanghai', '2026-12-06', '2026-12-07', '2026-12-10'],
  ]) {
    const result = await chooseCity({id: 1, name, timezone}, '明天下午在'+name+'跑步', '2026-12-07');
    assert.deepEqual(result, {date: tomorrow, min: today, max: last,
      note: '按'+name+'当地日期，明天为 '+tomorrow+'。'});
  }
});

test('明确日期及手动修改的日期在选定纽约后保留', async () => {
  const city = {id: 1, name: '纽约', timezone: 'America/New_York'};
  const absolute = await chooseCity(city, '2026-12-07下午在纽约跑步', '2026-12-07');
  assert.equal(absolute.date, '2026-12-07');
  const edited = await chooseCity(city, '明天下午在纽约跑步', '2026-12-07', '2026-12-08');
  assert.equal(edited.date, '2026-12-08');
});
