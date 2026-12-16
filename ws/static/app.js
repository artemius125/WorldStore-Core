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
function maintenance(d,metric,issues,history) {
  const {watchdog:w,integrity:i,growth:g} = d;
  const date = t => t ? new Date(t*1000).toLocaleString('ru') : 'Нет данных';
  const delta = n => n == null ? 'Нет данных' : (n<0?'−':n>0?'+':'')+sizeText(Math.abs(n));
  if (!w || w.stale) issues.push('Нет свежего отчёта наблюдателя.');
  else for (const k of w.issues) issues.push(notice(k)+'.');
  if (!i || i.stale) issues.push('Нет свежей проверки целостности.');
  const failed = i && (i.last_failed || i.missing || i.corrupt || i.errors);
  if (failed && !w?.issues.includes('integrity_failed')) issues.push('Проверьте целостность данных.');
  if (!g || g.stale) issues.push('Нет свежей статистики роста.');
  const rows = history.querySelector('tbody');
  rows.replaceChildren();
  for (const r of [...(g?.history||[])].reverse()) {
    const row = rows.insertRow();
    for (const value of [date(r.timestamp),sizeText(r.pg),sizeText(r.data),sizeText(r.free),sizeText(r.ram),r.cpu+' %'])
      row.append(el('td',value));
  }
  history.hidden = !rows.rows.length;
  const block = box('stack',el('h2','Здоровье хранилища'),box('metrics',
    metric('Наблюдатель',!w||w.stale?'Нет связи':({ok:'В норме',warning:'Внимание',critical:'Сбой'})[w.state],
      date(w?.timestamp)+' · Перезапусков за 30 дней — '+(w?.restarts_30d??'—')),
    metric('Сертификат HTTPS',w?.cert_days==null?'Нет данных':w.cert_days+' дн.'),
    metric('Целостность',!i||i.stale?'Нет данных':failed?'Есть ошибки':i.complete?'Проверено':'Идёт проверка',
      'Последний полный обход · '+date(i?.last_complete))));
  if (i) block.append(box('metrics',
    metric('Проверено файлов',i.checked+' из '+i.total,'Отсутствуют — '+i.missing+' · Повреждены — '+i.corrupt+' · Ошибок — '+i.errors),
    metric('Текущие вложения',sizeText(i.current_bytes),'Только в истории · '+sizeText(i.history_bytes)),
    metric('Без ссылок',sizeText(i.unlinked_bytes),i.complete?'По последней проверке':'Предварительные данные')));
  block.append(el('h2','Рост хранилища'),box('metrics',
    metric('С предыдущего дня',delta(g?.daily),'База и данные API'),
    metric('За 30 дней',delta(g?.monthly),'База и данные API'),
    metric('До заполнения раздела',g?.stale || g?.days_left==null?'Нет прогноза':g.days_left+' дн.',
      'По свободному месту всего раздела · от 7 дней наблюдений')));
  return block;
}
async function dashboard(gen,guest=false) {
  const signal = controller.signal;
  const summary = el('p','Проверяем соединение…','diagnosis');
  summary.setAttribute('role','status');
  const cards = box('stack'), events = box('card'), reportBox = box('stack');
  const scan = button('Посчитать вложения',async()=>{
    scan.disabled = true;
    reportBox.replaceChildren(el('small','Считаем файлы и ссылки из всех версий…'));
    try {
      const s = await api('/v3/admin/storage');
      if (gen !== epoch) return;
      reportBox.replaceChildren(
        box('metrics',metric('Текущие версии',sizeText(s.current_bytes)),
          metric('Только в истории',sizeText(s.history_bytes)),
          metric('Без видимых ссылок',sizeText(s.unlinked_bytes))),
        el('p','Файлов на диске — '+s.files+'. Отсутствует — '+s.missing+'.',s.missing?'warning':'muted'));
      if (s.missing) reportBox.append(el('p','Проверьте доступность хранилища и целостность вложений.'));
    } catch (e) {
      if (gen === epoch) reportBox.replaceChildren(el('p',e.status===409 ?
        'Подсчёт уже идёт. Повторите позже.' : 'Не удалось завершить подсчёт. Повторите при меньшей нагрузке.','warning'));
    } finally { scan.disabled = false; }
  });
  const storage = box('card',box('row',el('h2','Вложения'),scan),
    el('p','Каждый файл учитывается один раз. Во время загрузки файл может временно остаться без ссылки. Подсчёт не изменяет данные и не проверяет содержимое.','muted'),reportBox);
  const note = el('small','Замер ресурсов каждую минуту, размера данных каждые 15 минут. Пик памяти за последние 24 часа.');
  const panel = box('stack',summary,cards,note);
  const history = el('details',null,'card');
  history.hidden = true;
  const daily = el('table'), columns = daily.createTHead().insertRow();
  for (const t of ['Замер','PostgreSQL','Данные API','Свободно','Память','CPU']) columns.append(el('th',t));
  daily.createTBody();
  history.append(el('summary','Последний замер за каждый день · до 30 дней назад'),box('scroll event-list',daily));
  if (!guest) panel.append(history,storage,events);
  special.replaceChildren(panel);
  function metric(label,value,detail) {
    const node = box('metric',el('small',label),el('strong',value));
    if (detail) node.append(el('small',detail));
    return node;
  }
  let timer;
  signal.addEventListener('abort',()=>clearTimeout(timer),{once:true});
  async function update() {
    if (gen !== epoch) return;
    try {
      if (document.hidden) return;
      const d = await api(guest ? '/v3/admin/summary' : '/v3/admin/status');
      if (gen !== epoch) return;
      if (guest && !d.enabled) return showPanel(false);
      const h = d.host, p = d.product, issues = [];
      const clock = t => new Date(t*1000).toLocaleTimeString('ru');
      const percent = n => n == null ? 'Идёт замер' : n.toLocaleString('ru')+' %';
      if (!p) issues.push('Нет свежих замеров контейнеров. Проверьте сбор статистики.');
      else {
        if (!p.api_ok) issues.push('API не прошёл проверку Docker.');
        if (!p.db_ok) issues.push('PostgreSQL не прошёл проверку Docker.');
        if (!p.disk_at) issues.push('Не удалось измерить каталоги данных.');
      }
      if (!guest) {
        if (d.rls == null) issues.push('База не ответила. Проверьте PostgreSQL.');
        else if (!d.rls) issues.push('Проверьте ограничения доступа к строкам базы.');
        if (d.errors) issues.push('Есть ошибки сервера. Проверьте журнал.');
      }
      if (d.disk_free == null) issues.push('Диск недоступен.');
      else if (d.disk_free < d.disk_total*.1) issues.push('Свободно меньше 10% диска.');
      if (h && h.available < h.total*.1) issues.push('Доступно меньше 10% памяти сервера.');
      const health = guest ? null : maintenance(d,metric,issues,history);
      summary.classList.toggle('warning',!!issues.length);
      summary.textContent = (issues.join(' ') || 'API и PostgreSQL работают штатно.') +
        (p ? ' · Проверено в '+clock(p.timestamp) : '');
      const disk = metric('Диск сервера',sizeText(d.disk_free)+' свободно',
        d.disk_total ? 'Занято '+sizeText(d.disk_used)+' из '+sizeText(d.disk_total) : '');
      if (d.disk_total && d.disk_used != null) {
        const bar = el('progress');
        bar.max = d.disk_total;
        bar.value = d.disk_used;
        bar.setAttribute('aria-label','Занято на диске');
        disk.append(bar);
      }
      const total = p?.disk_at ? p.pg_disk+p.data_disk : null;
      const ram = metric('Оперативная память',sizeText(p?.ram),p ?
        'API '+sizeText(p.api_ram)+' · PostgreSQL '+sizeText(p.db_ram) : 'Процесс API '+sizeText(d.rss_bytes));
      if (p?.peak != null) ram.append(el('small','Пик '+sizeText(p.peak)+' · с '+
        new Date(p.since*1000).toLocaleString('ru',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'})));
      const used = metric('Данные на диске',sizeText(total),total != null ?
        'PostgreSQL '+sizeText(p.pg_disk)+' · API '+sizeText(p.data_disk) : '');
      if (total != null) used.append(el('small','С журналами, без образов и копий · '+clock(p.disk_at)));
      const cpu = p ? percent(p.cpu) : 'Нет данных';
      cards.replaceChildren(el('h2','WorldStore'),box('metrics',ram,used,
        metric('Процессор',cpu,'API и PostgreSQL · доля всех ядер')),
        el('h2','Сервер'),box('metrics',
        metric('Оперативная память',sizeText(h?.available)+' доступно',h?'Всего '+sizeText(h.total)+' · подкачка '+sizeText(h.swap):''),
        disk,metric('Процессор',p ? percent(p.host_cpu) : 'Нет данных','Все процессы сервера')));
      if (!guest) {
        cards.prepend(health);
        cards.append(el('h2','Диагностика'),box('metrics',
          metric('Отклик PostgreSQL',d.rls==null?'Нет связи':d.db_ms+' мс','База WorldStore '+sizeText(d.db_bytes)+' · подключений '+(d.connections??'—')),
          metric('95% ответов API в пределах',d.p95_ms==null?'Нет данных':d.p95_ms+' мс','До начала ответа · запросов '+d.requests),
          metric('Ошибки сервера',String(d.errors),'HTTP 5xx · последние '+d.requests+' запросов')));
        const names = {start:'Запуск API',failure:'Ошибка сервера',health:'Сбой проверки состояния',denied:'Отказ в доступе',slow:'Медленный ответ',login:'Вход в панель',logout:'Выход из панели',inventory:'Подсчёт вложений'};
        events.replaceChildren(el('h2','Журнал событий'));
        Object.assign(names,{issued:'Выдан ключ',revoked:'Отозван ключ',conflict:'Конфликт',missing:'Файл отсутствует',corrupt:'Ошибка хеша'});
        const all = [...(d.events||[]),...(d.watchdog?.events||[]).map(([t,k])=>[t,notice(k),0,0,'Наблюдатель'])]
          .sort((a,b)=>b[0]-a[0]);
        if (!all.length) events.append(el('p',d.events?'Событий пока нет.':'Журнал недоступен.'));
        else {
          const table = el('table');
          const head = table.createTHead().insertRow();
          for (const t of ['Время','Компонент','Событие','HTTP','Отклик']) head.append(el('th',t));
          const body = table.createTBody();
          for (const [ts,kind,code,ms,component] of all) {
            const row = body.insertRow();
            for (const value of [new Date(ts*1000).toLocaleString('ru'),component||'API',names[kind]||kind,code||'—',code?ms+' мс':'—'])
              row.append(el('td',value));
          }
          events.append(box('scroll event-list',table));
        }
      }
    } catch (e) {
      if (gen !== epoch) return;
      summary.classList.add('warning');
      summary.textContent = e.status===404 ? 'Обновите сервер для просмотра состояния.' : 'Состояние недоступно. Проверьте подключение и права.';
      cards.replaceChildren();
      history.hidden = true;
      history.querySelector('tbody').replaceChildren();
      events.replaceChildren();
      if ([401,403,404].includes(e.status)) { storage.remove(); note.textContent=''; return; }
    } finally {
      if (gen === epoch && panel.isConnected) timer = setTimeout(update,guest ? 60000 : 30000);
    }
  }
  await update();
}
async function navigate(next, focus) {
  clear();
  page = next;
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
  return navigate('feed');
}
pages.forEach((b,i)=>{
  b.dataset.icon = ['☷','▤','▦','▱','▥','◷','◇','◉'][i];
  b.onclick = ()=>{ if (user) { $('q').value=''; run(()=>navigate(b.dataset.page)); } };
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
