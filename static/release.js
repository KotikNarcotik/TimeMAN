(()=>{
 const person=el=>{
    const name=el.dataset.person.toLowerCase();
    let hash=0;
    for(const c of name)hash=(hash*31+c.codePointAt(0))>>>0;
    el.style.background=['#555dae','#287675','#906332','#7861ac','#3b6b95','#a14e69','#40805d'][hash%7];
    el.style.color='white';
 };
 document.querySelectorAll('[data-person]').forEach(person);
 const feed=document.querySelector('#chat-thread .team-message-list');
 if(feed)new MutationObserver(events=>{
    for(const event of events)for(const el of event.addedNodes)
       el.querySelectorAll?.('[data-person]').forEach(person);
 }).observe(feed,{childList:true});
 const copy=document.querySelector('[data-copy-link]');
 if(copy)copy.onclick=async()=>{
    const field=copy.previousElementSibling;
    try{await navigator.clipboard.writeText(field.value);copy.textContent='Скопировано'}
    catch{field.select();copy.textContent='Ссылка выделена'}
 };
 const trigger=document.querySelector('.roster-trigger');
 if(trigger){
    const menu=document.getElementById('roster-menu');
    const search=menu.querySelector('input[type=search]');
    const users=[...menu.querySelectorAll('[data-nick]')];
    function toggle(show){
        trigger.setAttribute('aria-expanded',String(show));
        menu.hidden=!show;
        if(show){
            if(search){search.value='';search.oninput()}
            menu.scrollTop=0;
            (search||menu.querySelector('button')).focus({preventScroll:true});
        }
    }
    trigger.onclick=()=>toggle(menu.hidden);
    if(search){
        search.oninput=()=>{
            const q=search.value.trim().replace(/^@/,'').toLowerCase();
            users.forEach(b=>b.hidden=!b.dataset.nick.toLowerCase().includes(q));
            menu.querySelector('small').hidden=users.some(b=>!b.hidden);
        };
        search.onkeydown=e=>{
            if(e.key==='Enter'){
                e.preventDefault();
                users.find(b=>!b.hidden)?.click();
            }
        };
    }
    for(const type of ['pointerdown','focusin'])document.addEventListener(type,e=>{
        if(!menu.hidden&&!trigger.parentElement.contains(e.target))toggle(false);
    });
    document.addEventListener('keydown',e=>{
        if(e.key==='Escape'&&!menu.hidden){toggle(false);trigger.focus()}
    });
 }
 const id=new URLSearchParams(location.search).get('responsible');
 if(id&&document.querySelector('.roster-filter')){
    for(const link of document.querySelectorAll('.view-btn,.phone-views a,.phone-nav a[href*="view=calendar"]')){
        const url=new URL(link.href);
        url.searchParams.set('responsible',id);
        link.href=url.href;
    }
 }
})();