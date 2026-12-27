(() => {
 const panel=document.querySelector('.timeline');
 if(!panel)return;
 const box=panel.querySelector('.timeline-window'),status=panel.querySelector('p');
 const day=86400000, num=s=>Date.parse(s+'T00:00:00Z')/day;
 const iso=n=>new Date(n*day).toISOString().slice(0,10);
 const format=(n,month='short')=>new Date(n*day).toLocaleDateString('ru-RU',{timeZone:'UTC',day:'numeric',month,year:'numeric'});
 const today=num(panel.dataset.today);
 const compact=matchMedia('(max-width:760px)');
 const unit=compact.matches?30:36,collapsed=new Set();
 panel.style.setProperty('--tick',unit+'px');
 const byId=new Map();
 const observer=new ResizeObserver(()=>box.onscroll?.());
 observer.observe(box);
 let messageTimer;
 function message(text='',temporary=false){
    clearTimeout(messageTimer);
    status.textContent=text;
    if(temporary)messageTimer=setTimeout(()=>message(),2500);
 }
 let tasks=[],first,last,busy=false;
 function el(parent,cls,text,tag='div'){
    const n=document.createElement(tag); n.className=cls;
    if(text!=null)n.textContent=text;
    parent.append(n);return n;
 }
 function draw(center=false){
    const x=box.scrollLeft,y=box.scrollTop;
    box.replaceChildren();
    const sheet=el(box,'tl-sheet'),head=el(sheet,'tl-head');
    const monthTitle=el(head,'tl-name');
    const dates=el(head,'tl-axis');
    sheet.style.setProperty('--span',((last-first+1)*unit)+'px');
    sheet.style.setProperty('--now',((today-first)*unit+unit/2)+'px');
    function fillDates(){
     const dayAtLeft=first+Math.round(box.scrollLeft/unit);
     monthTitle.textContent=new Date(dayAtLeft*day).toLocaleDateString('ru-RU',{timeZone:'UTC',month:'long',year:'numeric'});
     const from=Math.max(first,first+Math.floor(box.scrollLeft/unit)-12);
     const to=Math.min(last,from+Math.ceil(box.clientWidth/unit)+24);
     if(dates.childElementCount&&Number(dates.dataset.size)===box.clientWidth&&Math.abs(Number(dates.dataset.from)-from)<6)return;
     dates.dataset.from=from;dates.dataset.size=box.clientWidth;
     dates.replaceChildren();
     dates.style.paddingLeft=(from-first)*unit+'px';
     for(let d=from;d<=to;d++){
        const date=new Date(d*day),week=date.getUTCDay();
        const cell=el(dates,d===today?'is-today':week===6||!week?'weekend':'');
        if(d===first||date.getUTCDate()===1||date.getUTCDate()===15)
            el(cell,'',date.toLocaleDateString('ru-RU',{month:'long',year:'numeric',timeZone:'UTC'}),'strong');
        el(cell,'',date.getUTCDate(),'span');cell.title=format(d,'long');
     }
    }
    box.onscroll=()=>fillDates();
    const hidden=new Set(),rows=new Map(),parents=new Set(tasks.map(t=>t.parent));
    for(const t of tasks){
        if(hidden.has(t.parent)||collapsed.has(t.parent)){hidden.add(t.id);continue}
        const row=el(sheet,'tl-row');
        rows.set(t.id,rows.size);
        const label=el(row,'tl-name'),track=el(row,'tl-track');
        label.style.paddingLeft=(compact.matches?5+t.level*5:12+Math.min(t.level,4)*14)+'px';
        if(t.level)el(label,'ph ph-arrow-elbow-down-right',null,'i');
        if(t.total&&parents.has(t.id)){
            const fold=el(label,collapsed.has(t.id)?'ph ph-caret-right':'ph ph-caret-down',null,'button');
            fold.title=collapsed.has(t.id)?'Раскрыть ветку':'Свернуть ветку';
            fold.setAttribute('aria-expanded',!collapsed.has(t.id));
            fold.onclick=()=>{if(busy)return;collapsed.has(t.id)?collapsed.delete(t.id):collapsed.add(t.id);draw()};
        }
        const link=el(label,'',t.name,'a');link.href='/task/'+t.id;link.title=t.name;
        const sub=[];
        if(t.parent&&!compact.matches)sub.push('Ветка «'+t.parentName+'»');
        if(t.total)sub.push(t.progress+'%');
        if(compact.matches)sub.push(new Date(num(t.end)*day).toLocaleDateString('ru-RU',{timeZone:'UTC',day:'numeric',month:'short'}));
        if(t.locked)sub.push('Заблокирована');
        if(sub.length)el(link,'',sub.join(' · '),'small');
        if(t.dependencies.length)label.title='Зависит от задач · '+t.dependencies.map(id=>byId.get(id)?.name).join(', ');
        const jump=el(label,'tl-jump',new Date(num(t.end)*day).toLocaleDateString('ru-RU',{timeZone:'UTC',day:'numeric',month:'short'}),'button');
        jump.title='Показать дедлайн · '+format(num(t.end));
        jump.onclick=()=>box.scrollLeft=(num(t.end)-first-2)*unit;
        const bar=el(track,'tl-bar'+(t.locked?' locked':t.finished?' done':t.total?' root':t.parent?' child':''),null,'button');
        bar.disabled=!t.editable;
        bar.style.setProperty('--progress',t.progress+'%');
        el(bar,'tl-start',null,'i');el(bar,'',t.progress+'%','span');el(bar,'tl-end',null,'i');
        const a=num(t.start),b=num(t.end);
        function position(s,e){
            bar.style.left=(s-first)*unit+2+'px';
            bar.style.width=(e-s+1)*unit-4+'px';
            bar.title=t.name+' · '+format(s)+' — '+format(e);
            bar.setAttribute('aria-label',bar.title);
        }
        position(a,b);
        async function commit(s,e){
            if(s===a&&e===b){message();return}
            busy=true;
            try{
                const r=await fetch('/api/gantt_tasks/'+t.id,{method:'POST',body:new URLSearchParams({start:iso(s),end:iso(e),oldStart:t.start,oldEnd:t.end})});
                if(!r.ok||r.redirected)throw Error();
                t.start=iso(s);t.end=iso(e);
                message('Сохранено · '+t.name+' · '+format(s)+' — '+format(e),true);
                last=Math.max(last,e+14);
                draw();
            } catch {position(a,b);status.textContent='Не удалось сохранить срок. Обнови страницу и проверь права на задачу.'}
            finally{busy=false}
        }
        bar.onpointerdown=ev=>{
            if(busy||ev.button!==0||!t.editable)return;
            ev.preventDefault();
            const mode=ev.target.className,origin=ev.clientX+box.scrollLeft;
            let s=a,e=b;
            bar.setPointerCapture(ev.pointerId);
            bar.classList.add('moving');
            bar.onpointermove=p=>{
                const delta=Math.round((p.clientX+box.scrollLeft-origin)/unit);
                if(mode==='tl-start')s=Math.max(first,Math.min(b,a+delta));
                else if(mode==='tl-end')e=Math.min(last,Math.max(a,b+delta));
                else {s=Math.max(first,Math.min(last-b+a,a+delta));e=s+b-a}
                position(s,e);message(format(s)+' — '+format(e));
            };
            bar.onpointerup=()=>{bar.onpointermove=null;bar.classList.remove('moving');commit(s,e)};
            bar.onpointercancel=()=>{bar.onpointermove=null;bar.classList.remove('moving');position(a,b);message()};
        };
        bar.onkeydown=ev=>{
            if(busy||!['ArrowLeft','ArrowRight'].includes(ev.key))return;
            ev.preventDefault();
            const end=Math.min(last,Math.max(a,b+(ev.key==='ArrowLeft'?-1:1)));
            commit(a,end);
        };
    }
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.classList.add('tl-links');sheet.append(svg);
    for(const t of tasks)for(const id of t.dependencies){
        if(!rows.has(t.id)||!rows.has(id))continue;
        const x1=(num(byId.get(id).end)-first+1)*unit-2,x2=(num(t.start)-first)*unit+2;
        const y1=rows.get(id)*56+28,y2=rows.get(t.id)*56+28,mid=y1+Math.sign(y2-y1)*28;
        const path=document.createElementNS(svg.namespaceURI,'path');
        path.setAttribute('d','M'+x1+' '+y1+' h8 V'+mid+' H'+(x2-8)+' V'+y2+' H'+x2+' l-5 -4 m5 4 l-5 4');
        svg.append(path);
    }
    box.scrollLeft=center?(today-first-(compact.matches?1:3))*unit:x;box.scrollTop=y;fillDates();
 }
 async function load(){
    const r=await fetch('/api/gantt_tasks?'+new URLSearchParams({project_id:panel.dataset.project,responsible:new URLSearchParams(location.search).get('responsible')||''}));
    tasks=await r.json();
    tasks.forEach(t=>byId.set(t.id,t));
    if(!tasks.length){status.textContent='Укажи дедлайн в задаче, и она появится здесь.';return}
    first=Math.min(today,...tasks.map(t=>num(t.start)))-21;
    last=Math.max(today,...tasks.map(t=>num(t.end)))+42;
    
    message(tasks.some(t=>t.editable)?'':'Только просмотр');
    const now=panel.querySelector('[data-now]');
    now.onclick=()=>box.scrollLeft=(today-first-(compact.matches?1:3))*unit;
    for(const n of [-1,1]){
        const b=document.createElement('button');
        b.className='btn-secondary tl-week';
        b.textContent=n<0?'‹ Неделя':'Неделя ›';
        b.setAttribute('aria-label',n<0?'Предыдущая неделя':'Следующая неделя');
        b.onclick=()=>box.scrollBy({left:n*7*unit});
        if(n<0)now.before(b);else now.after(b);
    }
    draw(true);
 }
 load().catch(()=>status.textContent='Не удалось загрузить диаграмму. Обнови страницу.');
})();