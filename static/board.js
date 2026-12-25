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
        events:{url:'/api/calendar_tasks',extraParams:{project_id:box.dataset.pid}},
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
    calendar.render();
})();