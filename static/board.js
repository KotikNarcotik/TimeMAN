(() => {
    const $ = (s,p=document) => p.querySelector(s);
    const labels = {todo:'В планах',in_progress:'В работе',review:'На проверке',done:'Готово'};
    const dateText = day => day ? day.slice(0,10).split('-').reverse().join('.') : 'Без срока';
    function toast(text) {
        const node=document.createElement('div');
        node.className='team-alert save-toast error-toast';
        node.setAttribute('role','status');
        node.textContent=text;
        document.body.append(node);
        setTimeout(()=>node.remove(),3800);
    }
    const input=$('#global-search-input'), results=$('#search-results');
    let timer, controller;
    input.addEventListener('input',()=>{
        clearTimeout(timer);
        controller?.abort();
        const q=input.value.trim();
        results.replaceChildren();
        if(!q)return;
        results.textContent='Ищем задачи…';
        timer=setTimeout(async()=>{
            controller=new AbortController();
            try{
                const r=await fetch('/api/search_tasks?q='+encodeURIComponent(q),{signal:controller.signal});
                if(!r.ok)throw Error();
                const tasks=await r.json();
                if(input.value.trim()!==q)return;
                results.replaceChildren();
                if(!tasks.length)results.textContent='Задач с таким названием нет';
                for(const t of tasks){
                    const a=document.createElement('a'), meta=document.createElement('small');
                    a.className='search-result-item';
                    a.href='/task/'+t.id;
                    a.textContent=t.title;
                    meta.textContent=[t.project||'Инбокс',labels[t.status],dateText(t.due_date),t.due_time].filter(Boolean).join(' · ');
                    a.append(meta);results.append(a);
                }
            }catch(e){if(e.name!=='AbortError')results.textContent='Не удалось загрузить результаты'}
        },300);
    });
    const sorters=[];
    if(window.Sortable)document.querySelectorAll('.order-projects').forEach(group=>{
        sorters.push(new Sortable(group,{
            animation:document.documentElement.dataset.hide?.includes('motion')||matchMedia('(prefers-reduced-motion: reduce)').matches?0:160,
            handle:'.project-item',delayOnTouchOnly:true,delay:180,
            async onEnd(e){
                if(e.oldIndex===e.newIndex)return;
                const ids=Array.from(document.querySelectorAll('.order-projects [data-pid]'),n=>+n.dataset.pid);
                sorters.forEach(s=>s.option('disabled',true));
                try{
                    const r=await fetch('/api/projects/order',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(ids)});
                    if(!r.ok||r.redirected)throw Error();
                }catch{
                    e.item.remove();group.insertBefore(e.item,group.children[e.oldIndex]||null);
                    toast('Порядок проектов не сохранён. Обнови страницу.');
                }finally{sorters.forEach(s=>s.option('disabled',false))}
            }
        }));
    });
    const box=$('#calendar');
    if(!box)return;
    const popup=$('#cal-pop'), form=$('form[action="/add_task"]');
    let hide=false;
    const saving=new Set();
    $('button',popup).onclick=()=>popup.close();
    popup.onclick=e=>{if(e.target===popup)popup.close()};
    const scope={project_id:box.dataset.pid,responsible:new URLSearchParams(location.search).get('responsible')||''};
    const calendar=new FullCalendar.Calendar(box,{
        initialView:'dayGridMonth',initialDate:box.dataset.today,locale:'ru',firstDay:1,
        fixedWeekCount:false,height:'auto',dayMaxEvents:2,allDayText:'Весь день',
        moreLinkText:n=>'+'+n+' ещё',noEventsText:'Нет задач',eventDurationEditable:false,
        headerToolbar:{left:'prev,next today',center:'title',right:'finished dayGridMonth,dayGridWeek'},
        buttonText:{today:'Сегодня',month:'Месяц',week:'Неделя',day:'День'},
        views:{
            dayGridWeek:{dayMaxEvents:false,dayMaxEventRows:false,eventOrder:'start,title',buttonText:'Неделя'},
            timeGridDay:{slotDuration:'00:30:00',slotLabelInterval:'01:00:00',nowIndicator:true,
                scrollTime:'08:00:00',dayHeaders:false,slotLabelFormat:{hour:'2-digit',minute:'2-digit',hour12:false},
                eventMinHeight:38,allDayText:'Без времени'}
        },
        dayHeaderContent(info){
            if(info.view.type!=='dayGridWeek')return info.text;
            const button=document.createElement('button');
            button.type='button';
            button.className='week-heading';
            button.title='Расписание на день';
            button.textContent=info.date.toLocaleDateString('ru-RU',{weekday:'short'});
            const number=document.createElement('b');
            number.textContent=info.date.getDate();
            button.append(number);
            button.onclick=e=>{e.stopPropagation();calendar.changeView('timeGridDay',info.date)};
            return {domNodes:[button]};
        },
        eventContent(info){
            if(info.view.type!=='dayGridWeek')return true;
            const card=document.createElement('div');
            card.className='week-note';
            const time=document.createElement('small'),title=document.createElement('span'),project=document.createElement('small');
            time.textContent=info.event.extendedProps.clock||'Без времени';
            title.className='fc-event-title';
            title.textContent=info.event.title;
            project.textContent=info.event.extendedProps.project;
            card.append(time,title,project);
            return {domNodes:[card]};
        },
        customButtons:{finished:{text:'Скрыть готовые',hint:'Выполненные задачи',click(){
            hide=!hide;
            const btn=$('.fc-finished-button',box);
            btn.textContent=hide?'Показать готовые':'Скрыть готовые';
            btn.setAttribute('aria-pressed',String(hide));
            calendar.batchRendering(()=>calendar.getEvents().forEach(e=>{
                if(e.extendedProps.status==='done')e.setProp('display',hide?'none':'auto');
            }));
        }}},
        events:{url:'/api/calendar_tasks',extraParams:scope},
        eventDataTransform:t=>({...t,display:hide&&t.status==='done'?'none':'auto'}),
        loading(active){
            box.setAttribute('aria-busy',String(active));
        },
        eventSourceFailure:()=>toast('Не удалось получить задачи календаря'),
        datesSet({view}){
            box.dataset.mode=view.type;
            const week=$('.fc-dayGridWeek-button',box);
            if(week)week.textContent=view.type==='timeGridDay'?'К неделе':'Неделя';
            const btn=$('.fc-finished-button',box);
            if(btn)btn.textContent=hide?'Показать готовые':'Скрыть готовые';
        },
        dateClick(info){
            if(!form)return toast('У тебя нет прав на создание задач в этом проекте');
            form.elements.due_date.value=info.dateStr.slice(0,10);
            form.elements.due_time.value=info.allDay?'':info.dateStr.slice(11,16);
            form.elements.due_date.dispatchEvent(new Event('change',{bubbles:true}));
            form.scrollIntoView({block:'nearest'});
            form.elements.title.focus();
        },
        eventClassNames:({event})=>{
            const t=event.extendedProps;
            return [t.status==='done'?'cal-done':t.overdue?'cal-late':'cal-active',
                t.priority==='Высокий'?'cal-important':t.priority==='Низкий'?'cal-low':'cal-normal'];
        },
        eventDidMount({event,el}){
            el.style.setProperty('--event-tone',event.backgroundColor);
            el.title=[event.title,event.extendedProps.project,event.extendedProps.priority].join(' · ');
        },
        eventClick({event}){
            const t=event.extendedProps;
            $('h3',popup).textContent=event.title;
            $('p',popup).textContent=[t.project,labels[t.status],t.priority+' приоритет',dateText(event.startStr),t.clock].filter(Boolean).join(' · ');
            $('a',popup).href='/task/'+event.id;
            popup.showModal();
        },
        async eventDrop({event,oldEvent,revert}){
            if(saving.has(event.id))return revert();
            saving.add(event.id);
            const oldTime=oldEvent.extendedProps.clock;
            const clock=event.allDay?'':event.startStr.slice(11,16);
            try{
                const r=await fetch('/api/calendar_tasks/'+event.id,{method:'POST',
                    body:new URLSearchParams({oldDate:oldEvent.startStr.slice(0,10),oldTime,
                        date:event.startStr.slice(0,10),time:clock})});
                if(!r.ok||r.redirected)throw Error();
                event.setExtendedProp('clock',clock);
                calendar.refetchEvents();
            }catch{revert();toast('Не удалось изменить срок. Обнови календарь и проверь права.')}
            finally{saving.delete(event.id)}
        }
    });
    window.calendar=calendar;
    const compact=matchMedia('(max-width:760px)');
    const phone=document.createElement('section');
    phone.className='pocket-calendar glass-panel';
    box.before(phone);
    const day=86400000,stamp=iso=>Date.parse(iso+'T00:00:00Z');
    const iso=t=>new Date(t).toISOString().slice(0,10);
    const monday=t=>t-((new Date(t).getUTCDay()+6)%7)*day;
    const label=(t,opts)=>new Date(t).toLocaleDateString('ru-RU',{...opts,timeZone:'UTC'});
    const today=stamp(box.dataset.today);
    let selected=today,weekly=false,finished=false,range='',items=[],calendarRequest;
    const controls=document.createElement('div');
    controls.className='pocket-controls';
    phone.append(controls);
    function button(container,text,click,hint){
        const b=document.createElement('button');
        b.type='button'; b.textContent=text;b.onclick=click;
        if(hint)b.setAttribute('aria-label',hint);
        container.append(b);
        return b;
    }
    function step(n){
        const d=new Date(selected);
        selected=weekly?selected+n*7*day:Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+n,1);
        showMonth();
    }
    button(controls,'‹',()=>step(-1),'Назад');
    const heading=document.createElement('strong');
    controls.append(heading);
    button(controls,'›',()=>step(1),'Вперёд');
    const modes=document.createElement('div');
    modes.className='pocket-modes';phone.append(modes);
    button(modes,'Сегодня',()=>{selected=today;showMonth()});
    const toggle=button(modes,'Неделя',()=>{weekly=!weekly;showMonth()});
    const filter=button(modes,'Скрыть готовые',()=>{finished=!finished;showMonth()});
    const grid=document.createElement('div'),agenda=document.createElement('div');
    grid.className='pocket-grid';agenda.className='agenda';agenda.setAttribute('aria-live','polite');
    phone.append(grid,agenda);
    async function showMonth(){
        const d=new Date(selected),year=d.getUTCFullYear(),month=d.getUTCMonth();
        const first=weekly?monday(selected):monday(Date.UTC(year,month,1));
        const end=weekly?first+day*7:monday(Date.UTC(year,month+1,0))+7*day;
        heading.textContent=label(selected,{year:'numeric',month:'long'});
        toggle.textContent=weekly?'Месяц':'Неделя';
        filter.textContent=finished?'Показать готовые':'Скрыть готовые';
        if(range!==iso(first)+iso(end)){
            calendarRequest?.abort();
            calendarRequest=new AbortController();
            const signal=calendarRequest.signal;
            grid.replaceChildren();agenda.textContent='Загружаем задачи…';
            try{
                const params=new URLSearchParams({...scope,start:iso(first),end:iso(end)});
                const response=await fetch('/api/calendar_tasks?'+params,{signal});
                if(!response.ok)throw Error();
                const data=await response.json();
                if(signal.aborted)return;
                items=data;
                range=iso(first)+iso(end);
            }catch(err){
                if(!signal.aborted){
                    agenda.textContent='Не удалось открыть календарь. ';
                    button(agenda,'Повторить',showMonth);
                }
                return;
            }
        }
        grid.replaceChildren();agenda.replaceChildren();
        const grouped=new Map();
        for(const t of items){
            if(finished&&t.status==='done')continue;
            const key=t.start.slice(0,10);
            if(!grouped.has(key))grouped.set(key,[]);
            grouped.get(key).push(t);
        }
        for(const name of ['Пн','Вт','Ср','Чт','Пт','Сб','Вс']){
            const weekday=document.createElement('small');weekday.textContent=name;grid.append(weekday);
        }
        for(let t=first;t<end;t+=day){
            const date=new Date(t),rows=grouped.get(iso(t))||[];
            const b=button(grid,date.getUTCDate(),()=>{selected=t;showMonth()},
                label(t,{day:'numeric',month:'long'})+' · задач '+rows.length);
            b.classList.toggle('outside',!weekly&&date.getUTCMonth()!==month);
            if(t===today)b.setAttribute('aria-current','date');
            b.setAttribute('aria-pressed',String(t===selected));
            const marks=document.createElement('span');
            for(const color of [...new Set(rows.map(r=>r.backgroundColor))].slice(0,3)){
                const dot=document.createElement('i');dot.style.backgroundColor=color;marks.append(dot);
            }
            b.append(marks);
        }
        const title=document.createElement('header');
        title.textContent=label(selected,{weekday:'short',day:'numeric',month:'long'});
        agenda.append(title);
        if(form)button(title,'+ Задача',()=>{
            form.elements.due_date.value=iso(selected);
            form.elements.due_time.value='';
            form.elements.due_date.dispatchEvent(new Event('change',{bubbles:true}));
            if(matchMedia('(max-width:700px)').matches)document.getElementById('phone-add').click();
            else form.elements.title.focus();
        });
        const rows=grouped.get(iso(selected))||[];
        if(!rows.length){
            const empty=document.createElement('p');
            empty.textContent=finished?'Нет незавершённых задач':'На этот день задач нет';
            agenda.append(empty);
        }
        for(const task of rows.sort((a,b)=>(a.clock||'99').localeCompare(b.clock||'99'))){
            const a=document.createElement('a'),time=document.createElement('b'),body=document.createElement('span'),meta=document.createElement('small');
            a.href='/task/'+task.id;
            a.style.borderLeftColor=task.backgroundColor;
            time.textContent=task.clock||'—';
            body.textContent=task.title;
            meta.textContent=task.project+' · '+(task.overdue?'Просрочено':labels[task.status]);
            if(task.overdue)meta.className='text-red';
            body.append(meta);a.append(time,body);agenda.append(a);
        }
    }
    let rendered=false;
    function calendarLayout(){
        box.hidden=compact.matches;
        phone.hidden=!compact.matches;
        if(compact.matches)showMonth();
        else if(rendered)calendar.updateSize();
        else{calendar.render();rendered=true}
    }
    compact.addEventListener('change',calendarLayout);
    calendarLayout();
})();