(() => {
    const $=s=>document.querySelector(s);
    const root=document.documentElement;
    const sidebar=$('#sidebar'), open=$('#drawer-open'), close=$('#sidebar-toggle');
    const small=matchMedia('(max-width:960px)');
    const main=$('.main-content'), dock=$('.bottom-right-widget');
    let opener=open;
    function drawer(value,focus=false){
        if(value)opener=document.activeElement===$('#phone-menu')?$('#phone-menu'):open;
        root.classList.toggle('drawer-visible',value);
        sidebar.inert=small.matches&&!value;
        main.inert=dock.inert=$('.phone-nav').inert=value;
        $('#phone-menu').setAttribute('aria-expanded',String(value));
        open.setAttribute('aria-expanded',String(value));
        if(small.matches){
            close.title='Закрыть меню';
            close.setAttribute('aria-expanded',String(value));
            if(focus)(value?close:opener).focus({preventScroll:true});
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
    const header=$('.top-bar');
    function updateHeader(){
        header.classList.toggle('is-scrolled',narrow.matches && window.scrollY>2);
    }
    window.addEventListener('scroll',updateHeader,{passive:true});
    narrow.addEventListener('change',updateHeader);
    updateHeader();
    function searchLayout(){
        if(narrow.matches){
            $('.search-box').prepend(filter);
            $('.top-actions').before(dock,$('#theme-toggle'));
            filter.querySelector('.search-input').placeholder='Поиск в текущем разделе';
            globalInput.placeholder='Поиск по всем задачам';
        }else{
            $('.top-actions').prepend(filter);
            $('.phone-nav').after(dock);
            $('.top-actions').append($('#theme-toggle'));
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
    document.querySelectorAll('.view-btn').forEach((a,i)=>a.setAttribute('aria-label',['Доска','Список','Календарь','Диаграмма Ганта','Дерево задач'][i]));
    const views=$('.phone-views');
    document.addEventListener('click',e=>{
        if(!views.contains(e.target)||e.target.closest('a'))views.open=false;
    },true);
    document.addEventListener('keydown',e=>{
        if(e.key==='Escape'&&views.open){
            views.open=false;
            views.querySelector('summary').focus();
        }
    });
    narrow.addEventListener('change',()=>views.open=false);
    const compose=$('#phone-compose'), slot=$('#add-slot'), add=$('#phone-add');
    const form=slot?.querySelector('.add-task-container');
    $('#phone-menu').onclick=()=>drawer(true,true);
    if(form){
        add.onclick=()=>{
            compose.append(form);
            compose.showModal();
            form.querySelector('.main-input').focus();
        };
        compose.querySelector('button').onclick=()=>compose.close();
        compose.addEventListener('click',e=>{
            if(e.target===compose && e.clientY<compose.getBoundingClientRect().top)compose.close();
        });
        compose.onclose=()=>slot.append(form);
        narrow.addEventListener('change',()=>{if(!narrow.matches)compose.close()});
    }else add.hidden=true;
    const board=$('.kanban-board');
    // Resolve each gesture once so opening the drawer never changes columns.
    let swipe=null;
    main.addEventListener('touchstart',e=>{
        swipe=null;
        if(!narrow.matches||e.touches.length!==1||
           e.target.closest('input,textarea,select,[contenteditable],.notif-dropdown,.tl-bar'))return;
        const {clientX:x,clientY:y}=e.touches[0];
        swipe={x,y,onBoard:board?.contains(e.target)};
    },{passive:true});
    main.addEventListener('touchcancel',()=>{swipe=null},{passive:true});
    main.addEventListener('touchend',e=>{
        const start=swipe;
        swipe=null;
        if(!start||!narrow.matches||e.touches.length||main.inert)return;
        const dx=e.changedTouches[0].clientX-start.x;
        const dy=e.changedTouches[0].clientY-start.y;
        if(Math.abs(dx)<=Math.max(55,Math.abs(dy)*2))return;
        if(dx>0&&start.x<=48){
            views.open=false;
            drawer(true,true);
        }else if(start.onBoard){
            const active=$('.phone-stages [aria-pressed=true]');
            const next=dx<0?active?.nextElementSibling:active?.previousElementSibling;
            next?.click();
        }
    },{passive:true});
    if(board){
        const tabs=[...document.querySelectorAll('[data-column]')];
        const cols=[...board.querySelectorAll('.kanban-column')];
        const key='column:'+location.pathname+location.search;
        let index=Math.max(0,tabs.findIndex(b=>b.dataset.column===sessionStorage.getItem(key)));
        function select(i){
            index=i;
            tabs.forEach((b,n)=>{
                b.setAttribute('aria-pressed',String(n===i));
                cols[n].classList.toggle('phone-current',n===i);
            });
            sessionStorage.setItem(key,tabs[i].dataset.column);
        }
        tabs.forEach((b,i)=>b.onclick=()=>select(i));
        select(index);
        narrow.addEventListener('change',()=>{
            board.querySelectorAll('.kanban-list').forEach(el=>window.Sortable?.get(el)?.option('disabled',narrow.matches));
        });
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