'use strict';
(function(){
  const palettes={date:[['soon','До 6 месяцев','#187765'],['year','7–12 месяцев','#4e92a1'],['two','13–24 месяца','#c09536'],['later','Более 24 месяцев','#b96b4a'],['ready','Готов по данным источника','#3767a1'],['past','Плановый срок прошёл','#7a657b'],['unknown','Срок не подтверждён','#8b9292']],price:[['low','До $120 000','#187765'],['medium','$120 000–150 000','#4e92a1'],['high','$150 000–180 000','#c09536'],['premium','Более $180 000','#b96b4a'],['unknown','Цена не подтверждена','#8b9292']]};
  function classify(p,{mode='date',typology=1,snapshotAt=new Date().toISOString()}={}){
    let key='unknown';
    if(mode==='price'){
      const n=p.prices?.[typology],check=p.fieldChecks?.['prices.'+typology];
      if(n>0&&(!check||check.status==='confirmed'))key=n<=120000?'low':n<=150000?'medium':n<=180000?'high':'premium';
    }else{
      const check=p.fieldChecks?.date,verified=check?check.status==='confirmed':p.dateVerified;
      if((!p.fieldChecks?.stage||p.fieldChecks.stage.status==='confirmed')&&/(?:a estrenar|terminado|finalizado|готов)/i.test(p.stage||''))key='ready';
      else if(verified&&/^(0[1-9]|1[0-2])\.20\d{2}$/.test(p.date||'')){
        const [m,y]=p.date.split('.').map(Number),base=new Date(snapshotAt);
        const months=(y-base.getUTCFullYear())*12+m-(base.getUTCMonth()+1);
        key=months<0?'past':months<=6?'soon':months<=12?'year':months<=24?'two':'later';
      }
    }
    const item=palettes[mode==='price'?'price':'date'].find(x=>x[0]===key);
    return {key,label:item[1],color:item[2]};
  }
  window.MapLegends={classify,palettes};
})();
