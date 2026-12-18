'use strict';
(() => {
const $ = id => document.getElementById(id);
const pages = [...document.querySelectorAll('nav button')];
const dialog = document.querySelector('dialog');
const list = $('list'), detail = $('detail'), special = $('special');
let user, key = '', journalKey = '', page, selected, epoch = 0, selection = 0;
let controller = new AbortController();
const local = location.hostname === '127.0.0.1' && location.protocol === 'http:' && document.documentElement.hasAttribute('data-desktop');
const standalone = document.documentElement.hasAttribute('data-admin');
const session = local ? document.documentElement.dataset.desktop : standalone ? 'admin' : 'ui';
document.documentElement.removeAttribute('data-desktop');
const id = () => crypto.randomUUID();
const enc = encodeURIComponent;
const json = value => JSON.stringify(value, null, 2);
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const box = (cls,...nodes) => {
  const node = el('div',null,cls);
  node.append(...nodes);
  return node;
};
function report(error) {
  if (error?.name === 'AbortError') return;
  $('status').hidden = !error;
  $('status').textContent = error?.message || '';
}
function run(fn) {
  report();
  return Promise.resolve().then(fn).catch(report);
}
function button(text, fn, cls) {
  const node = el('button', text, cls);
  node.type = 'button';
  node.onclick = () => run(fn);
  return node;
}
function clear() {
  window.lockSecrets?.();
  controller.abort();
  controller = new AbortController();
  ++epoch;
  ++selection;
  selected = journalKey = '';
  list.replaceChildren();
  detail.replaceChildren();
  special.replaceChildren();
  $('split').classList.remove('open');
  dialog.close();
  $('fields').replaceChildren();
  report();
}
async function api(path, opts = {}) {
  if (!/^\/(v1|v3|private\/journal|local)\//.test(path)) throw Error('Недоступный путь');
  const headers = new Headers({'X-WorldStore':session});
  if (!local && key) headers.set('Authorization', path.startsWith('/private/') && journalKey ? 'Journal '+journalKey : 'Bearer '+key);
  if (typeof opts.body === 'string') headers.set('Content-Type','application/json');
  const signal = opts.signal ? AbortSignal.any([controller.signal,opts.signal]) : controller.signal;
  let res;
  try {
    res = await fetch(path,{...opts,headers,signal,redirect:'error',cache:'no-store'});
  } catch (e) {
    if (signal.aborted) throw signal.reason;
    throw Error('Нет соединения. Проверьте доступ к WorldStore.');
  }
  if (!res.ok) {
    if (standalone && res.status === 401 && path !== '/v3/admin/session') {
      showPanel(false);
      report(Error('Сеанс завершён. Войдите снова.'));
    }
    const message = {401:'Проверьте ключ доступа.',403:'Нет доступа к разделу или записи.',404:'Запись не найдена.',409:'Версия изменилась. Скопируйте правки и обновите запись.',413:'Файл слишком большой.',422:'Проверьте поля и формат данных.'};
    throw Object.assign(Error(message[res.status] || 'Ошибка сервера ('+res.status+')'),{status:res.status});
  }
  const value = res.status === 204 ? null : opts.binary ? await res.blob() : await res.json();
  signal.throwIfAborted();
  if (opts.journal) value.writable = local ? res.headers.get("X-WorldStore-Journal") === "write" : !!journalKey;
  return value;
}
function showPanel(active) {
  controller.abort();
  controller = new AbortController();
  ++epoch;
  special.replaceChildren();
  const guest = active === 'guest';
  $('auth').hidden = !!active;
  $('details').hidden = !guest;
  $('logout').hidden = active !== true;
  $('workspace').hidden = !active;
  $('token').value = key = '';
  if (active) return dashboard(epoch,guest);
}
const notices = {
  api_down:'API остановлен',api_unhealthy:'Сбой проверки API',health_failed:'Нет ответа HTTPS',
  db_down:'База недоступна',disk_low:'Осталось до 20% диска',disk_elevated:'Мало места',
  disk_critical:'Диск почти заполнен',disk_unknown:'Не удалось измерить диск',
  metrics_stale:'Замеры устарели',cert_expiring:'Сертификат скоро истечёт',cert_invalid:'Ошибка сертификата',
  maintenance:'Обслуживание',integrity_failed:'Нарушена целостность',integrity_stale:'Проверьте сканирование',
  growth_stale:'Статистика роста устарела',growth_fast:'Диск может заполниться в течение месяца',
  restart_failed:'Не удалось перезапустить API',restart_limited:'Лимит перезапусков',
  notify_failed:'Ошибка уведомления',state_invalid:'Повреждён отчёт наблюдателя',
  restart_attempt:'Попытка перезапуска',restart_done:'API перезапущен',notified:'Уведомление отправлено',
  recovered:'Уведомление о восстановлении отправлено'
};
const notice = k => k.startsWith('cleared_') ? 'Устранено · '+notice(k.slice(8)) : notices[k] || k;
if (standalone) {
  const endpoint = '/v3/admin/session';
  const resume = async () => {
    if (location.protocol !== 'https:') throw Error('Для входа нужен HTTPS.');
    try { await showPanel((await api(endpoint)).active || 'guest'); }
    catch(e) { showPanel(false); throw e; }
  };
  $('auth').onsubmit = event => {
    event.preventDefault();
    if ($('enter').disabled) return;
    $('enter').disabled = true;
    run(async()=>{
      key = $('token').value.trim();
      $('token').value = '';
      try { await api(endpoint,{method:'POST'}); }
      finally { key = ''; $('enter').disabled = false; }
      await showPanel(true);
    });
  };
  $('details').onclick = () => { showPanel(false); $('back').hidden=false; $('token').focus(); };
  $('back').onclick = () => run(()=>{ report(); return showPanel('guest'); });
  $('refresh').onclick = () => run(resume);
  $('logout').onclick = () => run(async()=>{
    $('logout').disabled = true;
    try { await api(endpoint,{method:'DELETE'}); await showPanel('guest'); }
    catch(e) { throw Error('Не удалось завершить сеанс на сервере. Повторите выход.'); }
    finally { $('logout').disabled = false; }
  });
  window.addEventListener('pagehide',()=>showPanel(false));
  window.addEventListener('pageshow',e=>{ if (e.persisted) run(resume); });
  run(resume);
  return;
}
const post = (path, data) => api(path,{method:'POST',body:JSON.stringify(data)});
const canWrite = ns => !['legacy','journal'].includes(ns) && (user.owner || user.write.includes(ns));
const kinds = {note:'Заметка',file:'Файл','ws.table':'Таблица','ws.row':'Строка','ws.view':'Вид',link:'Связь'};
const timestamp = r => r.created_at ?? r.recorded ?? r.event_at ?? r.updated_at;
function millis(r) {
  const value = timestamp(r);
  if (value == null || value === '') return 0;
  if (typeof value === 'number' || /^\d{10,13}$/.test(value))
    return Number(value) * (Number(value) < 1e11 ? 1000 : 1);
  return Date.parse(value) || 0;
}
const newest = (a,b) => millis(b)-millis(a) || (b.seq || 0)-(a.seq || 0);
const dateLabel = r => millis(r) ? new Date(millis(r)).toLocaleString('ru-RU',{dateStyle:'medium',timeStyle:'short'}) : '';
const statuses = {unknown:'Без статуса',open:'Открыто',done:'Готово',cancelled:'Отменено'};
const layers = {source:'Источник',fact:'Факт',knowledge:'Знание',operation:'Действие'};
const legacyKinds = {object:'Объект',value:'Значение',link:'Связь',property:'Свойство',type:'Тип'};
function legacyText(r) {
  const value = r.value;
  const content = value && typeof value === 'object' ? value.text || value.description || value.body : value;
  return [...new Set([r.description,r.text,r.body,content].filter(v=>v != null && typeof v !== 'object' && String(v).trim()))].join('\n\n');
}
const label = r => r.title || r.name || (r.namespace === 'legacy' && r.body?.split('\n')[0].slice(0,80)) || r.id;
function legacyCard(r) {
  const title = r.name || r.title || layers[r.layer] || legacyKinds[r.kind] || 'Запись';
  const info = [dateLabel(r),layers[r.layer],statuses[r.status]].filter(Boolean).join(' · ');
  const card = box('stack',el('h2',title),el('small',info),el('p',legacyText(r),'body'));
  if (r.property || r.target) card.append(el('small',[r.subject,r.property,r.target].filter(Boolean).join(' → ')));
  return card;
}
function fold(title, ...nodes) {
  const d = el('details');
  d.append(el('summary',title),...nodes);
  return d;
}
function input(name, title, value='', type='text', required=true) {
  const field = el(type === 'textarea' ? 'textarea' : 'input');
  if (type !== 'textarea') field.type = type;
  field.name = name;
  field.autocomplete = 'off';
  field.required = required;
  field.value = value;
  const wrapper = el('label',title);
  wrapper.append(field);
  $('fields').append(wrapper);
  return field;
}
function edit(title, action) {
  $('fields').replaceChildren();
  $('caption').textContent = title;
  $('error').textContent = '';
  const form = $('editor');
  form.onsubmit = async event => {
    event.preventDefault();
    $('save').disabled = $('close').disabled = true;
    try {
      const after = await action(Object.fromEntries(new FormData(form)));
      dialog.close();
      $('fields').replaceChildren();
      if (after) run(after);
    } catch(e) { $('error').textContent = e.message; }
    finally { $('save').disabled = $('close').disabled = false; }
  };
  dialog.showModal();
}
dialog.oncancel = e => { if ($('save').disabled) e.preventDefault(); };
$('close').onclick = () => { dialog.close(); $('fields').replaceChildren(); };
function compose(kind, record) {
  const rid = record?.id || id();
  edit(record ? 'Редактировать' : kinds[kind],async data => {
    const base = {id:rid,expected:record?.version || 0,namespace:data.namespace || record?.namespace};
    if (kind === 'file') {
      const params = new URLSearchParams({namespace:base.namespace,expected:0,title:data.file.name});
      await api('/v3/files/'+rid+'?'+params,{method:'PUT',body:data.file});
    } else if (kind === 'ws.table') {
      const columns = data.columns.split('\n').filter(line => line.trim()).map(line => {
        const [name,type] = line.split(':').map(s => s.trim());
        return {name,type:type || 'text'};
      });
      await post('/v3/tables',{...base,title:data.title,columns});
    } else {
      const op = {...base,kind,title:data.title,body:data.body};
      if (record) {
        for (const k of ['data','metadata','external_ids','provenance','source_id','target_id','event_at','valid_from','valid_to'])
          if (record[k] != null) op[k] = record[k];
      }
      await post('/v3/commit',{ops:[op]});
    }
    return () => { $('ns').value = base.namespace; $('q').value = ''; return navigate(record ? page : kind,rid); };
  });
  if (!record) input('namespace','Пространство',$('ns').value || (user.owner ? 'main' : user.write[0])).setAttribute('list','spaces');
  if (kind === 'file') input('file','Выберите файл','','file');
  else input('title','Название',record?.title || '').focus();
  if (kind === 'note') input('body','Текст',record?.body || '','textarea',false);
  if (kind === 'ws.table') input('columns','Столбцы по одному в строке · имя:type','Название:text\nКоличество:integer','textarea');
}
async function table(record, parent, offset=0) {
  const path = '/v3/tables/'+enc(record.id);
  const result = await post(path+'/query',{limit:40,offset});
  const rows = result.rows || result.items;
  const columns = record.data.columns;
  const grid = el('table'), head = el('tr');
  for (const c of columns) head.append(el('th',c.name));
  grid.append(head);
  for (const row of rows) {
    const tr = el('tr');
    const values = row.values || row.data?.values || row;
    for (const c of columns) tr.append(el('td',values[c.name] ?? '—'));
    grid.append(tr);
  }
  const actions = box('row');
  if (offset) actions.append(button('Назад',()=>table(record,parent,offset-40)));
  if (rows.length === 40) actions.append(button('Далее',()=>table(record,parent,offset+40)));
  if (canWrite(record.namespace) && !user.ids) actions.append(button('＋ Строка',()=>{
    edit('Строка таблицы',async data=>{
      const values = Object.create(null);
      columns.forEach((c,i)=>{
        const v = data['c'+i];
        if (!v) return;
        if (c.type === 'boolean' && !['true','false'].includes(v)) throw Error('Введите true или false');
        values[c.name] = ['integer','number'].includes(c.type) ? Number(v) : c.type === 'boolean' ? v === 'true' : v;
      });
      await post(path+'/rows',{id:id(),expected:0,values});
      return ()=>table(record,parent,offset);
    });
    columns.forEach((c,i)=>input('c'+i,c.name+' · '+c.type,'',c.type === 'date' ? 'date':'text',!!c.required));
  }));
  parent.replaceChildren(box('scroll',grid),actions);
}
async function inspect(rid) {
  const current = ++selection;
  const record = await api('/v3/records/'+enc(rid));
  if (current !== selection) return;
  if (record.namespace === 'journal') throw Error('Откройте запись через раздел «Журнал».');
  selected = rid;
  for (const node of list.children) node.classList.toggle('active',node.dataset.id === rid);
  $('split').classList.add('open');
  const actions = box('row',button('← Назад',()=>$('split').classList.remove('open'),'back'),
    el('small',record.namespace+'  /  '+(kinds[record.kind] || record.kind)+'  ·  v'+record.version));
  detail.replaceChildren(actions,el('h2',label(record)),el('p',record.body,'body'));
  if (record.namespace === 'legacy') {
    detail.replaceChildren(actions,legacyCard({...record.data,title:record.title,body:record.body,kind:record.kind}));
  }
  detail.scrollTop = 0;
  if (record.kind === 'note' && !record.deleted && !record.sha256 && canWrite(record.namespace))
    actions.append(button('Изменить',()=>compose('note',record)));
  if (record.sha256) actions.append(button('Скачать',async()=>{
    const blob = await api('/v3/files/'+enc(rid)+'?at='+record.seq,{binary:true});
    const a = el('a');
    a.href = URL.createObjectURL(blob);
    a.download = record.title || rid;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),60000);
  }));
  if (record.kind === 'ws.table') {
    const host = box('stack');
    detail.append(host);
    run(()=>table(record,host));
  }
  for (const ref of [record.source_id,record.target_id,record.data?.table_id])
    if (typeof ref === 'string') detail.append(button('↗ '+ref,()=>inspect(ref)));
  const links = box('stack'), history = box('stack');
  detail.append(fold('Связи',links),fold('История версий',history));
  if (record.namespace !== 'legacy') detail.append(fold('Данные записи',el('pre',json(record))));
  else detail.append(el('small','ID · '+record.id));
  if (canWrite(record.namespace) && !user.ids && !record.deleted) {
    links.append(button('＋ Связь',()=>{
      edit('Новая связь',async data=>{
        await post('/v3/commit',{ops:[{
          id:id(),namespace:record.namespace,expected:0,kind:'link',
          source_id:rid,target_id:data.target,title:data.title
        }]});
        return ()=>inspect(rid);
      });
      input('title','Название связи').focus();
      input('target','ID связанной записи');
    }));
  }
  async function related(offset=0) {
    const {items} = await post('/v3/ui/feed',{related:rid,offset});
    if (!items.length && !offset) links.append(el('small','Связей пока нет'));
    for (const item of items) {
      const ref = item.source_id === rid ? item.target_id : item.source_id;
      links.append(button(label(item)+' → '+ref,()=>inspect(ref || item.id)));
    }
    if (items.length === 40) more(links,()=>related(offset+40));
  }
  async function versions(after=0) {
    const data = await api('/v3/history/'+enc(rid)+'?limit=40&after='+after);
    const items = data.items || data;
    for (const v of items) {
      const content = v.namespace === 'legacy' ? legacyCard({...v.data,title:v.title,body:v.body,kind:v.kind}) : el('pre',json(v));
      history.append(fold('v'+v.version+' · '+(v.title || v.id),content));
    }
    if (items.length === 40) more(history,()=>versions(items.at(-1).seq));
  }
  run(related);
  run(versions);
}
function more(root, fn) {
  const b = button('Ещё',async()=>{b.disabled=true; try { await fn(); b.remove(); } finally {b.disabled=false;}});
  root.append(b);
}
async function journal(area='review') {
  const current = ++selection;
  const {items,writable} = await api('/private/journal/'+area,{journal:true});
  if (current !== selection) return;
  items.sort(newest);
  const rows = box('stack');
  const search = el('input');
  search.type = 'search';
  search.placeholder = 'Поиск в журнале';
  const render = () => {
    const term = search.value.toLowerCase();
    const found = items.filter(r=>[r.text,r.name,r.description,r.category,statuses[r.status],dateLabel(r)].join(' ').toLowerCase().includes(term));
    rows.replaceChildren(el('small','Записей · '+found.length));
    function chunk(start) {
      for (const r of found.slice(start,start+40)) {
        const info = [dateLabel(r),r.category,layers[r.layer],statuses[r.status],r.archived && 'Архив'].filter(Boolean).join(' · ');
        const card = box('card',el('small',info));
        if (r.name || r.title) card.append(el('h3',r.name || r.title));
        card.append(el('p',r.text || r.description || 'Без текста','body'));
        if (writable && area === 'derived' && r.layer === 'operation') {
          const actions = box('row');
          for (const [status,title] of Object.entries({open:'Открыть',done:'Готово',cancelled:'Отменить'}))
            actions.append(button(title,async()=>{
              await post('/private/journal/derived',{id:r.id,expected:r.seq,status});
              return journal(area);
            }));
          card.append(actions);
        }
        rows.append(card);
      }
      if (found.length > start+40) more(rows,()=>chunk(start+40));
    }
    chunk(0);
  };
  search.oninput=render;
  special.replaceChildren(box('stack',box('row',button('Записи',()=>journal()),button('Разбор',()=>journal('derived')),search),rows));
  if (!writable) {
    const info = box('row',el('small','Только чтение'));
    if (!local) info.append(button('Ввести ключ журнала',()=>journalLogin()));
    special.prepend(info);
  }
  render();
}
async function legacy() {
  const items = [];
  let params = {limit:100};
  list.append(el('small','Загрузка архива…'));
  while (params) {
    const result = await api('/v1/records?'+new URLSearchParams(params));
    items.push(...result.items);
    params = result.continueWith;
  }
  list.replaceChildren();
  items.sort(newest);
  function chunk(start) {
    for (const item of items.slice(start,start+40)) {
      const b = button('',()=>{
        $('split').classList.add('open');
        for (const other of list.children) other.classList.toggle('active',other===b);
        detail.replaceChildren(button('← Назад',()=>$('split').classList.remove('open'),'back'),legacyCard(item));
        detail.scrollTop = 0;
      });
      b.append(el('small',dateLabel(item)),el('strong',item.name || layers[item.layer] || legacyKinds[item.kind] || 'Запись'),
        el('span',legacyText(item),'muted'));
      list.append(b);
    }
    if (items.length > start+40) more(list,()=>chunk(start+40));
  }
  chunk(0);
  if (!items.length) list.append(el('small','Нет доступных записей'));
  else if (matchMedia('(min-width:851px)').matches) list.firstElementChild.click();
}
function journalLogin() {
  special.replaceChildren();
  const form = el('form',null,'stack card'), field = el('input');
  field.type='password';
  field.autocomplete='off';
  field.placeholder='Отдельный ключ журнала';
  field.required=true;
  form.append(field,el('button','Открыть журнал','primary'));
  form.onsubmit = e => {
    e.preventDefault();
    journalKey=field.value.trim();
    field.value='';
    run(()=>journal());
  };
  special.append(form);
}
function sizeText(bytes) {
  if (bytes == null) return 'Нет данных';
  const units = ['Б','КиБ','МиБ','ГиБ','ТиБ'];
  let i = 0;
  while (bytes >= 1024 && i < units.length-1) { bytes /= 1024; i++; }
  return bytes.toLocaleString('ru',{maximumFractionDigits:1})+' '+units[i];
}
const CHART_COLORS = ['#0f7b6c', '#2f6fad', '#b7791f'];
const statePeriods = [[300, '5 мин'], [900, '15 мин'], [3600, '1 ч']];

function svgNode(tag, attrs) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  if (attrs) for (const [key, value] of Object.entries(attrs))
    if (value != null) node.setAttribute(key, String(value));
  return node;
}

function lineChart(series, from, to, formatY, height = 132, gapSeconds = 60) {
  const W = 320, H = height, L = 40, R = 8, T = 8, B = 20;
  const svg = svgNode('svg', {viewBox: '0 0 ' + W + ' ' + H, class: 'chart-svg', role: 'img',
    'aria-label': series.map(s => s.name).join(', ')});
  const prepared = series.map((s, index) => ({
    name: s.name, color: s.color || CHART_COLORS[index % CHART_COLORS.length],
    points: (s.points || []).filter(p => p && p.t >= from && p.t <= to && Number.isFinite(p.t)).sort((a, b) => a.t - b.t)
  }));
  const times = new Set();
  for (const s of prepared) for (const p of s.points)
    if (p.v != null && Number.isFinite(p.v)) times.add(p.t);
  const values = prepared.flatMap(s => s.points.filter(p => p.v != null && Number.isFinite(p.v)).map(p => p.v));
  if (!values.length) {
    const empty = svgNode('text', {x: W / 2, y: H / 2, 'text-anchor': 'middle'});
    empty.textContent = 'Нет данных';
    svg.append(empty);
    return {node: svg, count: 0};
  }
  const max = Math.max(...values) * 1.12 || 1;
  const min = Math.min(0, ...values);
  const span = to - from || 1;
  const X = t => L + (W - L - R) * ((t - from) / span);
  const Y = v => T + (H - T - B) * (1 - (v - min) / (max - min || 1));
  for (let i = 0; i <= 2; i++) {
    const yy = T + (H - T - B) * i / 2;
    svg.append(svgNode('line', {x1: L, y1: yy, x2: W - R, y2: yy, class: 'grid'}));
    const label = svgNode('text', {x: L - 4, y: yy + 3, 'text-anchor': 'end'});
    label.textContent = formatY(max - (max - min) * i / 2);
    svg.append(label);
  }
  for (const s of prepared) {
    let segment = [];
    let previous = null;
    const flush = () => {
      if (segment.length > 1) {
        svg.append(svgNode('polyline', {points: segment.join(' '), fill: 'none', stroke: s.color,
          'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}));
      } else if (segment.length === 1) {
        const [cx, cy] = segment[0].split(',');
        svg.append(svgNode('circle', {cx, cy, r: 2.4, fill: s.color}));
      }
      segment = [];
    };
    for (const p of s.points) {
      if (p.v == null || !Number.isFinite(p.v)) { flush(); previous = null; continue; }
      if (previous != null && p.t - previous > gapSeconds) flush();
      segment.push(X(p.t).toFixed(1) + ',' + Y(p.v).toFixed(1));
      previous = p.t;
    }
    flush();
    const last = [...s.points].reverse().find(p => p.v != null && Number.isFinite(p.v));
    if (last) svg.append(svgNode('circle', {cx: X(last.t), cy: Y(last.v), r: 2.8, fill: s.color}));
  }
  [[0, 'start'], [0.5, 'middle'], [1, 'end']].forEach(([fraction, anchor]) => {
    const t = from + span * fraction;
    const tick = svgNode('text', {x: L + (W - L - R) * fraction, y: H - 4, 'text-anchor': anchor});
    const date = new Date(t * 1000);
    const sameDay = new Date(from * 1000).toDateString() === new Date(to * 1000).toDateString();
    tick.textContent = sameDay
      ? date.toLocaleTimeString('ru', {hour: '2-digit', minute: '2-digit'})
      : date.toLocaleDateString('ru', {day: 'numeric', month: 'short'});
    svg.append(tick);
  });
  const title = svgNode('title');
  title.textContent = prepared.map(s => s.name).join(', ');
  svg.append(title);
  return {node: svg, count: times.size};
}

function seriesStats(points, from, to, format) {
  const values = points.filter(p => p.t >= from && p.t <= to && p.v != null && Number.isFinite(p.v)).map(p => p.v);
  if (!values.length) return '';
  const min = Math.min(...values), max = Math.max(...values);
  const average = values.reduce((a, b) => a + b, 0) / values.length;
  return 'мин ' + format(min) + ' · сред ' + format(average) + ' · макс ' + format(max);
}

function metricCard(title, initialValue, initialDetail) {
  const card = el('div', null, 'chart-card');
  const head = box('chart-head');
  const titles = box('chart-title');
  titles.append(el('h3', title));
  const value = el('strong', initialValue);
  const detail = box('chart-detail', value, el('small', initialDetail));
  head.append(titles, detail);
  const legend = el('div', null, 'chart-legend');
  const host = el('div', null, 'chart-host');
  const stats = el('small', null, 'chart-stats');
  card.append(head, legend, host, stats);
  return {card, value, detailSmall: detail.querySelector('small'), legend, host, stats};
}

function drawMetricCard(card, cfg) {
  card.value.textContent = cfg.value;
  card.detailSmall.textContent = cfg.detail;
  card.legend.replaceChildren(...cfg.series.map((s, i) => {
    const item = el('span', null, 'chart-legend-item');
    item.append(el('i', null, 'swatch sw' + ((i % 3) + 1)), el('span', s.name));
    return item;
  }));
  const chart = lineChart(cfg.series, cfg.from, cfg.to, cfg.formatY);
  card.host.replaceChildren(chart.node);
  if (chart.count < 2) card.host.append(el('small', 'Собираем историю: замеров — ' + chart.count, 'chart-note'));
  card.stats.textContent = cfg.stats || '';
}

const eventBad = new Set(['api_down', 'api_unhealthy', 'db_down', 'health_failed', 'failure', 'conflict', 'missing',
  'corrupt', 'integrity_failed', 'restart_failed', 'notify_failed', 'disk_critical', 'cert_invalid', 'state_invalid']);
const eventWarn = new Set(['denied', 'slow', 'health', 'metrics_stale', 'disk_low', 'disk_elevated', 'disk_unknown',
  'cert_expiring', 'maintenance', 'integrity_stale', 'growth_stale', 'growth_fast', 'restart_attempt',
  'restart_limited', 'notified', 'recovered']);

function levelForKind(kind) {
  if (kind.startsWith('cleared_')) return 'info';
  if (eventBad.has(kind) || kind.endsWith('_down') || kind.endsWith('_failed')) return 'bad';
  if (eventWarn.has(kind)) return 'warn';
  return 'info';
}

function eventLabel(kind) {
  return notices[kind] || (kind.startsWith('cleared_') ? 'Устранено · ' + eventLabel(kind.slice(8)) : kind);
}

async function dashboard(gen) {
  const signal = controller.signal;
  let period = 900;
  let lastData = null;
  let eventFilter = null;
  let eventsCache = [];

  const section = (cls, ...nodes) => { const node = el('section', null, cls); node.append(...nodes); return node; };
  const verdict = el('section', null, 'state-verdict');
  const issueList = el('ul', null, 'state-issues');
  verdict.append(el('strong', 'Проверяем соединение…'), issueList);
  const periodBar = box('period-bar');
  const periodButtons = statePeriods.map(([seconds, text]) => {
    const b = button(text, () => {
      period = seconds;
      syncPeriod();
      if (lastData) renderMetrics(lastData);
    });
    b.dataset.period = String(seconds);
    b.type = 'button';
    b.setAttribute('aria-pressed', seconds === period ? 'true' : 'false');
    return b;
  });
  periodBar.append(el('span', 'Графики:', 'period-label'), ...periodButtons);
  function syncPeriod() {
    for (const b of periodButtons) {
      const active = Number(b.dataset.period) === period;
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    }
  }
  syncPeriod();
  const chartsNote = el('small', 'Графики копят историю, пока открыта эта вкладка; после перезапуска API история начинается заново. Один замер в 5 секунд.', 'muted');
  const metricSpecs = [
    ['cpu', 'Процессор', '—', ''],
    ['memory', 'Оперативная память', '—', ''],
    ['disk', 'Диск сервера', '—', ''],
    ['api', 'Ответ API · 95%', '—', ''],
    ['db', 'PostgreSQL', '—', ''],
    ['errors', 'Ошибки сервера · 5xx', '—', '']
  ];
  const metricCards = Object.fromEntries(metricSpecs.map(([key, title, value, detail]) => [key, metricCard(title, value, detail)]));
  const charts = box('charts-grid', ...metricSpecs.map(([key]) => metricCards[key].card));

  const maintenanceHost = box('stack');
  const maintenanceNote = el('small', 'Фоновые задачи выполняются на сервере по расписанию; из интерфейса они не запускаются.', 'muted');
  const maintenanceCard = section('card stack', el('h2', 'Фоновые задачи'), maintenanceHost, maintenanceNote);

  const growthHost = section('card stack');
  const growthMeta = el('div', null, 'muted');
  const growthStale = el('p', null, 'warning');
  growthStale.hidden = true;
  const growthChartHost = el('div', null, 'chart-host');
  const growthDetails = el('details');
  const growthTable = el('table');
  const growthHead = growthTable.createTHead().insertRow();
  for (const t of ['Замер', 'PostgreSQL', 'Данные API', 'Свободно', 'Память', 'CPU']) growthHead.append(el('th', t));
  const growthBody = growthTable.createTBody();
  growthDetails.append(el('summary', 'Показать таблицу замеров · до 30 дней'), box('scroll event-list', growthTable));
  const growthLegend = el('span', null, 'chart-legend-item');
  growthLegend.append(el('i', null, 'swatch sw1'), el('span', 'Занято базой и файлами'));
  growthHost.append(el('h2', 'Рост хранилища · 30 дней'), growthMeta, growthStale,
    box('chart-legend', growthLegend), growthChartHost, growthDetails);

  const storageHost = section('card stack');
  const storageCounts = el('div', null, 'chips');
  const scan = button('Посчитать вложения', async () => {
    scan.disabled = true;
    storageResult.replaceChildren(el('small', 'Считаем файлы и ссылки из всех версий…'));
    try {
      const s = await api('/v3/admin/storage');
      if (gen !== epoch) return;
      storageResult.replaceChildren(
        box('metrics',
          box('metric', el('small', null, 'Текущие версии'), el('strong', null, sizeText(s.current_bytes))),
          box('metric', el('small', null, 'Только в истории'), el('strong', null, sizeText(s.history_bytes))),
          box('metric', el('small', null, 'Без видимых ссылок'), el('strong', null, sizeText(s.unlinked_bytes)))),
        el('p', 'Файлов на диске — ' + s.files + '. Отсутствует — ' + s.missing + '.', s.missing ? 'warning' : 'muted'),
        el('p', 'Файлы без ссылок не удаляются автоматически. Подсчёт не изменяет данные и не проверяет содержимое.', 'muted'));
    } catch (e) {
      if (gen === epoch) storageResult.replaceChildren(el('p', e.status === 409 ?
        'Подсчёт уже идёт. Повторите позже.' : 'Не удалось завершить подсчёт. Повторите при меньшей нагрузке.', 'warning'));
    } finally { scan.disabled = false; }
  });
  const storageResult = el('div', null, 'stack');
  storageHost.append(el('h2', 'Хранилище'), storageCounts,
    el('p', 'Только структура и объёмы: без названий и содержимого записей.', 'muted'),
    box('row', scan), storageResult);

  const tokensHost = section('card stack');
  const tokensList = el('div', null, 'tokens-list');
  const revokedDetails = el('details');
  const revokedList = el('div', null, 'tokens-list');
  revokedDetails.append(el('summary', 'Отозванные ключи'), revokedList);
  const keysReload = button('Обновить список', async () => { tokensList.replaceChildren(el('small', 'Загружаем…')); await loadTokens(); });
  tokensHost.append(box('row', el('h2', 'Ключи доступа'), keysReload),
    el('p', 'Один ключ обслуживает один коннектор. Отзыв необратим: клиенты с этим ключом потеряют доступ.', 'muted'),
    tokensList, revokedDetails);

  const eventsHost = section('card stack');
  const eventsFilters = box('event-filters');
  const eventsList = el('div', null, 'events-list');
  const eventsCount = el('small', null, 'muted');
  let eventsSignature = '';
  const eventFilterDefs = [['all', 'Все'], ['important', 'Важные'], ['bad', 'Ошибки']];
  const eventFilterButtons = eventFilterDefs.map(([key]) => {
    const b = button('', () => {
      eventFilter = key;
      if (lastData) renderEvents(lastData);
    });
    b.dataset.filter = key;
    return b;
  });
  eventsFilters.append(...eventFilterButtons);
  eventsHost.append(el('h2', 'События сервера'), box('row', eventsFilters, eventsCount), eventsList);

  special.replaceChildren(box('stack',
    verdict,
    section('card stack', el('h2', 'Ресурсы и отклик'), periodBar, charts, chartsNote),
    maintenanceCard, growthHost, storageHost, tokensHost, eventsHost));

  function tokenSummary(t) {
    const read = (t.read || []).join(', ') || '—';
    const write = (t.write || []).join(', ') || 'нет';
    const ids = t.ids ? ' · ID: ' + t.ids.length : '';
    return 'чтение: ' + read + ' · запись: ' + write + ids;
  }
  function tokenRow(t) {
    const row = box('token-row');
    const left = box('token-info');
    left.append(el('strong', t.name || 'Без имени'), el('small', tokenSummary(t)));
    const dates = [];
    if (t.created_at) dates.push('создан ' + new Date(t.created_at).toLocaleDateString('ru'));
    if (t.expires_at) dates.push('до ' + new Date(t.expires_at).toLocaleString('ru'));
    if (t.revoked_at) dates.push('отозван ' + new Date(t.revoked_at).toLocaleString('ru'));
    left.append(el('small', dates.join(' · '), 'muted'));
    row.append(left);
    if (!t.revoked_at) {
      const revoke = button('Отозвать', async () => {
        if (!confirm('Отозвать ключ «' + (t.name || t.digest.slice(0, 8)) + '»? Клиенты с этим ключом потеряют доступ. Отзыв необратим.')) return;
        revoke.disabled = true;
        try {
          await api('/v3/tokens/' + enc(t.digest), {method: 'DELETE'});
          await loadTokens();
          report();
        } catch (e) {
          if (e.status !== 404) throw e;
          await loadTokens();
        } finally { revoke.disabled = false; }
      });
      revoke.classList.add('danger');
      row.append(revoke);
    }
    return row;
  }
  async function loadTokens() {
    try {
      const list = await api('/v3/tokens');
      if (gen !== epoch) return;
      const active = list.filter(t => !t.revoked_at);
      const revoked = list.filter(t => t.revoked_at);
      tokensList.replaceChildren(...(active.length ? active.map(tokenRow) : [el('small', 'Активных ключей нет.', 'muted')]));
      revokedList.replaceChildren(...(revoked.length ? revoked.map(tokenRow) : [el('small', 'Отозванных ключей нет.', 'muted')]));
      revokedDetails.hidden = !revoked.length;
      keysReload.textContent = 'Обновить список';
    } catch (e) {
      if (gen !== epoch) return;
      tokensList.replaceChildren(el('small', e.status === 403 ? 'Список ключей доступен только владельцу.' : 'Не удалось загрузить ключи.', 'warning'));
      revokedDetails.hidden = true;
    }
  }
  loadTokens();

  function taskRow(title, level, status, detail) {
    const row = box('task-row');
    const info = box('token-info');
    info.append(el('strong', title), el('small', null, detail));
    row.append(el('span', level === 'ok' ? 'В норме' : level === 'warn' ? 'Внимание' : 'Сбой', 'badge ' + level), info);
    return row;
  }

  function renderMetrics(d) {
    lastData = d;
    const p = d.product || {};
    const h = d.host;
    const hist = (Array.isArray(d.metrics_history) ? d.metrics_history : [])
      .map(x => x && Number.isFinite(x.timestamp ?? x.t) ? {...x, t: x.timestamp ?? x.t} : null)
      .filter(Boolean).sort((a, b) => a.t - b.t);
    const lastT = hist.length ? hist[hist.length - 1].t : Math.floor(Date.now() / 1000);
    const from = lastT - period, to = lastT;
    const points = field => hist.map(x => ({t: x.t, v: x[field]}));
    const pct = v => v == null || !Number.isFinite(v) ? '—' : v.toLocaleString('ru', {maximumFractionDigits: 1}) + ' %';
    const ms = v => v == null || !Number.isFinite(v) ? '—' : Math.round(v) + ' мс';
    const percentValue = v => v == null || !Number.isFinite(v) ? '—' : Math.round(v) + '%';
    const diskPct = hist.map(x => ({t: x.t, v: (x.disk_used != null && x.disk_total) ? x.disk_used / x.disk_total * 100 : null}));

    drawMetricCard(metricCards.cpu, {
      value: pct(p.cpu),
      detail: 'WorldStore ' + pct(p.cpu) + ' · сервер ' + pct(p.host_cpu),
      series: [{name: 'WorldStore', points: points('cpu')}, {name: 'Сервер', points: points('host_cpu')}],
      from, to, formatY: percentValue, stats: seriesStats(points('cpu'), from, to, percentValue)
    });
    drawMetricCard(metricCards.memory, {
      value: p.ram != null ? sizeText(p.ram) : '—',
      detail: 'API ' + sizeText(p.api_ram) + ' · PostgreSQL ' + sizeText(p.db_ram) + (h ? ' · свободно ' + sizeText(h.available) : ''),
      series: [{name: 'Всего WorldStore', points: points('ram')}, {name: 'PostgreSQL', points: points('db_ram')}, {name: 'API', points: points('api_ram')}],
      from, to, formatY: sizeText, stats: seriesStats(points('ram'), from, to, sizeText)
    });
    drawMetricCard(metricCards.disk, {
      value: d.disk_free == null ? '—' : sizeText(d.disk_free) + ' свободно',
      detail: d.disk_total ? 'Занято ' + sizeText(d.disk_used) + ' из ' + sizeText(d.disk_total) : 'Нет данных о диске',
      series: [{name: 'Занято диска', points: diskPct}],
      from, to, formatY: percentValue, stats: seriesStats(diskPct, from, to, percentValue)
    });
    drawMetricCard(metricCards.api, {
      value: ms(d.p95_ms),
      detail: (d.requests || 0) + ' запросов · ' + (d.errors || 0) + ' ошибок 5xx',
      series: [{name: '95% ответов API', points: points('p95_ms')}],
      from, to, formatY: v => Math.round(v) + ' мс', stats: seriesStats(points('p95_ms'), from, to, v => Math.round(v) + ' мс')
    });
    drawMetricCard(metricCards.db, {
      value: d.rls == null ? 'Нет связи' : ms(d.db_ms),
      detail: 'База ' + sizeText(d.db_bytes) + ' · подключений ' + (d.connections ?? '—'),
      series: [{name: 'Отклик PostgreSQL', points: points('db_ms')}],
      from, to, formatY: v => Math.round(v) + ' мс', stats: seriesStats(points('db_ms'), from, to, v => Math.round(v) + ' мс')
    });
    drawMetricCard(metricCards.errors, {
      value: String(d.errors ?? 0),
      detail: 'HTTP 5xx · последние ' + (d.requests || 0) + ' запросов',
      series: [{name: 'Ошибки 5xx', points: points('errors')}],
      from, to, formatY: v => String(Math.round(v)), stats: seriesStats(points('errors'), from, to, v => String(Math.round(v)))
    });
    metricCards.errors.card.classList.toggle('metric-bad', (d.errors || 0) > 0);
  }

  function renderVerdict(d) {
    const h = d.host, p = d.product;
    const issues = [];
    const bad = [];
    const add = (text, level) => { issues.push([text, level]); if (level === 'bad') bad.push(text); };
    if (!p) add('Нет свежих замеров контейнеров. Проверьте сбор статистики на сервере.', 'warn');
    else {
      if (!p.api_ok) add('API не прошёл проверку Docker.', 'bad');
      if (!p.db_ok) add('PostgreSQL не прошёл проверку Docker.', 'bad');
      if (!p.disk_at) add('Не удалось измерить каталоги данных.', 'warn');
    }
    if (d.rls == null) add('База не ответила. Проверьте PostgreSQL.', 'bad');
    else if (!d.rls) add('Проверьте ограничения доступа к строкам базы.', 'bad');
    if (d.errors) add('Есть ошибки сервера. Проверьте события ниже.', 'warn');
    if (d.disk_free == null) add('Диск недоступен.', 'bad');
    else if (d.disk_total && d.disk_free < d.disk_total * 0.1) add('Свободно меньше 10% диска.', 'bad');
    if (h && h.total && h.available < h.total * 0.1) add('Доступно меньше 10% памяти сервера.', 'warn');
    const w = d.watchdog, i = d.integrity, g = d.growth;
    if (!w || w.stale) add('Нет свежего отчёта наблюдателя.', 'warn');
    else {
      for (const k of w.issues) add(notice(k) + '.', /down|failed|corrupt|missing|critical/.test(k) ? 'bad' : 'warn');
      if (w.state === 'critical') add('Наблюдатель сообщает о сбое.', 'bad');
      else if (w.state === 'warning' && !w.issues.length) add('Наблюдатель сообщает о предупреждении.', 'warn');
    }
    if (!i || i.stale) add('Нет свежей проверки целостности.', 'warn');
    else if (i.last_failed || i.missing || i.corrupt || i.errors) {
      const failed = i.missing || i.corrupt || i.errors;
      add('Целостность файлов: ' + [i.missing && ('отсутствуют ' + i.missing), i.corrupt && ('повреждены ' + i.corrupt), i.errors && ('ошибок ' + i.errors)].filter(Boolean).join(', ') + '.', failed ? 'bad' : 'warn');
    }
    if (!g || g.stale) add('Нет свежей статистики роста.', 'warn');
    const level = bad.length ? 'bad' : issues.length ? 'warn' : 'ok';
    const checked = p ? ' · Проверено в ' + new Date(p.timestamp * 1000).toLocaleTimeString('ru') : '';
    verdict.className = 'state-verdict ' + level;
    verdict.replaceChildren(
      el('strong', level === 'ok' ? '● Всё в порядке' : level === 'bad' ? '! Есть сбой: ' + bad.length : '! Требует внимания: ' + issues.length),
      el('small', (level === 'ok' ? 'API и PostgreSQL работают штатно.' : 'Ниже — что проверить в первую очередь.') + checked),
      issueList);
    issueList.replaceChildren(...issues.map(([text, lvl]) => {
      const li = el('li', text);
      li.className = lvl;
      return li;
    }));
    issueList.hidden = !issues.length;
  }

  function renderMaintenance(d) {
    const w = d.watchdog, i = d.integrity, g = d.growth;
    const age = t => t ? Math.max(0, Math.round(Date.now() / 1000 - t)) + ' с назад' : 'нет данных';
    const wLevel = !w || w.stale ? 'warn' : w.state === 'ok' ? 'ok' : w.state === 'critical' ? 'bad' : 'warn';
    const wDetail = !w ? 'Отчёт ещё не поступал.' : (w.stale ? 'Отчёт устарел (' + age(w.timestamp) + '). ' : 'Обновлён ' + age(w.timestamp) + '. ') +
      'Перезапусков за 30 дней: ' + (w.restarts_30d ?? '—') + ' · сертификат: ' + (w.cert_days == null ? '—' : w.cert_days + ' дн.');
    const failed = i && (i.last_failed || i.missing || i.corrupt || i.errors);
    const iLevel = !i || i.stale ? 'warn' : failed ? 'bad' : 'ok';
    const iDetail = !i || i.stale ? 'Свежего отчёта проверки нет.' :
      'Проверено ' + i.checked + ' из ' + i.total + ' · отсутствуют ' + i.missing + ' · повреждены ' + i.corrupt + ' · ошибок ' + i.errors +
      ' · последний полный обход: ' + (i.last_complete ? new Date(i.last_complete * 1000).toLocaleString('ru') : 'не завершён') +
      ' · без ссылок: ' + sizeText(i.unlinked_bytes);
    const gLevel = !g || g.stale ? 'warn' : 'ok';
    const delta = n => n == null ? '—' : (n < 0 ? '−' : n > 0 ? '+' : '') + sizeText(Math.abs(n));
    const gDetail = !g ? 'Отчёт ещё не поступал.' : (g.stale ? 'Отчёт устарел. ' : 'Обновлён ' + age(g.timestamp) + '. ') +
      'За сутки: ' + delta(g.daily) + ' · за 30 дней: ' + delta(g.monthly) + ' · до заполнения: ' + (g.stale || g.days_left == null ? 'нет прогноза' : g.days_left + ' дн.');
    maintenanceHost.replaceChildren(
      taskRow('Наблюдатель', wLevel, wLevel === 'ok' ? 'В норме' : wLevel === 'warn' ? 'Внимание' : 'Сбой', wDetail),
      taskRow('Целостность файлов', iLevel, iLevel === 'ok' ? 'В норме' : iLevel === 'warn' ? 'Внимание' : 'Сбой', iDetail),
      taskRow('Прогноз роста', gLevel, gLevel === 'ok' ? 'В норме' : 'Внимание', gDetail));
  }

  function renderGrowth(d) {
    const g = d.growth;
    const rows = ((g && Array.isArray(g.history)) ? g.history : []).filter(r => r && Number.isFinite(r.timestamp)).sort((a, b) => a.timestamp - b.timestamp);
    const delta = n => n == null ? '—' : (n < 0 ? '−' : n > 0 ? '+' : '') + sizeText(Math.abs(n));
    growthMeta.textContent = !g ? 'Отчёт о росте ещё не поступал.' :
      'С предыдущего дня: ' + delta(g.daily) + ' · за 30 дней: ' + delta(g.monthly) + ' · прогноз заполнения: ' +
      (g.stale || g.days_left == null ? 'нет данных' : g.days_left + ' дн. (оценка)');
    growthStale.hidden = !(g && g.stale);
    growthStale.textContent = 'Отчёт о росте устарел — данные ниже могут быть неполными.';
    if (rows.length) {
      const from = rows[0].timestamp, to = rows[rows.length - 1].timestamp;
      const dataPts = rows.map(r => ({t: r.timestamp, v: (r.pg || 0) + (r.data || 0)}));
      const chart = lineChart([{name: 'Занято базой и файлами', points: dataPts}], Math.min(from, to - 86400), Math.max(to, from + 86400), sizeText, 150, 3 * 86400);
      growthChartHost.replaceChildren(chart.node);
      if (chart.count < 2) growthChartHost.append(el('small', 'Нужно минимум два суточных замера для графика.', 'chart-note'));
    } else {
      growthChartHost.replaceChildren(el('small', 'Суточных замеров пока нет. Они появляются после отчёта наблюдателя.', 'muted'));
    }
    growthBody.replaceChildren();
    for (const r of [...rows].reverse()) {
      const tr = growthBody.insertRow();
      for (const value of [new Date(r.timestamp * 1000).toLocaleString('ru'), sizeText(r.pg), sizeText(r.data), sizeText(r.free), sizeText(r.ram), (r.cpu ?? '—') + ' %'])
        tr.append(el('td', value));
    }
    growthDetails.hidden = !rows.length;
  }

  function renderStorage(d) {
    const list = Array.isArray(d.records_by_kind) ? d.records_by_kind : null;
    if (!list) {
      storageCounts.replaceChildren(el('small', 'Сводка по разделам сейчас недоступна.', 'warning'));
      return;
    }
    const total = list.reduce((sum, item) => sum + item.count, 0);
    const chips = list.slice().sort((a, b) => b.count - a.count).map(item => el('span', item.namespace + ' / ' + (kinds[item.kind] || item.kind) + ' · ' + item.count, 'chip'));
    storageCounts.replaceChildren(el('span', 'живых записей: ' + total, 'chip'), ...chips);
  }

  function renderEvents(d) {
    const names = Object.assign({start: 'Запуск API', failure: 'Ошибка сервера', health: 'Сбой проверки состояния',
      denied: 'Отказ в доступе', slow: 'Медленный ответ', login: 'Вход в панель', logout: 'Выход из панели',
      inventory: 'Подсчёт вложений', issued: 'Выдан ключ', revoked: 'Отозван ключ', conflict: 'Конфликт',
      missing: 'Файл отсутствует', corrupt: 'Ошибка хеша'}, {});
    for (const [k, v] of Object.entries(names)) notices[k] = notices[k] || v;
    const rows = [];
    for (const [ts, kind, code, ms, component] of (d.events || [])) {
      rows.push({ts, kind, code, ms, component: component || 'API', label: eventLabel(kind), level: levelForKind(kind)});
    }
    for (const [ts, kind] of ((d.watchdog && d.watchdog.events) || [])) {
      rows.push({ts, kind, code: 0, ms: 0, component: 'Наблюдатель', label: eventLabel(kind), level: levelForKind(kind)});
    }
    rows.sort((a, b) => b.ts - a.ts);
    eventsCache = rows;
    const counts = {
      all: rows.length,
      important: rows.filter(r => r.level !== 'info').length,
      bad: rows.filter(r => r.level === 'bad').length
    };
    if (eventFilter == null) eventFilter = counts.important ? 'important' : 'all';
    for (const [key, text] of eventFilterDefs) {
      const b = eventFilterButtons.find(node => node.dataset.filter === key);
      b.textContent = text + ' · ' + counts[key];
      const active = eventFilter === key;
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    }
    eventsCount.textContent = 'последние ' + rows.length + ' событий';
    const shown = rows.filter(r => eventFilter === 'all' ? true : eventFilter === 'bad' ? r.level === 'bad' : r.level !== 'info');
    const signature = JSON.stringify([eventFilter, shown.map(r => [r.ts, r.kind, r.code, r.ms, r.component])]);
    if (signature === eventsSignature) return;
    eventsSignature = signature;
    const scrollTop = eventsList.scrollTop;
    if (!shown.length) {
      eventsList.replaceChildren(el('small', rows.length ? 'Событий выбранной важности нет.' : (d.events ? 'Событий пока нет.' : 'Журнал событий недоступен.'), 'muted'));
      return;
    }
    eventsList.replaceChildren(...shown.map(r => {
      const row = box('event-row');
      const badge = el('span', r.level === 'bad' ? 'Сбой' : r.level === 'warn' ? 'Внимание' : 'Инфо', 'badge ' + (r.level === 'bad' ? 'bad' : r.level === 'warn' ? 'warn' : 'info'));
      const info = box('event-info', el('strong', r.label),
        el('small', new Date(r.ts * 1000).toLocaleString('ru') + ' · ' + r.component + (r.code ? ' · HTTP ' + r.code : '') + (r.code ? ' · ' + r.ms + ' мс' : '')));
      row.append(badge, info);
      return row;
    }));
    eventsList.scrollTop = scrollTop;
  }

  let timer;
  let failures = 0;
  let busy = false;
  let stopped = false;
  signal.addEventListener('abort', () => clearTimeout(timer), {once: true});
  const onVisible = () => {
    if (!document.hidden && panelConnected() && !busy) { clearTimeout(timer); update(); }
  };
  document.addEventListener('visibilitychange', onVisible);
  signal.addEventListener('abort', () => document.removeEventListener('visibilitychange', onVisible), {once: true});
  function panelConnected() { return verdict.isConnected; }

  async function update() {
    if (gen !== epoch || busy) return;
    busy = true;
    try {
      if (document.hidden) return;
      const d = await api('/v3/admin/status');
      if (gen !== epoch) return;
      failures = 0;
      renderVerdict(d);
      renderMetrics(d);
      renderMaintenance(d);
      renderGrowth(d);
      renderStorage(d);
      renderEvents(d);
    } catch (e) {
      if (gen !== epoch) return;
      failures++;
      const denied = [401, 403].includes(e.status);
      verdict.className = 'state-verdict bad';
      verdict.replaceChildren(el('strong', '! Состояние недоступно'),
        el('small', denied ? 'Доступ к состоянию закрыт. Войдите заново ключом владельца.' :
          e.status === 404 ? 'Обновите сервер для просмотра состояния.' : 'Проверьте подключение и права. Повторная попытка…'),
        issueList);
      issueList.replaceChildren();
      issueList.hidden = true;
      if (denied) stopped = true;
      if (stopped) return;
    } finally {
      busy = false;
      if (!stopped && gen === epoch && panelConnected()) {
        const delay = failures ? Math.min(60000, 10000 * 2 ** failures) : 10000;
        timer = setTimeout(update, delay);
      }
    }
  }
  await update();
}

function pageValue(next) {
  return next === 'admin' ? 'state' : next;
}
function pageUrl(next) {
  const url = new URL(location.href);
  if (url.pathname === '/admin') url.pathname = '/';
  const value = pageValue(next);
  if (!value || value === 'feed') url.searchParams.delete('page');
  else url.searchParams.set('page', value);
  return url.pathname + url.search;
}
function allowedPage(next) {
  if (!next || !pages.some(b => b.dataset.page === next)) return false;
  if (next === 'admin') return !!user?.owner;
  if (user?.legacy) return ['feed', 'journal', 'vault'].includes(next);
  if (next === 'archive') return !!user?.owner || (user?.read || []).includes('legacy');
  return true;
}

async function navigate(next, focus) {
  clear();
  page = next;
  history.replaceState({page: next}, '', pageUrl(next));
  const gen = epoch;
  const normal = !['journal','vault','admin'].includes(page);
  const kind = ['feed','archive'].includes(page) ? undefined : page;
  $('ns').hidden = page === 'archive';
  for (const b of pages) {
    b.hidden = !!user.legacy && !['feed','journal','vault'].includes(b.dataset.page);
    if (b.dataset.page === 'archive') b.hidden = !user.owner && !user.read.includes('legacy');
    if (b.dataset.page === 'admin') b.hidden = !user.owner;
    b.classList.toggle('active',b.dataset.page === page);
    if (b.dataset.page === page) $('title').textContent = user.legacy && normal ? 'Архив v1' : b.textContent;
  }
  $('filters').hidden = !normal || !!user.legacy;
  $('split').hidden = !normal;
  $('create').hidden = !normal || page === 'archive' || !user.write.length || user.ids != null;
  $('create').textContent = '＋ '+kinds[kind || 'note'];
  $('create').onclick = () => compose(kind || 'note');
  if (page === 'admin') {
    if (user.owner) return dashboard(gen);
    return;
  }
  if (page === 'vault') {
    if (!window.mountSecrets) throw Error('Модуль сейфа не установлен.');
    return window.mountSecrets(special,api);
  }
  if (page === 'journal') {
    if (local || user.owner) return journal();
    return journalLogin();
  }
  if (user.legacy) return legacy();
  const q = $('q').value.trim(), namespace = page === 'archive' ? 'legacy' : $('ns').value.trim() || undefined;
  async function load(offset=0) {
    const {items} = await post(q ? '/v3/search':'/v3/ui/feed',{kind,namespace,offset,...(q ? {q,limit:40}:{})});
    if (gen !== epoch) return;
    if (!offset) list.replaceChildren();
    for (const item of items) {
      if (item.namespace === 'journal') continue;
      const b = button('',()=>inspect(item.id));
      b.dataset.id = item.id;
      b.append(el('small',(kinds[item.kind] || legacyKinds[item.kind] || item.kind)+' · '+(item.namespace === 'legacy' ? 'Архив' : item.namespace)+(item.recorded ? ' · '+dateLabel(item) : '')),el('strong',label(item)));
      if (item.body) b.append(el('span',item.body,'muted'));
      list.append(b);
    }
    if (items.length === 40) more(list,()=>load(offset+40));
    const first = items.find(item=>item.namespace !== 'journal');
    if (!offset && !first) list.append(el('p',q ? 'Ничего не найдено' : 'Здесь пока нет записей','card muted'));
    if (!offset && (focus || (first && matchMedia('(min-width:851px)').matches)))
      await inspect(focus || first.id);
  }
  list.append(el('small','Загрузка…'));
  try { await load(); } catch(e) { if (gen===epoch && !list.querySelector('button')) list.replaceChildren(); throw e; }
}
async function connect() {
  clear();
  try { user = await api('/v3/me'); }
  catch(e) {
    if (![401,403].includes(e.status)) throw e;
    try { await api('/v1/describe'); }
    catch (err) { key=''; throw err; }
    user = {legacy:true,name:'Архив v1',write:[],read:[]};
  }
  $('spaces').replaceChildren(...user.read.filter(n=>n!=='*').map(n=>el('option',n)));
  $('who').textContent = user.name;
  $('login').hidden = true;
  $('workspace').hidden = $('logout').hidden = false;
  const requested = new URLSearchParams(location.search).get('page');
  const initial = requested === 'state' || location.pathname === '/admin' ? 'admin' : requested;
  if (initial === 'admin' && !user.owner) {
    await navigate('feed');
    report(Error('Раздел «Состояние» доступен только владельцу.'));
    return;
  }
  return navigate(allowedPage(initial) ? initial : 'feed');
}
pages.forEach((b,i)=>{
  b.dataset.icon = ['◉','☷','▤','▦','▱','▥','◷','◇'][i];
  b.onclick = ()=>{
    if (!user) return;
    $('q').value = '';
    history.pushState({page: b.dataset.page}, '', pageUrl(b.dataset.page));
    run(()=>navigate(b.dataset.page));
  };
});
window.addEventListener('popstate', () => {
  if (!user) return;
  const requested = new URLSearchParams(location.search).get('page');
  const next = requested === 'state' ? 'admin' : requested;
  run(()=>navigate(allowedPage(next) ? next : 'feed'));
});
$('filters').onsubmit = e=>{ e.preventDefault(); run(()=>navigate(page)); };
$('refresh').onclick = ()=>run(()=>navigate(page));
$('auth').onsubmit = e=>{
  e.preventDefault();
  key=$('token').value.trim();
  $('token').value='';
  run(connect);
};
function reset() {
  clear();
  user=null;
  key='';
  $('who').textContent=$('q').value=$('ns').value='';
  $('spaces').replaceChildren();
  $('workspace').hidden = $('logout').hidden = true;
  for (const b of pages) { b.hidden=b.dataset.page==='admin'; b.classList.remove('active'); }
  $('login').hidden = local;
}
$('logout').onclick = ()=>{
  reset();
  if (local) run(async()=>{
    await api('/local/logout',{method:'POST'});
    report(Error('Сеанс завершён. Закройте вкладку.'));
  });
};
window.addEventListener('pagehide',reset);
reset();
if (local) run(connect);
})();
