'use strict';
(function(){
  const baseline=JSON.parse(JSON.stringify(window.PROJECTS));
  const snapshots=new Map();let selectedVersion='',busy=false;
  const $=id=>document.getElementById(id);
  const label=meta=>new Intl.DateTimeFormat('ru-RU',{dateStyle:'medium',timeStyle:'medium',timeZone:'Europe/Lisbon'}).format(new Date(meta.snapshotCreatedAt))+' · Лиссабон';
  function signature(s){return JSON.stringify(s.projects.map(p=>[p.id,p.prices,p.garage,p.date,p.stage,p.expenses,p.fieldChecks,p.availability]));}
  function register(snapshot){
    const old=snapshots.get(snapshot.meta.version);
    if(old&&signature(old)!==signature(snapshot))throw Error('Для одного номера версии получены разные данные.');
    if(!old)snapshots.set(snapshot.meta.version,snapshot);
    return snapshot;
  }
  function list(){return [...snapshots.values()].sort((a,b)=>a.meta.snapshotCreatedAt.localeCompare(b.meta.snapshotCreatedAt));}
  function updateControls(){
    const select=$('snapshotSelect');select.replaceChildren();
    for(const s of list().reverse()){const option=document.createElement('option');option.value=s.meta.version;option.textContent=label(s.meta);select.append(option);}
    if(selectedVersion)select.value=selectedVersion;
    if(window.CatalogAnalytics)CatalogAnalytics.render({snapshots:list(),baseline,onSelect:id=>{showTab('catalog');selectProject(Number(id));$('detail').scrollIntoView({block:'nearest'});}});
  }
  function activate(version){
    const s=snapshots.get(version);if(!s)return;
    selectedVersion=version;$('snapshotSelect').value=version;
    window.PROJECTS.splice(0,window.PROJECTS.length,...JSON.parse(JSON.stringify(s.projects)));
    if(typeof map!=='undefined'&&map)map.closePopup();
    if(typeof selected==='number'&&!s.projects.some(p=>p.id===selected))selected=s.projects.some(p=>p.id===26)?26:s.projects[0].id;
    if($('catalogTotal'))$('catalogTotal').textContent=String(s.projects.length);
    $('edition').textContent='Снапшот '+label(s.meta);
    $('snapshotTime').textContent='Время снапшота: '+label(s.meta)+'. Версия '+s.meta.version;
    const errors=s.projects.filter(p=>p.refreshState?.status==='error').length;
    $('dataStatus').textContent=errors?'Ошибки источников: '+errors+'. Сохранены предыдущие значения с их датами.':'Цены из выбранного снапшота. Непереподтверждённые поля отмечены отдельно.';
    if(window.render)render();
    if(window.setSnapshotForMap)setSnapshotForMap(s.meta.snapshotCreatedAt);
    if(window.detail){const p=s.projects.find(p=>p.id===(typeof selected==='number'?selected:26));if(p)detail(p);}
    $('dataStatus').classList.remove('stale');
  }
  function showTab(name){
    const analytic=name==='analytics';$('catalogView').hidden=analytic;$('analyticsView').hidden=!analytic;
    $('catalogTab').setAttribute('aria-selected',String(!analytic));$('analyticsTab').setAttribute('aria-selected',String(analytic));
  }
  async function fetchCSV(relative,{allowSubset=false}={}){
    const url=new URL(relative,document.baseURI);url.searchParams.set('v',String(Date.now()));
    const response=await fetch(url,{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(20000)});
    if(!response.ok)throw Error('HTTP '+response.status);
    const text=await response.text();if(text.length>1000000||/^\s*</.test(text))throw Error('Вместо CSV получена другая страница.');
    return CatalogCSV.decode(text,baseline,{allowSubset});
  }
  async function bootstrap(){
    try{
      const current=await fetchCSV('data/projects.csv');register(current);activate(current.meta.version);updateControls();
      const url=new URL('data/snapshots.json',document.baseURI);url.searchParams.set('v',String(Date.now()));
      const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(15000)});if(!response.ok)throw Error('Список истории недоступен.');
      const manifest=await response.json();
      if(manifest.schemaVersion!==1||!Array.isArray(manifest.snapshots)||manifest.snapshots.length>300)throw Error('Неверный список снапшотов.');
      const results=await Promise.allSettled(manifest.snapshots.map(async entry=>{
        if(!/^snapshots\/[A-Za-z0-9_-]+\.csv$/.test(entry.url))throw Error('Неизвестный путь снапшота.');
        if(entry.version===current.meta.version){if(entry.createdAt!==current.meta.snapshotCreatedAt)throw Error('Дата снапшота не совпадает.');return;}
        const s=await fetchCSV('data/'+entry.url,{allowSubset:true});
        if(s.meta.version!==entry.version||s.meta.snapshotCreatedAt!==entry.createdAt)throw Error('Версия снапшота не совпадает с историей.');
        register(s);
      }));
      const rejected=results.filter(x=>x.status==='rejected').length;
      if(rejected)$('importStatus').textContent='Не удалось загрузить снапшотов: '+rejected+'. Остальные версии доступны.';
      updateControls();
    }catch(error){
      if(!snapshots.size){
        if(window.CATALOG_META){try{register({meta:window.CATALOG_META,projects:baseline});activate(window.CATALOG_META.version);updateControls();}catch(_){}}
        $('edition').textContent='Резервная версия';
        $('dataStatus').textContent='Не удалось загрузить опубликованный CSV: '+error.message+' Показана встроенная версия '+(window.CATALOG_META?label(window.CATALOG_META):'06.11.2026')+'.';$('dataStatus').classList.add('stale');
      }else $('importStatus').textContent='Текущая версия загружена; история недоступна: '+error.message;
    }
  }
  $('snapshotSelect').addEventListener('change',event=>activate(event.target.value));
  $('snapshotFiles').addEventListener('change',async event=>{
    if(busy)return;busy=true;let added=0;const failures=[];
    for(const file of [...event.target.files].slice(0,100)){
      try{if(file.size>1000000)throw Error('файл больше 1 МБ');const snapshot=CatalogCSV.decode(await file.text(),baseline,{allowSubset:true});const had=snapshots.has(snapshot.meta.version);register(snapshot);if(!had)added++;}
      catch(error){failures.push(file.name+': '+error.message);}
    }
    $('importStatus').textContent='Добавлено версий: '+added+'. '+(failures.length?'Ошибки: '+failures.join('; '):'Файлы используются только в этой вкладке браузера.');
    updateControls();event.target.value='';busy=false;
  });
  document.querySelectorAll('header nav a').forEach(a=>a.addEventListener('click',()=>showTab('catalog')));
  $('catalogTab').addEventListener('click',()=>showTab('catalog'));$('analyticsTab').addEventListener('click',()=>showTab('analytics'));
  window.CatalogStore={list,activate,register,showTab};bootstrap();
})();
