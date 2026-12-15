'use strict';
(() => {
  const subject='ws.vault.root', property='ws.vault.sealed', header='ws.vault.header';
  const encoding=new TextEncoder(), decoding=new TextDecoder('utf-8',{fatal:true});
  const random=n=>crypto.getRandomValues(new Uint8Array(n));
  const to64=a=>btoa(Array.from(a,b=>String.fromCharCode(b)).join(''));
  const from64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
  const invalid=()=>{throw new Error('Не удалось проверить целостность сейфа')};
  const timeout=120000;

  // ws1 fixes all algorithms and sizes. Never accept parameters from the server.
  async function derive(passphrase,salt){
    if(salt.length!==16)invalid();
    const bytes=encoding.encode(passphrase);
    try {
      const base=await crypto.subtle.importKey('raw',bytes,'PBKDF2',false,['deriveKey']);
      return await crypto.subtle.deriveKey({name:'PBKDF2',iterations:600000,hash:'SHA-256',salt},
        base,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
    } finally {bytes.fill(0)}
  }
  const algorithm=(id,iv)=>({name:'AES-GCM',iv,tagLength:128,
    additionalData:encoding.encode('ws1|'+subject+'|'+property+'|'+id)});
  async function seal(key,id,data){
    const iv=random(12), plain=encoding.encode(JSON.stringify(data));
    try{
      if(plain.length>65536)throw new RangeError();
      const sealed=await crypto.subtle.encrypt(algorithm(id,iv),key,plain);
      return 'ws1.'+to64(iv)+'.'+to64(new Uint8Array(sealed));
    }finally{plain.fill(0)}
  }
  async function unseal(key,{id,value}){
    const parts=value.split('.');
    if(parts.length!==3||parts[0]!=='ws1'||value.length>90000)invalid();
    const iv=from64(parts[1]);
    if(iv.length!==12)invalid();
    const plain=new Uint8Array(await crypto.subtle.decrypt(algorithm(id,iv),key,from64(parts[2])));
    try{return JSON.parse(decoding.decode(plain))}
    finally{plain.fill(0)}
  }
  const record=(id,value)=>({id,kind:'value',subject,property,value});
  async function setup(phrase){
    const salt=random(16),key=await derive(phrase,salt);
    const proof=await seal(key,header,'WorldStore');
    return {key,ops:[
      {kind:'type',id:'ws.vault.type',name:'Сейф'},
      {kind:'object',id:subject,type_id:'ws.vault.type',name:'Личный сейф'},
      {kind:'property',id:property,format:'text',name:'Шифротекст'},
      record(header,to64(salt)+':'+proof)
    ]};
  }
  async function unlock(phrase,row){
    const parts=row.value.split(':');
    if(row.id!==header||parts.length!==2)invalid();
    const key=await derive(phrase,from64(parts[0]));
    if(await unseal(key,{id:header,value:parts[1]})!=='WorldStore')invalid();
    return key;
  }
  async function operation(key,data,previous){
    const id=previous?.id??'ws.vault.item.'+crypto.randomUUID();
    const value=await seal(key,id,data);
    return previous?{id,expected:previous.seq,value}:record(id,value);
  }
  async function readAll(api,signal){
    let query={subject,property,kind:'value',limit:100};
    const rows=[];
    do{
      const page=await api('/v1/records?'+new URLSearchParams(query),{signal});
      rows.push(...page.items);
      query=page.continueWith;
    }while(query&&!signal.aborted);
    if(rows.length&&!rows.some(r=>r.id===header))invalid();
    return rows;
  }
  if(typeof window==='undefined'){
    module.exports={setup,unlock,operation,unseal,readAll};
    return;
  }
  let stop=()=>{};
  window.lockSecrets=()=>stop();
  window.mountSecrets=function mountSecrets(root,api){
    stop();
    let key=null,timer,deadline,canWrite=false,rows=[];
    const controller=new AbortController(),signal=controller.signal;
    const active=()=>!signal.aborted&&root.isConnected;
    function clear(){
      for(const field of root.querySelectorAll('input,textarea'))field.value='';
      root.replaceChildren();
    }
    stop=()=>{
      controller.abort();
      clearTimeout(timer);
      key=null;
      rows=[];
      clear();
      stop=()=>{};
    };
    function lock(){
      if(!active())return;
      stop();
      const panel=node(root,'section','','stack card');
      node(panel,'h2','Сейф заблокирован');
      button(panel,'Открыть сейф',()=>mountSecrets(root,api));
    }
    function reset(){
      if(deadline&&Date.now()>=deadline)return lock();
      deadline=Date.now()+timeout;
      clearTimeout(timer);
      timer=setTimeout(lock,timeout);
    }
    for(const ev of ['pointerdown','keydown','input'])root.addEventListener(ev,reset,{signal});
    document.addEventListener('visibilitychange',()=>{if(document.hidden)lock()},{signal});
    window.addEventListener('pagehide',lock,{signal});
    reset();
    function node(parent,tag,text='',cls=''){
      const el=document.createElement(tag);
      el.textContent=text;
      if(cls)el.className=cls;
      parent.append(el);
      return el;
    }
    function button(parent,title,fn,primary=false){
      const el=node(parent,'button',title,primary?'primary':'');
      el.type='button';
      el.onclick=fn;
      return el;
    }
    function field(parent,title,type='text'){
      const label=node(parent,'label',title);
      const el=node(label,type==='textarea'?'textarea':'input');
      if(type==='textarea')el.rows=4;
      else el.type=type;
      el.autocomplete=type==='password'?'new-password':'off';
      el.spellcheck=false;
      el.setAttribute('autocapitalize','off');
      return el;
    }
    function page(title){
      clear();
      const panel=node(root,'section','','stack card');
      const line=node(panel,'div','','row');
      node(line,'h2',title);
      button(line,'Заблокировать',lock);
      return panel;
    }
    const commit=ops=>api('/v1/commits',{method:'POST',signal,
      body:JSON.stringify({key:crypto.randomUUID(),ops})});
    async function init(){
      clear();
      if(!window.isSecureContext||!window.crypto?.subtle){
        node(root,'p','Для сейфа нужен защищённый контекст HTTPS. Проверьте сертификат сервера.');
        return;
      }
      node(root,'p','Проверяем доступ…','muted');
      const info=await api('/v1/describe',{signal});
      if(!active())return;
      if(info.scope){
        clear();
        node(root,'p','Для сейфа нужен личный ключ без ограничений выборки.');
        return;
      }
      canWrite=info.writable;
      rows=await readAll(api,signal);
      if(!active())return;
      const proof=rows.find(r=>r.id===header);
      const panel=page(proof?'Личный сейф':'Создать личный сейф');
      if(!proof&&!canWrite){
        node(panel,'p','Сейф ещё не создан. Для создания нужны права записи.');
        return;
      }
      node(panel,'p',proof?'Введите отдельную мастер-фразу. Сейф блокируется через две минуты бездействия или при смене вкладки.':
        'Заголовки, логины и секреты шифруются в браузере. Придумайте длинную уникальную фразу из случайных слов и сохраните её отдельно. Восстановить её через сервер нельзя.','muted');
      const pass=field(panel,'Мастер-фраза','password');
      const repeat=proof?null:field(panel,'Повторите мастер-фразу','password');
      const message=node(panel,'div');
      message.setAttribute('role','status');
      const go=button(panel,proof?'Открыть':'Создать сейф',async()=>{
        if(!pass.value.trim()||(!proof&&pass.value.trim().length<16)){
          message.textContent='Для нового сейфа нужно не менее 16 символов.';return;
        }
        if(repeat&&pass.value!==repeat.value){message.textContent='Фразы различаются.';return}
        go.disabled=true;
        message.textContent='Проверяем…';
        try {
          const pending=proof?unlock(pass.value,proof):setup(pass.value);
          pass.value='';
          if(repeat)repeat.value='';
          const result=await pending;
          if(!active())return;
          if(!proof)await commit(result.ops);
          if(!active())return;
          key=proof?result:result.key;
          await list();
        }catch{
          if(!active())return;
          go.disabled=false;
          message.textContent=proof?'Неверная мастер-фраза или повреждённый сейф.':
            'Не удалось подтвердить создание. Откройте вкладку заново и проверьте состояние.';
        }
      },true);
      (repeat||pass).onkeydown=e=>{if(e.key==='Enter')go.click()};
    }
    async function list(){
      if(!active()||!key)return;
      const panel=page('Личный сейф');
      node(panel,'p','Автоблокировка через 2 минуты бездействия.','muted');
      if(canWrite)button(panel,'Добавить секрет',()=>edit(),true);
      const items=rows.filter(r=>r.id!==header);
      if(!items.length)node(panel,'p','Здесь можно хранить пароли и ключи доступа.');
      for(const row of items){
        let title;
        try{
          title=(await unseal(key,row)).title;
          if(typeof title!=='string')invalid();
        }catch{
          if(active()&&panel.isConnected)node(panel,'p','Нарушена целостность записи. Проверьте резервную копию.');
          continue;
        }
        if(!active()||!panel.isConnected)return;
        button(panel,title,()=>edit(row));
      }
    }
    async function edit(row){
      const panel=page(row?'Секрет':'Новый секрет');
      let data={title:'',login:'',secret:'',note:''};
      try{if(row)data=await unseal(key,row)}
      catch{if(active()&&panel.isConnected)node(panel,'p','Не удалось расшифровать запись.');return}
      if(!active()||!panel.isConnected)return;
      const title=field(panel,'Название'),login=field(panel,'Логин или сервис');
      const secret=field(panel,'Пароль или ключ','textarea');
      const note=field(panel,'Комментарий','textarea');
      title.value=data.title; login.value=data.login; note.value=data.note;
      // Textareas normalize line breaks. Preserve existing CRLF on unrelated edits.
      secret.value=data.secret;
      let modified=false;
      secret.oninput=()=>{modified=true};
      secret.hidden=true;
      const reveal=button(panel,'Показать секрет',()=>{
        secret.hidden=!secret.hidden;
        reveal.textContent=secret.hidden?'Показать секрет':'Скрыть секрет';
      });
      if(!row)reveal.click();
      for(const el of [title,login,secret,note])el.readOnly=!canWrite;
      const message=node(panel,'div');
      message.setAttribute('role','status');
      const buttons=node(panel,'div','','row');
      const back=button(buttons,'Назад',list);
      if(!canWrite)return;
      const save=button(buttons,'Сохранить',async()=>{
        if(!title.value.trim()||!secret.value){message.textContent='Заполните название и секрет.';return}
        back.disabled=save.disabled=true;
        const payload={title:title.value.trim(),login:login.value,secret:modified||!row?secret.value:data.secret,note:note.value};
        try{
          const op=await operation(key,payload,row);
          if(!active())return;
          const result=await commit([op]);
          if(!active())return;
          rows=[result.records[0],...rows.filter(r=>r.id!==op.id)];
          await list();
        }catch(err){
          if(!active())return;
          message.textContent=err instanceof RangeError?'Сократите запись до 64 КиБ вместе с полями.':
            'Сохранение не подтверждено. Проверьте связь и откройте сейф заново, чтобы сверить версию.';
          back.disabled=false;
          save.disabled=!(err instanceof RangeError);
        }
      },true);
    }
    init().catch(()=>{
      if(!active())return;
      clear();
      node(root,'p','Сейф недоступен. Проверьте права, подключение и целостность записей.');
    });
  };
})();
