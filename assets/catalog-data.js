'use strict';
// The CSV is the only mutable public data file. Project identity and tax evidence
// stay in the reviewed catalogue metadata and are never inferred from price data.
(function () {
  const fields = ['prices.0','prices.1','prices.2','garage','date','stage','expenses'];
  const values = ['studio_usd','one_bed_usd','two_bed_usd','garage_usd','delivery','stage','expenses'];
  const headers = ['schema_version','version','snapshot_created_at','id','name',...values];
  for (const field of fields) for (const suffix of ['status','checked_at','attempted_at']) headers.push(field.replace('.','_')+'_'+suffix);
  headers.push('source_url','source_list_date','availability_total','availability_status','availability_checked_at','last_attempt_at','refresh_status','refresh_message');
  function parse(text) {
    text=text.replace(/^\uFEFF/,'');
    const rows=[]; let row=[],cell='',quoted=false,closed=false;
    for(let i=0;i<text.length;i++) {
      const c=text[i];
      if(quoted) {if(c==='"'){if(text[i+1]==='"'){cell+='"';i++;}else{quoted=false;closed=true;}}else cell+=c;continue;}
      if(c==='"'){if(cell||closed)throw Error('Некорректные кавычки в CSV.');quoted=true;continue;}
      if(c===','||c==='\r'||c==='\n'){row.push(cell);cell='';closed=false;if(c!==','){rows.push(row);row=[];if(c==='\r'&&text[i+1]==='\n')i++;}continue;}
      if(closed)throw Error('Текст после закрывающей кавычки CSV.');
      cell+=c;
    }
    if(quoted)throw Error('Не закрыты кавычки CSV.');
    if(cell||row.length) {row.push(cell);rows.push(row);}
    return rows;
  }
  function iso(s,required=false) {
    if(!s&&!required)return '';
    if(!required&&/^\d{4}-\d{2}-\d{2}$/.test(s))s+='T00:00:00Z';
    if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(s)||!Number.isFinite(Date.parse(s)))throw Error('Неверная дата CSV.');
    if(new Date(s.slice(0,10)+'T00:00:00Z').toISOString().slice(0,10)!==s.slice(0,10))throw Error('Несуществующая календарная дата CSV.');
    return s;
  }
  function decode(text,baseline,{allowSubset=false}={}) {
    const rows=parse(text),head=rows.shift();
    if(JSON.stringify(head)!==JSON.stringify(headers))throw Error('Файл данных имеет неизвестную схему.');
    // Older snapshots can contain a reviewed subset. Current data stays strict:
    // callers must explicitly opt in when reading a historical snapshot.
    if(!rows.length||rows.length>baseline.length||(!allowSubset&&rows.length!==baseline.length))throw Error('CSV содержит неполный список проектов.');
    const known=new Map(baseline.map(p=>[p.id,p])),seen=new Set();let meta;
    const projects=rows.map(cells=>{
      if(cells.length!==headers.length)throw Error('Повреждена строка CSV.');
      const r=Object.fromEntries(headers.map((h,i)=>[h,cells[i]])),id=Number(r.id),base=known.get(id);
      if(r.schema_version!=='1'||!base||seen.has(id)||r.name!==base.name||r.source_url!==base.links[0].url)throw Error('Не совпадает идентификатор или источник проекта.');
      seen.add(id);
      const current={schemaVersion:1,version:r.version,snapshotCreatedAt:iso(r.snapshot_created_at,true)};
      if(!current.version||(meta&&JSON.stringify(current)!==JSON.stringify(meta)))throw Error('В CSV смешаны версии.');
      meta=current;
      const p=JSON.parse(JSON.stringify(base));p.fieldChecks={};
      fields.forEach((f,i)=>{
        let value=r[values[i]],pre=f.replace('.','_');
        if(i<4){if(value&&!/^\d{1,8}(?:\.\d{1,2})?$/.test(value))throw Error('Неправильный формат цены.');value=value?Number(value):(f==='garage'?null:0);if(value>10000000)throw Error('Цена вне допустимого диапазона.');}
        else if(value.length>500)throw Error('Слишком длинное значение CSV.');
        if(f==='date'&&value&&!/^(0[1-9]|1[0-2])\.20\d{2}$/.test(value))throw Error('Неизвестный формат срока сдачи.');
        const status=r[pre+'_status'];if(!['confirmed','retained','unavailable'].includes(status))throw Error('Неизвестный статус проверки.');
        p.fieldChecks[f]={status,checkedAt:iso(r[pre+'_checked_at']),attemptedAt:iso(r[pre+'_attempted_at']),source:r.source_url};
        if(f.startsWith('prices.'))p.prices[Number(f.at(-1))]=value;else p[f]=value;
      });
      if(!['baseline','ok','partial','error'].includes(r.refresh_status))throw Error('Неизвестный результат проверки.');
      p.refreshState={status:r.refresh_status,message:r.refresh_message.slice(0,2000),attemptedAt:iso(r.last_attempt_at),sourceListDate:r.source_list_date.slice(0,100)};
      if(r.availability_total&&!/^\d{1,5}$/.test(r.availability_total))throw Error('Неверное количество квартир.');
      if(!['confirmed','retained','unknown'].includes(r.availability_status))throw Error('Неверный статус наличия квартир.');
      p.availability={availableTotal:r.availability_total?Number(r.availability_total):null,status:r.availability_status,checkedAt:iso(r.availability_checked_at),source:r.source_url};
      if(r.refresh_status!=='error'&&r.refresh_status!=='baseline')p.links[0].check='Основной источник прочитан '+r.last_attempt_at.slice(0,10);
      p.dateVerified=p.fieldChecks.date.status==='confirmed';p.garageVerified=p.fieldChecks.garage.status==='confirmed';
      return p;
    });
    return {projects,meta};
  }
  async function load(baseline){
    const url=new URL('data/projects.csv',location.href);url.searchParams.set('v',Date.now().toString());
    const response=await fetch(url,{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(20000)});
    if(!response.ok)throw Error('Файл данных недоступен (HTTP '+response.status+').');
    const text=await response.text();if(text.length>1000000||/^\s*</.test(text))throw Error('Сервер вернул другую страницу вместо CSV.');
    return decode(text,baseline);
  }
  window.CatalogCSV={parse,decode,load,headers};
})();
