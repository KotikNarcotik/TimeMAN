(() => {
    const $=s=>document.querySelector(s);
    const root=document.documentElement;
    const sidebar=$('#sidebar'), open=$('#drawer-open'), close=$('#sidebar-toggle');
    const small=matchMedia('(max-width:960px)');
    const main=$('.main-content'), dock=$('.bottom-right-widget');
    function drawer(value,focus=false){
        root.classList.toggle('drawer-visible',value);
        sidebar.inert=small.matches&&!value;
        main.inert=dock.inert=value;
        open.setAttribute('aria-expanded',String(value));
        if(small.matches){
            close.title='Закрыть меню';
            close.setAttribute('aria-expanded',String(value));
            if(focus)(value?close:open).focus({preventScroll:true});
        }
    }
    function layout(){
        root.classList.toggle('sidebar-collapsed',!small.matches&&localStorage.getItem('sidebar')==='collapsed');
        drawer(false);
        if(!small.matches)syncSide();
    }
    small.addEventListener('change',layout);
    layout();
    open.onclick=()=>drawer(true,true);
    $('.drawer-dim').onclick=()=>drawer(false,true);
    close.addEventListener('click',()=>{if(small.matches)drawer(false,true)});
    sidebar.addEventListener('click',e=>{
        if(small.matches&&e.target.closest('.sidebar-footer button'))drawer(false);
    });
    document.addEventListener('keydown',e=>{
        if(e.key==='Escape'&&root.classList.contains('drawer-visible')&&!$('dialog[open]')&&!$('.custom-select.open'))drawer(false,true);
    },true);
    const narrow=matchMedia('(max-width:700px)');
    const filter=$('.top-actions .search-form'), globalInput=$('#global-search-input');
    const originalPlaceholder=globalInput.placeholder;
    function searchLayout(){
        if(narrow.matches){
            $('.search-box').prepend(filter);
            filter.querySelector('.search-input').placeholder='Поиск в текущем разделе';
            globalInput.placeholder='Поиск по всем задачам';
        }else{
            $('.top-actions').prepend(filter);
            filter.querySelector('.search-input').placeholder='Поиск...';
            globalInput.placeholder=originalPlaceholder;
        }
    }
    narrow.addEventListener('change',searchLayout);
    searchLayout();
    $('#phone-search').onclick=()=>{
        $('#search-modal').classList.add('active');
        $('#global-search-input').focus();
    };
    document.querySelectorAll('.view-btn').forEach((a,i)=>a.setAttribute('aria-label',['Доска','Список','Календарь','Диаграмма Ганта'][i]));
    const board=$('.kanban-board');
    if(board){
        const tabs=[...document.querySelectorAll('[data-column]')];
        const cols=[...board.querySelectorAll('.kanban-column')];
        const update=()=>{
            const distance=cols.map(c=>Math.abs(c.getBoundingClientRect().left-board.getBoundingClientRect().left-12));
            const index=distance.indexOf(Math.min(...distance));
            tabs.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
        };
        tabs.forEach((b,i)=>b.onclick=()=>{
            board.scrollTo({left:cols[i].offsetLeft-cols[0].offsetLeft,behavior:root.matches('[data-hide~=motion]')||matchMedia('(prefers-reduced-motion:reduce)').matches?'instant':'smooth'});
        });
        board.addEventListener('scroll',update,{passive:true});
        new ResizeObserver(update).observe(board);
        update();
    }
    document.addEventListener('click',async e=>{
        const b=e.target.closest('[data-move]');
        if(!b)return;
        b.disabled=true;
        try{
            const r=await fetch('/api/move_task/'+b.dataset.move+'/'+b.dataset.stage,{method:'POST'});
            const data=await r.json();
            if(r.ok&&data.success)location.reload();
            else alert(data.error||'Не удалось изменить статус');
        }catch{alert('Проверь подключение к сайту')}
        finally{b.disabled=false}
    });

    // Keep native scrolling for the wheel, keyboard and touch. Only the handle is custom.
    for(const area of sidebar.querySelectorAll('.sidebar-projects')){
        const rail=document.createElement('div'), thumb=document.createElement('div');
        rail.className='tm-rail';
        rail.setAttribute('aria-hidden','true');
        rail.append(thumb);
        sidebar.append(rail);
        let travel=0,range=0;
        function position(){
            if(range>0)thumb.style.transform='translateY('+area.scrollTop*travel/range+'px)';
        }
        function measure(){
            const height=area.clientHeight-12;
            range=area.scrollHeight-area.clientHeight;
            rail.hidden=range<=1||height<30;
            if(rail.hidden)return;
            rail.style.top=area.offsetTop+6+'px';
            rail.style.height=height+'px';
            const size=Math.max(26,height*area.clientHeight/area.scrollHeight);
            thumb.style.height=size+'px';
            travel=height-size;
            position();
        }
        let delta=0;
        function move(e){
            if(travel>0)area.scrollTop=(e.clientY-rail.getBoundingClientRect().top-delta)*range/travel;
        }
        rail.onpointerdown=e=>{
            if(e.button!==0)return;
            e.preventDefault();
            delta=e.target===thumb?e.clientY-thumb.getBoundingClientRect().top:thumb.offsetHeight/2;
            rail.setPointerCapture(e.pointerId);
            move(e);
        };
        rail.onpointermove=e=>{if(rail.hasPointerCapture(e.pointerId))move(e)};
        rail.onwheel=e=>{e.preventDefault();area.scrollTop+=e.deltaY};
        const observer=new ResizeObserver(measure);
        observer.observe(area);
        for(const child of area.children)observer.observe(child);
        area.addEventListener('scroll',position,{passive:true});
        area.classList.add('tm-scroller');
        measure();
    }
})();